"""FastAPI boundary for clothing search and market intelligence."""

from __future__ import annotations

import base64
import binascii
import logging
import os
import threading
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .auth.auth import EbayAuthError, EbayAuthConfig
from .matching.configuration import matching_service_from_env
from .market_intelligence import MarketIntelligenceService
from .market_intelligence.market import ListingMarketAssessment, MarketIntelligenceReport
from .negotiate.agent import ToolCallingNegotiationAgent
from .negotiate.seller import MockSellerModel
from .search import EbayApiError, EbayClient, NoMatchQueryStore, SearchRequest, SearchService
from .search.models import SearchListing, SearchResult
from .search.pricing import display_price_label, market_price
from .shared.models import Listing, NegotiationState
from .transaction.offer_api import MockOfferApi


logger = logging.getLogger(__name__)
_session_lock = threading.RLock()
_search_sessions: dict[str, tuple[SearchResult, MarketIntelligenceReport]] = {}
_negotiations: dict[str, "NegotiationRun"] = {}
_active_negotiation_by_search: dict[str, str] = {}


class NegotiationStartPayload(BaseModel):
    search_id: str = Field(min_length=1, max_length=64)
    listing_id: str = Field(min_length=1, max_length=200)
    budget: float = Field(gt=0, le=1_000_000)
    target_total: float | None = Field(default=None, gt=0, le=1_000_000)
    confirmed: bool


class NegotiationMessagePayload(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


class NegotiationBudgetPayload(BaseModel):
    budget: float = Field(gt=0, le=1_000_000)
    confirmed: bool


@dataclass
class NegotiationRun:
    negotiation_id: str
    search_id: str
    item_id: str
    budget_total: float
    tax_estimate_missing: bool
    agent: ToolCallingNegotiationAgent
    status: str = "running"
    message: str = "Starting the seller-model negotiation."
    error: str | None = None

    def response(self) -> dict[str, object]:
        decision = self.agent.decision_summary()
        offer_history = self.agent.offer_history()
        latest_offer = offer_history[-1] if offer_history else None
        budget_state = self.agent.budget_state
        known_costs = sum(float(cost.amount) for cost in (
            budget_state.known_shipping,
            budget_state.known_tax,
            budget_state.estimated_shipping,
            budget_state.estimated_tax,
        ) if cost is not None)
        can_accept_counter = bool(
            latest_offer
            and latest_offer["actor"] == "seller"
            and latest_offer["status"] == "PENDING"
            and latest_offer["price"] <= self.agent.budget_ceiling
        )
        can_continue = self.agent.state == NegotiationState.OFFER_SENT and self.agent.offers_sent < self.agent.max_offers
        market = self.agent.market_summary
        return {
            "negotiation_id": self.negotiation_id,
            "search_id": self.search_id,
            "listing_id": self.item_id,
            "status": self.status,
            "state": self.agent.state.value,
            "message": self.message,
            "error": self.error,
            "budget_total": self.budget_total,
            "target_total": round(self.agent.target_price + known_costs, 2),
            "target_item_price": self.agent.target_price,
            "item_offer_ceiling": self.agent.budget_ceiling,
            "tax_estimate_missing": self.tax_estimate_missing,
            "offers_sent": self.agent.offers_sent,
            "max_offers": self.agent.max_offers,
            "offers_remaining": decision["offers_remaining"],
            "budget_remaining": decision["budget_remaining"],
            "decision_action": decision["action"],
            "decision_reason_code": decision["reason_code"],
            "decision_rationale": decision["rationale"],
            "permitted_offer_range": decision["offer_range"],
            "decision_evidence": decision["evidence_refs"],
            "latest_buyer_offer": decision["latest_buyer_offer"],
            "offer_strategy": decision["offer_strategy"],
            "market_evidence": asdict(market) if market else None,
            "offer_history": offer_history,
            "can_continue": can_continue and self.status == "active",
            "can_accept_counter": can_accept_counter and self.status in {"active", "awaiting_user"},
            "can_continue_after_counter": self.status == "awaiting_user" and decision["reason_code"] in {"counter_requires_user_choice", "counter_exceeds_target"},
            "can_continue_after_no_progress": self.status == "awaiting_user" and decision["reason_code"] == "no_progress_requires_user_choice",
            "can_change_budget": self.status == "awaiting_user",
            "offer_api": {
                "negotiation_id": getattr(self.agent.offer_api, "negotiation_id", None),
                "latest_offer": getattr(self.agent.offer_api, "latest_offer", None),
            },
            "transcript": [asdict(event) for event in self.agent.history],
        }


class SearchPayload(BaseModel):
    """JSON search input; images are base64 encoded by the caller."""

    model_config = ConfigDict(extra="forbid")

    text_description: str | None = Field(default=None, max_length=1000)
    image_base64: str | None = Field(default=None, max_length=8_000_000)
    size: str = Field(min_length=1, max_length=50)
    postal_code: str = Field(pattern=r"^[0-9]{5}(?:-[0-9]{4})?$")
    category_id: str = Field(default="11450", min_length=1, max_length=30)
    brand: str | None = Field(default=None, max_length=100)
    color: str | None = Field(default=None, max_length=100)
    condition: str | None = Field(default=None, max_length=100)
    gender: str | None = Field(default=None, max_length=100)
    size_system: str = Field(default="US", min_length=2, max_length=16)
    keywords: list[str] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=40, ge=1, le=200)

    @model_validator(mode="after")
    def require_search_input(self) -> "SearchPayload":
        if not (self.text_description and self.text_description.strip()) and not self.image_base64:
            raise ValueError("Provide a text description, an image, or both")
        return self


@lru_cache(maxsize=1)
def _services() -> tuple[SearchService, MarketIntelligenceService]:
    load_dotenv(Path(__file__).with_name(".env"), override=False)
    # This app serves the user's production Browse keyset by default. Set
    # EBAY_ENVIRONMENT=sandbox explicitly when a sandbox run is intended.
    os.environ.setdefault("EBAY_ENVIRONMENT", "production")
    config = EbayAuthConfig.from_env()
    ebay = EbayClient(
        config.app_id,
        config.cert_id,
        production=config.environment == "production",
        max_retries=int(os.getenv("EBAY_MAX_RETRIES", "3")),
        retry_backoff_seconds=float(os.getenv("EBAY_RETRY_BACKOFF_SECONDS", "0.5")),
    )
    search = SearchService(
        ebay,
        matching=_build_matching_service(),
        no_match_store=NoMatchQueryStore(os.getenv("SEARCH_DB_PATH", "search.sqlite3")),
    )
    return search, MarketIntelligenceService()


def _build_matching_service():
    return matching_service_from_env()


def _listing_response(listing: object) -> dict[str, object]:
    # Explicitly omit raw eBay payloads so the API contract stays small and
    # cannot accidentally expose fields that were never intended for the UI.
    return {
        "id": listing.item_id,
        "title": listing.title,
        "url": listing.item_url,
        "image_urls": list(listing.image_urls),
        "price": listing.item_price,
        "shipping": listing.shipping_price,
        "tax": listing.tax_price,
        "display_price_label": display_price_label(listing.item_price, listing.shipping_price, listing.tax_price),
        "market_price": market_price(listing.item_price, listing.shipping_price),
        "currency": listing.currency,
        "condition": listing.condition,
        "buying_options": list(listing.buying_options),
        "aspects": listing.aspects,
        "availability": listing.availability,
        "size_normalization": listing.size_normalization,
        "listing_metadata": listing.listing_metadata,
        "description": listing.description,
        "short_description": listing.short_description,
    }


def _domain_listing(
    listing: SearchListing,
    assessment: ListingMarketAssessment | None = None,
) -> Listing:
    if listing.item_price is None:
        raise ValueError("Negotiation needs a known item price")
    try:
        item_price = float(listing.item_price)
        shipping = float(listing.shipping_price) if listing.shipping_price is not None else 0.0
    except (TypeError, ValueError) as exc:
        raise ValueError("Negotiation needs a valid item price and shipping estimate") from exc
    return Listing(
        item_id=listing.item_id,
        title=listing.title,
        price=item_price,
        shipping=shipping,
        condition=listing.condition or "Unknown",
        description=listing.description or listing.short_description or "",
        quality_score=assessment.condition.score if assessment else 100,
        item_url=listing.item_url,
    )


def _finish_run(run: NegotiationRun, result: object) -> None:
    run.message = result.message
    run.error = None
    if result.awaiting_user:
        run.status = "awaiting_user"
    elif run.agent.state in {NegotiationState.ACCEPTED, NegotiationState.CLOSED}:
        run.status = "completed"
    elif run.agent.state == NegotiationState.DECLINED:
        run.status = "declined"
    else:
        run.status = "active"
    if run.status in {"completed", "declined"}:
        with _session_lock:
            if _active_negotiation_by_search.get(run.search_id) == run.negotiation_id:
                _active_negotiation_by_search.pop(run.search_id, None)


def _run_agent(negotiation_id: str, action: str, message: str | None = None) -> None:
    with _session_lock:
        run = _negotiations.get(negotiation_id)
        if run is None or run.status == "stopped":
            return
    try:
        if action == "start":
            result = run.agent.start(user_approved=True)
        elif action == "continue":
            result = run.agent.continue_run()
        elif action == "respond":
            result = run.agent.resume_user(message or "")
        elif action == "budget-change":
            if message is None:
                raise RuntimeError("A confirmed total budget is required")
            run.agent.change_total_budget(float(message))
            run.budget_total = float(run.agent.budget_state.user_total_budget.amount)
            result = run.agent.continue_run()
        else:
            raise RuntimeError("Unsupported negotiation action")
        _finish_run(run, result)
    except Exception:
        logger.exception("Seller-model negotiation run failed")
        run.status = "error"
        run.error = "The seller-model run failed. Check the backend logs and configuration, then try again."
        with _session_lock:
            if _active_negotiation_by_search.get(run.search_id) == run.negotiation_id:
                _active_negotiation_by_search.pop(run.search_id, None)


def create_app() -> FastAPI:
    app = FastAPI(title="Second Look API", version="0.1.0")
    origins = [
        origin.strip()
        for origin in os.getenv("FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
        if origin.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/search")
    def search(payload: SearchPayload) -> dict[str, object]:
        try:
            image_base64 = payload.image_base64
            if image_base64:
                try:
                    base64.b64decode(image_base64, validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise HTTPException(status_code=422, detail="image_base64 must be valid base64") from exc

            request = SearchRequest(
                text_description=payload.text_description,
                image_base64=image_base64,
                size=payload.size,
                size_system=payload.size_system,
                postal_code=payload.postal_code,
                category_id=payload.category_id,
                brand=payload.brand,
                color=payload.color,
                condition=payload.condition,
                gender=payload.gender,
                keywords=tuple(payload.keywords),
                limit=payload.limit,
            )
            search_service, market_service = _services()
            result = search_service.search(request)
            report = market_service.analyze(
                result.listings,
                result.matches,
                search_service=search_service,
                search_request=request,
            )
        except EbayAuthError as exc:
            raise HTTPException(
                status_code=503,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc
        except EbayApiError as exc:
            raise HTTPException(
                status_code=503 if exc.status_code == 429 else 502,
                detail={
                    "code": "EBAY_RATE_LIMITED" if exc.status_code == 429 else "EBAY_REQUEST_FAILED",
                    "message": "eBay is rate limiting search requests" if exc.status_code == 429 else "eBay search could not be completed",
                },
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        match_by_id = {match.listing.item_id: match for match in result.matches}
        assessment_by_id = {assessment.item_id: assessment for assessment in report.assessments}
        search_id = uuid4().hex
        with _session_lock:
            _search_sessions[search_id] = (result, report)
        listings = []
        for listing in result.listings:
            match = match_by_id.get(listing.item_id)
            assessment = assessment_by_id.get(listing.item_id)
            listings.append(
                {
                    **_listing_response(listing),
                    "match": {
                        "score": match.match_score,
                        "label": match.match_label,
                        "raw_score": match.raw_score,
                        "evidence": asdict(match.evidence),
                    } if match else None,
                    "market": asdict(assessment) if assessment else None,
                }
            )

        return {
            "search_id": search_id,
            "query": result.query_text,
            "searched_by": list(result.searched_by),
            "total_candidates": result.total_candidates,
            "warnings": list(result.warnings) + list(report.warnings),
            "listings": listings,
            "market": asdict(report),
        }

    @app.post("/api/negotiations")
    def start_negotiation(
        payload: NegotiationStartPayload,
        background_tasks: BackgroundTasks,
    ) -> dict[str, object]:
        from .negotiate.state import BudgetState, ConditionWarning, ListingAvailability, Money

        if not payload.confirmed:
            raise HTTPException(status_code=400, detail="Explicit confirmation is required")
        with _session_lock:
            stored = _search_sessions.get(payload.search_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Search session not found; run the search again")
            if any(run.status in {"running", "active", "awaiting_user", "queued"} for run in _negotiations.values()):
                raise HTTPException(status_code=409, detail="Only one negotiation may be active at a time")

            search_result, report = stored
            listing_by_id = {listing.item_id: listing for listing in search_result.listings}
            target = listing_by_id.get(payload.listing_id)
            if target is None:
                raise HTTPException(status_code=404, detail="Listing is not part of this search")
            if target.availability in {"UNAVAILABLE", "OUT_OF_STOCK", "TEMPORARILY_OUT_OF_STOCK", "SOLD_OUT", "ENDED", "DELETED"}:
                raise HTTPException(status_code=409, detail="This listing is no longer available")
            if target.shipping_price is None:
                raise HTTPException(status_code=422, detail="A shipping estimate is required for the budget check")

            assessment_by_id = {assessment.item_id: assessment for assessment in report.assessments}
            try:
                target_listing = _domain_listing(target, assessment_by_id.get(target.item_id))
                estimated_tax = float(target.tax_price) if target.tax_price is not None else 0.0
            except (ValueError, TypeError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

            item_offer_ceiling = round(payload.budget - target_listing.shipping - estimated_tax, 2)
            if item_offer_ceiling <= 0:
                raise HTTPException(
                    status_code=422,
                    detail="The budget must leave a positive amount for the item after estimated shipping and tax.",
                )

            comparable_ids = set(report.comparable_listing_ids)
            comparables = []
            for item_id, candidate in listing_by_id.items():
                if item_id == target.item_id or (comparable_ids and item_id not in comparable_ids):
                    continue
                try:
                    comparables.append(_domain_listing(candidate, assessment_by_id.get(item_id)))
                except ValueError:
                    continue
            if not comparables:
                comparables = [target_listing]

            target_price = min(round(target_listing.price * 0.80, 2), item_offer_ceiling)
            target_item_price = target_price
            if payload.target_total is not None:
                if payload.target_total > payload.budget:
                    raise HTTPException(status_code=422, detail="The target total price cannot exceed the maximum total price.")
                target_item_price = round(payload.target_total - target_listing.shipping - estimated_tax, 2)
                if target_item_price <= 0:
                    raise HTTPException(
                        status_code=422,
                        detail="The target total price must leave a positive amount for the item after known shipping and tax.",
                    )
            currency_code = target.currency or "USD"
            if target.availability in {"AVAILABLE", "IN_STOCK"}:
                availability = ListingAvailability.AVAILABLE
            elif target.availability in {"UNAVAILABLE", "OUT_OF_STOCK", "TEMPORARILY_OUT_OF_STOCK", "SOLD_OUT", "ENDED", "DELETED"}:
                availability = ListingAvailability.UNAVAILABLE
            else:
                availability = ListingAvailability.UNKNOWN
            target_assessment = assessment_by_id.get(target.item_id)
            condition_warnings = tuple(
                ConditionWarning(warning, "market_intelligence")
                for warning in (target_assessment.condition.warnings if target_assessment else ())
            )
            agent = ToolCallingNegotiationAgent(
                listing=target_listing,
                comparable_listings=comparables,
                target_price=target_item_price,
                budget_ceiling=item_offer_ceiling,
                budget_state=BudgetState(
                    user_total_budget=Money(payload.budget, currency_code),
                    known_shipping=Money(target_listing.shipping, currency_code),
                    estimated_tax=Money(estimated_tax, currency_code) if target.tax_price is not None else None,
                ),
                listing_availability=availability,
                condition_warnings=condition_warnings,
                offer_api=MockOfferApi(
                    target_listing,
                    MockSellerModel(reservation_price=round(target_listing.price * 0.85, 2)),
                    currency=currency_code,
                    eligible="BEST_OFFER" in target.buying_options,
                ),
                max_offers=5,
            )
            negotiation_id = uuid4().hex
            run = NegotiationRun(
                negotiation_id=negotiation_id,
                search_id=payload.search_id,
                item_id=target.item_id,
                budget_total=round(payload.budget, 2),
                tax_estimate_missing=target.tax_price is None,
                agent=agent,
            )
            _negotiations[negotiation_id] = run
            _active_negotiation_by_search[payload.search_id] = negotiation_id

        background_tasks.add_task(_run_agent, negotiation_id, "start")
        return run.response()

    @app.get("/api/negotiations/{negotiation_id}")
    def get_negotiation(negotiation_id: str) -> dict[str, object]:
        with _session_lock:
            run = _negotiations.get(negotiation_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Negotiation not found")
        return run.response()

    @app.post("/api/negotiations/{negotiation_id}/continue")
    def continue_negotiation(negotiation_id: str, background_tasks: BackgroundTasks) -> dict[str, object]:
        with _session_lock:
            run = _negotiations.get(negotiation_id)
            if run is None:
                raise HTTPException(status_code=404, detail="Negotiation not found")
            if run.status != "active" or run.agent.state != NegotiationState.OFFER_SENT:
                raise HTTPException(status_code=409, detail="Negotiation is not ready to continue")
            if run.agent.offers_sent >= run.agent.max_offers:
                run.status = "declined"
                run.message = "The five buyer-offer limit has been reached."
                _active_negotiation_by_search.pop(run.search_id, None)
                return run.response()
            run.status = "running"
        background_tasks.add_task(_run_agent, negotiation_id, "continue")
        return run.response()

    @app.post("/api/negotiations/{negotiation_id}/respond")
    def respond_to_negotiation(
        negotiation_id: str,
        payload: NegotiationMessagePayload,
        background_tasks: BackgroundTasks,
    ) -> dict[str, object]:
        with _session_lock:
            run = _negotiations.get(negotiation_id)
            if run is None:
                raise HTTPException(status_code=404, detail="Negotiation not found")
            if run.status != "awaiting_user" or run.agent.state != NegotiationState.USER_INPUT_REQUIRED:
                raise HTTPException(status_code=409, detail="Negotiation is not waiting for user input")
            run.status = "running"
        background_tasks.add_task(_run_agent, negotiation_id, "respond", payload.message)
        return run.response()

    @app.post("/api/negotiations/{negotiation_id}/budget")
    def change_negotiation_budget(
        negotiation_id: str,
        payload: NegotiationBudgetPayload,
        background_tasks: BackgroundTasks,
    ) -> dict[str, object]:
        if not payload.confirmed:
            raise HTTPException(status_code=400, detail="Confirm the revised total budget before applying it")
        with _session_lock:
            run = _negotiations.get(negotiation_id)
            if run is None:
                raise HTTPException(status_code=404, detail="Negotiation not found")
            if run.status != "awaiting_user" or run.agent.state != NegotiationState.USER_INPUT_REQUIRED:
                raise HTTPException(status_code=409, detail="Budget can be changed only while the agent is waiting for user input")
            try:
                # Validate before queueing so the UI receives an immediate useful error.
                current_budget = run.agent.budget_state.user_total_budget
                shipping_tax_total = current_budget.amount - run.agent.budget_ceiling
                if payload.budget <= float(shipping_tax_total):
                    raise ValueError("The new budget must leave a positive amount for the item after known shipping and tax estimates")
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            run.status = "running"
        background_tasks.add_task(_run_agent, negotiation_id, "budget-change", f"{payload.budget:.2f}")
        return run.response()

    @app.post("/api/negotiations/{negotiation_id}/accept-counter")
    def accept_simulated_counter(negotiation_id: str) -> dict[str, object]:
        with _session_lock:
            run = _negotiations.get(negotiation_id)
            if run is None:
                raise HTTPException(status_code=404, detail="Negotiation not found")
            if run.status != "active" or not run.response()["can_accept_counter"]:
                raise HTTPException(status_code=409, detail="No simulated counteroffer is ready to accept")
            run.agent.approve_counter_acceptance()
            result = run.agent.execute_tool("accept_counteroffer", {}, source="user")
            if not result.get("ok"):
                raise HTTPException(status_code=409, detail=str(result.get("error", "Counteroffer cannot be accepted")))
            run.agent.execute_tool("close_deal", {})
            run.status = "completed"
            run.message = "The counteroffer was accepted in the seller-model simulation. No purchase was made."
            _active_negotiation_by_search.pop(run.search_id, None)
        return run.response()

    @app.post("/api/negotiations/{negotiation_id}/stop")
    def stop_negotiation(negotiation_id: str) -> dict[str, object]:
        with _session_lock:
            run = _negotiations.get(negotiation_id)
            if run is None:
                raise HTTPException(status_code=404, detail="Negotiation not found")
            if run.status == "running":
                raise HTTPException(status_code=409, detail="Wait for the current seller-model step to finish")
            run.agent.execute_tool("end_negotiation", {"reason": "User stopped the seller-model simulation."}, source="user")
            run.status = "stopped"
            run.message = "You stopped the seller-model simulation. No purchase was made."
            _active_negotiation_by_search.pop(run.search_id, None)
        return run.response()

    return app


app = create_app()

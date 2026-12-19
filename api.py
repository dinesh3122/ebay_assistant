"""FastAPI boundary for clothing search and market intelligence."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import os
import threading
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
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
from .negotiate.agent import NegotiationAgentService, NegotiationRunResult
from .negotiate.seller import MockSellerModel
from .negotiate.state import (
    AuthorizedAction,
    CostEstimate,
    CostEstimateStatus,
    ListingAvailability,
    ListingFacts,
    MarketPriceDistribution,
    Money,
    NegotiationAuditEvent,
    NegotiationContext,
    OfferActor,
    OfferKind,
)
from .negotiate.tools import NegotiationToolContext, NegotiationToolbox
from .search import EbayApiError, EbayClient, NoMatchQueryStore, SearchRequest, SearchService
from .search.demo import DemoSearchService
from .search.models import SearchListing, SearchResult
from .search.pricing import display_price_label, market_price
from .shared.models import Listing
from .transaction.offer_api import MockOfferApi


logger = logging.getLogger(__name__)
_session_lock = threading.RLock()
_search_sessions: dict[str, tuple[SearchResult, MarketIntelligenceReport, str]] = {}
_negotiations: dict[str, "NegotiationRun"] = {}
_active_negotiation_by_search: dict[str, str] = {}


class NegotiationStartPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    search_id: str = Field(min_length=1, max_length=64)
    listing_id: str = Field(min_length=1, max_length=200)
    target_total: float = Field(gt=0, le=1_000_000)
    confirmed: bool


class NegotiationResumePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choice: str = Field(min_length=1, max_length=40)
    target_total: float | None = Field(default=None, gt=0, le=1_000_000)


@dataclass
class NegotiationRun:
    negotiation_id: str
    search_id: str
    item_id: str
    context: NegotiationToolContext
    agent_service: NegotiationAgentService
    error: str | None = None

    def response(self) -> dict[str, object]:
        state = self.context.state
        decision_evidence = next(
            (
                list(event.evidence)
                for event in reversed(state.audit_events)
                if event.actor == "agent_guardrail"
            ),
            [],
        )
        offer_history = _serialize_offer_history(state.offer_history)
        latest_buyer = next(
            (
                event for event in reversed(state.offer_history)
                if event.actor is OfferActor.BUYER and event.kind in {OfferKind.OFFER, OfferKind.COUNTER}
            ),
            None,
        )
        distribution = state.market_distribution
        market = None if distribution is None else {
            "sample_size": distribution.sample_size,
            "median_price": float(distribution.median_total.amount),
            "first_quartile": float(distribution.first_quartile_total.amount),
            "third_quartile": float(distribution.third_quartile_total.amount),
            "standard_deviation": float(distribution.standard_deviation.amount),
            "confidence": distribution.confidence,
            "source": distribution.source,
            "currency": distribution.median_total.currency,
        }
        shipping_missing = state.listing.shipping.status is CostEstimateStatus.UNKNOWN
        tax_missing = state.listing.tax.status is CostEstimateStatus.UNKNOWN
        return {
            "negotiation_id": self.negotiation_id,
            "search_id": self.search_id,
            "listing_id": self.item_id,
            "status": self.context.status,
            "state": self.context.decision_action,
            "message": self.context.message,
            "error": self.error,
            "target_total": float(state.target_total.amount),
            "currency": state.target_total.currency,
            "shipping_estimate_missing": shipping_missing,
            "tax_estimate_missing": tax_missing,
            "offers_sent": state.buyer_offers_sent,
            "max_offers": state.buyer_offer_limit,
            "offers_remaining": state.offers_remaining,
            "decision_action": self.context.decision_action,
            "decision_reason_code": self.context.decision_reason_code,
            "decision_rationale": self.context.decision_rationale,
            "decision_evidence": decision_evidence,
            "latest_buyer_offer": None if latest_buyer is None else {
                "price": float(latest_buyer.item_price.amount),
                "estimated_total": None if latest_buyer.total_price is None else float(latest_buyer.total_price.amount),
                "currency": latest_buyer.item_price.currency,
            },
            "market_evidence": market,
            "offer_history": offer_history,
            "pending_question": self.context.pending_question,
            "trace": [
                {
                    "actor": event.actor,
                    "event_type": event.event_type,
                    "message": event.message,
                    "created_at": event.created_at.isoformat() if event.created_at else None,
                    "evidence": list(event.evidence),
                }
                for event in state.audit_events
            ],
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


def _demo_mode_enabled() -> bool:
    return os.getenv("EBAY_DEMO_MODE", "").strip().lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def _services() -> tuple[SearchService | DemoSearchService, MarketIntelligenceService]:
    load_dotenv(Path(__file__).with_name(".env"), override=False)
    if _demo_mode_enabled():
        return DemoSearchService(), MarketIntelligenceService()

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


def _availability_from_status(status: object) -> ListingAvailability:
    value = str(status or "UNKNOWN").upper()
    if value in {"AVAILABLE", "IN_STOCK"}:
        return ListingAvailability.AVAILABLE
    if value in {"UNAVAILABLE", "OUT_OF_STOCK", "TEMPORARILY_OUT_OF_STOCK", "SOLD_OUT", "ENDED", "DELETED"}:
        return ListingAvailability.UNAVAILABLE
    return ListingAvailability.UNKNOWN


def _create_availability_checker(search_service: object, postal_code: str):
    def check(listing: ListingFacts) -> ListingAvailability:
        check_method = getattr(search_service, "check_availability", None)
        status = check_method(listing.item_id, postal_code=postal_code) if callable(check_method) else listing.availability.value
        return _availability_from_status(status)

    return check


def _create_negotiation_tool_context(
    state: NegotiationContext,
    offer_api: MockOfferApi,
    availability_check,
) -> NegotiationToolContext:
    return NegotiationToolContext(
        state=state,
        offer_api=offer_api,
        availability_check=availability_check,
        turn_delay_seconds=max(0.0, float(os.getenv("NEGOTIATION_TURN_DELAY_SECONDS", "10"))),
    )


def _create_negotiation_agent_service() -> NegotiationAgentService:
    return NegotiationAgentService(max_turns=12)


def _market_distribution(report: MarketIntelligenceReport, currency: str) -> MarketPriceDistribution | None:
    summary = report.market_summary
    if summary is None or summary.sample_size < 1:
        return None
    return MarketPriceDistribution(
        sample_size=summary.sample_size,
        median_total=Money(summary.median_price, currency),
        first_quartile_total=Money(summary.first_quartile, currency),
        third_quartile_total=Money(summary.third_quartile, currency),
        standard_deviation=Money(summary.standard_deviation, currency),
        source=report.source,
        confidence=0.90 if report.sample_sufficient else 0.55,
    )


def _serialize_offer_history(events) -> list[dict[str, object]]:
    serialized: list[dict[str, object]] = []
    for index, event in enumerate(events):
        if event.actor is OfferActor.BUYER and event.kind is OfferKind.ACCEPTED:
            continue
        status = event.kind.value.upper()
        if event.actor is OfferActor.BUYER and event.kind in {OfferKind.OFFER, OfferKind.COUNTER}:
            next_event = events[index + 1] if index + 1 < len(events) else None
            status = {
                OfferKind.COUNTER: "COUNTERED",
                OfferKind.ACCEPTED: "SELLER_ACCEPTED",
                OfferKind.DECLINED: "DECLINED",
            }.get(next_event.kind, "PENDING") if next_event and next_event.actor is OfferActor.SELLER else "PENDING"
        elif event.actor is OfferActor.SELLER and event.kind is OfferKind.COUNTER:
            if any(
                later.actor is OfferActor.BUYER
                and later.kind is OfferKind.ACCEPTED
                and later.offer_id == event.offer_id
                for later in events[index + 1:]
            ):
                status = "ACCEPTED"
            else:
                status = "PENDING"
        elif event.kind is OfferKind.ACCEPTED:
            status = "SELLER_ACCEPTED"
        serialized.append(
            {
                "offer_id": event.offer_id or f"event-{index}",
                "actor": event.actor.value,
                "price": float(event.item_price.amount),
                "estimated_total": float(event.total_price.amount) if event.total_price else None,
                "currency": event.item_price.currency,
                "message": event.message,
                "created_at": event.created_at.isoformat() if event.created_at else None,
                "status": status,
            }
        )
    return serialized


def _finish_run(run: NegotiationRun, result: NegotiationRunResult) -> None:
    with run.context._control_lock:
        if run.context.stop_requested:
            run.context.status = "stopped"
            run.context.message = "You stopped the local simulation. No purchase was made."
            run.context.decision_action = "stop"
            run.context.decision_reason_code = "user_stopped"
            run.context.decision_rationale = run.context.message
            run.context.pending_question = None
            run.error = None
            return
        run.context.status = result.status
        run.context.message = result.message
        run.context.decision_action = result.decision_action
        run.context.decision_reason_code = result.reason_code
        run.context.decision_rationale = result.rationale
        run.context.pending_question = result.pending_question
        run.error = result.message if result.status == "error" else None
        terminal = run.context.status in {"completed", "stopped", "error"}
    if terminal:
        with _session_lock:
            if _active_negotiation_by_search.get(run.search_id) == run.negotiation_id:
                _active_negotiation_by_search.pop(run.search_id, None)


def _run_agent(negotiation_id: str) -> None:
    with _session_lock:
        run = _negotiations.get(negotiation_id)
        if run is None or run.context.status == "stopped":
            return
    try:
        result = asyncio.run(run.agent_service.run(run.context))
        _finish_run(run, result)
    except Exception as exc:
        # Keep provider/network exception text out of logs and user-visible data.
        logger.error("Negotiation agent orchestration failed (%s)", type(exc).__name__)
        with run.context._control_lock:
            if run.context.stop_requested:
                run.context.status = "stopped"
                run.context.message = "You stopped the local simulation. No purchase was made."
                run.context.decision_action = "stop"
                run.context.decision_reason_code = "user_stopped"
                run.context.decision_rationale = run.context.message
                run.context.pending_question = None
                return
            run.context.status = "error"
            run.context.message = "The negotiation agent failed safely. No further offer was sent."
            run.context.decision_action = "stop"
            run.context.decision_reason_code = "agent_error"
            run.context.decision_rationale = "The SDK run ended without a guarded terminal outcome."
            run.error = "The negotiation agent failed safely. No further offer was sent."
            audit = NegotiationAuditEvent(
                "agent_guardrail",
                "agent_error",
                run.context.decision_rationale,
                datetime.now(timezone.utc),
            )
            run.context.state = replace(run.context.state, audit_events=run.context.state.audit_events + (audit,))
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
        demo_snapshot = None
        session_postal_code = payload.postal_code
        if isinstance(search_service, DemoSearchService):
            snapshot = search_service.snapshot
            demo_snapshot = {
                "id": snapshot.snapshot_id,
                "retrieved_at": snapshot.retrieved_at,
                "fixed_query": snapshot.fixed_query,
                "postal_code_context": snapshot.postal_code_context,
            }
            session_postal_code = snapshot.postal_code_context
        with _session_lock:
            _search_sessions[search_id] = (result, report, session_postal_code)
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

        response = {
            "search_id": search_id,
            "query": result.query_text,
            "data_mode": "demo" if demo_snapshot is not None else "live",
            "searched_by": list(result.searched_by),
            "total_candidates": result.total_candidates,
            "warnings": list(result.warnings) + list(report.warnings),
            "listings": listings,
            "market": asdict(report),
        }
        if demo_snapshot is not None:
            response["demo_snapshot"] = demo_snapshot
        return response

    @app.post("/api/negotiations")
    def start_negotiation(
        payload: NegotiationStartPayload,
        background_tasks: BackgroundTasks,
    ) -> dict[str, object]:
        if not payload.confirmed:
            raise HTTPException(status_code=400, detail="Explicit confirmation is required")
        with _session_lock:
            stored = _search_sessions.get(payload.search_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Search session not found; run the search again")
            if any(run.context.status in {"running", "active", "awaiting_user", "queued"} for run in _negotiations.values()):
                raise HTTPException(status_code=409, detail="Only one negotiation may be active at a time")

            search_result, report, postal_code = stored
            listing_by_id = {listing.item_id: listing for listing in search_result.listings}
            target = listing_by_id.get(payload.listing_id)
            if target is None:
                raise HTTPException(status_code=404, detail="Listing is not part of this search")
            if "BEST_OFFER" not in target.buying_options:
                raise HTTPException(status_code=409, detail="This listing does not support offers")

            assessment_by_id = {assessment.item_id: assessment for assessment in report.assessments}
            try:
                target_listing = _domain_listing(target, assessment_by_id.get(target.item_id))
                currency_code = target.currency or "USD"
                target_price = Money(target.item_price, currency_code)
                target_total = Money(payload.target_total, currency_code)
            except (ValueError, TypeError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

            availability = _availability_from_status(target.availability)
            shipping = (
                CostEstimate(Money(target.shipping_price, currency_code), CostEstimateStatus.ESTIMATED, "eBay Browse estimate")
                if target.shipping_price is not None
                else CostEstimate(None, CostEstimateStatus.UNKNOWN)
            )
            tax = (
                CostEstimate(Money(target.tax_price, currency_code), CostEstimateStatus.ESTIMATED, "eBay Browse estimate")
                if target.tax_price is not None
                else CostEstimate(None, CostEstimateStatus.UNKNOWN)
            )
            listing_facts = ListingFacts(
                item_id=target.item_id,
                title=target.title,
                asking_price=target_price,
                shipping=shipping,
                tax=tax,
                availability=availability,
                availability_checked_at=datetime.now(timezone.utc),
            )
            target_assessment = assessment_by_id.get(target.item_id)
            context = NegotiationContext(
                listing=listing_facts,
                target_total=target_total,
                approved_actions=frozenset(
                    {
                        AuthorizedAction.SEND_SIMULATED_OFFERS,
                        AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET,
                    }
                ),
                market_distribution=_market_distribution(report, currency_code),
                market_target_total=(
                    Money(report.market_summary.first_quartile, currency_code)
                    if report.market_summary is not None
                    else None
                ),
                market_evidence=tuple(
                    (
                        f"comparable_item_id:{comp.item_id}; "
                        f"item_price:{comp.item_price} {comp.currency or currency_code}; "
                        f"shipping_estimate:{comp.shipping_price if comp.shipping_price is not None else 'unknown'}"
                    )
                    for comparable_id in report.comparable_listing_ids
                    if (comp := listing_by_id.get(comparable_id)) is not None
                ),
                condition_warnings=tuple(
                    target_assessment.condition.warnings if target_assessment else ()
                ),
                observed_facts=(
                    f"item_id:{target.item_id}",
                    f"asking_price:{target.item_price} {currency_code}",
                    f"availability:{target.availability}",
                ),
                seller_claims=tuple(
                    value for value in (
                        f"title:{target.title}" if target.title else None,
                        f"condition:{target.condition}" if target.condition else None,
                        (
                            f"listing_description_unverified:{(target.description or target.short_description)[:4000]}"
                            if target.description or target.short_description
                            else None
                        ),
                    ) if value
                ),
            )
            negotiation_id = uuid4().hex
            offer_api = MockOfferApi(
                target_listing,
                MockSellerModel(
                    reservation_price=round(target_listing.price * 0.85, 2),
                    seed=negotiation_id,
                ),
                currency=currency_code,
                eligible=True,
            )
            search_service, _ = _services()
            availability_check = _create_availability_checker(search_service, postal_code)
            tool_context = _create_negotiation_tool_context(context, offer_api, availability_check)
            NegotiationToolbox(tool_context).record_user_action(
                "simulation_authorized",
                "The user confirmed local simulated offers and automatic acceptance of seller counters strictly below target.",
                evidence=(f"listing_id:{target.item_id}", f"target_total:{target_total.amount:.2f} {currency_code}"),
            )
            run = NegotiationRun(
                negotiation_id=negotiation_id,
                search_id=payload.search_id,
                item_id=target.item_id,
                context=tool_context,
                agent_service=_create_negotiation_agent_service(),
            )
            _negotiations[negotiation_id] = run
            _active_negotiation_by_search[payload.search_id] = negotiation_id

        background_tasks.add_task(_run_agent, negotiation_id)
        return run.response()

    @app.get("/api/negotiations/{negotiation_id}")
    def get_negotiation(negotiation_id: str) -> dict[str, object]:
        with _session_lock:
            run = _negotiations.get(negotiation_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Negotiation not found")
        return run.response()

    @app.post("/api/negotiations/{negotiation_id}/resume")
    def resume_negotiation(
        negotiation_id: str,
        payload: NegotiationResumePayload,
        background_tasks: BackgroundTasks,
    ) -> dict[str, object]:
        with _session_lock:
            run = _negotiations.get(negotiation_id)
            if run is None:
                raise HTTPException(status_code=404, detail="Negotiation not found")
            question = run.context.pending_question
            if run.context.status != "awaiting_user" or question is None:
                raise HTTPException(status_code=409, detail="This negotiation is not waiting for a user choice")
            if payload.choice not in question.get("choices", []):
                raise HTTPException(status_code=409, detail="That choice is not available for this negotiation pause")

            toolbox = NegotiationToolbox(run.context)
            toolbox.record_user_action(
                "resume_choice",
                f"The user chose {payload.choice} in response to the pending negotiation question.",
                evidence=(f"choice:{payload.choice}",),
            )
            if payload.choice == "stop":
                toolbox.record_user_action("user_stopped", "The user stopped the local simulation before resuming.")
                run.context.status = "stopped"
                run.context.message = "You stopped the local simulation. No purchase was made."
                run.context.decision_action = "stop"
                run.context.decision_reason_code = "user_stopped"
                run.context.decision_rationale = run.context.message
                run.context.pending_question = None
                run.context.user_guidance = None
                _active_negotiation_by_search.pop(run.search_id, None)
                return run.response()

            if payload.choice == "change_target":
                if payload.target_total is None:
                    raise HTTPException(status_code=422, detail="A new all-in target total is required")
                try:
                    new_target = Money(payload.target_total, run.context.state.target_total.currency)
                except (TypeError, ValueError) as exc:
                    raise HTTPException(status_code=422, detail="The new target total is invalid") from exc
                previous_target = run.context.state.target_total
                run.context.state = replace(run.context.state, target_total=new_target)
                toolbox.record_user_action(
                    "target_changed",
                    "The user changed the all-in negotiation target.",
                    evidence=(
                        f"previous_target:{previous_target.amount:.2f} {previous_target.currency}",
                        f"new_target:{new_target.amount:.2f} {new_target.currency}",
                    ),
                )
                run.context.user_guidance = f"The user changed the all-in target to {new_target.amount:.2f} {new_target.currency}. Reinspect market evidence, then continue only within the deterministic guardrails."
                latest_seller = run.context.state.latest_seller_event
                if latest_seller is not None and NegotiationToolbox(run.context).accept_counter_with_user_approval():
                    run.context.pending_question = None
                    _active_negotiation_by_search.pop(run.search_id, None)
                    return run.response()
            elif payload.choice == "accept_counter":
                toolbox.record_user_action(
                    "counter_acceptance_authorized",
                    "The user explicitly chose to accept the eligible simulated seller counter.",
                )
                if not NegotiationToolbox(run.context).accept_counter_with_user_approval():
                    raise HTTPException(status_code=409, detail="The seller counter is not eligible for below-target acceptance")
                run.context.pending_question = None
                _active_negotiation_by_search.pop(run.search_id, None)
                return run.response()
            elif payload.choice == "retry_availability":
                run.context.user_guidance = "The user asked you to retry the listing availability check. Inspect the market, then verify availability immediately before any offer."
            elif payload.choice == "continue":
                run.context.user_guidance = "The user chose to continue. Reinspect the market and seller history, then proceed autonomously within the existing target and hard guardrails."
            else:
                raise HTTPException(status_code=409, detail="That choice is not supported")

            run.context.status = "running"
            run.context.message = "The agent resumed with the user's choice."
            run.context.decision_action = "continue"
            run.context.decision_reason_code = "user_resumed"
            run.context.decision_rationale = "The agent will continue within the existing deterministic guardrails."
            run.context.pending_question = None
            run.context.market_reviewed = False
            run.context.replan_required = False
            _active_negotiation_by_search[run.search_id] = run.negotiation_id

        background_tasks.add_task(_run_agent, negotiation_id)
        return run.response()

    @app.post("/api/negotiations/{negotiation_id}/stop")
    def stop_negotiation(negotiation_id: str) -> dict[str, object]:
        with _session_lock:
            run = _negotiations.get(negotiation_id)
            if run is None:
                raise HTTPException(status_code=404, detail="Negotiation not found")
            with run.context._control_lock:
                if run.context.status in {"running", "awaiting_user"}:
                    run.context.stop_requested = True
                    run.context.status = "stopped"
                    run.context.message = "You stopped the local simulation. No purchase was made."
                    run.context.decision_action = "stop"
                    run.context.decision_reason_code = "user_stopped"
                    run.context.decision_rationale = run.context.message
                    run.context.pending_question = None
                    NegotiationToolbox(run.context).record_user_action(
                        "user_stopped",
                        "The user stopped the local negotiation simulation.",
                    )
                    _active_negotiation_by_search.pop(run.search_id, None)
        return run.response()

    return app


app = create_app()

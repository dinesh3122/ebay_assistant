"""Deterministic local negotiation loop for the mock Offer API."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from time import sleep
from typing import Any, Callable, Protocol

from .policy import DecisionAction, DeterministicNegotiationPolicy, PolicyDecision
from .strategy import MarketAwareOfferStrategy
from .state import (
    CENT,
    AuthorizedAction,
    ListingAvailability,
    Money,
    NegotiationAuditEvent,
    NegotiationContext,
    OfferActor,
    OfferEvent,
    OfferKind,
)


class OfferApi(Protocol):
    listing: Any
    latest_offer: dict[str, Any] | None

    def makeOffer(self, input: dict[str, Any]) -> dict[str, Any]: ...
    def counterOffer(self, input: dict[str, Any]) -> dict[str, Any]: ...
    def acceptOffer(self, input: dict[str, Any]) -> dict[str, Any]: ...
    def simulateSellerResponse(self) -> dict[str, Any] | None: ...


class OfferSelector(Protocol):
    def choose(self, state: NegotiationContext, decision: PolicyDecision) -> Money | None: ...


@dataclass(frozen=True)
class NegotiationResult:
    state: NegotiationContext
    decision: PolicyDecision
    status: str
    message: str


class DeterministicNegotiationEngine:
    """Run a bounded negotiation against a local, API-shaped mock adapter."""

    def __init__(
        self,
        state: NegotiationContext,
        offer_api: OfferApi,
        *,
        policy: DeterministicNegotiationPolicy | None = None,
        offer_selector: OfferSelector | Callable[[NegotiationContext, PolicyDecision], Money | None] | None = None,
        availability_check: Callable[[Any], ListingAvailability] | None = None,
        sleeper: Callable[[float], None] = sleep,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        turn_delay_seconds: float = 10.0,
    ) -> None:
        if turn_delay_seconds < 0:
            raise ValueError("turn_delay_seconds must be non-negative")
        self.state = state
        self.offer_api = offer_api
        self.policy = policy or DeterministicNegotiationPolicy()
        self.offer_selector = offer_selector or MarketAwareOfferStrategy()
        self.availability_check = availability_check or (lambda listing: listing.availability)
        self.sleeper = sleeper
        self.clock = clock
        self.turn_delay_seconds = turn_delay_seconds
        self.last_decision: PolicyDecision | None = None
        self._stop_requested = False
        if self.state.approved_actions and not any(
            event.event_type == "authorization" for event in self.state.audit_events
        ):
            self._audit(
                "user",
                "authorization",
                "Authorized actions: " + ", ".join(sorted(action.value for action in self.state.approved_actions)),
            )

    def request_stop(self) -> None:
        """Ask the loop to stop before the next buyer offer."""

        self._stop_requested = True

    def run(self) -> NegotiationResult:
        decision = self._evaluate()
        if decision.action is not DecisionAction.CONTINUE:
            return self._result(decision)

        while decision.action is DecisionAction.CONTINUE:
            if self._stop_requested:
                decision = self._decision(
                    DecisionAction.STOP,
                    "user_stopped",
                    "The user stopped the local negotiation simulation.",
                )
                return self._result(decision)
            if decision.waiting_for_seller:
                decision = self._decision(
                    DecisionAction.ASK_USER,
                    "seller_response_missing",
                    "The local seller has not returned a response for the pending offer.",
                )
                return self._result(decision)

            if self.state.buyer_offers_sent:
                self.sleeper(self.turn_delay_seconds)
                if self._stop_requested:
                    decision = self._decision(
                        DecisionAction.STOP,
                        "user_stopped",
                        "The user stopped the local negotiation simulation.",
                    )
                    return self._result(decision)

            try:
                availability = ListingAvailability(self.availability_check(self.state.listing))
            except Exception as error:
                decision = self._decision(
                    DecisionAction.ASK_USER,
                    "availability_check_failed",
                    f"Listing availability could not be verified: {error}",
                )
                return self._result(decision)
            checked_at = self.clock()
            self.state = replace(
                self.state,
                listing=replace(
                    self.state.listing,
                    availability=availability,
                    availability_checked_at=checked_at,
                ),
            )
            self._audit(
                "availability",
                "checked",
                f"Listing availability checked: {availability.value}.",
                evidence=(self.state.listing.item_id,),
            )
            decision = self._evaluate()
            if decision.action is not DecisionAction.CONTINUE:
                return self._result(decision)

            offer_price = self._select_and_validate_offer(decision)
            if isinstance(offer_price, PolicyDecision):
                return self._result(offer_price)
            self._audit(
                "strategy",
                "offer_selected",
                f"Selected buyer offer ${offer_price.amount:.2f} {offer_price.currency}.",
                evidence=decision.evidence,
            )

            buyer_offer = self._submit_offer(offer_price)
            if isinstance(buyer_offer, PolicyDecision):
                return self._result(buyer_offer)
            self.state = replace(self.state, offer_history=self.state.offer_history + (buyer_offer,))

            try:
                response = self.offer_api.simulateSellerResponse()
            except Exception as error:  # the adapter is local; surface failures to the caller
                decision = self._decision(
                    DecisionAction.ASK_USER,
                    "seller_response_failed",
                    f"The local seller simulation failed: {error}",
                )
                return self._result(decision)
            if response is None:
                decision = self._decision(
                    DecisionAction.ASK_USER,
                    "seller_response_missing",
                    "The local seller did not return a response for the pending offer.",
                )
                return self._result(decision)

            seller_event = self._seller_event(response, buyer_offer)
            if isinstance(seller_event, PolicyDecision):
                return self._result(seller_event)
            self.state = replace(self.state, offer_history=self.state.offer_history + (seller_event,))
            self._audit(
                "seller",
                seller_event.kind.value,
                seller_event.message,
                evidence=(f"offer:{seller_event.offer_id}",) if seller_event.offer_id else (),
            )
            decision = self._evaluate()

            if decision.action is DecisionAction.ACCEPT and seller_event.kind is OfferKind.COUNTER:
                accepted = self._accept_counter(seller_event)
                if isinstance(accepted, PolicyDecision):
                    return self._result(accepted)
                self.state = replace(self.state, offer_history=self.state.offer_history + (accepted,))
                self._audit("buyer", "counter_accepted", accepted.message, evidence=(f"offer:{seller_event.offer_id}",))
                return self._result(decision)

            if decision.action is not DecisionAction.CONTINUE:
                return self._result(decision)

        return self._result(decision)

    def _evaluate(self) -> PolicyDecision:
        decision = self.policy.evaluate(self.state)
        self.last_decision = decision
        self._audit(
            "policy",
            decision.action.value,
            f"{decision.reason_code}: {decision.rationale}",
            evidence=decision.evidence,
        )
        return decision

    def _decision(self, action: DecisionAction, reason: str, rationale: str) -> PolicyDecision:
        decision = PolicyDecision(action, reason, rationale)
        self.last_decision = decision
        self._audit("policy", action.value, f"{reason}: {rationale}")
        return decision

    def _audit(
        self,
        actor: str,
        event_type: str,
        message: str,
        *,
        evidence: tuple[str, ...] = (),
    ) -> None:
        event = NegotiationAuditEvent(actor, event_type, message, self.clock(), evidence)
        self.state = replace(self.state, audit_events=self.state.audit_events + (event,))

    def _select_and_validate_offer(self, decision: PolicyDecision) -> Money | PolicyDecision:
        if callable(self.offer_selector) and not hasattr(self.offer_selector, "choose"):
            offer = self.offer_selector(self.state, decision)
        else:
            offer = self.offer_selector.choose(self.state, decision)
        if offer is None:
            return self._decision(
                DecisionAction.STOP,
                "no_improving_offer",
                "No distinct buyer offer remains within the permitted range.",
            )
        cap = decision.highest_permitted_item_offer
        last_buyer = next(
            (
                event.item_price
                for event in reversed(self.state.offer_history)
                if event.actor is OfferActor.BUYER and event.kind in {OfferKind.OFFER, OfferKind.COUNTER}
            ),
            None,
        )
        total = self.state.total_for_item_price(offer)
        if (
            cap is None
            or offer.currency != cap.currency
            or offer.amount > cap.amount
            or offer.amount >= self.state.current_seller_item_price.amount
            or (last_buyer is not None and offer.amount <= last_buyer.amount)
            or total is None
            or total.amount >= self.state.target_total.amount
        ):
            return self._decision(
                DecisionAction.STOP,
                "offer_outside_policy_range",
                "The proposed offer did not pass target, seller-price, currency, or progress validation.",
            )
        return offer

    def _submit_offer(self, price: Money) -> OfferEvent | PolicyDecision:
        latest = self.offer_api.latest_offer
        common = {
            "itemId": self.state.listing.item_id,
            "proposedPrice": {"value": float(price.amount), "currency": price.currency},
            "quantity": 1,
            "message": f"I can offer ${price.amount:.2f} for this item.",
        }
        if latest is not None and latest.get("status") == "PENDING" and latest.get("offerCreatorRole") == "SELLER":
            operation = "counterOffer"
            payload = {**common, "offerId": latest.get("offerId")}
        elif latest is None:
            operation = "makeOffer"
            payload = common
        else:
            return self._decision(
                DecisionAction.ASK_USER,
                "offer_api_state_conflict",
                "The mock Offer API does not have an actionable seller counter for the next buyer offer.",
            )

        try:
            result = self.offer_api.counterOffer(payload) if operation == "counterOffer" else self.offer_api.makeOffer(payload)
        except Exception as error:
            return self._decision(DecisionAction.ASK_USER, "offer_api_failed", f"The mock Offer API failed: {error}")
        offer = self._operation_offer(result, operation, "CounterOfferSent" if operation == "counterOffer" else "MakeOfferSent")
        if offer is None:
            return self._decision(
                DecisionAction.ASK_USER,
                "offer_api_rejected",
                f"The mock Offer API rejected the buyer offer: {result}",
            )
        total = self.state.total_for_item_price(price)
        return OfferEvent(
            OfferActor.BUYER,
            OfferKind.OFFER,
            price,
            total,
            str(offer.get("message") or ""),
            offer_id=offer.get("offerId"),
            created_at=self.clock(),
        )

    def _seller_event(self, response: dict[str, Any], buyer_offer: OfferEvent) -> OfferEvent | PolicyDecision:
        if not isinstance(response, dict):
            return self._decision(
                DecisionAction.ASK_USER,
                "seller_response_unrecognized",
                "The local seller returned an invalid response.",
            )
        response_type = response.get("response_type")
        message = str(response.get("message") or "")
        price_value = response.get("price")
        if response_type == "countered":
            if price_value is None:
                return self._decision(DecisionAction.ASK_USER, "counter_price_missing", "Seller counter has no price.")
            try:
                price = Money(price_value, buyer_offer.item_price.currency)
            except (TypeError, ValueError):
                return self._decision(DecisionAction.ASK_USER, "counter_price_invalid", "Seller counter has an invalid price.")
            if price.amount <= 0:
                return self._decision(DecisionAction.ASK_USER, "counter_price_invalid", "Seller counter must be positive.")
            latest = self.offer_api.latest_offer or {}
            return OfferEvent(
                OfferActor.SELLER,
                OfferKind.COUNTER,
                price,
                self.state.total_for_item_price(price),
                message,
                offer_id=latest.get("offerId"),
                created_at=self.clock(),
            )
        if response_type == "accepted":
            try:
                price = Money(
                    price_value if price_value is not None else buyer_offer.item_price.amount,
                    buyer_offer.item_price.currency,
                )
            except (TypeError, ValueError):
                return self._decision(DecisionAction.ASK_USER, "seller_price_invalid", "Seller acceptance has an invalid price.")
            if price.amount <= 0:
                return self._decision(DecisionAction.ASK_USER, "seller_price_invalid", "Seller acceptance price must be positive.")
            latest = self.offer_api.latest_offer or {}
            return OfferEvent(
                OfferActor.SELLER,
                OfferKind.ACCEPTED,
                price,
                self.state.total_for_item_price(price),
                message,
                offer_id=latest.get("offerId"),
                created_at=self.clock(),
            )
        if response_type == "declined":
            latest = self.offer_api.latest_offer or {}
            return OfferEvent(
                OfferActor.SELLER,
                OfferKind.DECLINED,
                buyer_offer.item_price,
                buyer_offer.total_price,
                message,
                offer_id=latest.get("offerId"),
                created_at=self.clock(),
            )
        return self._decision(
            DecisionAction.ASK_USER,
            "seller_response_unrecognized",
            "The local seller returned an unrecognized response.",
        )

    def _accept_counter(self, seller_event: OfferEvent) -> OfferEvent | PolicyDecision:
        if seller_event.offer_id is None:
            return self._decision(DecisionAction.ASK_USER, "counter_offer_id_missing", "The seller counter has no offer identifier.")
        try:
            response = self.offer_api.acceptOffer(
                {"itemId": self.state.listing.item_id, "offerId": seller_event.offer_id}
            )
        except Exception as error:
            return self._decision(DecisionAction.ASK_USER, "accept_api_failed", f"The mock acceptance failed: {error}")
        accepted = self._operation_offer(response, "acceptOffer", "AcceptOfferSent")
        if accepted is None or accepted.get("status") != "ACCEPTED":
            return self._decision(
                DecisionAction.ASK_USER,
                "accept_api_rejected",
                f"The mock Offer API did not accept the under-target counter: {response}",
            )
        return OfferEvent(
            OfferActor.BUYER,
            OfferKind.ACCEPTED,
            seller_event.item_price,
            seller_event.total_price,
            "Accepted the simulated seller counter below target; no purchase was made.",
            offer_id=seller_event.offer_id,
            created_at=self.clock(),
        )

    @staticmethod
    def _operation_offer(response: Any, operation: str, expected_type: str) -> dict[str, Any] | None:
        if not isinstance(response, dict):
            return None
        data = response.get("data")
        if not isinstance(data, dict):
            return None
        operation_result = data.get(operation)
        if not isinstance(operation_result, dict) or operation_result.get("__typename") != expected_type:
            return None
        offer = operation_result.get("offer")
        return offer if isinstance(offer, dict) else None

    def _result(self, decision: PolicyDecision) -> NegotiationResult:
        if decision.action is DecisionAction.ACCEPT:
            status = "completed"
            message = decision.rationale
        elif decision.action is DecisionAction.ASK_USER:
            status = "awaiting_user"
            message = decision.rationale
        else:
            status = "stopped"
            message = decision.rationale
        return NegotiationResult(self.state, decision, status, message)

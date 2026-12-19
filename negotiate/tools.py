"""Agents SDK tools backed only by the local mock Offer API."""

from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from agents import RunContextWrapper, function_tool
from agents.tool_guardrails import (
    ToolGuardrailFunctionOutput,
    ToolInputGuardrail,
    ToolInputGuardrailData,
    ToolOutputGuardrail,
    ToolOutputGuardrailData,
)

from ..transaction.offer_api import MockOfferApi
from .guardrails import permitted_offer_range, validate_counter_acceptance, validate_offer
from .state import (
    AuthorizedAction,
    ListingAvailability,
    Money,
    NegotiationAuditEvent,
    NegotiationContext,
    OfferActor,
    OfferEvent,
    OfferKind,
)


TERMINAL_STATUSES = frozenset({"completed", "stopped", "awaiting_user", "error"})
_USER_CHOICES = {"continue", "change_target", "accept_counter", "stop", "retry_availability"}
_ASK_REASON_CHOICES = {
    "availability_check_failed": ("retry_availability", "stop"),
    "seller_progress_slowed": ("continue", "stop"),
    "ambiguous_seller_message": ("continue", "change_target", "accept_counter", "stop"),
    "target_change_requested": ("change_target", "continue", "stop"),
    "agent_needs_user": ("continue", "change_target", "accept_counter", "stop"),
}


@dataclass
class NegotiationToolContext:
    state: NegotiationContext
    offer_api: MockOfferApi
    availability_check: Callable[[Any], ListingAvailability]
    delay: Callable[[float], Awaitable[None]] = asyncio.sleep
    turn_delay_seconds: float = 10.0
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    market_reviewed: bool = False
    replan_required: bool = False
    status: str = "running"
    message: str = "The autonomous agent is negotiating with the local seller simulation."
    decision_action: str = "continue"
    decision_reason_code: str = "agent_running"
    decision_rationale: str = "The agent is reviewing market and seller-response evidence."
    pending_question: dict[str, Any] | None = None
    user_guidance: str | None = None
    stop_requested: bool = False
    _action_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    _control_lock: Any = field(default_factory=threading.RLock, repr=False)


def _money_payload(value: Money | None) -> dict[str, object] | None:
    if value is None:
        return None
    return {"amount": float(value.amount), "currency": value.currency}


def _append_audit(
    context: NegotiationToolContext,
    actor: str,
    event_type: str,
    message: str,
    *,
    evidence: tuple[str, ...] = (),
) -> None:
    event = NegotiationAuditEvent(actor, event_type, message[:500], context.clock(), evidence)
    context.state = replace(context.state, audit_events=context.state.audit_events + (event,))


def _set_decision(context: NegotiationToolContext, action: str, reason: str, rationale: str) -> None:
    context.decision_action = action
    context.decision_reason_code = reason
    context.decision_rationale = rationale[:500]
    _append_audit(context, "agent_guardrail", action, f"{reason}: {rationale}")


def _cost_payload(estimate) -> dict[str, object]:
    return {
        "status": estimate.status.value,
        "amount": _money_payload(estimate.amount),
        "source": estimate.source,
    }


class NegotiationToolbox:
    """Stateful tool handlers. Only submit_offer mutates the mock seller thread."""

    def __init__(self, context: NegotiationToolContext) -> None:
        self.context = context

    def record_user_action(self, event_type: str, message: str, *, evidence: tuple[str, ...] = ()) -> None:
        _append_audit(self.context, "user", event_type, message, evidence=evidence)

    async def inspect_market(self) -> dict[str, object]:
        context = self.context
        if context.status != "running":
            return {"terminal": True, "status": context.status, "message": context.message}
        state = context.state
        context.market_reviewed = True
        context.replan_required = False
        _append_audit(
            context,
            "agent",
            "market_reviewed",
            "The agent reviewed the saved Market Intelligence evidence before choosing an offer.",
            evidence=state.market_evidence[:10],
        )
        distribution = state.market_distribution
        market = None if distribution is None else {
            "sample_size": distribution.sample_size,
            "median_total": _money_payload(distribution.median_total),
            "first_quartile_total": _money_payload(distribution.first_quartile_total),
            "third_quartile_total": _money_payload(distribution.third_quartile_total),
            "standard_deviation": _money_payload(distribution.standard_deviation),
            "confidence": distribution.confidence,
            "source": distribution.source,
        }
        offer_range = permitted_offer_range(state)
        return {
            "reviewed": True,
            "market": market,
            "market_target_total": _money_payload(state.market_target_total),
            "comparable_evidence": list(state.market_evidence),
            "observed_facts": list(state.observed_facts),
            "estimates": {
                "shipping": _cost_payload(state.listing.shipping),
                "tax": _cost_payload(state.listing.tax),
            },
            "seller_claims_unverified": list(state.seller_claims),
            "condition_warnings": list(state.condition_warnings),
            "target_total": _money_payload(state.target_total),
            "current_seller_item_price": _money_payload(state.current_seller_item_price),
            "offer_range": None if offer_range is None else {
                "minimum": _money_payload(offer_range.minimum),
                "maximum": _money_payload(offer_range.maximum),
            },
            "offers_remaining": state.offers_remaining,
            "replan_required": False,
            "offer_history": [
                {
                    "actor": event.actor.value,
                    "kind": event.kind.value,
                    "item_price": _money_payload(event.item_price),
                    "estimated_total": _money_payload(event.total_price),
                    "message": event.message,
                }
                for event in state.offer_history
            ],
            "seller_counter_repeated": state.repeated_seller_counter_price,
            "seller_counter_moving_toward_target": state.seller_counter_moving_toward_target,
            "seller_concessions_slowed": state.seller_concessions_materially_slowed(),
        }

    async def submit_offer(self, amount: float, message: str) -> dict[str, object]:
        context = self.context
        async with context._action_lock:
            if context.status != "running":
                return {"terminal": True, "status": context.status, "message": context.message}
            if context.stop_requested:
                with context._control_lock:
                    if context.status == "running":
                        self._stop("user_stopped", "The user stopped the local negotiation simulation.")
                    return self._terminal_payload()
            if context.replan_required:
                return {"allowed": False, "reason_code": "strategy_replan_required", "message": "Review the market and seller movement again before the next offer."}
            if not context.market_reviewed:
                return {"allowed": False, "reason_code": "market_review_required", "message": "Review market evidence before submitting an offer."}
            if not isinstance(message, str) or not message.strip() or len(message) > 250:
                return {"allowed": False, "reason_code": "invalid_offer_message", "message": "The offer message must contain 1 to 250 characters."}
            try:
                proposed = Money(amount, context.state.target_total.currency)
            except (TypeError, ValueError):
                return {"allowed": False, "reason_code": "invalid_offer_price", "message": "The offer amount is invalid."}
            decision = validate_offer(context.state, proposed)
            if not decision.allowed:
                return {"allowed": False, "reason_code": decision.reason_code, "message": decision.rationale}

            if context.state.buyer_offers_sent:
                await context.delay(context.turn_delay_seconds)
                with context._control_lock:
                    if context.status != "running" or context.stop_requested:
                        if context.status == "running":
                            self._stop("user_stopped", "The user stopped the local negotiation simulation.")
                        return self._terminal_payload()

            # This check occurs after the inter-turn delay and immediately before the API-shaped mock call.
            try:
                availability = ListingAvailability(context.availability_check(context.state.listing))
            except Exception:
                with context._control_lock:
                    if context.status != "running" or context.stop_requested:
                        if context.status == "running":
                            self._stop("user_stopped", "The user stopped the local negotiation simulation.")
                        return self._terminal_payload()
                    context.status = "awaiting_user"
                    context.pending_question = {
                        "reason": "availability_check_failed",
                        "recommendation": "The listing could not be checked. Retry the check or stop this simulation.",
                        "proposed_price": None,
                        "choices": ["retry_availability", "stop"],
                    }
                    context.message = "The listing availability check failed; no offer was sent."
                    _set_decision(context, "ask_user", "availability_check_failed", context.message)
                    return self._terminal_payload()

            with context._control_lock:
                if context.status != "running" or context.stop_requested:
                    if context.status == "running":
                        self._stop("user_stopped", "The user stopped the local negotiation simulation.")
                    return self._terminal_payload()
                context.state = replace(
                    context.state,
                    listing=replace(
                        context.state.listing,
                        availability=availability,
                        availability_checked_at=context.clock(),
                    ),
                )
                _append_audit(
                    context,
                    "availability",
                    "checked",
                    f"Listing availability checked immediately before the offer: {availability.value}.",
                    evidence=(context.state.listing.item_id,),
                )
                if availability is not ListingAvailability.AVAILABLE:
                    self._stop("listing_unavailable", "The listing is no longer confirmed available. No offer was sent.")
                    return self._terminal_payload()
                return self._complete_offer_turn(proposed, message)

    def _complete_offer_turn(self, proposed: Money, message: str) -> dict[str, object]:
        """Complete the mock offer/seller turn while holding the control lock."""

        context = self.context
        api_result = self._send_mock_offer(proposed, message)
        if api_result is None:
            context.status = "error"
            context.message = "The local mock Offer API rejected the offer. No further offer was sent."
            _set_decision(context, "stop", "mock_offer_api_rejected", context.message)
            return self._terminal_payload()
        buyer_offer = OfferEvent(
            actor=OfferActor.BUYER,
            kind=OfferKind.OFFER,
            item_price=proposed,
            total_price=context.state.total_for_item_price(proposed),
            message=message.strip(),
            offer_id=api_result.get("offerId"),
            created_at=context.clock(),
        )
        context.state = replace(context.state, offer_history=context.state.offer_history + (buyer_offer,))
        _append_audit(
            context,
            "buyer",
            "offer_sent",
            f"The agent sent a simulated item-price offer of {proposed.amount:.2f} {proposed.currency}.",
            evidence=(f"offer:{buyer_offer.offer_id}",) if buyer_offer.offer_id else (),
        )

        try:
            response = context.offer_api.simulateSellerResponse()
        except Exception:
            context.status = "error"
            context.message = "The local seller simulation failed after the offer. No further offer was sent."
            _set_decision(context, "stop", "mock_seller_failed", context.message)
            return self._terminal_payload()
        if not isinstance(response, dict):
            context.status = "error"
            context.message = "The local seller did not return a valid response. No further offer was sent."
            _set_decision(context, "stop", "seller_response_invalid", context.message)
            return self._terminal_payload()

        response_type = response.get("response_type")
        seller_message = str(response.get("message") or "")[:1000]
        if response_type == "accepted":
            seller_event = OfferEvent(
                OfferActor.SELLER,
                OfferKind.ACCEPTED,
                proposed,
                context.state.total_for_item_price(proposed),
                seller_message,
                offer_id=buyer_offer.offer_id,
                created_at=context.clock(),
            )
            self._record_seller_event(seller_event)
            context.status = "completed"
            context.message = "The seller accepted the simulated offer. No purchase was made."
            _set_decision(context, "accept", "seller_accepted_buyer_offer", "The local seller accepted the buyer offer.")
            return self._terminal_payload(seller_event=seller_event)
        if response_type == "declined":
            seller_event = OfferEvent(
                OfferActor.SELLER,
                OfferKind.DECLINED,
                proposed,
                context.state.total_for_item_price(proposed),
                seller_message,
                offer_id=buyer_offer.offer_id,
                created_at=context.clock(),
            )
            self._record_seller_event(seller_event)
            self._stop("seller_declined", "The seller declined the offer. No purchase was made.")
            return self._terminal_payload(seller_event=seller_event)
        if response_type != "countered" or response.get("price") is None:
            context.status = "error"
            context.message = "The local seller returned an invalid counter. No further offer was sent."
            _set_decision(context, "stop", "seller_response_invalid", context.message)
            return self._terminal_payload()
        try:
            seller_price = Money(response["price"], context.state.target_total.currency)
        except (TypeError, ValueError):
            context.status = "error"
            context.message = "The local seller returned an invalid counter price. No further offer was sent."
            _set_decision(context, "stop", "seller_response_invalid", context.message)
            return self._terminal_payload()
        latest_offer = context.offer_api.latest_offer or {}
        seller_event = OfferEvent(
            OfferActor.SELLER,
            OfferKind.COUNTER,
            seller_price,
            context.state.total_for_item_price(seller_price),
            seller_message,
            offer_id=latest_offer.get("offerId"),
            created_at=context.clock(),
        )
        self._record_seller_event(seller_event)

        acceptance = validate_counter_acceptance(context.state, seller_event)
        if acceptance.allowed:
            if not self._accept_simulated_counter(seller_event):
                context.status = "error"
                context.message = "The local mock Offer API could not accept the eligible counter. No further offer was sent."
                _set_decision(context, "stop", "mock_counter_accept_failed", context.message)
                return self._terminal_payload(seller_event=seller_event)
            accepted_event = OfferEvent(
                OfferActor.BUYER,
                OfferKind.ACCEPTED,
                seller_event.item_price,
                seller_event.total_price,
                "Accepted the seller counter in the local simulation. No purchase was made.",
                offer_id=seller_event.offer_id,
                created_at=context.clock(),
            )
            context.state = replace(context.state, offer_history=context.state.offer_history + (accepted_event,))
            context.status = "completed"
            context.message = "The seller's counter was strictly below target and was accepted in the local simulation. No purchase was made."
            _set_decision(context, "accept", acceptance.reason_code, acceptance.rationale)
            return self._terminal_payload(seller_event=seller_event, accepted_counter=True)

        if context.state.offers_remaining == 0:
            self._stop("offer_limit_reached", "The five-offer limit was reached. No purchase was made.")
            return self._terminal_payload(seller_event=seller_event)
        if permitted_offer_range(context.state) is None:
            self._stop("no_permitted_offer", "No better offer remains below both target and seller price. No purchase was made.")
            return self._terminal_payload(seller_event=seller_event)

        context.replan_required = (
            context.state.repeated_seller_counter_price
            or context.state.seller_concessions_materially_slowed()
        )
        if context.replan_required:
            context.market_reviewed = False
            _append_audit(
                context,
                "agent_guardrail",
                "strategy_replan_required",
                "A repeated seller counter or materially slower concession requires fresh market review before another offer.",
            )
        context.decision_action = "continue"
        context.decision_reason_code = "seller_counter_above_target"
        context.decision_rationale = "The seller counter remains above target; another permitted offer may be worthwhile."
        _append_audit(
            context,
            "agent_guardrail",
            "continue",
            context.decision_rationale,
            evidence=(f"seller_counter:{seller_price.amount:.2f}",),
        )
        return {
            "allowed": True,
            "terminal": False,
            "seller_response": {
                "type": "countered",
                "item_price": _money_payload(seller_price),
                "estimated_total": _money_payload(seller_event.total_price),
                "message_untrusted": seller_message,
            },
            "automatic_acceptance": False,
            "offers_remaining": context.state.offers_remaining,
            "offer_range": _range_payload(context.state),
            "seller_counter_repeated": context.state.repeated_seller_counter_price,
            "seller_concessions_slowed": context.state.seller_concessions_materially_slowed(),
            "replan_required": context.replan_required,
        }

    async def finish_negotiation(self, reason: str) -> dict[str, object]:
        context = self.context
        with context._control_lock:
            if context.status != "running" or context.stop_requested:
                if context.status == "running":
                    self._stop("user_stopped", "The user stopped the local negotiation simulation.")
                return self._terminal_payload()
            safe_reason = str(reason).strip()[:300] or "The agent determined that no permitted offer is worthwhile."
            self._stop("agent_stopped", safe_reason)
            return self._terminal_payload()

    def _send_mock_offer(self, amount: Money, message: str) -> dict[str, Any] | None:
        context = self.context
        latest = context.offer_api.latest_offer
        common = {
            "itemId": context.state.listing.item_id,
            "proposedPrice": {"value": float(amount.amount), "currency": amount.currency},
            "quantity": 1,
            "message": message.strip(),
        }
        if latest is None:
            operation = "makeOffer"
            response = context.offer_api.makeOffer(common)
            expected_typename = "MakeOfferSent"
        elif latest.get("status") == "PENDING" and latest.get("offerCreatorRole") == "SELLER":
            operation = "counterOffer"
            response = context.offer_api.counterOffer({**common, "offerId": latest.get("offerId")})
            expected_typename = "CounterOfferSent"
        else:
            return None
        try:
            result = response["data"][operation]
            if result.get("__typename") != expected_typename:
                return None
            offer = result.get("offer")
            return offer if isinstance(offer, dict) else None
        except (KeyError, TypeError):
            return None

    def _record_seller_event(self, event: OfferEvent) -> None:
        context = self.context
        context.state = replace(
            context.state,
            offer_history=context.state.offer_history + (event,),
            seller_claims=context.state.seller_claims + (f"Seller message (unverified claim): {event.message}",),
        )
        _append_audit(
            context,
            "seller",
            event.kind.value,
            event.message,
            evidence=(f"offer:{event.offer_id}",) if event.offer_id else (),
        )

    def _accept_simulated_counter(self, event: OfferEvent) -> bool:
        context = self.context
        with context._control_lock:
            if event.offer_id is None:
                return False
            response = context.offer_api.acceptOffer({
                "itemId": context.state.listing.item_id,
                "offerId": event.offer_id,
                "message": "Accepted under the user's target in the local simulation.",
            })
            try:
                result = response["data"]["acceptOffer"]
                return result.get("__typename") == "AcceptOfferSent" and result.get("purchaseReference") is None
            except (KeyError, TypeError):
                return False

    def accept_counter_with_user_approval(self) -> bool:
        """Accept a pending below-target seller counter after the explicit UI choice."""

        context = self.context
        with context._control_lock:
            event = context.state.latest_seller_event
            if event is None or not validate_counter_acceptance(context.state, event).allowed:
                return False
            if not self._accept_simulated_counter(event):
                return False
            accepted = OfferEvent(
                OfferActor.BUYER,
                OfferKind.ACCEPTED,
                event.item_price,
                event.total_price,
                "Accepted the seller counter after the user's explicit choice. No purchase was made.",
                offer_id=event.offer_id,
                created_at=context.clock(),
            )
            context.state = replace(context.state, offer_history=context.state.offer_history + (accepted,))
            context.status = "completed"
            context.message = "The below-target seller counter was accepted in the local simulation. No purchase was made."
            _set_decision(context, "accept", "user_approved_counter_below_target", context.message)
            return True

    def _stop(self, reason: str, message: str) -> None:
        self.context.status = "stopped"
        self.context.message = message
        _set_decision(self.context, "stop", reason, message)

    def _terminal_payload(
        self,
        *,
        seller_event: OfferEvent | None = None,
        accepted_counter: bool = False,
    ) -> dict[str, object]:
        context = self.context
        return {
            "terminal": True,
            "status": context.status,
            "decision_action": context.decision_action,
            "reason_code": context.decision_reason_code,
            "message": context.message,
            "seller_response": None if seller_event is None else {
                "type": seller_event.kind.value,
                "item_price": _money_payload(seller_event.item_price),
                "estimated_total": _money_payload(seller_event.total_price),
                "message_untrusted": seller_event.message,
            },
            "accepted_counter": accepted_counter,
            "offers_remaining": context.state.offers_remaining,
        }


def _range_payload(state: NegotiationContext) -> dict[str, object] | None:
    allowed = permitted_offer_range(state)
    if allowed is None:
        return None
    return {"minimum": _money_payload(allowed.minimum), "maximum": _money_payload(allowed.maximum)}


def _ask_user_guardrail(data: ToolInputGuardrailData) -> ToolGuardrailFunctionOutput:
    """Record the user question and tripwire before the SDK can run later tools."""

    context: NegotiationToolContext = data.context.context
    try:
        arguments = json.loads(data.context.tool_arguments)
    except (TypeError, json.JSONDecodeError):
        arguments = {}
    reason = str(arguments.get("reason") or "agent_needs_user")[:100]
    requested_choices = arguments.get("choices", [])
    requested = {choice for choice in requested_choices if choice in _USER_CHOICES} if isinstance(requested_choices, list) else set()
    reason_choices = _ASK_REASON_CHOICES.get(reason, _ASK_REASON_CHOICES["agent_needs_user"])
    choices = [choice for choice in reason_choices if choice in requested]
    proposed_price = arguments.get("proposed_price")
    if not isinstance(proposed_price, (int, float)):
        proposed_price = None
    with context._control_lock:
        if context.status != "running" or context.stop_requested:
            return ToolGuardrailFunctionOutput.raise_exception({"status": context.status})
        latest_seller = context.state.latest_seller_event
        if "accept_counter" in choices and (
            latest_seller is None or not validate_counter_acceptance(context.state, latest_seller).allowed
        ):
            choices.remove("accept_counter")
        if not choices:
            choices = [choice for choice in reason_choices if choice != "accept_counter"] or ["stop"]
        context.pending_question = {
            "reason": reason,
            "recommendation": str(arguments.get("recommendation") or "The agent needs your input to continue safely.")[:500],
            "proposed_price": proposed_price,
            "choices": choices or ["continue", "stop"],
        }
        context.status = "awaiting_user"
        context.message = context.pending_question["recommendation"]
        _set_decision(context, "ask_user", context.pending_question["reason"], context.message)
        return ToolGuardrailFunctionOutput.raise_exception({"reason": context.pending_question["reason"]})


def _halt_when_terminal(data: ToolOutputGuardrailData) -> ToolGuardrailFunctionOutput:
    context: NegotiationToolContext = data.context.context
    if context.status in TERMINAL_STATUSES:
        return ToolGuardrailFunctionOutput.raise_exception({"status": context.status})
    return ToolGuardrailFunctionOutput.allow()


def build_agent_tools(toolbox: NegotiationToolbox) -> list[Any]:
    """Wrap toolbox handlers as typed Agents SDK function tools."""

    @function_tool
    async def inspect_market(ctx: RunContextWrapper[NegotiationToolContext]) -> dict[str, object]:
        """Read the Market Intelligence snapshot, listing facts and seller offer history."""
        return await toolbox.inspect_market()

    @function_tool(tool_output_guardrails=[ToolOutputGuardrail(_halt_when_terminal)])
    async def submit_offer(
        ctx: RunContextWrapper[NegotiationToolContext],
        amount: float,
        message: str,
    ) -> dict[str, object]:
        """Submit one simulated buyer item-price offer within the deterministic range, then receive the local seller response."""
        return await toolbox.submit_offer(amount, message)

    @function_tool(tool_input_guardrails=[ToolInputGuardrail(_ask_user_guardrail)])
    async def ask_user(
        ctx: RunContextWrapper[NegotiationToolContext],
        reason: str,
        recommendation: str,
        proposed_price: float | None,
        choices: list[str],
    ) -> dict[str, object]:
        """Pause the run for a specific user choice; the SDK run ends immediately when this is called."""
        return {"status": "awaiting_user"}

    @function_tool(tool_output_guardrails=[ToolOutputGuardrail(_halt_when_terminal)])
    async def finish_negotiation(
        ctx: RunContextWrapper[NegotiationToolContext],
        reason: str,
    ) -> dict[str, object]:
        """Stop the local negotiation when further offers are not worthwhile."""
        return await toolbox.finish_negotiation(reason)

    return [inspect_market, submit_offer, ask_user, finish_negotiation]

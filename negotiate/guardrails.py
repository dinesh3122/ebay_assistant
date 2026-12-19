"""Deterministic hard limits for the autonomous negotiation tools."""

from __future__ import annotations

from dataclasses import dataclass

from .state import (
    CENT,
    AuthorizedAction,
    Money,
    NegotiationContext,
    OfferActor,
    OfferEvent,
    OfferKind,
)


@dataclass(frozen=True)
class OfferRange:
    minimum: Money
    maximum: Money


@dataclass(frozen=True)
class GuardrailDecision:
    allowed: bool
    reason_code: str
    rationale: str


def permitted_offer_range(state: NegotiationContext) -> OfferRange | None:
    """Return the allowed item-price range, or None when no offer is permitted."""

    if AuthorizedAction.SEND_SIMULATED_OFFERS not in state.approved_actions:
        return None
    if state.listing.availability.value != "available":
        return None
    if state.offers_remaining <= 0 or state.waiting_for_seller:
        return None

    target_limit = state.target_item_price_limit
    if target_limit is None:
        return None
    seller_limit = state.current_seller_item_price.amount - CENT
    minimum = CENT
    last_buyer = next(
        (
            event.item_price
            for event in reversed(state.offer_history)
            if event.actor is OfferActor.BUYER and event.kind in {OfferKind.OFFER, OfferKind.COUNTER}
        ),
        None,
    )
    if last_buyer is not None:
        minimum = last_buyer.amount + CENT
    maximum = min(target_limit.amount, seller_limit)
    if maximum < minimum:
        return None
    return OfferRange(Money(minimum, target_limit.currency), Money(maximum, target_limit.currency))


def validate_offer(state: NegotiationContext, amount: Money) -> GuardrailDecision:
    """Check one model-proposed item price against authorization and hard bounds."""

    if AuthorizedAction.SEND_SIMULATED_OFFERS not in state.approved_actions:
        return GuardrailDecision(False, "offer_not_authorized", "The user has not authorized simulated offers.")
    if amount.currency != state.target_total.currency:
        return GuardrailDecision(False, "currency_mismatch", "The offer currency does not match the target currency.")
    if amount.amount <= 0:
        return GuardrailDecision(False, "offer_not_positive", "A buyer offer must be positive.")
    if state.listing.availability.value != "available":
        return GuardrailDecision(False, "listing_unavailable", "The listing is not confirmed available.")
    if state.offers_remaining <= 0:
        return GuardrailDecision(False, "offer_limit_reached", "The five-offer limit has been reached.")
    if amount.amount >= state.current_seller_item_price.amount:
        return GuardrailDecision(False, "offer_not_below_seller", "A buyer offer must remain below the current seller price.")

    total = state.total_for_item_price(amount)
    comparison = total or amount
    if comparison.amount >= state.target_total.amount:
        return GuardrailDecision(False, "offer_above_target", "A buyer offer must remain strictly below the target under the available cost rule.")

    last_buyer = next(
        (
            event.item_price
            for event in reversed(state.offer_history)
            if event.actor is OfferActor.BUYER and event.kind in {OfferKind.OFFER, OfferKind.COUNTER}
        ),
        None,
    )
    if last_buyer is not None and amount.amount <= last_buyer.amount:
        return GuardrailDecision(False, "offer_not_improving", "Each buyer offer must improve on the previous buyer price.")

    allowed_range = permitted_offer_range(state)
    if allowed_range is None:
        return GuardrailDecision(False, "no_permitted_offer", "No offer remains within authorization, availability, target, seller price, and offer-count limits.")
    if amount.amount > allowed_range.maximum.amount:
        return GuardrailDecision(False, "offer_above_target", "The offer exceeds the permitted item-price range.")
    return GuardrailDecision(True, "offer_permitted", "The offer is within the deterministic permitted range.")


def validate_counter_acceptance(state: NegotiationContext, event: OfferEvent) -> GuardrailDecision:
    """Allow only user-authorized acceptance of a seller counter strictly below target."""

    if event.actor is not OfferActor.SELLER or event.kind is not OfferKind.COUNTER:
        return GuardrailDecision(False, "not_a_seller_counter", "Only a seller counter can be accepted by this rule.")
    if AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET not in state.approved_actions:
        return GuardrailDecision(False, "acceptance_not_authorized", "The user has not authorized automatic acceptance.")
    if event.item_price.currency != state.target_total.currency:
        return GuardrailDecision(False, "currency_mismatch", "The seller counter currency does not match the target currency.")

    total = event.total_price or state.total_for_item_price(event.item_price)
    comparison = total or event.item_price
    if comparison.amount >= state.target_total.amount:
        return GuardrailDecision(False, "counter_not_below_target", "The seller counter is not strictly below the target under the available cost rule.")
    return GuardrailDecision(True, "counter_below_target", "The seller counter is strictly below target and automatic acceptance is authorized.")

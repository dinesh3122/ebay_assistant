from datetime import datetime, timezone

from ebay_negotiation_agent.negotiate.guardrails import (
    permitted_offer_range,
    validate_counter_acceptance,
    validate_offer,
)
from ebay_negotiation_agent.negotiate.state import (
    AuthorizedAction,
    CostEstimate,
    CostEstimateStatus,
    ListingAvailability,
    ListingFacts,
    Money,
    NegotiationContext,
    OfferActor,
    OfferEvent,
    OfferKind,
)


def context(*, shipping="10.00", tax="5.00", availability=ListingAvailability.AVAILABLE, history=(), authorized=True):
    currency = "USD"
    estimate = lambda value: CostEstimate(Money(value, currency), CostEstimateStatus.KNOWN) if value is not None else CostEstimate(None, CostEstimateStatus.UNKNOWN)
    actions = frozenset({AuthorizedAction.SEND_SIMULATED_OFFERS, AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET}) if authorized else frozenset()
    return NegotiationContext(
        listing=ListingFacts(
            item_id="item-1",
            title="Jacket",
            asking_price=Money("200.00", currency),
            shipping=estimate(shipping),
            tax=estimate(tax),
            availability=availability,
            availability_checked_at=datetime(2026, 12, 18, tzinfo=timezone.utc),
        ),
        target_total=Money("150.00", currency),
        offer_history=history,
        approved_actions=actions,
    )


def event(actor, kind, price, total=None):
    return OfferEvent(
        actor=actor,
        kind=kind,
        item_price=Money(price, "USD"),
        total_price=Money(total, "USD") if total is not None else None,
        message="test event",
    )


def test_permitted_range_subtracts_known_shipping_and_tax_and_is_strictly_below_target():
    allowed = permitted_offer_range(context())

    assert allowed.minimum == Money("0.01", "USD")
    assert allowed.maximum == Money("134.99", "USD")


def test_unknown_shipping_or_tax_uses_item_price_fallback_without_inventing_total():
    state = context(shipping=None)

    assert permitted_offer_range(state).maximum == Money("149.99", "USD")
    assert state.total_for_item_price(Money("100.00", "USD")) is None


def test_offer_range_is_empty_when_authorization_availability_or_offer_limit_fails():
    assert permitted_offer_range(context(authorized=False)) is None
    assert permitted_offer_range(context(availability=ListingAvailability.UNKNOWN)) is None
    exhausted = context(history=tuple(event(OfferActor.BUYER, OfferKind.OFFER, "10.00") for _ in range(5)))
    assert permitted_offer_range(exhausted) is None


def test_offer_validator_rejects_prices_at_or_above_target_or_seller_and_non_progressing_prices():
    state = context(history=(
        event(OfferActor.BUYER, OfferKind.OFFER, "100.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "190.00"),
    ))

    assert validate_offer(state, Money("100.00", "USD")).reason_code == "offer_not_improving"
    assert validate_offer(state, Money("135.00", "USD")).reason_code == "offer_above_target"
    assert validate_offer(state, Money("200.00", "USD")).reason_code == "offer_not_below_seller"
    assert validate_offer(state, Money("110.00", "USD")).allowed


def test_counter_acceptance_requires_authority_and_strictly_below_target():
    under = event(OfferActor.SELLER, OfferKind.COUNTER, "134.99", "149.99")
    equal = event(OfferActor.SELLER, OfferKind.COUNTER, "135.00", "150.00")

    assert validate_counter_acceptance(context(), under).allowed
    assert validate_counter_acceptance(context(), equal).reason_code == "counter_not_below_target"
    assert validate_counter_acceptance(context(authorized=False), under).reason_code == "acceptance_not_authorized"

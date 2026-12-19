from datetime import datetime, timezone
from decimal import Decimal

import pytest

from ebay_negotiation_agent.negotiate.state import (
    AuthorizedAction,
    CostEstimate,
    CostEstimateStatus,
    ListingAvailability,
    ListingFacts,
    Money,
    NegotiationAuditEvent,
    NegotiationContext,
    OfferActor,
    OfferEvent,
    OfferKind,
)


def money(value: str) -> Money:
    return Money(Decimal(value), "USD")


def costs(shipping: str | None = "10.00", tax: str | None = "5.00"):
    return (
        CostEstimate(money(shipping), CostEstimateStatus.KNOWN) if shipping is not None
        else CostEstimate(None, CostEstimateStatus.UNKNOWN),
        CostEstimate(money(tax), CostEstimateStatus.KNOWN) if tax is not None
        else CostEstimate(None, CostEstimateStatus.UNKNOWN),
    )


def make_context(*, target="150.00", asking_price="200.00", shipping="10.00", tax="5.00", events=(), confirmed=True):
    shipping_estimate, tax_estimate = costs(shipping, tax)
    listing = ListingFacts(
        item_id="listing-1",
        title="Leather jacket",
        asking_price=money(asking_price),
        shipping=shipping_estimate,
        tax=tax_estimate,
        availability=ListingAvailability.AVAILABLE,
        availability_checked_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
    )
    return NegotiationContext(
        listing=listing,
        target_total=money(target),
        offer_history=events,
        approved_actions=(
            frozenset({AuthorizedAction.SEND_SIMULATED_OFFERS, AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET})
            if confirmed else frozenset()
        ),
    )


def seller_counter(item_price: str, *, total_price: str | None = None) -> OfferEvent:
    return OfferEvent(
        actor=OfferActor.SELLER,
        kind=OfferKind.COUNTER,
        item_price=money(item_price),
        total_price=money(total_price) if total_price is not None else None,
        message=f"I can do ${item_price}.",
    )


def buyer_offer(item_price: str) -> OfferEvent:
    return OfferEvent(
        actor=OfferActor.BUYER,
        kind=OfferKind.OFFER,
        item_price=money(item_price),
        total_price=None,
        message=f"I offer ${item_price}.",
    )


def test_state_tracks_whether_seller_counter_is_moving_toward_buyer_target():
    state = make_context(events=(
        buyer_offer("100.00"), seller_counter("140.00"),
        buyer_offer("110.00"), seller_counter("135.00"),
    ))

    assert state.seller_counter_moving_toward_target is True
    assert state.repeated_seller_counter_price is False


def test_state_tracks_repeated_seller_counter_and_slowing_concessions():
    state = make_context(events=(
        buyer_offer("90.00"), seller_counter("140.00"),
        buyer_offer("95.00"), seller_counter("130.00"),
        buyer_offer("100.00"), seller_counter("127.00"),
    ))
    repeated = make_context(events=(
        buyer_offer("90.00"), seller_counter("140.00"),
        buyer_offer("95.00"), seller_counter("140.00"),
    ))

    assert state.seller_concessions_materially_slowed(Decimal("0.50")) is True
    assert repeated.repeated_seller_counter_price is True


def test_state_records_authorized_simulated_actions_explicitly():
    state = make_context()

    assert state.approved_actions == frozenset({
        AuthorizedAction.SEND_SIMULATED_OFFERS,
        AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET,
    })


def test_state_preserves_chronological_audit_events_separately_from_offer_history():
    first = NegotiationAuditEvent("user", "authorization", "Approved local simulation.")
    second = NegotiationAuditEvent("agent_guardrail", "decision", "Continue within target.")
    state = NegotiationContext(
        listing=make_context().listing,
        target_total=money("150.00"),
        approved_actions=frozenset({AuthorizedAction.SEND_SIMULATED_OFFERS}),
        audit_events=(first, second),
    )

    assert state.audit_events == (first, second)
    assert state.offer_history == ()


def test_offer_event_rejects_all_in_total_below_item_price():
    with pytest.raises(ValueError, match="cannot be lower than its item price"):
        OfferEvent(
            actor=OfferActor.SELLER,
            kind=OfferKind.COUNTER,
            item_price=money("100.00"),
            total_price=money("99.99"),
            message="Counteroffer",
        )


def test_estimated_shipping_and_tax_are_used_for_all_in_total_calculation():
    listing = ListingFacts(
        item_id="listing-1",
        title="Leather jacket",
        asking_price=money("200.00"),
        shipping=CostEstimate(money("10.00"), CostEstimateStatus.ESTIMATED, "shipping estimate"),
        tax=CostEstimate(money("5.00"), CostEstimateStatus.ESTIMATED, "tax estimate"),
        availability=ListingAvailability.AVAILABLE,
    )
    state = NegotiationContext(listing=listing, target_total=money("150.00"))

    assert state.total_for_item_price(money("100.00")) == money("115.00")


def test_buyer_offer_waits_for_seller_and_unknown_costs_never_invent_total():
    state = make_context(events=(buyer_offer("90.00"),))
    unknown_costs = make_context(shipping=None)

    assert state.waiting_for_seller is True
    assert unknown_costs.target_item_price_limit == money("149.99")
    assert unknown_costs.total_for_item_price(money("100.00")) is None


def test_offer_count_tracks_five_offer_limit():
    events = tuple(
        event
        for price in ("70.00", "75.00", "80.00", "85.00", "90.00")
        for event in (buyer_offer(price), seller_counter("130.00", total_price="145.00"))
    )
    state = make_context(events=events)

    assert state.buyer_offers_sent == 5
    assert state.offers_remaining == 0


def test_buyer_offer_limit_cannot_be_configured_above_five():
    state = make_context()

    with pytest.raises(ValueError, match="cannot exceed five"):
        NegotiationContext(
            listing=state.listing,
            target_total=state.target_total,
            approved_actions=state.approved_actions,
            buyer_offer_limit=6,
        )

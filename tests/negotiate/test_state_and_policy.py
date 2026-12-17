from datetime import datetime, timezone
from decimal import Decimal

import pytest

from ebay_negotiation_agent.negotiate.policy import DecisionAction, DeterministicNegotiationPolicy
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


def make_context(
    *,
    target: str = "150.00",
    asking_price: str = "200.00",
    shipping: str | None = "10.00",
    tax: str | None = "5.00",
    availability: ListingAvailability = ListingAvailability.AVAILABLE,
    events: tuple[OfferEvent, ...] = (),
    confirmed: bool = True,
):
    shipping_estimate, tax_estimate = costs(shipping, tax)
    listing = ListingFacts(
        item_id="listing-1",
        title="Leather jacket",
        asking_price=money(asking_price),
        shipping=shipping_estimate,
        tax=tax_estimate,
        availability=availability,
        availability_checked_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
    )
    return NegotiationContext(
        listing=listing,
        target_total=money(target),
        offer_history=events,
        approved_actions=(
            frozenset(
                {
                    AuthorizedAction.SEND_SIMULATED_OFFERS,
                    AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET,
                }
            )
            if confirmed
            else frozenset()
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


def test_offer_range_subtracts_shipping_and_tax_and_stays_strictly_below_target():
    decision = DeterministicNegotiationPolicy().evaluate(make_context())

    assert decision.action is DecisionAction.CONTINUE
    assert decision.highest_permitted_item_offer == money("134.99")


def test_offer_range_stays_below_listing_ask_even_when_target_is_higher():
    state = make_context(target="250.00", asking_price="100.00")

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.CONTINUE
    assert decision.highest_permitted_item_offer == money("99.99")


def test_seller_counter_is_accepted_when_all_in_total_is_strictly_below_target():
    state = make_context(events=(seller_counter("134.99", total_price="149.99"),))

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.ACCEPT


def test_seller_counter_equal_to_target_is_not_accepted():
    state = make_context(events=(seller_counter("130.00", total_price="150.00"),))

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.CONTINUE
    assert decision.highest_permitted_item_offer == money("129.99")


def test_counter_above_target_continues_and_replans_after_repeated_same_price():
    state = make_context(
        events=(
            buyer_offer("100.00"),
            seller_counter("136.00", total_price="151.00"),
            buyer_offer("105.00"),
            seller_counter("136.00", total_price="151.00"),
        ),
        tax="10.00",
    )

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.CONTINUE
    assert decision.recalculate_strategy is True
    assert decision.highest_permitted_item_offer == money("129.99")


def test_state_tracks_whether_seller_counter_is_moving_toward_buyer_target():
    state = make_context(
        events=(
            buyer_offer("100.00"),
            seller_counter("140.00"),
            buyer_offer("110.00"),
            seller_counter("135.00"),
        )
    )

    assert state.seller_counter_moving_toward_target is True


def test_policy_recalculates_when_seller_concessions_substantially_slow():
    state = make_context(
        target="130.00",
        events=(
            buyer_offer("90.00"),
            seller_counter("140.00"),
            buyer_offer("95.00"),
            seller_counter("130.00"),
            buyer_offer("100.00"),
            seller_counter("127.00"),
        ),
    )

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.CONTINUE
    assert decision.recalculate_strategy is True


def test_state_records_authorized_simulated_actions_explicitly():
    state = make_context()

    assert state.approved_actions == frozenset(
        {
            AuthorizedAction.SEND_SIMULATED_OFFERS,
            AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET,
        }
    )


def test_state_preserves_chronological_audit_events_separately_from_offer_history():
    first = NegotiationAuditEvent("user", "authorization", "Approved local simulation.")
    second = NegotiationAuditEvent("policy", "decision", "Continue within target.")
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


def test_estimated_shipping_and_tax_are_used_for_all_in_target_checks():
    listing = ListingFacts(
        item_id="listing-1",
        title="Leather jacket",
        asking_price=money("200.00"),
        shipping=CostEstimate(money("10.00"), CostEstimateStatus.ESTIMATED, "shipping estimate"),
        tax=CostEstimate(money("5.00"), CostEstimateStatus.ESTIMATED, "tax estimate"),
        availability=ListingAvailability.AVAILABLE,
    )
    state = NegotiationContext(
        listing=listing,
        target_total=money("150.00"),
        approved_actions=frozenset(
            {
                AuthorizedAction.SEND_SIMULATED_OFFERS,
                AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET,
            }
        ),
    )

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.CONTINUE
    assert decision.highest_permitted_item_offer == money("134.99")


def test_buyer_offer_waits_for_seller_without_asking_or_issuing_another_offer():
    state = make_context(events=(buyer_offer("90.00"),))

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.CONTINUE
    assert decision.waiting_for_seller is True
    assert decision.highest_permitted_item_offer is None


def test_unavailable_or_unknown_listing_stops_the_negotiation():
    policy = DeterministicNegotiationPolicy()

    unavailable = policy.evaluate(make_context(availability=ListingAvailability.UNAVAILABLE))
    unknown = policy.evaluate(make_context(availability=ListingAvailability.UNKNOWN))

    assert unavailable.action is DecisionAction.STOP
    assert unknown.action is DecisionAction.STOP


@pytest.mark.parametrize(
    ("shipping", "tax"),
    [(None, "5.00"), ("10.00", None), (None, None)],
)
def test_unknown_costs_allow_simulated_offers_bounded_by_item_price_target(shipping, tax):
    state = make_context(shipping=shipping, tax=tax)

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.CONTINUE
    assert decision.highest_permitted_item_offer == money("149.99")
    assert state.target_item_price_limit == money("149.99")


def test_unknown_costs_accept_seller_counter_below_item_price_target():
    state = make_context(tax=None, events=(seller_counter("149.99"),))

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.ACCEPT
    assert decision.reason_code == "seller_counter_under_item_price_target"


def test_unknown_costs_do_not_accept_seller_counter_equal_to_item_price_target():
    state = make_context(tax=None, events=(seller_counter("150.00"),))

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.CONTINUE
    assert decision.highest_permitted_item_offer == money("149.99")


@pytest.mark.parametrize(
    ("item_price", "action", "reason_code"),
    [
        ("149.99", DecisionAction.ACCEPT, "seller_accepted_below_item_price_target"),
        ("150.00", DecisionAction.STOP, "seller_accepted_outside_item_price_target"),
    ],
)
def test_unknown_costs_compare_seller_acceptance_to_item_price_target(item_price, action, reason_code):
    accepted = OfferEvent(
        actor=OfferActor.SELLER,
        kind=OfferKind.ACCEPTED,
        item_price=money(item_price),
        total_price=None,
        message="Seller accepted.",
    )
    state = make_context(tax=None, events=(accepted,))

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is action
    assert decision.reason_code == reason_code


def test_five_buyer_offers_stop_without_an_extra_offer():
    events = tuple(
        event
        for price in ("70.00", "75.00", "80.00", "85.00", "90.00")
        for event in (buyer_offer(price), seller_counter("130.00", total_price="145.00"))
    )
    state = make_context(target="140.00", events=events)

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.STOP
    assert decision.reason_code == "offer_limit_reached"


def test_buyer_offer_limit_cannot_be_configured_above_five():
    state = make_context()

    with pytest.raises(ValueError, match="cannot exceed five"):
        NegotiationContext(
            listing=state.listing,
            target_total=state.target_total,
            approved_actions=state.approved_actions,
            buyer_offer_limit=6,
        )


def test_unconfirmed_target_requires_user_confirmation_before_negotiation():
    decision = DeterministicNegotiationPolicy().evaluate(make_context(confirmed=False))

    assert decision.action is DecisionAction.ASK_USER
    assert decision.reason_code == "target_confirmation_required"


def test_below_target_counter_requires_explicit_acceptance_authority():
    state = make_context(
        events=(seller_counter("130.00", total_price="145.00"),),
        confirmed=False,
    )
    state = NegotiationContext(
        listing=state.listing,
        target_total=state.target_total,
        offer_history=state.offer_history,
        approved_actions=frozenset({AuthorizedAction.SEND_SIMULATED_OFFERS}),
    )

    decision = DeterministicNegotiationPolicy().evaluate(state)

    assert decision.action is DecisionAction.ASK_USER
    assert decision.reason_code == "acceptance_authority_required"

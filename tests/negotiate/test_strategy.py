from decimal import Decimal

from ebay_negotiation_agent.negotiate.policy import DeterministicNegotiationPolicy
from ebay_negotiation_agent.negotiate.state import (
    AuthorizedAction,
    CostEstimate,
    CostEstimateStatus,
    ListingAvailability,
    ListingFacts,
    MarketPriceDistribution,
    Money,
    NegotiationContext,
    OfferActor,
    OfferEvent,
    OfferKind,
)
from ebay_negotiation_agent.negotiate.strategy import MarketAwareOfferStrategy


APPROVALS = frozenset(
    {
        AuthorizedAction.SEND_SIMULATED_OFFERS,
        AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET,
    }
)


def money(value: str) -> Money:
    return Money(Decimal(value), "USD")


MARKET = MarketPriceDistribution(
    sample_size=40,
    median_total=money("100.00"),
    first_quartile_total=money("80.00"),
    third_quartile_total=money("125.00"),
    standard_deviation=money("20.00"),
    source="market_intelligence",
    confidence=0.90,
)


def event(actor: OfferActor, kind: OfferKind, price: str) -> OfferEvent:
    item_price = money(price)
    return OfferEvent(actor, kind, item_price, money(str(Decimal(price) + Decimal("15.00"))), "offer")


def state_with(
    *events: OfferEvent,
    market=MARKET,
    target="150.00",
    ask="200.00",
    shipping="10.00",
    tax="5.00",
    warnings=(),
):
    listing = ListingFacts(
        item_id="listing-1",
        title="Jacket",
        asking_price=money(ask),
        shipping=(CostEstimate(money(shipping), CostEstimateStatus.KNOWN) if shipping is not None else CostEstimate(None, CostEstimateStatus.UNKNOWN)),
        tax=(CostEstimate(money(tax), CostEstimateStatus.ESTIMATED) if tax is not None else CostEstimate(None, CostEstimateStatus.UNKNOWN)),
        availability=ListingAvailability.AVAILABLE,
    )
    return NegotiationContext(
        listing=listing,
        target_total=money(target),
        offer_history=events,
        approved_actions=APPROVALS,
        market_distribution=market,
        condition_warnings=warnings,
    )


def test_first_offer_uses_lower_market_quartile_and_converts_to_item_price():
    state = state_with()
    decision = DeterministicNegotiationPolicy().evaluate(state)

    offer = MarketAwareOfferStrategy().choose(state, decision)

    # Market prices include shipping but not tax. Subtract this listing's $10 shipping.
    assert offer == money("70.00")


def test_small_market_sample_uses_a_more_conservative_median_anchor():
    sparse_market = MarketPriceDistribution(
        sample_size=2,
        median_total=money("100.00"),
        first_quartile_total=money("80.00"),
        third_quartile_total=money("120.00"),
        standard_deviation=money("20.00"),
        source="market_intelligence",
        confidence=0.55,
    )
    state = state_with(market=sparse_market)
    decision = DeterministicNegotiationPolicy().evaluate(state)

    offer = MarketAwareOfferStrategy().choose(state, decision)

    assert offer == money("67.50")


def test_potential_damage_warning_reduces_market_opening_offer():
    clean = state_with()
    warned = state_with(warnings=("POTENTIAL_DAMAGE",))
    policy = DeterministicNegotiationPolicy()

    clean_offer = MarketAwareOfferStrategy().choose(clean, policy.evaluate(clean))
    warned_offer = MarketAwareOfferStrategy().choose(warned, policy.evaluate(warned))

    assert warned_offer.amount < clean_offer.amount


def test_seller_movement_toward_buyer_leads_to_smaller_buyer_concession():
    moving = state_with(
        event(OfferActor.BUYER, OfferKind.OFFER, "70.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "155.00"),
        event(OfferActor.BUYER, OfferKind.OFFER, "90.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "150.00"),
    )
    stalled = state_with(
        event(OfferActor.BUYER, OfferKind.OFFER, "70.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "150.00"),
        event(OfferActor.BUYER, OfferKind.OFFER, "90.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "150.00"),
    )
    policy = DeterministicNegotiationPolicy()

    moving_offer = MarketAwareOfferStrategy().choose(moving, policy.evaluate(moving))
    stalled_offer = MarketAwareOfferStrategy().choose(stalled, policy.evaluate(stalled))

    assert moving_offer.amount < stalled_offer.amount
    assert stalled_offer.amount < money("134.99").amount


def test_last_offer_is_reserved_for_a_seller_who_has_conceded():
    moving = state_with(
        event(OfferActor.BUYER, OfferKind.OFFER, "40.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "150.00"),
        event(OfferActor.BUYER, OfferKind.OFFER, "50.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "145.00"),
        event(OfferActor.BUYER, OfferKind.OFFER, "60.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "140.00"),
        event(OfferActor.BUYER, OfferKind.OFFER, "70.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "135.00"),
    )
    firm = state_with(
        event(OfferActor.BUYER, OfferKind.OFFER, "40.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "150.00"),
        event(OfferActor.BUYER, OfferKind.OFFER, "50.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "150.00"),
        event(OfferActor.BUYER, OfferKind.OFFER, "60.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "150.00"),
        event(OfferActor.BUYER, OfferKind.OFFER, "70.00"),
        event(OfferActor.SELLER, OfferKind.COUNTER, "150.00"),
    )
    strategy = MarketAwareOfferStrategy()
    policy = DeterministicNegotiationPolicy()

    closing_offer = strategy.choose(moving, policy.evaluate(moving))
    firm_offer = strategy.choose(firm, policy.evaluate(firm))

    assert closing_offer == money("134.99")
    assert firm_offer is None


def test_missing_market_data_uses_bounded_deterministic_fallback():
    state = state_with(market=None)
    decision = DeterministicNegotiationPolicy().evaluate(state)

    offer = MarketAwareOfferStrategy().choose(state, decision)

    assert offer == money("67.50")


def test_unknown_shipping_uses_bounded_item_price_fallback_for_market_opening():
    state = state_with(shipping=None)
    decision = DeterministicNegotiationPolicy().evaluate(state)

    offer = MarketAwareOfferStrategy().choose(state, decision)

    assert decision.highest_permitted_item_offer == money("149.99")
    assert offer == money("75.00")

from datetime import datetime, timezone

from ebay_negotiation_agent.negotiate.engine import DeterministicNegotiationEngine
from ebay_negotiation_agent.negotiate.policy import DecisionAction
from ebay_negotiation_agent.negotiate.seller import SellerResponse
from ebay_negotiation_agent.negotiate.state import (
    AuthorizedAction,
    CostEstimate,
    CostEstimateStatus,
    ListingAvailability,
    ListingFacts,
    MarketPriceDistribution,
    Money,
    NegotiationContext,
)
from ebay_negotiation_agent.shared.models import Listing
from ebay_negotiation_agent.transaction.offer_api import MockOfferApi


NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)
APPROVALS = frozenset(
    {
        AuthorizedAction.SEND_SIMULATED_OFFERS,
        AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET,
    }
)


def money(value: str) -> Money:
    return Money(value, "USD")


class ScriptedSeller:
    def __init__(self, responses: list[SellerResponse]) -> None:
        self.responses = iter(responses)
        self.calls: list[float] = []

    def respond(self, listing, buyer_price, history):
        self.calls.append(buyer_price)
        response = next(self.responses)
        if response.response_type == "accepted" and response.price is None:
            return SellerResponse("accepted", response.message, buyer_price)
        return response


def make_state(
    *,
    target: str = "120.00",
    asking_price: str = "100.00",
    shipping: str = "10.00",
    tax: str = "5.00",
    approved_actions=APPROVALS,
    market_distribution=None,
) -> NegotiationContext:
    listing = ListingFacts(
        item_id="jacket-1",
        title="Leather jacket",
        asking_price=money(asking_price),
        shipping=CostEstimate(money(shipping), CostEstimateStatus.KNOWN),
        tax=CostEstimate(money(tax), CostEstimateStatus.ESTIMATED),
        availability=ListingAvailability.AVAILABLE,
        availability_checked_at=NOW,
    )
    return NegotiationContext(
        listing=listing,
        target_total=money(target),
        approved_actions=approved_actions,
        market_distribution=market_distribution,
    )


def make_adapter(seller: ScriptedSeller, *, asking_price: float = 100.0, shipping: float = 10.0):
    listing = Listing(
        item_id="jacket-1",
        title="Leather jacket",
        price=asking_price,
        shipping=shipping,
        condition="Used - Good",
        description="A leather jacket.",
    )
    return MockOfferApi(listing, seller)


def make_engine(state, seller, *, availability_check=None, sleeper=None, offer_selector=None):
    sleeps: list[float] = []
    api = make_adapter(seller, asking_price=float(state.listing.asking_price.amount), shipping=float(state.listing.shipping.amount.amount))
    engine = DeterministicNegotiationEngine(
        state,
        api,
        availability_check=availability_check,
        sleeper=sleeper or sleeps.append,
        clock=lambda: NOW,
        offer_selector=offer_selector,
        turn_delay_seconds=10,
    )
    return engine, api, sleeps


def test_engine_continues_after_counter_at_target_then_auto_accepts_below_target():
    seller = ScriptedSeller(
        [
            SellerResponse("countered", "I can do $105.", 105.00),
            SellerResponse("countered", "I can do $100.", 100.00),
        ]
    )
    engine, api, sleeps = make_engine(make_state(), seller)

    result = engine.run()

    assert result.decision.action is DecisionAction.ACCEPT
    assert result.state.buyer_offers_sent == 2
    assert [event.item_price.amount for event in result.state.offer_history if event.actor.value == "buyer" and event.kind.value == "offer"] == [
        money("52.50").amount,
        money("65.62").amount,
    ]
    assert sleeps == [10]
    assert api.latest_offer["status"] == "ACCEPTED"
    assert all(price < 100 for price in seller.calls)


def test_engine_uses_market_distribution_for_its_opening_offer():
    seller = ScriptedSeller([SellerResponse("declined", "No, thank you.", None)])
    market = MarketPriceDistribution(
        sample_size=40,
        median_total=money("100.00"),
        first_quartile_total=money("80.00"),
        third_quartile_total=money("125.00"),
        standard_deviation=money("20.00"),
        source="market_intelligence",
        confidence=0.90,
    )
    state = make_state(target="150.00", asking_price="200.00", market_distribution=market)
    engine, _, _ = make_engine(state, seller)

    result = engine.run()

    buyer_offer = next(event for event in result.state.offer_history if event.actor.value == "buyer")
    assert buyer_offer.item_price == money("70.00")


def test_equal_target_counter_is_not_accepted_and_buyer_offers_stay_below_seller():
    seller = ScriptedSeller(
        [
            SellerResponse("countered", "Target exactly.", 105.00),
            SellerResponse("declined", "No lower price.", None),
        ]
    )
    engine, _, _ = make_engine(make_state(), seller)

    result = engine.run()

    assert result.decision.action is DecisionAction.STOP
    assert result.decision.reason_code == "seller_declined"
    assert result.state.buyer_offers_sent == 2
    buyer_prices = [event.item_price.amount for event in result.state.offer_history if event.actor.value == "buyer" and event.kind.value == "offer"]
    assert buyer_prices[0] < money("100.00").amount
    assert buyer_prices[1] < money("105.00").amount
    assert all(price < money("105.00").amount for price in buyer_prices[1:])


def test_engine_does_not_call_offer_api_when_availability_check_fails():
    seller = ScriptedSeller([])
    calls: list[ListingAvailability] = []

    def unavailable(_listing):
        calls.append(ListingAvailability.UNAVAILABLE)
        return ListingAvailability.UNAVAILABLE

    engine, api, _ = make_engine(make_state(), seller, availability_check=unavailable)

    result = engine.run()

    assert result.decision.action is DecisionAction.STOP
    assert result.decision.reason_code == "listing_unavailable"
    assert calls == [ListingAvailability.UNAVAILABLE]
    assert api.latest_offer is None


def test_availability_check_error_pauses_before_sending_any_offer():
    seller = ScriptedSeller([])

    def check(_listing):
        raise RuntimeError("availability source timed out")

    engine, api, _ = make_engine(make_state(), seller, availability_check=check)

    result = engine.run()

    assert result.decision.action is DecisionAction.ASK_USER
    assert result.decision.reason_code == "availability_check_failed"
    assert api.latest_offer is None


def test_engine_rechecks_availability_after_wait_and_immediately_before_next_offer():
    seller = ScriptedSeller(
        [
            SellerResponse("countered", "I can do $105.", 105.00),
            SellerResponse("countered", "I can do $100.", 100.00),
        ]
    )
    availability = {"value": ListingAvailability.AVAILABLE}
    checked_values: list[ListingAvailability] = []
    sleeps: list[float] = []

    def check(_listing):
        checked_values.append(availability["value"])
        return availability["value"]

    def sleep(seconds):
        sleeps.append(seconds)
        availability["value"] = ListingAvailability.UNAVAILABLE

    engine, api, _ = make_engine(
        make_state(),
        seller,
        availability_check=check,
        sleeper=sleep,
    )

    result = engine.run()

    assert sleeps == [10]
    assert checked_values == [ListingAvailability.AVAILABLE, ListingAvailability.UNAVAILABLE]
    assert result.decision.action is DecisionAction.STOP
    assert result.decision.reason_code == "listing_unavailable"
    assert result.state.buyer_offers_sent == 1
    assert api.latest_offer["offerCreatorRole"] == "SELLER"


def test_engine_asks_before_offering_when_user_has_not_authorized_simulation():
    seller = ScriptedSeller([])
    state = make_state(approved_actions=frozenset())
    engine, api, _ = make_engine(state, seller)

    result = engine.run()

    assert result.decision.action is DecisionAction.ASK_USER
    assert result.decision.reason_code == "target_confirmation_required"
    assert api.latest_offer is None


def test_offer_selector_cannot_exceed_policy_range_even_if_it_recommends_an_invalid_price():
    seller = ScriptedSeller([])
    engine, api, _ = make_engine(
        make_state(),
        seller,
        offer_selector=lambda _state, _decision: money("100.01"),
    )

    result = engine.run()

    assert result.decision.action is DecisionAction.STOP
    assert result.decision.reason_code == "offer_outside_policy_range"
    assert api.latest_offer is None


def test_engine_uses_reserved_fifth_offer_after_seller_makes_progress():
    seller = ScriptedSeller(
        [
            SellerResponse("countered", "Still too high.", price)
            for price in (150.00, 149.00, 148.00, 147.00, 146.00)
        ]
    )
    state = make_state(target="100.00", asking_price="200.00", shipping="0.00", tax="0.00")
    engine, _, sleeps = make_engine(seller=seller, state=state)

    result = engine.run()

    assert result.decision.action is DecisionAction.STOP
    assert result.decision.reason_code == "offer_limit_reached"
    assert result.state.buyer_offers_sent == 5
    assert sleeps == [10, 10, 10, 10]


def test_invalid_seller_counter_pauses_without_crashing():
    seller = ScriptedSeller([SellerResponse("countered", "Counter price missing or invalid.", 0)])
    engine, api, _ = make_engine(make_state(), seller)

    result = engine.run()

    assert result.decision.action is DecisionAction.ASK_USER
    assert result.decision.reason_code == "counter_price_invalid"
    assert api.latest_offer["offerCreatorRole"] == "SELLER"


def test_seller_acceptance_of_buyer_offer_below_target_completes_mock_run():
    seller = ScriptedSeller([SellerResponse("accepted", "Accepted.")])
    engine, api, _ = make_engine(make_state(), seller)

    result = engine.run()

    assert result.decision.action is DecisionAction.ACCEPT
    assert result.decision.reason_code == "seller_accepted_buyer_offer_under_target"
    assert result.status == "completed"
    assert api.latest_offer["status"] == "SELLER_ACCEPTED"
    assert not any("purchase" in event.message.lower() for event in api.simulation_events)

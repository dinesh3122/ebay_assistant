from dataclasses import replace

from ebay_negotiation_agent.negotiate.seller import MockSellerModel, SellerResponse
from ebay_negotiation_agent.shared.mock_data import get_mock_listings
from ebay_negotiation_agent.shared.models import NegotiationEvent


LISTING = replace(get_mock_listings()[8], price=120.0)


def run_sequence(seed: int, offers: tuple[float, ...]) -> list[SellerResponse]:
    seller = MockSellerModel(reservation_price=100.0, seed=seed)
    history: list[NegotiationEvent] = []
    responses = []
    for offer in offers:
        response = seller.respond(LISTING, offer, history)
        responses.append(response)
        history.append(
            NegotiationEvent(
                "seller",
                response.response_type,
                response.message,
                response.price,
            )
        )
        if response.response_type != "countered":
            break
    return responses


def test_same_seed_replays_gradual_seller_sequence():
    offers = (60.0, 65.0, 70.0, 75.0, 80.0)

    assert run_sequence(0, offers) == run_sequence(0, offers)


def test_near_reservation_offer_has_seeded_accept_and_counter_outcomes():
    accepts = MockSellerModel(reservation_price=100.0, seed=1).respond(LISTING, 97.0, [])
    counters = MockSellerModel(reservation_price=100.0, seed=2).respond(LISTING, 97.0, [])

    assert accepts.response_type == "accepted"
    assert counters.response_type == "countered"


def test_near_reservation_acceptance_threshold_includes_exact_five_percent_boundary():
    listing = replace(LISTING, price=80.0)
    seller = MockSellerModel(reservation_price=66.40, seed=1)

    response = seller.respond(listing, 63.08, [])

    assert response.response_type == "accepted"


def test_reservation_above_listing_ask_is_capped_at_the_ask():
    listing = replace(LISTING, price=100.0)
    seller = MockSellerModel(reservation_price=120.0, seed=0)

    response = seller.respond(listing, 100.0, [])

    assert response.response_type == "accepted"


def test_low_offers_get_gradually_lower_counters():
    responses = run_sequence(0, (60.0, 60.0, 60.0, 60.0, 60.0))
    prices = [response.price for response in responses]

    assert all(response.response_type == "countered" for response in responses)
    assert prices == sorted(prices, reverse=True)
    assert len(set(prices)) == len(prices)
    assert prices[0] == LISTING.price
    assert all(100.0 <= price <= LISTING.price for price in prices)


def test_counter_keeps_moving_by_a_cent_until_reservation_is_reached():
    listing = replace(LISTING, price=100.01)
    seller = MockSellerModel(reservation_price=100.0, seed=0)
    history: list[NegotiationEvent] = []
    prices = []
    for _ in range(5):
        response = seller.respond(listing, 80.0, history)
        assert response.response_type == "countered"
        prices.append(response.price)
        history.append(NegotiationEvent("seller", "countered", response.message, response.price))

    assert prices[0] == listing.price
    assert prices[1] == 100.0
    assert all(price >= 100.0 for price in prices)


def test_early_declines_are_rare_and_patience_declines_later():
    late_history = [
        NegotiationEvent("seller", "countered", "I can lower the price.", 110.0 - turn)
        for turn in range(4)
    ]
    early_declines = sum(
        MockSellerModel(reservation_price=100.0, seed=seed).respond(LISTING, 60.0, []).response_type == "declined"
        for seed in range(100)
    )
    late_declines = sum(
        MockSellerModel(reservation_price=100.0, seed=seed).respond(LISTING, 60.0, late_history).response_type == "declined"
        for seed in range(100)
    )

    assert early_declines <= 5
    assert late_declines > early_declines
    assert late_declines <= 20

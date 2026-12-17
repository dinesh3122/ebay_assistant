from ebay_negotiation_agent.negotiate.seller import MockSellerModel
from ebay_negotiation_agent.shared.mock_data import get_mock_listings
from ebay_negotiation_agent.transaction.offer_api import MockOfferApi


def build_offer_api(reservation_price=142.0):
    listing = get_mock_listings()[8]
    return MockOfferApi(listing, MockSellerModel(reservation_price=reservation_price, seed=0))


def make_offer(api, price=120.0, message="Opening offer."):
    return api.makeOffer({
        "itemId": api.listing.item_id,
        "proposedPrice": {"value": price, "currency": "USD"},
        "message": message,
    })


def test_make_offer_returns_pending_buyer_offer_in_graphql_shape():
    api = build_offer_api()

    response = make_offer(api)

    result = response["data"]["makeOffer"]
    assert result["__typename"] == "MakeOfferSent"
    assert result["offer"]["status"] == "PENDING"
    assert result["offer"]["offerCreatorRole"] == "BUYER"
    assert result["offer"]["message"] == "Opening offer."
    assert result["offer"]["quantity"] == 1
    assert result["offer"]["offerPrice"]["original"] == {"currency": "USD", "value": 120.0}


def test_buyer_history_exposes_latest_seller_counter_not_full_thread():
    api = build_offer_api()
    make_offer(api)
    api.simulateSellerResponse()

    history = api.buyerNegotiationHistory({"filters": {"statusFilter": "ACTIONABLE"}})
    item = history["data"]["buyerNegotiationHistory"]["itemNegotiations"][0]
    negotiations = item["negotiations"]

    assert len(negotiations) == 1
    assert negotiations[0]["latestOffer"]["offerCreatorRole"] == "SELLER"
    assert negotiations[0]["latestOffer"]["message"]
    assert len(negotiations[0]["offers"]) == 1
    assert len(api._threads[0].offers) == 2


def test_counter_offer_uses_seller_offer_id_and_creates_pending_buyer_offer():
    api = build_offer_api()
    make_offer(api)
    api.simulateSellerResponse()
    seller_offer = api.latest_offer
    assert api._threads[0].offers[0]["status"] == "COUNTERED"

    response = api.counterOffer({
        "itemId": api.listing.item_id,
        "offerId": seller_offer["offerId"],
        "proposedPrice": {"value": 130.0, "currency": "USD"},
        "message": "Would you consider this price?",
    })

    result = response["data"]["counterOffer"]
    assert result["__typename"] == "CounterOfferSent"
    assert result["offer"]["status"] == "PENDING"
    assert result["offer"]["offerCreatorRole"] == "BUYER"
    assert result["offer"]["message"] == "Would you consider this price?"
    assert api._threads[0].offers[1]["status"] == "COUNTERED"


def test_accept_and_decline_only_resolve_pending_seller_offers():
    accepted_api = build_offer_api()
    make_offer(accepted_api)
    accepted_api.simulateSellerResponse()
    seller_offer = accepted_api.latest_offer
    accepted = accepted_api.acceptOffer({"itemId": accepted_api.listing.item_id, "offerId": seller_offer["offerId"]})
    accept_result = accepted["data"]["acceptOffer"]
    assert accept_result["__typename"] == "AcceptOfferSent"
    assert accept_result["offer"]["status"] == "ACCEPTED"
    assert accept_result["purchaseReference"] is None

    declined_api = build_offer_api()
    make_offer(declined_api)
    declined_api.simulateSellerResponse()
    seller_offer = declined_api.latest_offer
    declined = declined_api.declineOffer({"itemId": declined_api.listing.item_id, "offerId": seller_offer["offerId"]})
    assert declined["data"]["declineOffer"]["offer"]["status"] == "DECLINED"


def test_offer_price_must_be_positive_and_match_listing_currency():
    api = build_offer_api()

    response = api.makeOffer({
        "itemId": api.listing.item_id,
        "proposedPrice": {"value": 0, "currency": "EUR"},
    })

    assert "errors" in response
    assert "makeOffer" in response["errors"][0]["message"]


def test_quantity_and_message_follow_offer_input_limits():
    api = MockOfferApi(
        get_mock_listings()[8],
        MockSellerModel(),
        available_quantity=3,
    )
    response = api.makeOffer({
        "itemId": api.listing.item_id,
        "proposedPrice": {"value": 120.0, "currency": "USD"},
        "quantity": 2,
        "message": "A" * 250,
    })
    assert response["data"]["makeOffer"]["offer"]["quantity"] == 2

    invalid = api.makeOffer({
        "itemId": api.listing.item_id,
        "proposedPrice": {"value": 120.0, "currency": "USD"},
        "quantity": 4,
        "message": "A" * 251,
    })
    assert "errors" in invalid


def test_history_pagination_returns_latest_offer_per_item_and_opaque_cursor():
    api = build_offer_api()
    make_offer(api)
    page = api.buyerNegotiationHistory({"filters": {"statusFilter": "ALL", "pagination": {"maxPageSize": 1}}})
    result = page["data"]["buyerNegotiationHistory"]
    assert result["itemNegotiations"]
    assert result["pagination"]["nextCursor"] is None

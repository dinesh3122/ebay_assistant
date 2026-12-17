import pytest

from ebay_negotiation_agent import api
from ebay_negotiation_agent.market_intelligence.market import (
    ConditionAssessment,
    ListingMarketAssessment,
    MarketIntelligenceReport,
    MarketSummary,
)
from ebay_negotiation_agent.search.models import SearchListing, SearchResult
from ebay_negotiation_agent.negotiate.engine import DeterministicNegotiationEngine
from ebay_negotiation_agent.negotiate.seller import MockSellerModel
from ebay_negotiation_agent.transaction.offer_api import MockOfferApi
from fastapi.testclient import TestClient


def seed_search(monkeypatch, *, shipping_price="10.00", tax_price="5.00"):
    listing = SearchListing(
        item_id="item-1",
        title="Black leather jacket",
        description="A black leather jacket.",
        short_description="Leather jacket",
        item_url="https://example.test/item-1",
        image_urls=("https://example.test/item-1.jpg",),
        item_price="80.00",
        shipping_price=shipping_price,
        currency="USD",
        condition="USED",
        buying_options=("FIXED_PRICE", "BEST_OFFER"),
        aspects={"Size": "M"},
        availability="AVAILABLE",
        raw_summary={"itemId": "item-1"},
        tax_price=tax_price,
    )
    search_result = SearchResult((listing,), "black jacket", ("text",), 1)
    condition = ConditionAssessment("NO_FLAG", 100)
    assessment = ListingMarketAssessment(
        item_id="item-1",
        market_price=90,
        raw_match_score=0.8,
        z_score=0,
        price_score=80,
        condition=condition,
        recommendation_score=80,
        budget_status="NOT_PROVIDED",
        recommendation="reasonable_deal",
    )
    summary = MarketSummary(40, 95, 90, 50, 150, 20, 80, 120)
    report = MarketIntelligenceReport(
        "ACTIVE_LISTINGS",
        summary,
        ("item-1",),
        40,
        32,
        True,
        (assessment,),
        False,
        False,
        (),
        (),
    )
    monkeypatch.setattr(api, "_search_sessions", {"search-1": (search_result, report, "02139")})
    monkeypatch.setattr(api, "_negotiations", {})
    monkeypatch.setattr(api, "_active_negotiation_by_search", {})
    monkeypatch.setattr(
        api,
        "MockSellerModel",
        lambda reservation_price, seed=None: MockSellerModel(reservation_price=reservation_price, seed=0),
    )
    monkeypatch.setattr(
        api,
        "_create_availability_checker",
        lambda _services, _postal_code: lambda facts: facts.availability,
        raising=False,
    )
    monkeypatch.setattr(
        api,
        "_create_negotiation_engine",
        lambda state, offer_api, availability_check: DeterministicNegotiationEngine(
            state,
            offer_api,
            availability_check=availability_check,
            sleeper=lambda _seconds: None,
            clock=lambda: __import__("datetime").datetime(2026, 12, 16, tzinfo=__import__("datetime").timezone.utc),
        ),
        raising=False,
    )
    monkeypatch.setattr(api, "_services", lambda: (None, None))
    return listing


def test_start_negotiation_accepts_target_only_and_serializes_engine_state(monkeypatch):
    seed_search(monkeypatch)
    client = TestClient(api.create_app())

    response = client.post(
        "/api/negotiations",
        json={
            "search_id": "search-1",
            "listing_id": "item-1",
            "target_total": 100,
            "confirmed": True,
        },
    )

    assert response.status_code == 200
    started = response.json()
    assert started["target_total"] == 100
    assert "budget_total" not in started
    assert "item_offer_ceiling" not in started
    assert "budget_remaining" not in started
    assert "trace" in started

    final = client.get(f"/api/negotiations/{started['negotiation_id']}").json()
    assert final["status"] == "completed"
    assert final["decision_action"] == "accept"
    assert final["offers_sent"] <= 5
    assert final["offer_history"]
    assert final["trace"]
    assert final["offer_history"][-1]["estimated_total"] < final["target_total"]


def test_negotiation_id_seeds_seller_for_reproducible_runs(monkeypatch):
    seed_search(monkeypatch)
    captured = {}

    def seller_factory(reservation_price, seed=None):
        captured["seed"] = seed
        return MockSellerModel(reservation_price=reservation_price, seed=seed)

    monkeypatch.setattr(api, "MockSellerModel", seller_factory)
    client = TestClient(api.create_app())

    response = client.post(
        "/api/negotiations",
        json={
            "search_id": "search-1",
            "listing_id": "item-1",
            "target_total": 100,
            "confirmed": True,
        },
    )

    assert response.status_code == 200
    assert captured["seed"] == response.json()["negotiation_id"]


def test_start_negotiation_requires_target_and_rejects_legacy_maximum_field(monkeypatch):
    seed_search(monkeypatch)
    client = TestClient(api.create_app())
    base = {"search_id": "search-1", "listing_id": "item-1", "confirmed": True}

    missing_target = client.post("/api/negotiations", json=base)
    legacy_maximum = client.post(
        "/api/negotiations",
        json={**base, "target_total": 100, "budget": 150},
    )

    assert missing_target.status_code == 422
    assert legacy_maximum.status_code == 422


@pytest.mark.parametrize(
    ("shipping_price", "tax_price"),
    [("10.00", None), (None, "5.00"), (None, None)],
)
def test_unknown_costs_do_not_pause_local_simulation_or_invent_total(monkeypatch, shipping_price, tax_price):
    seed_search(monkeypatch, shipping_price=shipping_price, tax_price=tax_price)
    client = TestClient(api.create_app())

    response = client.post(
        "/api/negotiations",
        json={
            "search_id": "search-1",
            "listing_id": "item-1",
            "target_total": 100,
            "confirmed": True,
        },
    )

    assert response.status_code == 200
    started = response.json()
    final = client.get(f"/api/negotiations/{started['negotiation_id']}").json()
    assert final["status"] == "completed"
    assert final["offers_sent"] > 0
    assert final["decision_action"] == "accept"
    assert final["shipping_estimate_missing"] is (shipping_price is None)
    assert final["tax_estimate_missing"] is (tax_price is None)
    assert final["latest_buyer_offer"]["estimated_total"] is None
    assert final["offer_history"][-1]["estimated_total"] is None


def test_legacy_budget_action_is_removed(monkeypatch):
    seed_search(monkeypatch)
    response = TestClient(api.create_app()).post("/api/negotiations/any/budget", json={"budget": 150, "confirmed": True})

    assert response.status_code == 404


def test_user_can_stop_a_paused_local_simulation_without_a_purchase(monkeypatch):
    seed_search(monkeypatch, tax_price=None)
    monkeypatch.setattr(MockOfferApi, "simulateSellerResponse", lambda _self: None)
    client = TestClient(api.create_app())
    start = client.post(
        "/api/negotiations",
        json={
            "search_id": "search-1",
            "listing_id": "item-1",
            "target_total": 100,
            "confirmed": True,
        },
    )
    negotiation_id = start.json()["negotiation_id"]
    assert client.get(f"/api/negotiations/{negotiation_id}").json()["status"] == "awaiting_user"

    stopped = client.post(f"/api/negotiations/{negotiation_id}/stop")

    assert stopped.status_code == 200
    assert stopped.json()["status"] == "stopped"
    assert "No purchase was made" in stopped.json()["message"]

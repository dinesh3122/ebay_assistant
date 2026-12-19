import pytest
import threading

from ebay_negotiation_agent import api
from ebay_negotiation_agent.market_intelligence.market import (
    ConditionAssessment,
    ListingMarketAssessment,
    MarketIntelligenceReport,
    MarketSummary,
)
from ebay_negotiation_agent.negotiate.agent import NegotiationRunResult
from ebay_negotiation_agent.negotiate.seller import MockSellerModel
from ebay_negotiation_agent.negotiate.tools import NegotiationToolbox
from ebay_negotiation_agent.search.models import SearchListing, SearchResult
from fastapi.testclient import TestClient


class ImmediateAgentService:
    async def run(self, context):
        toolbox = NegotiationToolbox(context)
        await toolbox.inspect_market()
        if context.status == "running":
            await toolbox.submit_offer(50, "Would you consider this offer?")
        if context.status == "running":
            await toolbox.finish_negotiation("The test agent stopped after one simulated turn.")
        return NegotiationRunResult(
            context.status,
            context.message,
            context.decision_action,
            context.decision_reason_code,
            context.decision_rationale,
            context.pending_question,
        )


class PausedAgentService:
    async def run(self, context):
        context.status = "awaiting_user"
        context.message = "A test pause requires a user choice."
        context.decision_action = "ask_user"
        context.decision_reason_code = "test_pause"
        context.decision_rationale = context.message
        context.pending_question = {
            "reason": "test_pause",
            "recommendation": context.message,
            "proposed_price": None,
            "choices": ["continue", "stop"],
        }
        return NegotiationRunResult(
            context.status,
            context.message,
            context.decision_action,
            context.decision_reason_code,
            context.decision_rationale,
            context.pending_question,
        )


class ExplodingAgentService:
    async def run(self, _context):
        raise RuntimeError("provider exception detail must not reach the UI")


class PauseThenTestAgentService:
    def __init__(self, observed_targets):
        self.calls = 0
        self.observed_targets = observed_targets

    async def run(self, context):
        self.calls += 1
        if self.calls == 1:
            context.status = "awaiting_user"
            context.message = "The agent needs a user choice."
            context.decision_action = "ask_user"
            context.decision_reason_code = "agent_needs_user"
            context.decision_rationale = context.message
            context.pending_question = {
                "reason": "agent_needs_user",
                "recommendation": context.message,
                "proposed_price": None,
                "choices": ["continue", "change_target", "stop"],
            }
        else:
            self.observed_targets.append(context.state.target_total.amount)
            toolbox = NegotiationToolbox(context)
            await toolbox.inspect_market()
            await toolbox.submit_offer(50, "Offer after user choice.")
            if context.status == "running":
                await toolbox.finish_negotiation("The test agent ended after resuming.")
        return NegotiationRunResult(
            context.status,
            context.message,
            context.decision_action,
            context.decision_reason_code,
            context.decision_rationale,
            context.pending_question,
        )


class CaptureClaimsAgentService:
    def __init__(self, claims):
        self.claims = claims

    async def run(self, context):
        self.claims.extend(context.state.seller_claims)
        context.status = "stopped"
        context.message = "Captured listing claims for the test."
        context.decision_action = "stop"
        context.decision_reason_code = "test_complete"
        context.decision_rationale = context.message
        return NegotiationRunResult(
            context.status,
            context.message,
            context.decision_action,
            context.decision_reason_code,
            context.decision_rationale,
            context.pending_question,
        )


def seed_search(monkeypatch, *, shipping_price="10.00", tax_price="5.00", service_factory=ImmediateAgentService):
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
    )
    monkeypatch.setattr(api, "_create_negotiation_agent_service", service_factory)
    monkeypatch.setattr(api, "_services", lambda: (None, None))
    return listing


def start(client):
    return client.post(
        "/api/negotiations",
        json={
            "search_id": "search-1",
            "listing_id": "item-1",
            "target_total": 100,
            "confirmed": True,
        },
    )


def test_start_negotiation_accepts_target_only_and_serializes_sdk_run_state(monkeypatch):
    seed_search(monkeypatch)
    client = TestClient(api.create_app())

    response = start(client)

    assert response.status_code == 200
    final = client.get(f"/api/negotiations/{response.json()['negotiation_id']}").json()
    assert final["target_total"] == 100
    assert "budget_total" not in final
    assert "item_offer_ceiling" not in final
    assert "budget_remaining" not in final
    assert "trace" in final
    assert final["offers_sent"] == 1
    assert final["offer_history"]
    assert final["trace"]
    assert any(
        event["actor"] == "user" and event["event_type"] == "simulation_authorized"
        for event in final["trace"]
    )
    assert final["status"] in {"completed", "stopped"}
    assert final["decision_action"] in {"accept", "stop"}


def test_negotiation_id_seeds_seller_for_reproducible_local_runs(monkeypatch):
    seed_search(monkeypatch)
    captured = {}

    def seller_factory(reservation_price, seed=None):
        captured["seed"] = seed
        return MockSellerModel(reservation_price=reservation_price, seed=seed)

    monkeypatch.setattr(api, "MockSellerModel", seller_factory)
    client = TestClient(api.create_app())

    response = start(client)

    assert response.status_code == 200
    assert captured["seed"] == response.json()["negotiation_id"]


def test_only_one_negotiation_can_be_active_across_search_sessions(monkeypatch):
    seed_search(monkeypatch, service_factory=PausedAgentService)
    api._search_sessions["search-2"] = api._search_sessions["search-1"]
    client = TestClient(api.create_app())

    first = start(client)
    second = client.post(
        "/api/negotiations",
        json={
            "search_id": "search-2",
            "listing_id": "item-1",
            "target_total": 100,
            "confirmed": True,
        },
    )

    assert first.status_code == 200
    assert client.get(f"/api/negotiations/{first.json()['negotiation_id']}").json()["status"] == "awaiting_user"
    assert second.status_code == 409
    assert "Only one negotiation" in second.json()["detail"]


def test_agent_receives_listing_description_as_untrusted_context(monkeypatch):
    claims = []
    seed_search(monkeypatch, service_factory=lambda: CaptureClaimsAgentService(claims))
    client = TestClient(api.create_app())

    response = start(client)

    assert response.status_code == 200
    assert "listing_description_unverified:A black leather jacket." in claims


def test_unexpected_agent_orchestration_failure_is_recorded_without_raw_exception(monkeypatch):
    seed_search(monkeypatch, service_factory=ExplodingAgentService)
    client = TestClient(api.create_app())

    started = start(client)
    final = client.get(f"/api/negotiations/{started.json()['negotiation_id']}").json()

    assert final["status"] == "error"
    assert "provider exception detail" not in final["message"]
    assert any(
        event["actor"] == "agent_guardrail" and event["event_type"] == "agent_error"
        for event in final["trace"]
    )


def test_start_requires_target_and_rejects_legacy_maximum_field(monkeypatch):
    seed_search(monkeypatch)
    client = TestClient(api.create_app())
    base = {"search_id": "search-1", "listing_id": "item-1", "confirmed": True}

    missing_target = client.post("/api/negotiations", json=base)
    legacy_maximum = client.post("/api/negotiations", json={**base, "target_total": 100, "budget": 150})

    assert missing_target.status_code == 422
    assert legacy_maximum.status_code == 422


@pytest.mark.parametrize(
    ("shipping_price", "tax_price"),
    [("10.00", None), (None, "5.00"), (None, None)],
)
def test_unknown_costs_keep_total_unknown_while_simulation_uses_item_price_fallback(monkeypatch, shipping_price, tax_price):
    seed_search(monkeypatch, shipping_price=shipping_price, tax_price=tax_price)
    client = TestClient(api.create_app())

    response = start(client)

    assert response.status_code == 200
    final = client.get(f"/api/negotiations/{response.json()['negotiation_id']}").json()
    assert final["offers_sent"] == 1
    assert final["shipping_estimate_missing"] is (shipping_price is None)
    assert final["tax_estimate_missing"] is (tax_price is None)
    assert final["latest_buyer_offer"]["estimated_total"] is None
    assert final["offer_history"][0]["estimated_total"] is None


def test_legacy_budget_action_is_removed(monkeypatch):
    seed_search(monkeypatch)
    response = TestClient(api.create_app()).post("/api/negotiations/any/budget", json={"budget": 150, "confirmed": True})

    assert response.status_code == 404


def test_paused_simulation_can_be_stopped_without_a_purchase(monkeypatch):
    seed_search(monkeypatch, service_factory=PausedAgentService)
    client = TestClient(api.create_app())
    started = start(client)
    negotiation_id = started.json()["negotiation_id"]
    assert client.get(f"/api/negotiations/{negotiation_id}").json()["status"] == "awaiting_user"

    stopped = client.post(f"/api/negotiations/{negotiation_id}/stop")

    assert stopped.status_code == 200
    assert stopped.json()["status"] == "stopped"
    assert "No purchase was made" in stopped.json()["message"]
    assert any(
        event["actor"] == "user" and event["event_type"] == "user_stopped"
        for event in stopped.json()["trace"]
    )


def test_resume_requires_a_reason_specific_choice_and_restarts_with_the_same_updated_state(monkeypatch):
    observed_targets = []
    service = PauseThenTestAgentService(observed_targets)
    seed_search(monkeypatch, service_factory=lambda: service)
    client = TestClient(api.create_app())
    started = start(client)
    negotiation_id = started.json()["negotiation_id"]
    paused = client.get(f"/api/negotiations/{negotiation_id}").json()

    assert paused["status"] == "awaiting_user"
    assert paused["offers_sent"] == 0
    assert client.post(
        f"/api/negotiations/{negotiation_id}/resume",
        json={"choice": "accept_counter"},
    ).status_code == 409

    resumed = client.post(
        f"/api/negotiations/{negotiation_id}/resume",
        json={"choice": "change_target", "target_total": 120},
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "running"
    final = client.get(f"/api/negotiations/{negotiation_id}").json()

    assert final["target_total"] == 120
    assert final["offers_sent"] == 1
    assert observed_targets == [120]
    assert any(
        event["actor"] == "user" and event["event_type"] == "resume_choice"
        for event in final["trace"]
    )
    assert any(
        event["actor"] == "user" and event["event_type"] == "target_changed"
        for event in final["trace"]
    )


def test_stop_during_availability_lookup_prevents_the_pending_offer(monkeypatch):
    check_started = threading.Event()
    release_check = threading.Event()
    seed_search(monkeypatch)

    def blocked_availability(_services, _postal_code):
        def check(facts):
            check_started.set()
            assert release_check.wait(timeout=5)
            return facts.availability
        return check

    monkeypatch.setattr(api, "_create_availability_checker", blocked_availability)
    app = api.create_app()
    response_box = {}

    def start_in_background():
        with TestClient(app) as client:
            response_box["start"] = start(client)

    worker = threading.Thread(target=start_in_background)
    worker.start()
    try:
        assert check_started.wait(timeout=5)
        with api._session_lock:
            negotiation_id = next(iter(api._negotiations))
        with TestClient(app) as client:
            stopped = client.post(f"/api/negotiations/{negotiation_id}/stop")
        assert stopped.status_code == 200
        assert stopped.json()["status"] == "stopped"
    finally:
        release_check.set()
        worker.join(timeout=5)

    assert not worker.is_alive()
    run = api._negotiations[negotiation_id]
    assert run.context.state.buyer_offers_sent == 0
    assert run.context.offer_api.latest_offer is None

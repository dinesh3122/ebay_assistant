from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ebay_negotiation_agent import api
from ebay_negotiation_agent.negotiate.agent import NegotiationRunResult
from ebay_negotiation_agent.search.demo import DemoSearchService


@pytest.fixture(autouse=True)
def clear_services_cache():
    api._services.cache_clear()
    api._search_sessions.clear()
    api._negotiations.clear()
    api._active_negotiation_by_search.clear()
    yield
    api._services.cache_clear()
    api._search_sessions.clear()
    api._negotiations.clear()
    api._active_negotiation_by_search.clear()


def _forbid(*_args, **_kwargs):
    raise AssertionError("live eBay and matching dependencies must not be constructed in demo mode")


def _demo_env(monkeypatch):
    monkeypatch.setenv("EBAY_DEMO_MODE", "true")
    monkeypatch.delenv("EBAY_APP_ID", raising=False)
    monkeypatch.delenv("EBAY_CERT_ID", raising=False)


def _search_payload(**overrides):
    return {
        "text_description": "black leather jacket",
        "size": "XS",
        "postal_code": "10001",
        **overrides,
    }


def test_demo_services_do_not_require_ebay_credentials_or_build_live_dependencies(monkeypatch):
    _demo_env(monkeypatch)
    monkeypatch.setattr(api, "EbayAuthConfig", SimpleNamespace(from_env=_forbid))
    monkeypatch.setattr(api, "EbayClient", _forbid)
    monkeypatch.setattr(api, "_build_matching_service", _forbid)

    search_service, market_service = api._services()

    assert isinstance(search_service, DemoSearchService)
    assert len(search_service.search(api.SearchRequest("jacket", None, "M", "10001")).listings) == 40
    assert isinstance(market_service, api.MarketIntelligenceService)


def test_demo_search_response_identifies_fixed_snapshot(monkeypatch):
    _demo_env(monkeypatch)
    monkeypatch.setattr(api, "EbayAuthConfig", SimpleNamespace(from_env=_forbid))
    monkeypatch.setattr(api, "EbayClient", _forbid)
    monkeypatch.setattr(api, "_build_matching_service", _forbid)

    response = TestClient(api.create_app()).post("/api/search", json=_search_payload())

    assert response.status_code == 200
    payload = response.json()
    assert payload["data_mode"] == "demo"
    assert payload["demo_snapshot"] == {
        "id": "ebay-image-search-orange-nike-polo-2026-12-12",
        "retrieved_at": "2026-12-13T03:11:07+00:00",
        "fixed_query": "orange Nike polo shirt M",
        "postal_code_context": "02139",
    }
    assert payload["query"] == "orange Nike polo shirt M"
    assert len(payload["listings"]) == 40


def test_demo_negotiation_availability_uses_snapshot_without_live_ebay_calls(monkeypatch):
    _demo_env(monkeypatch)
    monkeypatch.setenv("NEGOTIATION_TURN_DELAY_SECONDS", "0")
    monkeypatch.setattr(api, "EbayAuthConfig", SimpleNamespace(from_env=_forbid))
    monkeypatch.setattr(api, "EbayClient", _forbid)
    monkeypatch.setattr(api, "_build_matching_service", _forbid)
    observed = {}

    class CaptureAvailabilityService:
        async def run(self, context):
            observed["status"] = context.availability_check(context.state.listing)
            context.status = "stopped"
            context.message = "Stopped by demo test."
            context.decision_action = "stop"
            context.decision_reason_code = "demo_test_complete"
            context.decision_rationale = context.message
            return NegotiationRunResult(
                context.status,
                context.message,
                context.decision_action,
                context.decision_reason_code,
                context.decision_rationale,
                context.pending_question,
            )

    monkeypatch.setattr(api, "_create_negotiation_agent_service", CaptureAvailabilityService)

    client = TestClient(api.create_app())
    search_response = client.post("/api/search", json=_search_payload())
    assert search_response.status_code == 200
    search = search_response.json()
    listing = next(item for item in search["listings"] if "BEST_OFFER" in item["buying_options"])

    response = client.post(
        "/api/negotiations",
        json={
            "search_id": search["search_id"],
            "listing_id": listing["id"],
            "target_total": 100,
            "confirmed": True,
        },
    )

    assert response.status_code == 200
    assert observed["status"].value == "available"
    assert api._services()[0].check_availability("unknown-listing", postal_code="02139") == "UNKNOWN"


def test_explicit_live_mode_constructs_existing_ebay_service(monkeypatch):
    monkeypatch.setenv("EBAY_DEMO_MODE", "false")
    config = SimpleNamespace(app_id="app-id", cert_id="cert-id", environment="production")
    ebay_client = object()
    matching_service = object()
    search_service = object()
    calls = {}

    monkeypatch.setattr(api, "EbayAuthConfig", SimpleNamespace(from_env=lambda: config))

    def make_client(*args, **kwargs):
        calls["client"] = (args, kwargs)
        return ebay_client

    def make_search(client, *, matching, no_match_store):
        calls["search"] = (client, matching, no_match_store)
        return search_service

    monkeypatch.setattr(api, "EbayClient", make_client)
    monkeypatch.setattr(api, "_build_matching_service", lambda: matching_service)
    monkeypatch.setattr(api, "NoMatchQueryStore", lambda path: ("store", path))
    monkeypatch.setattr(api, "SearchService", make_search)

    selected, _market_service = api._services()

    assert selected is search_service
    assert calls["client"][0] == ("app-id", "cert-id")
    assert calls["search"][0] is ebay_client
    assert calls["search"][1] is matching_service


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE", " Yes "])
def test_demo_mode_parser_accepts_common_true_values(monkeypatch, value):
    monkeypatch.setenv("EBAY_DEMO_MODE", value)

    assert api._demo_mode_enabled() is True

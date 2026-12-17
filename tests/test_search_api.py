from dataclasses import dataclass

from fastapi.testclient import TestClient

from ebay_negotiation_agent import api
from ebay_negotiation_agent.market_intelligence.market import (
    ConditionAssessment,
    ListingMarketAssessment,
    MarketIntelligenceReport,
    MarketSummary,
)
from ebay_negotiation_agent.matching.service import MatchEvidence, MatchResult
from ebay_negotiation_agent.search.models import SearchListing, SearchResult


@dataclass
class FakeServices:
    search_result: SearchResult
    report: MarketIntelligenceReport
    request_seen: object | None = None
    analyzed: bool = False

    def search(self, request):
        self.request_seen = request
        return self.search_result

    def analyze(self, listings, matches, *, search_service, search_request):
        self.analyzed = True
        assert listings == self.search_result.listings
        assert matches == self.search_result.matches
        assert search_service is self
        assert search_request is self.request_seen
        return self.report


def fixture_services():
    listing = SearchListing(
        item_id="item-1",
        title="Black leather jacket",
        description="A black leather jacket.",
        short_description="Leather jacket",
        item_url="https://example.test/item-1",
        image_urls=("https://example.test/item-1.jpg",),
        item_price="80.00",
        shipping_price="10.00",
        currency="USD",
        condition="USED",
        buying_options=("FIXED_PRICE", "BEST_OFFER"),
        aspects={"Size": "M"},
        availability="AVAILABLE",
        raw_summary={"itemId": "item-1"},
        tax_price="5.00",
    )
    match = MatchResult(
        listing,
        raw_score=0.04,
        match_score=88,
        match_label="STRONG_MATCH",
        evidence=MatchEvidence(1, None, None, 0.5, None, None, 0.04, ("leather",)),
    )
    result = SearchResult((listing,), "black leather jacket", ("image",), 1, (), (match,))
    condition = ConditionAssessment("POTENTIAL_DAMAGE", 25, ("POTENTIAL_DAMAGE",), ("tear",))
    assessment = ListingMarketAssessment(
        item_id="item-1",
        market_price=90,
        raw_match_score=0.04,
        z_score=-0.5,
        price_score=62,
        condition=condition,
        recommendation_score=16,
        budget_status="NOT_PROVIDED",
        recommendation="weak_deal",
    )
    summary = MarketSummary(1, 90, 90, 90, 90, 0, 90, 90)
    report = MarketIntelligenceReport(
        "ACTIVE_LISTINGS", summary, ("item-1",), 1, 32, False,
        (assessment,), True, False, ("item-1",), ("POTENTIAL_DAMAGE:item-1",),
    )
    return FakeServices(result, report)


def test_search_endpoint_passes_normalized_search_contract_to_market_intelligence(monkeypatch):
    services = fixture_services()
    monkeypatch.setattr(api, "_services", lambda: (services, services))
    response = TestClient(api.create_app()).post(
        "/api/search",
        json={
            "text_description": "black leather jacket",
            "image_base64": "aW1hZ2U=",
            "size": "M",
            "postal_code": "02139",
            "limit": 40,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["searched_by"] == ["image"]
    assert payload["listings"][0]["match"]["score"] == 88
    assert payload["listings"][0]["market"]["condition"]["warnings"] == ["POTENTIAL_DAMAGE"]
    assert "POTENTIAL_DAMAGE:item-1" in payload["warnings"]
    assert payload["listings"][0]["display_price_label"] == "$95.00 total"
    assert services.request_seen.text_description == "black leather jacket"
    assert services.request_seen.size == "M"
    assert services.request_seen.postal_code == "02139"
    assert services.analyzed is True


def test_search_endpoint_validates_required_size_and_postal_code():
    response = TestClient(api.create_app()).post(
        "/api/search",
        json={"text_description": "jacket", "image_base64": None},
    )

    assert response.status_code == 422

from ebay_negotiation_agent.matching.service import (
    MatchingService,
    RankedItem,
    reciprocal_rank_fusion,
)
from ebay_negotiation_agent.search.models import SearchListing


def listing(item_id: str, title: str, description: str = "") -> SearchListing:
    return SearchListing(
        item_id=item_id,
        title=title,
        description=description,
        short_description=None,
        item_url=None,
        image_urls=(),
        item_price=None,
        shipping_price=None,
        currency="USD",
        condition="USED",
        buying_options=("FIXED_PRICE",),
        aspects={"Size": "M"},
        availability="AVAILABLE",
        raw_summary={},
    )


class FakeSemanticProvider:
    def score(self, query, listings):
        return {item.item_id: (1.0 if item.item_id == "semantic" else 0.2) for item in listings}


class FakeImageProvider:
    def score(self, query_image, listings):
        return {item.item_id: (1.0 if item.item_id == "visual" else 0.2) for item in listings}


def test_rrf_combines_ranked_lists_and_supports_missing_items():
    fused = reciprocal_rank_fusion(
        {
            "text": [RankedItem("a", 1.0, 1), RankedItem("b", 0.5, 2)],
            "image": [RankedItem("b", 1.0, 1)],
        },
        k=60,
    )
    assert fused["b"] > fused["a"]
    assert set(fused) == {"a", "b"}


def test_matching_service_uses_bm25_embedding_and_resnet_signals():
    listings = [
        listing("text", "Black leather jacket", "cropped jacket with silver hardware"),
        listing("semantic", "Outerwear", "black moto jacket with metal zipper"),
        listing("visual", "Vintage coat", "wool coat"),
    ]
    results = MatchingService(FakeSemanticProvider(), FakeImageProvider()).rank(
        "black leather cropped jacket", listings, query_image=b"image"
    )
    assert {result.listing.item_id for result in results} == {"text", "semantic", "visual"}
    assert results[0].evidence.ranking_version == "matching-rrf-v1"
    assert all(0 <= result.match_score <= 100 for result in results)
    assert all(result.raw_score >= 0 for result in results)
    assert any(result.evidence.resnet_rank is not None for result in results)


def test_matching_service_can_run_without_optional_live_providers():
    results = MatchingService().rank(
        "black leather jacket", [listing("one", "Black leather jacket")]
    )
    assert results[0].listing.item_id == "one"
    assert results[0].evidence.embedding_rank is None
    assert results[0].evidence.resnet_rank is None

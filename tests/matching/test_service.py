from ebay_negotiation_agent.matching.service import (
    CohereEmbeddingProvider,
    MatchContext,
    MatchingService,
    ResNet10ImageProvider,
    RankedItem,
    reciprocal_rank_fusion,
)
from ebay_negotiation_agent.search.models import SearchListing, SearchRequest
from ebay_negotiation_agent.search.service import SearchService


def listing(
    item_id: str,
    title: str,
    description: str = "",
    *,
    condition: str | None = "USED",
    short_description: str | None = None,
    aspects: dict[str, str] | None = None,
    image_urls: tuple[str, ...] = (),
    listing_metadata: dict[str, object] | None = None,
) -> SearchListing:
    return SearchListing(
        item_id=item_id,
        title=title,
        description=description,
        short_description=short_description,
        item_url=None,
        image_urls=image_urls,
        item_price=None,
        shipping_price=None,
        currency="USD",
        condition=condition,
        buying_options=("FIXED_PRICE",),
        aspects=aspects or {"Size": "M"},
        availability="AVAILABLE",
        raw_summary={},
        listing_metadata=listing_metadata or {},
    )


class FakeSemanticProvider:
    def score(self, query, listings):
        return {item.item_id: (1.0 if item.item_id == "semantic" else 0.2) for item in listings}


class FakeImageProvider:
    def score(self, query_image, listings):
        return {item.item_id: (1.0 if item.item_id == "visual" else 0.2) for item in listings}


class CapturingSemanticProvider:
    def __init__(self):
        self.query = None

    def score(self, query, listings):
        self.query = query
        return {item.item_id: 0.9 for item in listings}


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


def test_weighted_rrf_gives_image_half_of_the_available_signal_weight():
    fused = reciprocal_rank_fusion(
        {
            "bm25": [RankedItem("text", 1.0, 1)],
            "embedding": [RankedItem("text", 1.0, 1)],
            "resnet": [RankedItem("image", 1.0, 1)],
        },
        k=60,
        weights={"bm25": 0.25, "embedding": 0.25, "resnet": 0.50},
    )

    assert abs(fused["image"] - fused["text"]) < 1e-12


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
    assert results[0].evidence.ranking_version == "matching-rrf-v2"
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


def test_failed_semantic_provider_degrades_to_bm25():
    class BrokenSemanticProvider:
        def score(self, query, listings):
            raise RuntimeError("provider unavailable")

    result = MatchingService(semantic_provider=BrokenSemanticProvider()).rank(
        "black leather jacket", [listing("one", "Black leather jacket")]
    )[0]

    assert result.raw_score > 0
    assert result.evidence.bm25_rank == 1
    assert result.evidence.embedding_rank is None


def test_matching_uses_hydrated_fields_and_search_attributes_as_evidence():
    candidate = listing(
        "good",
        "Leather jacket",
        "Silver hardware and lining",
        short_description="Cropped moto jacket",
        condition="NEW",
        aspects={
            "Brand": "Acme",
            "Color": "Black",
            "Condition": "New",
            "Department": "Women",
            "Size": "M",
        },
    )
    unrelated = listing("weak", "Rain shell", "Blue lightweight outerwear", aspects={"Size": "L"})
    context = MatchContext(
        size="M", brand="Acme", color="black", condition="new", gender="women",
        keywords=("cropped", "silver hardware"),
    )

    results = MatchingService().rank("black leather jacket", [unrelated, candidate], context=context)

    assert [result.listing.item_id for result in results] == ["good", "weak"]
    assert results[0].match_label == "STRONG_MATCH"
    assert {"acme", "black", "cropped", "jacket", "leather", "m", "new", "silver", "women"}.issubset(
        results[0].evidence.matched_terms
    )
    assert results[1].match_label == "WEAK_MATCH"
    assert results[1].evidence.bm25_rank is None


def test_matching_uses_product_metadata_and_condition_description():
    candidate = listing(
        "metadata",
        "Leather outerwear",
        listing_metadata={
            "product": {"brand": "Example Atelier", "title": "Cropped biker jacket"},
            "condition_description": "New with tags",
            "categories": [{"category_name": "Coats and Jackets"}],
        },
    )

    result = MatchingService().rank(
        "Example Atelier cropped biker", [candidate],
        context=MatchContext(condition="new with tags"),
    )[0]

    assert {"example", "atelier", "cropped", "biker", "new", "tags"}.issubset(
        result.evidence.matched_terms
    )


def test_image_only_matching_uses_visual_evidence():
    results = MatchingService(image_provider=FakeImageProvider()).rank(
        "", [listing("other", "Textless coat"), listing("visual", "Another coat")],
        query_image=b"query-image",
    )

    assert results[0].listing.item_id == "visual"
    assert results[0].evidence.resnet_rank == 1
    assert results[0].evidence.bm25_rank is None


def test_duplicate_listing_ids_are_returned_once_in_deterministic_order():
    results = MatchingService().rank(
        "leather jacket",
        [listing("same", "Leather jacket"), listing("same", "Different duplicate"), listing("other", "Leather jacket")],
    )

    assert [result.listing.item_id for result in results].count("same") == 1
    assert {result.listing.item_id for result in results} == {"same", "other"}


def test_no_evidence_remains_visible_as_weak_match():
    results = MatchingService().rank("", [listing("unknown", "Unrelated wool coat")])

    assert len(results) == 1
    assert results[0].raw_score == 0
    assert results[0].match_score == 0
    assert results[0].match_label == "WEAK_MATCH"
    assert results[0].evidence.bm25_rank is None


def test_search_passes_original_description_to_cohere_and_attributes_to_bm25():
    semantic = CapturingSemanticProvider()
    matching = MatchingService(semantic_provider=semantic)
    search = SearchService(ebay=object(), matching=matching)
    request = SearchRequest(
        "black leather jacket", None, "M", "02139", brand="Acme", color="black",
        condition="new", gender="women", keywords=("cropped",),
    )
    candidate = listing(
        "candidate", "Jacket", "",
        short_description="Cropped leather jacket",
        condition="NEW",
        aspects={"Brand": "Acme", "Color": "Black", "Condition": "New", "Department": "Women", "Size": "M"},
    )

    result = search.rank_listings(request, [candidate])[0]

    assert semantic.query == "black leather jacket"
    assert {"acme", "black", "cropped", "m", "new", "women"}.issubset(result.evidence.matched_terms)


def test_cohere_provider_uses_search_query_and_document_input_types():
    class FakeCohereClient:
        def __init__(self):
            self.calls = []

        def embed(self, **kwargs):
            self.calls.append(kwargs)
            vectors = [[1.0, 0.0]] if kwargs["input_type"] == "search_query" else [[1.0, 0.0], [0.0, 1.0]]
            return type("Response", (), {"embeddings": type("Embeddings", (), {"float": vectors})()})()

    client = FakeCohereClient()
    provider = CohereEmbeddingProvider("test-key", model="embed-v4.0", client=client)

    scores = provider.score("leather jacket", [listing("near", "Leather"), listing("far", "Wool")])

    assert client.calls[0]["input_type"] == "search_query"
    assert client.calls[0]["inputs"] == ["leather jacket"]
    assert client.calls[1]["input_type"] == "search_document"
    assert scores == {"near": 1.0, "far": 0.0}


def test_resnet_adapter_uses_injected_encoder_and_skips_broken_listing_image():
    provider = ResNet10ImageProvider(
        model=lambda image: {b"query": [1.0, 0.0], b"match": [1.0, 0.0]}[image],
        image_loader=lambda url: b"match" if url == "good-image" else (_ for _ in ()).throw(OSError()),
    )
    results = provider.score(
        b"query",
        [listing("good", "Jacket", image_urls=("good-image",)), listing("broken", "Coat", image_urls=("gone",))],
    )

    assert results == {"good": 1.0}

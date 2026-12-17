import importlib
import importlib.util
import json
from pathlib import Path

import pytest

from ebay_negotiation_agent.search.models import SearchRequest


def demo_api():
    module_path = "ebay_negotiation_agent.search.demo"
    assert importlib.util.find_spec(module_path) is not None, "demo module is missing"
    return importlib.import_module(module_path)


def test_load_demo_snapshot_preserves_40_listings_and_saved_search_context():
    snapshot = demo_api().load_demo_snapshot()

    assert snapshot.snapshot_id == "ebay-image-search-orange-nike-polo-2026-12-12"
    assert snapshot.fixed_query == "orange Nike polo shirt M"
    assert snapshot.postal_code_context == "02139"
    assert len(snapshot.search_result.listings) == 40
    saved_payload = json.loads(
        (Path(__file__).resolve().parents[2] / "frontend/src/data/ebay_image_search_snapshot.json").read_text()
    )
    assert [listing.item_id for listing in snapshot.search_result.listings] == [
        item["id"] for item in saved_payload["listings"]
    ]
    assert snapshot.search_result.listings[0].item_id == "v1|960301534148|0"
    assert snapshot.search_result.listings[0].image_urls[0] == (
        "https://i.ebayimg.com/images/g/634AAeSw~3trHLqR/s-l1600.jpg"
    )
    assert snapshot.search_result.listings[0].item_price == "10.00"
    assert snapshot.search_result.listings[0].shipping_price == "6.36"
    assert snapshot.search_result.matches[0].match_score == 100.0
    assert snapshot.search_result.matches[0].evidence.bm25_rank == 1


def test_demo_search_replays_snapshot_for_different_search_inputs():
    service = demo_api().DemoSearchService()
    request = SearchRequest(
        text_description="black leather jacket",
        image_base64=None,
        size="XS",
        postal_code="10001",
    )

    result = service.search(request)

    assert result.query_text == "orange Nike polo shirt M"
    assert len(result.listings) == 40
    assert result.listings[0].item_id == "v1|960301534148|0"


def test_demo_availability_comes_from_snapshot():
    service = demo_api().DemoSearchService()

    assert service.check_availability("v1|960301534148|0", postal_code="10001") == "AVAILABLE"
    assert service.check_availability("unknown-listing", postal_code="02139") == "UNKNOWN"


@pytest.mark.parametrize("contents", ["{", '{"snapshot_id":"incomplete"}'])
def test_invalid_snapshot_fails_clearly(tmp_path, contents):
    fixture_path = tmp_path / "invalid-snapshot.json"
    fixture_path.write_text(contents)

    with pytest.raises(ValueError, match="demo snapshot"):
        demo_api().load_demo_snapshot(fixture_path)

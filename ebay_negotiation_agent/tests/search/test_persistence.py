from ebay_negotiation_agent.search.models import SearchRequest
from ebay_negotiation_agent.search.persistence import NoMatchQueryStore


def test_no_match_store_persists_search_context(tmp_path):
    store = NoMatchQueryStore(tmp_path / "search.sqlite3")
    request = SearchRequest(
        text_description="black leather jacket",
        image_base64="aW1hZ2U=",
        size="M",
        postal_code="02139",
    )

    record_id = store.record(request)
    records = store.list()

    assert record_id == 1
    assert records[0].text_description == "black leather jacket"
    assert records[0].image_base64 == "aW1hZ2U="
    assert records[0].category_id == "11450"

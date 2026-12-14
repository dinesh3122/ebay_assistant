from ebay_negotiation_agent.search.models import SearchRequest
from ebay_negotiation_agent.search.persistence import NoMatchQueryStore
import sqlite3


def test_no_match_store_persists_search_context(tmp_path):
    store = NoMatchQueryStore(tmp_path / "search.sqlite3")
    request = SearchRequest(
        text_description="black leather jacket",
        image_base64="aW1hZ2U=",
        size="M",
        postal_code="02139",
        size_system="EU",
        brand="Example Brand",
        color="black",
        condition="USED",
        gender="Women",
        keywords=("cropped", "silver hardware"),
        limit=75,
    )

    record_id = store.record(request)
    records = store.list()

    assert record_id == 1
    assert records[0].text_description == "black leather jacket"
    assert records[0].image_base64 == "aW1hZ2U="
    assert records[0].category_id == "11450"
    assert records[0].request_context == {
        "brand": "Example Brand",
        "color": "black",
        "condition": "USED",
        "gender": "Women",
        "size_system": "EU",
        "keywords": ["cropped", "silver hardware"],
        "limit": 75,
    }


def test_store_migrates_existing_database_schema(tmp_path):
    db_path = tmp_path / "existing.sqlite3"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """CREATE TABLE no_match_queries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text_description TEXT,
                image_base64 TEXT,
                size TEXT NOT NULL,
                postal_code TEXT NOT NULL,
                category_id TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )

    store = NoMatchQueryStore(db_path)
    request = SearchRequest("jacket", None, "M", "02139", brand="Legacy-safe")
    store.record(request)

    assert store.list()[0].request_context["brand"] == "Legacy-safe"

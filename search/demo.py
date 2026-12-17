"""Credential-free Search service backed by the captured eBay result snapshot."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ebay_negotiation_agent.matching.service import MatchEvidence, MatchResult

from .models import SearchListing, SearchRequest, SearchResult


DEFAULT_DEMO_SNAPSHOT = (
    Path(__file__).resolve().parents[1]
    / "frontend"
    / "src"
    / "data"
    / "ebay_image_search_snapshot.json"
)


@dataclass(frozen=True)
class DemoSnapshot:
    snapshot_id: str
    retrieved_at: str
    fixed_query: str
    postal_code_context: str
    search_result: SearchResult


def load_demo_snapshot(path: Path | None = None) -> DemoSnapshot:
    """Load and validate the saved, normalized eBay Browse response."""

    fixture_path = path or DEFAULT_DEMO_SNAPSHOT
    try:
        payload = json.loads(fixture_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError
        snapshot_id = _required_string(payload, "snapshot_id")
        retrieved_at = _required_string(payload, "retrieved_at")
        search = payload["search"]
        if not isinstance(search, dict):
            raise ValueError
        fixed_query = _required_string(search, "query")
        postal_code_context = _required_string(search, "postal_code_context")
        searched_by = search["searched_by"]
        source_listings = payload["listings"]
        result_count = int(search["result_count"])
        if (
            not isinstance(searched_by, list)
            or not all(isinstance(value, str) for value in searched_by)
            or not isinstance(source_listings, list)
            or not source_listings
            or result_count != len(source_listings)
        ):
            raise ValueError

        listings: list[SearchListing] = []
        matches: list[MatchResult] = []
        for item in source_listings:
            listing, match = _load_listing(item)
            listings.append(listing)
            matches.append(match)

        result = SearchResult(
            listings=tuple(listings),
            query_text=fixed_query,
            searched_by=tuple(searched_by),
            total_candidates=result_count,
            warnings=(),
            matches=tuple(matches),
        )
        return DemoSnapshot(
            snapshot_id=snapshot_id,
            retrieved_at=retrieved_at,
            fixed_query=fixed_query,
            postal_code_context=postal_code_context,
            search_result=result,
        )
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid demo snapshot: saved eBay search data is unreadable") from exc


def _load_listing(item: Any) -> tuple[SearchListing, MatchResult]:
    if not isinstance(item, dict):
        raise ValueError
    item_id = _required_string(item, "id")
    title = _required_string(item, "title")
    image_urls = [item.get("image_url"), *(item.get("additional_image_urls") or [])]
    aspects = item.get("aspects")
    buying_options = item.get("buying_options")
    if (
        not isinstance(aspects, dict)
        or not all(isinstance(key, str) and isinstance(value, str) for key, value in aspects.items())
        or not isinstance(buying_options, list)
        or not all(isinstance(value, str) for value in buying_options)
        or not isinstance(item.get("match_evidence"), dict)
    ):
        raise ValueError

    listing = SearchListing(
        item_id=item_id,
        title=title,
        description=_optional_string(item.get("description")),
        short_description=None,
        item_url=_optional_string(item.get("url")),
        image_urls=tuple(str(url) for url in image_urls if url),
        item_price=_optional_string(item.get("price")),
        shipping_price=_optional_string(item.get("shipping")),
        currency=_optional_string(item.get("currency")),
        condition=_optional_string(item.get("condition")),
        buying_options=tuple(buying_options),
        aspects=dict(aspects),
        availability=_required_string(item, "availability"),
        raw_summary={"itemId": item_id},
        tax_price=None,
    )
    saved_evidence = item["match_evidence"]
    evidence = MatchEvidence(
        bm25_rank=_optional_int(saved_evidence.get("bm25_rank")),
        embedding_rank=_optional_int(saved_evidence.get("embedding_rank")),
        resnet_rank=_optional_int(saved_evidence.get("resnet_rank")),
        bm25_score=_optional_float(saved_evidence.get("bm25_score")),
        embedding_score=_optional_float(saved_evidence.get("embedding_score")),
        resnet_score=_optional_float(saved_evidence.get("resnet_score")),
        rrf_score=_required_float(saved_evidence, "rrf_score"),
        matched_terms=tuple(str(term) for term in saved_evidence.get("matched_terms", ())),
        ranking_version=str(saved_evidence.get("ranking_version", "matching-rrf-v1")),
    )
    match = MatchResult(
        listing=listing,
        raw_score=evidence.rrf_score,
        match_score=_required_float(item, "match_score"),
        match_label=_required_string(item, "match_label"),
        evidence=evidence,
    )
    return listing, match


def _required_string(payload: dict[str, Any], key: str) -> str:
    value = payload[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError
    return value


def _required_float(payload: dict[str, Any], key: str) -> float:
    value = payload[key]
    if isinstance(value, bool):
        raise ValueError
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError from exc
    return result


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError from exc


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError from exc


class DemoSearchService:
    """Replay one fixed snapshot and read availability from its listings."""

    def __init__(self, snapshot: DemoSnapshot | None = None) -> None:
        self.snapshot = snapshot or load_demo_snapshot()
        self._availability = {
            listing.item_id: listing.availability
            for listing in self.snapshot.search_result.listings
        }
        self.postal_code_context = self.snapshot.postal_code_context

    def search(self, request: SearchRequest) -> SearchResult:
        """Return the saved result regardless of the submitted search inputs."""

        del request
        return self.snapshot.search_result

    def check_availability(self, item_id: str, *, postal_code: str) -> str:
        """Return the captured listing status without contacting eBay."""

        del postal_code
        return self._availability.get(item_id, "UNKNOWN")

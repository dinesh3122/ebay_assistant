"""Deterministic eBay listing retrieval and hydration."""

from __future__ import annotations

import base64
import re
from typing import Any
from urllib.parse import quote
from urllib.request import Request as UrlRequest, urlopen

from ebay_negotiation_agent.matching.service import MatchResult, MatchingService

from .ebay_api import EbayClient
from .models import SearchListing, SearchRequest, SearchResult
from .persistence import NoMatchQueryStore


class SearchService:
    def __init__(
        self,
        ebay: EbayClient,
        matching: MatchingService | None = None,
        no_match_store: NoMatchQueryStore | None = None,
        image_fetcher: Any | None = None,
    ):
        self.ebay = ebay
        self.matching = matching or MatchingService()
        self.no_match_store = no_match_store
        self.image_fetcher = image_fetcher or self._fetch_image

    def search(self, request: SearchRequest) -> SearchResult:
        query = build_query(request)
        summaries: dict[str, dict[str, Any]] = {}
        searched_by: list[str] = []

        if request.text_description:
            searched_by.append("text")
            for item in self.ebay.search_text_summaries(
                query,
                request.category_id,
                postal_code=request.postal_code,
                limit=request.limit,
            ):
                summaries.setdefault(str(item.get("itemId", "")), item)

        if request.image_base64:
            searched_by.append("image")
            for item in self.ebay.search_image_summaries(
                request.image_base64,
                request.category_id,
                postal_code=request.postal_code,
                limit=request.limit,
            ):
                summaries.setdefault(str(item.get("itemId", "")), item)

        listings = tuple(
            self._hydrate(item, request.postal_code)
            for item in summaries.values()
            if item.get("itemId")
        )
        match_results = self.rank_listings(request, listings)
        listings = tuple(result.listing for result in match_results)

        warnings: list[str] = []
        if not listings:
            warnings.append("NO_MATCHES")
            if self.no_match_store is not None:
                self.no_match_store.record(request)
        return SearchResult(
            listings=listings,
            query_text=query,
            searched_by=tuple(searched_by),
            total_candidates=len(summaries),
            warnings=tuple(warnings),
            matches=match_results,
        )

    def rank_listings(
        self, request: SearchRequest, listings: tuple[SearchListing, ...] | list[SearchListing]
    ) -> tuple[MatchResult, ...]:
        """Rank a candidate pool against the original search context."""

        if not listings:
            return ()
        query_for_matching = request.text_description or build_query(request) or request.size
        query_image = base64.b64decode(request.image_base64) if request.image_base64 else None
        return tuple(self.matching.rank(query_for_matching, listings, query_image=query_image))

    def expand_from_seeds(
        self,
        request: SearchRequest,
        seeds: tuple[SearchListing, ...] | list[SearchListing],
        limit_per_seed: int = 25,
    ) -> SearchResult:
        """Retrieve more candidates from high-ranking listing seeds.

        This intentionally does not relax filters. Each seed contributes a
        title/aspect text search and, when available, a visual search from its
        first listing image. The caller is responsible for deciding whether to
        continue expanding or eventually relax filters.
        """

        if not 1 <= limit_per_seed <= 200:
            raise ValueError("limit_per_seed must be between 1 and 200")
        summaries: dict[str, dict[str, Any]] = {}
        searched_by: list[str] = []
        for seed in seeds:
            seed_query = _seed_query(seed)
            if seed_query:
                searched_by.append("seed_text")
                for item in self.ebay.search_text_summaries(
                    seed_query,
                    request.category_id,
                    postal_code=request.postal_code,
                    limit=limit_per_seed,
                ):
                    if item.get("itemId"):
                        summaries.setdefault(str(item["itemId"]), item)
            if seed.image_urls:
                try:
                    seed_image = base64.b64encode(self.image_fetcher(seed.image_urls[0])).decode("ascii")
                    searched_by.append("seed_image")
                    for item in self.ebay.search_image_summaries(
                        seed_image,
                        request.category_id,
                        postal_code=request.postal_code,
                        limit=limit_per_seed,
                    ):
                        if item.get("itemId"):
                            summaries.setdefault(str(item["itemId"]), item)
                except Exception:
                    # Seed expansion is opportunistic; one unavailable image
                    # must not prevent text-based expansion or the base result.
                    continue

        listings = tuple(
            self._hydrate(item, request.postal_code)
            for item in summaries.values()
        )
        matches = self.rank_listings(request, listings)
        ranked_listings = tuple(match.listing for match in matches)
        warnings = ("NO_MATCHES",) if not ranked_listings else ()
        return SearchResult(
            listings=ranked_listings,
            query_text=build_query(request),
            searched_by=tuple(searched_by),
            total_candidates=len(summaries),
            warnings=warnings,
            matches=matches,
        )

    @staticmethod
    def _fetch_image(url: str) -> bytes:
        request = UrlRequest(url, headers={"User-Agent": "ebay-negotiation-agent/1.0"})
        with urlopen(request, timeout=10) as response:  # nosec B310: eBay image URLs
            return response.read()

    def _hydrate(self, summary: dict[str, Any], postal_code: str) -> SearchListing:
        item_id = str(summary["itemId"])
        detail = self.ebay.get_item(item_id, postal_code=postal_code)
        merged = {**summary, **detail}
        price = merged.get("price") or {}
        shipping_options = merged.get("shippingOptions") or []
        shipping = (shipping_options[0].get("shippingCost") or {}) if shipping_options else {}
        image_urls = []
        for image in [merged.get("image"), *(merged.get("additionalImages") or [])]:
            if image and image.get("imageUrl"):
                image_urls.append(str(image["imageUrl"]))
        aspects = {
            str(aspect.get("name")): str(aspect.get("value"))
            for aspect in (merged.get("localizedAspects") or [])
            if aspect.get("name") and aspect.get("value")
        }
        return SearchListing(
            item_id=item_id,
            title=str(merged.get("title", "")),
            description=merged.get("description"),
            short_description=merged.get("shortDescription"),
            item_url=merged.get("itemWebUrl"),
            image_urls=tuple(image_urls),
            item_price=str(price["value"]) if price.get("value") is not None else None,
            shipping_price=str(shipping["value"]) if shipping.get("value") is not None else None,
            currency=price.get("currency"),
            condition=merged.get("condition"),
            buying_options=tuple(merged.get("buyingOptions") or ()),
            aspects=aspects,
            availability=str(merged.get("estimatedAvailabilityStatus", "AVAILABLE")),
            raw_summary=summary,
            raw_detail=detail,
        )


def build_query(request: SearchRequest) -> str | None:
    if not request.text_description:
        return None
    pieces = [request.text_description, request.size, request.brand, request.color, *request.keywords]
    text = " ".join(piece.strip() for piece in pieces if piece and piece.strip())
    text = re.sub(r"\s+", " ", text).strip()
    return text[:100]


def _seed_query(listing: SearchListing) -> str:
    pieces = [listing.title, *[f"{key} {value}" for key, value in listing.aspects.items()]]
    return re.sub(r"\s+", " ", " ".join(piece for piece in pieces if piece).strip())[:100]

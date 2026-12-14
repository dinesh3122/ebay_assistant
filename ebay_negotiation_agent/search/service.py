"""Deterministic eBay listing retrieval and hydration."""

from __future__ import annotations

import base64
import re
from typing import Any
from urllib.parse import quote
from urllib.request import Request as UrlRequest, urlopen

from ebay_negotiation_agent.matching.service import MatchResult, MatchingService

from .ebay_api import EbayApiError, EbayClient
from .models import SearchListing, SearchRequest, SearchResult
from .persistence import NoMatchQueryStore
from .size import canonical_alpha_size, normalize_size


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
            self._hydrate(item, request)
            for item in summaries.values()
            if item.get("itemId")
        )
        match_results = self.rank_listings(request, listings)
        listings = tuple(result.listing for result in match_results)

        warnings: list[str] = []
        warnings.extend(
            f"LISTING_UNAVAILABLE:{listing.item_id}"
            for listing in listings
            if listing.availability in _UNAVAILABLE_STATUSES
        )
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
            self._hydrate(item, request)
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

    def _hydrate(self, summary: dict[str, Any], request: SearchRequest) -> SearchListing:
        item_id = str(summary["itemId"])
        try:
            detail = self.ebay.get_item(item_id, postal_code=request.postal_code)
            unavailable = False
        except EbayApiError as exc:
            if exc.status_code not in {404, 410}:
                raise
            detail = {}
            unavailable = True
        merged = {**summary, **detail}
        price = merged.get("price") or {}
        shipping_options = merged.get("shippingOptions") or []
        shipping_option = shipping_options[0] if shipping_options else {}
        shipping = shipping_option.get("shippingCost") or {}
        if not shipping and str(shipping_option.get("shippingCostType", "")).upper() == "FREE":
            shipping = {"value": "0.00", "currency": price.get("currency")}
        image_urls = []
        for image in [merged.get("image"), *(merged.get("additionalImages") or [])]:
            if image and image.get("imageUrl"):
                image_urls.append(str(image["imageUrl"]))
        aspects = {
            str(aspect.get("name")): str(aspect.get("value"))
            for aspect in (merged.get("localizedAspects") or [])
            if aspect.get("name") and aspect.get("value")
        }
        listing_size = _aspect_value(aspects, "Size")
        listing_system = _aspect_value(aspects, "Size System") or _aspect_value(aspects, "Size Region")
        listing_gender = (
            _aspect_value(aspects, "Department")
            or _aspect_value(aspects, "Gender")
            or request.gender
        )
        size_normalization = normalize_size(
            listing_size,
            listing_system,
            request.size_system,
            listing_gender,
        )
        normalized_listing_size = canonical_alpha_size(
            listing_size, listing_system, listing_gender
        )
        if normalized_listing_size:
            aspects["Normalized Size"] = normalized_listing_size
        availability = _availability(merged)
        if unavailable:
            availability = "UNAVAILABLE"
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
            availability=availability,
            raw_summary=summary,
            raw_detail=detail or None,
            tax_price=_amount_string(merged.get("estimatedTax") or merged.get("tax")),
            size_normalization=size_normalization.to_dict() if size_normalization else None,
        )


def build_query(request: SearchRequest) -> str | None:
    if not request.text_description:
        return None
    size_value = canonical_alpha_size(request.size, request.size_system, request.gender)
    pieces = [request.text_description, size_value or request.size, request.brand, request.color, request.gender, *request.keywords]
    text = " ".join(piece.strip() for piece in pieces if piece and piece.strip())
    text = re.sub(r"\s+", " ", text).strip()
    return text[:100]


def _seed_query(listing: SearchListing) -> str:
    pieces = [listing.title, *[f"{key} {value}" for key, value in listing.aspects.items()]]
    return re.sub(r"\s+", " ", " ".join(piece for piece in pieces if piece).strip())[:100]


def _aspect_value(aspects: dict[str, str], target: str) -> str | None:
    target_key = re.sub(r"[^a-z]", "", target.casefold())
    return next(
        (value for key, value in aspects.items() if re.sub(r"[^a-z]", "", key.casefold()) == target_key),
        None,
    )


def _amount_string(value: object) -> str | None:
    if isinstance(value, dict):
        value = value.get("value") if value.get("value") is not None else value.get("amount")
    if value is None:
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    return str(amount) if amount >= 0 else None


def _availability(item: dict[str, Any]) -> str:
    status = item.get("estimatedAvailabilityStatus")
    if not status:
        estimates = item.get("estimatedAvailabilities") or []
        if estimates and isinstance(estimates[0], dict):
            status = estimates[0].get("estimatedAvailabilityStatus")
    return str(status or "AVAILABLE").upper()


_UNAVAILABLE_STATUSES = {
    "UNAVAILABLE", "OUT_OF_STOCK", "TEMPORARILY_OUT_OF_STOCK", "SOLD_OUT", "ENDED", "DELETED",
}

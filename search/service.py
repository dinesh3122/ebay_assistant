"""Deterministic eBay listing retrieval and hydration."""

from __future__ import annotations

import base64
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote
from urllib.request import Request as UrlRequest, urlopen

from ebay_negotiation_agent.matching.service import MatchContext, MatchResult, MatchingService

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

        # With a reference image, use eBay's visual retrieval as the candidate
        # source. The original description remains in SearchRequest and is
        # passed to Matching below for BM25/Cohere relevance scoring.
        if request.text_description and not request.image_base64:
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

    def check_availability(self, item_id: str, *, postal_code: str) -> str:
        """Re-fetch one item immediately before a negotiation offer."""

        try:
            item = self.ebay.get_item(item_id, postal_code=postal_code)
        except EbayApiError as error:
            if error.status_code == 404:
                return "UNAVAILABLE"
            raise
        if not isinstance(item, dict) or not item:
            return "UNKNOWN"
        availabilities = item.get("estimatedAvailabilities") or []
        has_status = bool(item.get("estimatedAvailabilityStatus")) or any(
            isinstance(value, dict) and value.get("estimatedAvailabilityStatus")
            for value in availabilities
        ) or bool(item.get("itemEndDate"))
        if not has_status:
            return "UNKNOWN"
        return _availability(item)

    def rank_listings(
        self, request: SearchRequest, listings: tuple[SearchListing, ...] | list[SearchListing]
    ) -> tuple[MatchResult, ...]:
        """Rank a candidate pool against the original search context."""

        if not listings:
            return ()
        normalized_size = canonical_alpha_size(
            request.size, request.size_system, request.gender
        ) or request.size
        context = MatchContext(
            size=normalized_size,
            brand=request.brand,
            color=request.color,
            condition=request.condition,
            gender=request.gender,
            keywords=request.keywords,
        )
        query_image = base64.b64decode(request.image_base64) if request.image_base64 else None
        description = request.text_description or ""
        return tuple(
            self.matching.rank(
                description,
                listings,
                query_image=query_image,
                semantic_query=description,
                context=context,
            )
        )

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
            listing_metadata=_listing_metadata(merged),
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
    item_end_date = item.get("itemEndDate")
    if item_end_date:
        try:
            parsed_end = datetime.fromisoformat(str(item_end_date).replace("Z", "+00:00"))
            if parsed_end.tzinfo is None:
                parsed_end = parsed_end.replace(tzinfo=timezone.utc)
            if parsed_end <= datetime.now(timezone.utc):
                return "ENDED"
        except (TypeError, ValueError, OverflowError):
            pass
    return str(status or "AVAILABLE").upper()


_UNAVAILABLE_STATUSES = {
    "UNAVAILABLE", "OUT_OF_STOCK", "TEMPORARILY_OUT_OF_STOCK", "SOLD_OUT", "ENDED", "DELETED",
}


def _listing_metadata(item: dict[str, Any]) -> dict[str, object]:
    """Keep useful Browse detail metadata in an allowlisted normalized shape."""

    metadata: dict[str, object] = {}
    scalar_fields = {
        "category_id": "categoryId",
        "category_path": "categoryPath",
        "category_id_path": "categoryIdPath",
        "item_creation_date": "itemCreationDate",
        "item_end_date": "itemEndDate",
        "listing_marketplace_id": "listingMarketplaceId",
        "condition_description": "conditionDescription",
    }
    for normalized, source in scalar_fields.items():
        value = item.get(source)
        if value is not None:
            metadata[normalized] = _json_value(value)

    metadata_fields = {
        "item_location": ("itemLocation", {
            "city": "city", "state_or_province": "stateOrProvince", "country": "country",
        }),
        "seller": ("seller", {
            "username": "username", "feedback_score": "feedbackScore",
            "feedback_percentage": "feedbackPercentage", "top_rated_seller": "topRatedSeller",
            "seller_account_types": "sellerAccountTypes",
        }),
        "return_terms": ("returnTerms", {
            "returns_accepted": "returnsAccepted", "return_period": "returnPeriod",
            "return_shipping_cost_payer": "returnShippingCostPayer",
        }),
        "product": ("product", {
            "epid": "epid", "title": "title", "brand": "brand", "mpn": "mpn",
            "gtins": "gtins", "image_urls": "imageUrls",
        }),
        "item_group": ("itemGroup", {"item_group_id": "itemGroupId", "item_group_type": "itemGroupType"}),
        "marketing_price": ("marketingPrice", {
            "original_price": "originalPrice", "discount_percentage": "discountPercentage",
            "price_treatment": "priceTreatment",
        }),
    }
    for normalized, (source, fields) in metadata_fields.items():
        raw = item.get(source)
        selected = _select_metadata_fields(raw, fields)
        if selected:
            metadata[normalized] = selected

    categories = item.get("categories")
    if isinstance(categories, list):
        normalized_categories = [
            selected for category in categories
            if (selected := _select_metadata_fields(category, {
                "category_id": "categoryId", "category_name": "categoryName",
            }))
        ]
        if normalized_categories:
            metadata["categories"] = normalized_categories

    condition_descriptors = item.get("conditionDescriptors")
    if isinstance(condition_descriptors, list) and condition_descriptors:
        metadata["condition_descriptors"] = [
            selected for descriptor in condition_descriptors
            if (selected := _select_metadata_fields(descriptor, {
                "name": "name", "values": "values", "additional_info": "additionalInfo",
            }))
        ]

    shipping_options = item.get("shippingOptions")
    if isinstance(shipping_options, list) and shipping_options:
        normalized_shipping = []
        for option in shipping_options:
            selected = _select_metadata_fields(option, {
                "shipping_service_code": "shippingServiceCode",
                "shipping_carrier_code": "shippingCarrierCode",
                "shipping_cost_type": "shippingCostType",
                "shipping_cost": "shippingCost",
                "additional_shipping_cost_per_unit": "additionalShippingCostPerUnit",
                "min_estimated_delivery_date": "minEstimatedDeliveryDate",
                "max_estimated_delivery_date": "maxEstimatedDeliveryDate",
                "shipping_package": "shippingPackage",
                "ship_to_locations": "shipToLocations",
            })
            for field in ("shipping_cost", "additional_shipping_cost_per_unit"):
                money = selected.get(field)
                if isinstance(money, dict):
                    selected[field] = _select_metadata_fields(money, {
                        "value": "value", "currency": "currency",
                    })
            if selected:
                normalized_shipping.append(selected)
        if normalized_shipping:
            metadata["shipping_options"] = normalized_shipping

    availabilities = item.get("estimatedAvailabilities")
    if isinstance(availabilities, list) and availabilities:
        metadata["estimated_availabilities"] = [
            selected for availability in availabilities
            if (selected := _select_metadata_fields(availability, {
                "availability_type": "availabilityType",
                "estimated_availability_status": "estimatedAvailabilityStatus",
                "estimated_available_quantity": "estimatedAvailableQuantity",
                "estimated_sold_quantity": "estimatedSoldQuantity",
                "estimated_remaining_quantity": "estimatedRemainingQuantity",
            }))
        ]

    return metadata


def _select_metadata_fields(value: object, fields: dict[str, str]) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    return {
        normalized: _json_value(value[source])
        for normalized, source in fields.items()
        if value.get(source) is not None
    }


def _json_value(value: object) -> object:
    """Copy JSON-compatible API values without retaining custom objects."""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, list):
        return [_json_value(entry) for entry in value]
    if isinstance(value, dict):
        return {str(key): _json_value(entry) for key, entry in value.items()}
    return str(value)

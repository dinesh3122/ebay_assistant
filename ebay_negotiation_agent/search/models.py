"""Typed Search service contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .size import normalize_system

if TYPE_CHECKING:
    from ebay_negotiation_agent.matching.service import MatchResult


DEFAULT_CLOTHING_CATEGORY_ID = "11450"  # Clothing, Shoes & Accessories


@dataclass(frozen=True)
class SearchRequest:
    text_description: str | None
    image_base64: str | None
    size: str
    postal_code: str
    category_id: str = DEFAULT_CLOTHING_CATEGORY_ID
    brand: str | None = None
    color: str | None = None
    condition: str | None = None
    gender: str | None = None
    size_system: str = "US"
    keywords: tuple[str, ...] = ()
    limit: int = 50

    def __post_init__(self) -> None:
        if not (self.text_description and self.text_description.strip()) and not self.image_base64:
            raise ValueError("text_description or image_base64 is required")
        if not self.size or not self.size.strip():
            raise ValueError("size is required")
        if not self.postal_code or not self.postal_code.strip():
            raise ValueError("postal_code is required")
        if normalize_system(self.size_system) is None:
            raise ValueError("size_system must be US, EU, UK, or AU")
        if not self.category_id or not self.category_id.strip():
            raise ValueError("category_id is required")
        if not 1 <= self.limit <= 200:
            raise ValueError("limit must be between 1 and 200")


@dataclass(frozen=True)
class SearchListing:
    item_id: str
    title: str
    description: str | None
    short_description: str | None
    item_url: str | None
    image_urls: tuple[str, ...]
    item_price: str | None
    shipping_price: str | None
    currency: str | None
    condition: str | None
    buying_options: tuple[str, ...]
    aspects: dict[str, str]
    availability: str
    raw_summary: dict[str, object] = field(repr=False)
    raw_detail: dict[str, object] | None = field(default=None, repr=False)
    tax_price: str | None = None
    size_normalization: dict[str, object] | None = None
    listing_metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class SearchResult:
    listings: tuple[SearchListing, ...]
    query_text: str | None
    searched_by: tuple[str, ...]
    total_candidates: int
    warnings: tuple[str, ...] = ()
    matches: tuple[MatchResult, ...] = ()

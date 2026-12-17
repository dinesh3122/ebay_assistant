"""Deterministic market statistics and offer evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import sqrt
from statistics import median
from typing import TYPE_CHECKING, Sequence

from ..shared.models import Listing

if TYPE_CHECKING:
    from ..matching.service import MatchResult
    from ..search.models import SearchListing


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * weight


@dataclass(frozen=True)
class MarketSummary:
    sample_size: int
    average_price: float
    median_price: float
    minimum_price: float
    maximum_price: float
    standard_deviation: float
    first_quartile: float
    third_quartile: float

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class DealAssessment:
    proposed_price: float
    market_median: float
    discount_from_median: float
    price_percentile: float
    price_score: int
    quality_score: int
    deal_score: int
    budget_status: str
    recommendation: str
    confidence: float

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class ConditionAssessment:
    status: str
    score: int
    warnings: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class ListingMarketAssessment:
    item_id: str
    market_price: float
    raw_match_score: float | None
    z_score: float | None
    price_score: int | None
    condition: ConditionAssessment
    recommendation_score: int
    budget_status: str
    recommendation: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class MarketIntelligenceReport:
    source: str
    market_summary: MarketSummary | None
    comparable_listing_ids: tuple[str, ...]
    sample_size: int
    minimum_sample_size: int
    sample_sufficient: bool
    assessments: tuple[ListingMarketAssessment, ...]
    expansion_needed: bool
    expansion_performed: bool
    seed_listing_ids: tuple[str, ...]
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


_DAMAGE_TERMS = (
    "damaged",
    "damage",
    "defect",
    "flaw",
    "hole",
    "missing button",
    "broken",
    "ripped",
    "rip ",
    "tear",
    "stain",
)
_UNCERTAINTY_TERMS = (
    "as-is",
    "as is",
    "untested",
    "unknown",
    "not sure",
    "unable to inspect",
    "see photos",
)


def assess_condition(listing: "SearchListing") -> ConditionAssessment:
    """Apply conservative deterministic condition warnings to a listing."""

    text = " ".join(
        value or ""
        for value in (listing.condition, listing.title, listing.short_description, listing.description)
    ).lower()
    damage_evidence = tuple(term.strip() for term in _DAMAGE_TERMS if term in text)
    if damage_evidence:
        return ConditionAssessment(
            status="POTENTIAL_DAMAGE",
            score=25,
            warnings=("POTENTIAL_DAMAGE",),
            evidence=damage_evidence,
        )

    uncertainty_evidence = tuple(term for term in _UNCERTAINTY_TERMS if term in text)
    if not listing.condition or str(listing.condition).upper() in {"UNKNOWN", "UNSPECIFIED"}:
        uncertainty_evidence = uncertainty_evidence + ("missing_condition",)
    if uncertainty_evidence:
        return ConditionAssessment(
            status="CONDITION_UNCERTAIN",
            score=60,
            warnings=("CONDITION_UNCERTAIN",),
            evidence=uncertainty_evidence,
        )

    return ConditionAssessment(status="NO_FLAG", score=100)


def _search_listing_price(listing: "SearchListing") -> float | None:
    """Return item price plus known shipping, excluding tax."""

    if listing.item_price is None or listing.shipping_price is None:
        return None
    try:
        item_price = float(listing.item_price)
        shipping = float(listing.shipping_price)
    except (TypeError, ValueError):
        return None
    return round(item_price + shipping, 2)


class MarketIntelligenceService:
    """Analyze active Search/Matching results for market value and deal quality.

    This service does not retrieve more listings itself. When the comparable
    sample is too small, it returns high-raw-score seed IDs and an expansion
    flag so the Search service can perform seed expansion before relaxing
    filters.
    """

    SOURCE = "ACTIVE_LISTINGS"

    def __init__(self, minimum_sample_size: int = 32, raw_match_threshold: float = 0.50) -> None:
        if minimum_sample_size < 1:
            raise ValueError("minimum_sample_size must be positive")
        if not 0 < raw_match_threshold <= 1:
            raise ValueError("raw_match_threshold must be between 0 and 1")
        self.minimum_sample_size = minimum_sample_size
        self.raw_match_threshold = raw_match_threshold

    def summarize_comparables(self, listings: Sequence[Listing]) -> MarketSummary:
        """Return market facts for already selected comparable listings."""

        return summarize_market(list(listings))

    def select_comparables(
        self,
        listings: Sequence["SearchListing"],
        matches: Sequence["MatchResult"] = (),
    ) -> tuple["SearchListing", ...]:
        """Select comparable listings using raw RRF scores only."""

        available = tuple(listing for listing in listings if _is_active(listing))
        if not matches:
            return available
        raw_scores = {match.listing.item_id: match.raw_score for match in matches}
        top_raw_score = max(raw_scores.values(), default=0.0)
        cutoff = top_raw_score * self.raw_match_threshold
        return tuple(
            listing
            for listing in available
            if raw_scores.get(listing.item_id, 0.0) >= cutoff
        )

    def seed_listing_ids(
        self,
        matches: Sequence["MatchResult"],
        limit: int = 10,
    ) -> tuple[str, ...]:
        """Return high-raw-score listing IDs for seed-first expansion."""

        ordered = sorted(
            (match for match in matches if _is_active(match.listing)),
            key=lambda match: (-match.raw_score, match.listing.item_id),
        )
        return tuple(match.listing.item_id for match in ordered[:limit])

    def analyze(
        self,
        listings: Sequence["SearchListing"],
        matches: Sequence["MatchResult"] = (),
        budget: float | None = None,
        search_service: object | None = None,
        search_request: object | None = None,
    ) -> MarketIntelligenceReport:
        """Return price distribution, condition findings, and deal scores."""

        working_listings = tuple(listings)
        working_matches = tuple(matches)
        expansion_performed = False
        comparable_listings = self.select_comparables(working_listings, working_matches)
        priced_comparables = [
            (listing, price)
            for listing in comparable_listings
            if (price := _search_listing_price(listing)) is not None
        ]
        if (
            len(priced_comparables) < self.minimum_sample_size
            and search_service is not None
            and search_request is not None
            and working_matches
        ):
            seeds = tuple(
                match.listing
                for match in self._ordered_matches(working_matches)
                if _is_active(match.listing)
            )[:10]
            expand = getattr(search_service, "expand_from_seeds", None)
            rank = getattr(search_service, "rank_listings", None)
            if expand is not None and rank is not None:
                expanded = expand(search_request, seeds)
                merged: dict[str, "SearchListing"] = {
                    listing.item_id: listing for listing in working_listings
                }
                merged.update({listing.item_id: listing for listing in expanded.listings})
                working_listings = tuple(merged.values())
                working_matches = tuple(rank(search_request, working_listings))
                comparable_listings = self.select_comparables(working_listings, working_matches)
                priced_comparables = [
                    (listing, price)
                    for listing in comparable_listings
                    if (price := _search_listing_price(listing)) is not None
                ]
                expansion_performed = True
        prices = [price for _, price in priced_comparables]
        summary = _summarize_prices(prices) if prices else None
        raw_scores = {match.listing.item_id: match.raw_score for match in working_matches}
        warnings: list[str] = []
        if len(prices) < self.minimum_sample_size:
            warnings.append("INSUFFICIENT_COMPARABLES")
        if not prices:
            warnings.append("NO_PRICED_LISTINGS")

        assessments: list[ListingMarketAssessment] = []
        for listing in working_listings:
            if not _is_active(listing):
                continue
            market_price = _search_listing_price(listing)
            if market_price is None or summary is None:
                continue
            condition = assess_condition(listing)
            for warning in condition.warnings:
                warning_key = f"{warning}:{listing.item_id}"
                if warning_key not in warnings:
                    warnings.append(warning_key)
            z_score: float | None = None
            price_score: int | None = None
            if summary.standard_deviation > 0:
                z_score = round((market_price - summary.average_price) / summary.standard_deviation, 4)
                price_score = round(max(0, min(100, 50 - (25 * z_score))))
                recommendation_score = round(price_score * condition.score / 100)
            else:
                # With no price variation, condition is the only differentiator.
                recommendation_score = condition.score
            if budget is None:
                budget_status = "NOT_PROVIDED"
            else:
                budget_status = "WITHIN_BUDGET" if market_price <= budget else "OVER_BUDGET"
            assessments.append(
                ListingMarketAssessment(
                    item_id=listing.item_id,
                    market_price=market_price,
                    raw_match_score=raw_scores.get(listing.item_id),
                    z_score=z_score,
                    price_score=price_score,
                    condition=condition,
                    recommendation_score=recommendation_score,
                    budget_status=budget_status,
                    recommendation=_recommendation(recommendation_score),
                )
            )

        seeds = self.seed_listing_ids(working_matches) if len(prices) < self.minimum_sample_size else ()
        return MarketIntelligenceReport(
            source=self.SOURCE,
            market_summary=summary,
            comparable_listing_ids=tuple(listing.item_id for listing in comparable_listings),
            sample_size=len(prices),
            minimum_sample_size=self.minimum_sample_size,
            sample_sufficient=len(prices) >= self.minimum_sample_size,
            assessments=tuple(assessments),
            expansion_needed=len(prices) < self.minimum_sample_size,
            expansion_performed=expansion_performed,
            seed_listing_ids=seeds,
            warnings=tuple(warnings),
        )

    @staticmethod
    def _ordered_matches(matches: Sequence["MatchResult"]) -> list["MatchResult"]:
        return sorted(matches, key=lambda match: (-match.raw_score, match.listing.item_id))


def _summarize_prices(prices: list[float]) -> MarketSummary:
    average = sum(prices) / len(prices)
    variance = sum((price - average) ** 2 for price in prices) / len(prices)
    return MarketSummary(
        sample_size=len(prices),
        average_price=round(average, 2),
        median_price=round(median(prices), 2),
        minimum_price=round(min(prices), 2),
        maximum_price=round(max(prices), 2),
        standard_deviation=round(sqrt(variance), 2),
        first_quartile=round(_percentile(prices, 0.25), 2),
        third_quartile=round(_percentile(prices, 0.75), 2),
    )


def _is_active(listing: "SearchListing") -> bool:
    return listing.availability.upper() not in {
        "UNAVAILABLE", "OUT_OF_STOCK", "TEMPORARILY_OUT_OF_STOCK", "SOLD_OUT", "ENDED", "DELETED",
    }


def _recommendation(score: int) -> str:
    if score >= 85:
        return "excellent_deal"
    if score >= 70:
        return "reasonable_deal"
    if score >= 50:
        return "fair_market_price"
    return "weak_deal"


def summarize_market(listings: list[Listing]) -> MarketSummary:
    if not listings:
        raise ValueError("At least one comparable listing is required")
    prices = [listing.total_price for listing in listings]
    average = sum(prices) / len(prices)
    variance = sum((price - average) ** 2 for price in prices) / len(prices)
    return MarketSummary(
        sample_size=len(prices),
        average_price=round(average, 2),
        median_price=round(median(prices), 2),
        minimum_price=round(min(prices), 2),
        maximum_price=round(max(prices), 2),
        standard_deviation=round(sqrt(variance), 2),
        first_quartile=round(_percentile(prices, 0.25), 2),
        third_quartile=round(_percentile(prices, 0.75), 2),
    )


def evaluate_deal(
    proposed_price: float,
    listings: list[Listing],
    budget_ceiling: float,
    quality_score: int = 100,
) -> DealAssessment:
    """Score price value independently from listing quality."""

    summary = summarize_market(listings)
    prices = sorted(listing.total_price for listing in listings)
    percentile = sum(price <= proposed_price for price in prices) / len(prices)
    discount = (summary.median_price - proposed_price) / summary.median_price
    price_score = round(max(0, min(100, 100 * (1 - percentile))))
    normalized_quality = max(0, min(100, int(quality_score)))
    deal_score = round(price_score * normalized_quality / 100)
    budget_status = "OVER_BUDGET" if proposed_price > budget_ceiling else "WITHIN_BUDGET"

    if deal_score >= 85 and budget_status == "WITHIN_BUDGET":
        recommendation = "excellent_deal"
    elif deal_score >= 70 and budget_status == "WITHIN_BUDGET":
        recommendation = "reasonable_deal"
    elif proposed_price <= summary.third_quartile:
        recommendation = "fair_market_price"
    else:
        recommendation = "weak_deal"

    return DealAssessment(
        proposed_price=round(proposed_price, 2),
        market_median=summary.median_price,
        discount_from_median=round(discount, 4),
        price_percentile=round(percentile, 4),
        price_score=price_score,
        quality_score=normalized_quality,
        deal_score=deal_score,
        budget_status=budget_status,
        recommendation=recommendation,
        confidence=round(min(0.98, 0.55 + min(len(prices), 20) / 100), 2),
    )

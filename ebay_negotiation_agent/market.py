"""Deterministic market statistics and offer evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import sqrt
from statistics import median

from .models import Listing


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

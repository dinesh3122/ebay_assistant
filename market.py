"""Deterministic market research shared by the pipeline and agent."""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from statistics import median

from .models import Listing


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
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


@dataclass(frozen=True)
class DealAssessment:
    proposed_price: float
    market_median: float
    discount_from_median: float
    price_percentile: float
    deal_score: int
    budget_status: str
    recommendation: str
    confidence: float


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
) -> DealAssessment:
    """Evaluate a proposed price using only deterministic market evidence."""

    summary = summarize_market(listings)
    prices = sorted(listing.total_price for listing in listings)
    below_or_equal = sum(price <= proposed_price for price in prices)
    percentile = below_or_equal / len(prices)
    discount = (summary.median_price - proposed_price) / summary.median_price

    # A below-median price is better, but prices far below the market can also
    # indicate condition or authenticity problems, so the score is capped.
    score = round(75 + discount * 100 - max(0, 0.20 - percentile) * 40)
    score = max(0, min(100, score))
    if proposed_price > budget_ceiling:
        budget_status = "OVER_BUDGET"
    else:
        budget_status = "WITHIN_BUDGET"

    if score >= 85 and budget_status == "WITHIN_BUDGET":
        recommendation = "excellent_deal"
    elif score >= 70 and budget_status == "WITHIN_BUDGET":
        recommendation = "reasonable_deal"
    elif proposed_price <= summary.third_quartile:
        recommendation = "fair_market_price"
    else:
        recommendation = "weak_deal"

    confidence = min(0.98, 0.55 + min(summary.sample_size, 20) / 100)
    return DealAssessment(
        proposed_price=round(proposed_price, 2),
        market_median=summary.median_price,
        discount_from_median=round(discount, 4),
        price_percentile=round(percentile, 4),
        deal_score=score,
        budget_status=budget_status,
        recommendation=recommendation,
        confidence=round(confidence, 2),
    )

"""Market-aware offer pacing, constrained by the deterministic policy."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from .policy import PolicyDecision
from .state import CENT, Money, NegotiationContext, OfferActor, OfferKind


@dataclass(frozen=True)
class MarketAwareOfferStrategy:
    """Choose an opening and paced counter inside a policy-approved ceiling.

    Comparable prices are item price plus shipping (tax excluded). With a
    reliable sample, the opening is anchored to the lower quartile. Later
    offers move toward the policy ceiling over the remaining offer budget,
    more slowly when the seller is conceding. One closing offer is reserved
    only when the seller has moved toward the buyer.
    """

    minimum_reliable_samples: int = 32
    minimum_reliable_confidence: float = 0.65
    sparse_sample_opening_fraction: Decimal = Decimal("0.75")
    seller_movement_factor: Decimal = Decimal("0.75")
    replan_factor: Decimal = Decimal("1.50")
    potential_damage_discount: Decimal = Decimal("0.15")
    condition_uncertainty_discount: Decimal = Decimal("0.05")

    def __post_init__(self) -> None:
        if self.minimum_reliable_samples < 1:
            raise ValueError("minimum_reliable_samples must be positive")
        if not 0 <= self.minimum_reliable_confidence <= 1:
            raise ValueError("minimum_reliable_confidence must be between zero and one")
        if not Decimal("0") < self.sparse_sample_opening_fraction <= Decimal("1"):
            raise ValueError("sparse_sample_opening_fraction must be in (0, 1]")
        if not Decimal("0") < self.seller_movement_factor <= Decimal("1"):
            raise ValueError("seller_movement_factor must be in (0, 1]")
        if self.replan_factor < Decimal("1"):
            raise ValueError("replan_factor must be at least one")
        if not Decimal("0") <= self.potential_damage_discount < Decimal("1"):
            raise ValueError("potential_damage_discount must be in [0, 1)")
        if not Decimal("0") <= self.condition_uncertainty_discount < Decimal("1"):
            raise ValueError("condition_uncertainty_discount must be in [0, 1)")

    def choose(self, state: NegotiationContext, decision: PolicyDecision) -> Money | None:
        policy_ceiling = decision.highest_permitted_item_offer
        if policy_ceiling is None:
            return None

        seller_ceiling = min(
            policy_ceiling.amount,
            state.current_seller_item_price.amount - CENT,
        )
        if seller_ceiling <= 0:
            return None

        last_buyer_offer = self._last_buyer_offer(state)
        if last_buyer_offer is None:
            return self._opening_offer(state, policy_ceiling.currency, seller_ceiling)

        offers_remaining = state.offers_remaining
        if offers_remaining <= 0:
            return None
        if offers_remaining == 1:
            if state.seller_counter_moving_toward_target is not True:
                return None
            return Money(seller_ceiling, policy_ceiling.currency)

        movement = state.seller_counter_moving_toward_target
        multiplier = (
            self.replan_factor
            if decision.recalculate_strategy
            else self.seller_movement_factor
            if movement is True
            else Decimal("1.00")
        )
        gap = seller_ceiling - last_buyer_offer.amount
        if gap <= 0:
            return None
        increment = gap / Decimal(offers_remaining) * multiplier
        proposed = last_buyer_offer.amount + increment

        # Stay within the comparable fair-price range until the reserved close.
        market_ceiling = self._market_item_price(state, "third_quartile_total")
        if market_ceiling is not None:
            proposed = min(proposed, max(last_buyer_offer.amount, market_ceiling))
        proposed = min(proposed, seller_ceiling)
        proposed = proposed.quantize(CENT, rounding=ROUND_HALF_UP)
        if proposed <= last_buyer_offer.amount:
            return None
        return Money(proposed, policy_ceiling.currency)

    def _opening_offer(self, state: NegotiationContext, currency: str, cap: Decimal) -> Money | None:
        market = state.market_distribution
        if market is None:
            amount = state.target_item_price_limit
            raw = amount.amount * Decimal("0.50") if amount is not None else Decimal("0")
        else:
            shipping = state.listing.shipping.amount
            if shipping is None:
                return None
            if (
                market.sample_size >= self.minimum_reliable_samples
                and market.confidence >= self.minimum_reliable_confidence
            ):
                raw = market.first_quartile_total.amount - shipping.amount
            else:
                median_item_price = market.median_total.amount - shipping.amount
                raw = median_item_price * self.sparse_sample_opening_fraction
            if raw <= 0:
                raw = (market.median_total.amount - shipping.amount) * self.sparse_sample_opening_fraction

        warnings = set(state.condition_warnings)
        if "POTENTIAL_DAMAGE" in warnings:
            raw *= Decimal("1") - self.potential_damage_discount
        elif "CONDITION_UNCERTAIN" in warnings:
            raw *= Decimal("1") - self.condition_uncertainty_discount

        amount = min(raw, cap).quantize(CENT, rounding=ROUND_HALF_UP)
        if amount <= 0:
            return None
        return Money(amount, currency)

    @staticmethod
    def _last_buyer_offer(state: NegotiationContext) -> Money | None:
        return next(
            (
                event.item_price
                for event in reversed(state.offer_history)
                if event.actor is OfferActor.BUYER and event.kind in {OfferKind.OFFER, OfferKind.COUNTER}
            ),
            None,
        )

    @staticmethod
    def _market_item_price(state: NegotiationContext, field: str) -> Decimal | None:
        market = state.market_distribution
        shipping = state.listing.shipping.amount
        if market is None or shipping is None:
            return None
        total = getattr(market, field)
        return max(Decimal("0"), total.amount - shipping.amount)

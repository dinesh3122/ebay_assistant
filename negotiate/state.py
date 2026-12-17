"""Typed state for a single local negotiation simulation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum


CENT = Decimal("0.01")


@dataclass(frozen=True)
class Money:
    amount: Decimal | str | int | float
    currency: str = "USD"

    def __post_init__(self) -> None:
        try:
            value = Decimal(str(self.amount)).quantize(CENT, rounding=ROUND_HALF_UP)
        except Exception as exc:
            raise ValueError("Money amount must be a finite decimal value") from exc
        if not value.is_finite() or value < 0:
            raise ValueError("Money amount must be finite and non-negative")
        currency = self.currency.strip().upper()
        if len(currency) != 3:
            raise ValueError("Currency must be a three-letter code")
        object.__setattr__(self, "amount", value)
        object.__setattr__(self, "currency", currency)


class CostEstimateStatus(str, Enum):
    KNOWN = "known"
    ESTIMATED = "estimated"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class CostEstimate:
    amount: Money | None
    status: CostEstimateStatus
    source: str | None = None

    def __post_init__(self) -> None:
        if self.status is CostEstimateStatus.UNKNOWN and self.amount is not None:
            raise ValueError("Unknown costs cannot have an amount")
        if self.status is not CostEstimateStatus.UNKNOWN and self.amount is None:
            raise ValueError("Known or estimated costs require an amount")


class ListingAvailability(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ListingFacts:
    item_id: str
    title: str
    asking_price: Money
    shipping: CostEstimate
    tax: CostEstimate
    availability: ListingAvailability
    availability_checked_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.item_id.strip():
            raise ValueError("Listing item_id is required")
        if self.asking_price.amount <= 0:
            raise ValueError("Listing asking price must be positive")
        for estimate in (self.shipping, self.tax):
            if estimate.amount is not None and estimate.amount.currency != self.asking_price.currency:
                raise ValueError("Listing costs must use the asking-price currency")


class OfferActor(str, Enum):
    BUYER = "buyer"
    SELLER = "seller"


class OfferKind(str, Enum):
    OFFER = "offer"
    COUNTER = "counter"
    ACCEPTED = "accepted"
    DECLINED = "declined"


class AuthorizedAction(str, Enum):
    """Actions the user authorized for this local simulation."""

    SEND_SIMULATED_OFFERS = "send_simulated_offers"
    ACCEPT_COUNTER_BELOW_TARGET = "accept_counter_below_target"


@dataclass(frozen=True)
class OfferEvent:
    actor: OfferActor
    kind: OfferKind
    item_price: Money
    total_price: Money | None
    message: str
    offer_id: str | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.item_price.amount <= 0:
            raise ValueError("Offer item price must be positive")
        if self.total_price is not None and self.total_price.currency != self.item_price.currency:
            raise ValueError("Offer item and total prices must use the same currency")
        if self.total_price is not None and self.total_price.amount < self.item_price.amount:
            raise ValueError("Offer total price cannot be lower than its item price")


@dataclass(frozen=True)
class NegotiationAuditEvent:
    actor: str
    event_type: str
    message: str
    created_at: datetime | None = None
    evidence: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.actor.strip() or not self.event_type.strip():
            raise ValueError("Audit events require an actor and event type")
        object.__setattr__(self, "evidence", tuple(self.evidence))


@dataclass(frozen=True)
class MarketPriceDistribution:
    """Comparable item-plus-shipping distribution; tax is not part of market data."""

    sample_size: int
    median_total: Money
    first_quartile_total: Money
    third_quartile_total: Money
    standard_deviation: Money
    source: str
    confidence: float

    def __post_init__(self) -> None:
        if self.sample_size < 1:
            raise ValueError("Market distribution requires at least one comparable")
        if not self.source.strip():
            raise ValueError("Market distribution source is required")
        amounts = (
            self.median_total,
            self.first_quartile_total,
            self.third_quartile_total,
            self.standard_deviation,
        )
        if any(value.currency != self.median_total.currency for value in amounts):
            raise ValueError("Market distribution prices must use one currency")
        if self.standard_deviation.amount < 0:
            raise ValueError("Market standard deviation must be non-negative")
        if not 0 <= self.confidence <= 1:
            raise ValueError("Market confidence must be between 0 and 1")


@dataclass(frozen=True)
class NegotiationContext:
    listing: ListingFacts
    target_total: Money
    offer_history: tuple[OfferEvent, ...] = ()  # chronological, oldest first
    audit_events: tuple[NegotiationAuditEvent, ...] = ()  # chronological, oldest first
    buyer_offer_limit: int = 5
    approved_actions: frozenset[AuthorizedAction] = frozenset()
    market_distribution: MarketPriceDistribution | None = None
    market_target_total: Money | None = None
    market_evidence: tuple[str, ...] = ()
    condition_warnings: tuple[str, ...] = ()
    observed_facts: tuple[str, ...] = ()
    seller_claims: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.target_total.amount <= 0:
            raise ValueError("Target total must be positive")
        if self.target_total.currency != self.listing.asking_price.currency:
            raise ValueError("Target and listing must use the same currency")
        if self.market_target_total is not None and self.market_target_total.currency != self.target_total.currency:
            raise ValueError("Market target must use the target currency")
        if self.market_distribution is not None and self.market_distribution.median_total.currency != self.target_total.currency:
            raise ValueError("Market distribution must use the target currency")
        if self.buyer_offer_limit < 1:
            raise ValueError("Buyer offer limit must be positive")
        if self.buyer_offer_limit > 5:
            raise ValueError("Buyer offer limit cannot exceed five")
        object.__setattr__(self, "offer_history", tuple(self.offer_history))
        object.__setattr__(self, "audit_events", tuple(self.audit_events))
        object.__setattr__(
            self,
            "approved_actions",
            frozenset(
                action if isinstance(action, AuthorizedAction) else AuthorizedAction(action)
                for action in self.approved_actions
            ),
        )
        object.__setattr__(self, "market_evidence", tuple(self.market_evidence))
        object.__setattr__(self, "condition_warnings", tuple(self.condition_warnings))
        object.__setattr__(self, "observed_facts", tuple(self.observed_facts))
        object.__setattr__(self, "seller_claims", tuple(self.seller_claims))
        for event in self.offer_history:
            if event.item_price.currency != self.target_total.currency:
                raise ValueError("Offer history must use the target currency")

    @property
    def available_cost_total(self) -> Money | None:
        """Sum known or estimated costs; return None if any cost is unknown."""

        if self.listing.shipping.amount is None or self.listing.tax.amount is None:
            return None
        return Money(
            self.listing.shipping.amount.amount + self.listing.tax.amount.amount,
            self.target_total.currency,
        )

    def total_for_item_price(self, item_price: Money) -> Money | None:
        if item_price.currency != self.target_total.currency:
            return None
        costs = self.available_cost_total
        if costs is None:
            return None
        return Money(item_price.amount + costs.amount, self.target_total.currency)

    @property
    def target_item_price_limit(self) -> Money | None:
        """Highest cent-denominated item price whose computed total is below target."""

        costs = self.available_cost_total
        if costs is None:
            return None
        amount = self.target_total.amount - costs.amount - CENT
        if amount <= 0:
            return None
        return Money(amount, self.target_total.currency)

    @property
    def buyer_offers_sent(self) -> int:
        return sum(event.actor is OfferActor.BUYER and event.kind in {OfferKind.OFFER, OfferKind.COUNTER} for event in self.offer_history)

    @property
    def offers_remaining(self) -> int:
        return max(0, self.buyer_offer_limit - self.buyer_offers_sent)

    @property
    def latest_seller_event(self) -> OfferEvent | None:
        return next((event for event in reversed(self.offer_history) if event.actor is OfferActor.SELLER), None)

    @property
    def current_seller_item_price(self) -> Money:
        latest_seller = self.latest_seller_event
        return latest_seller.item_price if latest_seller is not None else self.listing.asking_price

    @property
    def waiting_for_seller(self) -> bool:
        return bool(
            self.offer_history
            and self.offer_history[-1].actor is OfferActor.BUYER
            and self.offer_history[-1].kind in {OfferKind.OFFER, OfferKind.COUNTER}
        )

    @property
    def repeated_seller_counter_price(self) -> bool:
        counters = [
            event.item_price.amount
            for event in self.offer_history
            if event.actor is OfferActor.SELLER and event.kind is OfferKind.COUNTER
        ]
        return len(counters) >= 2 and counters[-1] == counters[-2]

    @property
    def seller_counter_moving_toward_target(self) -> bool | None:
        """Whether the latest counter is lower than the seller's prior counter."""

        counters = [
            event
            for event in self.offer_history
            if event.actor is OfferActor.SELLER and event.kind is OfferKind.COUNTER
        ]
        if len(counters) < 2:
            return None
        previous, latest = counters[-2:]
        previous_total = previous.total_price or self.total_for_item_price(previous.item_price)
        latest_total = latest.total_price or self.total_for_item_price(latest.item_price)
        if previous_total is not None and latest_total is not None:
            if previous_total.currency != latest_total.currency:
                return None
            return latest_total.amount < previous_total.amount
        if previous.item_price.currency != latest.item_price.currency:
            return None
        return latest.item_price.amount < previous.item_price.amount

    @property
    def seller_concession_amounts(self) -> tuple[Decimal, ...]:
        counters = [
            event.item_price.amount
            for event in self.offer_history
            if event.actor is OfferActor.SELLER and event.kind is OfferKind.COUNTER
        ]
        return tuple(max(Decimal("0.00"), previous - latest) for previous, latest in zip(counters, counters[1:]))

    def seller_concessions_materially_slowed(self, threshold: Decimal = Decimal("0.50")) -> bool:
        concessions = self.seller_concession_amounts
        if len(concessions) < 2 or concessions[-2] <= 0:
            return False
        return concessions[-1] < concessions[-2] * threshold

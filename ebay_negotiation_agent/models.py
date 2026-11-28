"""Shared domain models for the negotiation prototype."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


@dataclass(frozen=True)
class Listing:
    """A normalized eBay-like listing used by the domain layer."""

    item_id: str
    title: str
    price: float
    shipping: float
    condition: str
    description: str
    quality_score: int = 100

    @property
    def total_price(self) -> float:
        return round(self.price + self.shipping, 2)


class NegotiationState(str, Enum):
    AWAITING_APPROVAL = "awaiting_approval"
    OFFER_SENT = "offer_sent"
    USER_INPUT_REQUIRED = "user_input_required"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    CLOSED = "closed"


@dataclass(frozen=True)
class NegotiationEvent:
    """An immutable entry in the negotiation audit trail."""

    actor: str
    event_type: str
    message: str
    price: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

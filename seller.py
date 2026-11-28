"""Seller-model interface and deterministic mock seller."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .models import Listing, NegotiationEvent


@dataclass(frozen=True)
class SellerResponse:
    response_type: str
    message: str
    price: float | None = None


class SellerModel(Protocol):
    def respond(
        self,
        listing: Listing,
        offer_price: float,
        history: list[NegotiationEvent],
    ) -> SellerResponse:
        """Generate the seller's next response."""


class MockSellerModel:
    """A predictable stand-in for a seller LLM during local development."""

    def __init__(self, reservation_price: float = 142.0) -> None:
        self.reservation_price = reservation_price

    def respond(
        self,
        listing: Listing,
        offer_price: float,
        history: list[NegotiationEvent],
    ) -> SellerResponse:
        if offer_price >= self.reservation_price:
            return SellerResponse(
                "accepted",
                f"Thanks. I accept your ${offer_price:.2f} offer.",
                offer_price,
            )
        if offer_price < listing.price * 0.60:
            return SellerResponse(
                "declined",
                "I cannot consider an offer that far below the listing price.",
            )

        counter = round(max(self.reservation_price, (offer_price + self.reservation_price) / 2), 2)
        return SellerResponse(
            "countered",
            f"I can meet you at ${counter:.2f}. The bag is in excellent condition and has a clean interior.",
            counter,
        )

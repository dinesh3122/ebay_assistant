"""Seller-model interface and deterministic mock seller."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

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


class InteractiveSellerModel:
    """Terminal seller model for manually testing buyer-agent behavior."""

    def __init__(
        self,
        input_fn: Callable[[str], str] = input,
        output_fn: Callable[[str], None] = print,
    ) -> None:
        self.input_fn = input_fn
        self.output_fn = output_fn

    def respond(
        self,
        listing: Listing,
        offer_price: float,
        history: list[NegotiationEvent],
    ) -> SellerResponse:
        self.output_fn(f"\nSeller view — buyer offered ${offer_price:.2f} for '{listing.title}'.")
        while True:
            action = self.input_fn("Seller response [a]ccept, [c]ounter, [d]ecline: ").strip().lower()
            if action in {"a", "accept", "accepted"}:
                return SellerResponse("accepted", f"I accept your ${offer_price:.2f} offer.", offer_price)
            if action in {"d", "decline", "declined"}:
                message = self.input_fn("Seller message: ").strip() or "I decline the offer."
                return SellerResponse("declined", message)
            if action in {"c", "counter", "counteroffer"}:
                while True:
                    raw_price = self.input_fn("Counteroffer price: ").strip()
                    try:
                        counter_price = round(float(raw_price), 2)
                    except ValueError:
                        self.output_fn("Please enter a numeric price.")
                        continue
                    if counter_price <= 0:
                        self.output_fn("Counteroffer must be greater than zero.")
                        continue
                    message = self.input_fn("Seller message: ").strip()
                    return SellerResponse(
                        "countered",
                        message or f"I can do ${counter_price:.2f}.",
                        counter_price,
                    )
            self.output_fn("Choose a, c, or d.")

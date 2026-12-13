"""Seller adapters used by the tool-calling agent."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Callable, Protocol

from ..shared.models import Listing, NegotiationEvent


@dataclass(frozen=True)
class SellerResponse:
    response_type: str
    message: str
    price: float | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class SellerModel(Protocol):
    def respond(
        self,
        listing: Listing,
        offer_price: float,
        history: list[NegotiationEvent],
    ) -> SellerResponse:
        """Return the seller's next response."""


class MockSellerModel:
    """Predictable seller for automated tests."""

    def __init__(self, reservation_price: float = 142.0) -> None:
        self.reservation_price = reservation_price

    def respond(self, listing: Listing, offer_price: float, history: list[NegotiationEvent]) -> SellerResponse:
        if offer_price >= self.reservation_price:
            return SellerResponse("accepted", f"I accept ${offer_price:.2f}.", offer_price)
        if offer_price < listing.price * 0.60:
            return SellerResponse("declined", "I cannot consider an offer that far below the listing price.")
        counter = round(max(self.reservation_price, (offer_price + self.reservation_price) / 2), 2)
        return SellerResponse(
            "countered",
            f"I can meet you at ${counter:.2f}. The bag is in excellent condition and has a clean interior.",
            counter,
        )


class InteractiveSellerModel:
    """Let a human test seller responses without changing the agent."""

    def __init__(self, input_fn: Callable[[str], str] = input, output_fn: Callable[[str], None] = print) -> None:
        self.input_fn = input_fn
        self.output_fn = output_fn

    def respond(self, listing: Listing, offer_price: float, history: list[NegotiationEvent]) -> SellerResponse:
        self.output_fn(f"\nSeller view — buyer offered ${offer_price:.2f} for '{listing.title}'.")
        while True:
            action = self.input_fn("Seller response [a]ccept, [c]ounter, [d]ecline: ").strip().lower()
            if action in {"a", "accept"}:
                return SellerResponse("accepted", f"I accept ${offer_price:.2f}.", offer_price)
            if action in {"d", "decline"}:
                return SellerResponse("declined", self.input_fn("Seller message: ").strip() or "I decline the offer.")
            if action in {"c", "counter"}:
                while True:
                    try:
                        price = round(float(self.input_fn("Counteroffer price: ").strip()), 2)
                        if price <= 0:
                            raise ValueError
                        break
                    except ValueError:
                        self.output_fn("Enter a positive numeric price.")
                message = self.input_fn("Seller message: ").strip() or f"I can do ${price:.2f}."
                return SellerResponse("countered", message, price)
            self.output_fn("Choose a, c, or d.")

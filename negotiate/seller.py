"""Seller adapters used by the tool-calling agent."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import random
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
    """Gradual probabilistic seller for the local negotiation simulation."""

    def __init__(self, reservation_price: float = 142.0, *, seed: int | str | None = None) -> None:
        self.reservation_price = reservation_price
        self._random = random.Random(seed)

    def respond(self, listing: Listing, offer_price: float, history: list[NegotiationEvent]) -> SellerResponse:
        offer_cents = int(round(offer_price * 100))
        reservation = min(self.reservation_price, listing.price)
        reservation_cents = int(round(reservation * 100))
        if offer_cents >= reservation_cents:
            return SellerResponse("accepted", f"I accept ${offer_price:.2f}.", offer_price)

        if offer_cents * 100 >= reservation_cents * 95 and self._random.random() < 0.20:
            return SellerResponse("accepted", f"I can accept ${offer_price:.2f}.", offer_price)

        seller_turns = sum(event.actor == "seller" for event in history)
        decline_probability = min(0.08, 0.01 + 0.015 * seller_turns)
        if self._random.random() < decline_probability:
            return SellerResponse("declined", "Thanks for the offer, but I can't accept it.")

        previous_counter = next(
            (
                event.price
                for event in reversed(history)
                if event.actor == "seller" and event.event_type == "countered" and event.price is not None
            ),
            None,
        )
        if previous_counter is None:
            counter = round(listing.price, 2)
            message = f"My asking price is ${counter:.2f}."
        else:
            current_price = max(previous_counter, reservation)
            remaining_gap = current_price - reservation
            concession = remaining_gap * self._random.uniform(0.10, 0.20)
            counter = round(max(reservation, current_price - concession, offer_price + 0.01), 2)
            current_price = round(current_price, 2)
            if current_price > reservation and counter >= current_price:
                counter = round(max(reservation, current_price - 0.01), 2)
            message = f"I can come down to ${counter:.2f}."
        return SellerResponse(
            "countered",
            message,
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

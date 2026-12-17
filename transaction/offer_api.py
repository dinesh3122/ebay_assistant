"""Buyer Offer API contract and an in-memory, contract-shaped demo adapter.

The adapter models eBay's buyer Offer GraphQL operations. It never performs
network requests and its accept operation never creates a purchase.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol
from uuid import uuid4

from ..shared.models import Listing, NegotiationEvent


class SellerResponder(Protocol):
    """Local-only behavior used by the demo driver, not the Offer API."""

    def respond(
        self, listing: Listing, buyer_price: float, history: list[NegotiationEvent]
    ) -> Any: ...


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class BuyerOfferApi(Protocol):
    """The buyer operations exposed by eBay's GraphQL Offer API."""

    def makeOffer(self, input: dict[str, Any]) -> dict[str, Any]: ...
    def counterOffer(self, input: dict[str, Any]) -> dict[str, Any]: ...
    def acceptOffer(self, input: dict[str, Any]) -> dict[str, Any]: ...
    def declineOffer(self, input: dict[str, Any]) -> dict[str, Any]: ...
    def buyerNegotiationHistory(self, input: dict[str, Any]) -> dict[str, Any]: ...


@dataclass
class _Thread:
    item_id: str
    negotiation_id: str = field(default_factory=lambda: uuid4().hex)
    offers: list[dict[str, Any]] = field(default_factory=list)

    @property
    def latest(self) -> dict[str, Any]:
        return self.offers[-1]


class MockOfferApi:
    """In-memory mock of the buyer Offer API plus a demo-only seller driver.

    Mutation results use GraphQL ``data`` and ``__typename`` shapes. History
    returns item buckets and only the latest offer from each negotiation
    thread, matching eBay's documented query behavior.
    """

    def __init__(
        self,
        listing: Listing,
        seller_model: SellerResponder,
        *,
        buyer_id: str = "demo-buyer",
        currency: str = "USD",
        eligible: bool = True,
        counteroffers_allowed: bool = True,
        available_quantity: int = 1,
    ) -> None:
        self.listing = listing
        self.seller_model = seller_model
        self.buyer_id = buyer_id
        self.currency = currency
        self.eligible = eligible
        self.counteroffers_allowed = counteroffers_allowed
        if available_quantity < 1:
            raise ValueError("available_quantity must be positive")
        self.available_quantity = available_quantity
        self._threads: list[_Thread] = []
        self.simulation_events: list[NegotiationEvent] = []

    @staticmethod
    def _success(operation: str, result_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"data": {operation: {"__typename": result_type, **payload}}}

    @staticmethod
    def _failure(operation: str, error_type: str, message: str) -> dict[str, Any]:
        return {
            "data": {
                operation: {
                    "__typename": "OfferBusinessRulesViolated",
                    "errorCode": "OFFER_BUSINESS_RULES_VIOLATED",
                    "errorMessage": message,
                    "violations": [{"__typename": error_type, "ruleDescription": message}],
                }
            }
        }

    @staticmethod
    def _reference_failure(operation: str, argument_names: list[str]) -> dict[str, Any]:
        return {
            "data": {
                operation: {
                    "__typename": "ReferenceArgumentsNotFound",
                    "argumentNames": argument_names,
                    "errorCode": "REFERENCE_ARGUMENTS_NOT_FOUND",
                    "errorMessage": "One or more referenced item or offer identifiers were not found.",
                }
            }
        }

    @staticmethod
    def _input_error(operation: str, message: str) -> dict[str, Any]:
        # GraphQL coercion/validation failures are returned as top-level errors,
        # outside the operation's business-result union.
        return {"errors": [{"message": f"{operation}: {message}"}]}

    def _valid_offer_terms(self, amount: Any, quantity: Any, message: Any) -> tuple[float, int] | None:
        try:
            price = float(amount.get("value", 0))
            requested_quantity = int(quantity)
        except (AttributeError, TypeError, ValueError):
            return None
        if (
            price <= 0
            or amount.get("currency") != self.currency
            or requested_quantity < 1
            or requested_quantity > self.available_quantity
            or (message is not None and (not isinstance(message, str) or len(message) > 250))
        ):
            return None
        return price, requested_quantity

    def _find_offer(self, item_id: str, offer_id: str) -> tuple[_Thread, dict[str, Any]] | None:
        for thread in self._threads:
            if thread.item_id == item_id:
                for offer in thread.offers:
                    if offer["offerId"] == offer_id:
                        return thread, offer
        return None

    def _new_offer(
        self,
        *,
        item_id: str,
        price: float,
        role: str,
        message: str | None,
        quantity: int,
        status: str = "PENDING",
    ) -> dict[str, Any]:
        now = _now()
        return {
            "__typename": "NegotiationOfferDetails",
            "createdAt": now,
            "expiresAt": None,
            "message": message,
            "offerCreatorRole": role,
            "offerCreatorUser": {
                "__typename": "User",
                "userId": self.buyer_id if role == "BUYER" else "demo-seller",
            },
            "offerId": uuid4().hex,
            "offerPrice": {
                "original": {"currency": self.currency, "value": round(float(price), 2)},
                "converted": None,
            },
            "quantity": quantity,
            "status": status,
            "updatedAt": now,
            "itemId": item_id,
        }

    def makeOffer(self, input: dict[str, Any]) -> dict[str, Any]:
        item_id = input.get("itemId")
        terms = self._valid_offer_terms(input.get("proposedPrice") or {}, input.get("quantity", 1), input.get("message"))
        if not self.eligible or item_id != self.listing.item_id:
            return self._failure("makeOffer", "ItemNotEligibleForOffer", "This item is not eligible for offers.")
        if terms is None:
            return self._input_error("makeOffer", "Offer price, currency, quantity, or message is invalid.")
        price, quantity = terms
        if any(thread.latest["status"] == "PENDING" for thread in self._threads):
            return self._failure("makeOffer", "PendingOffer", "Resolve the active offer before starting another thread.")

        thread = _Thread(item_id=item_id)
        offer = self._new_offer(
            item_id=item_id,
            price=price,
            role="BUYER",
            message=input.get("message"),
            quantity=quantity,
        )
        thread.offers.append(offer)
        self._threads.append(thread)
        return self._success("makeOffer", "MakeOfferSent", {"offer": dict(offer)})

    def counterOffer(self, input: dict[str, Any]) -> dict[str, Any]:
        item_id, offer_id = input.get("itemId"), input.get("offerId")
        found = self._find_offer(item_id, offer_id)
        if not found:
            return self._reference_failure("counterOffer", ["itemId", "offerId"])
        thread, current = found
        if thread.latest is not current or current["status"] != "PENDING" or current["offerCreatorRole"] != "SELLER":
            return self._failure("counterOffer", "OfferNotActionable", "Only a pending seller offer can be countered.")
        if not self.counteroffers_allowed:
            return self._failure("counterOffer", "CounterOfferNotEnabled", "Counteroffers are not enabled.")
        terms = self._valid_offer_terms(input.get("proposedPrice") or {}, input.get("quantity", 1), input.get("message"))
        if terms is None:
            return self._input_error("counterOffer", "Counteroffer price, currency, quantity, or message is invalid.")
        price, quantity = terms
        offer = self._new_offer(
            item_id=item_id,
            price=price,
            role="BUYER",
            message=input.get("message"),
            quantity=quantity,
        )
        current["status"] = "COUNTERED"
        current["updatedAt"] = _now()
        thread.offers.append(offer)
        return self._success("counterOffer", "CounterOfferSent", {"offer": dict(offer)})

    def acceptOffer(self, input: dict[str, Any]) -> dict[str, Any]:
        found = self._find_offer(input.get("itemId"), input.get("offerId"))
        if not found:
            return self._reference_failure("acceptOffer", ["itemId", "offerId"])
        if input.get("message") is not None and (not isinstance(input["message"], str) or len(input["message"]) > 250):
            return self._input_error("acceptOffer", "Message must be at most 250 characters.")
        thread, current = found
        if thread.latest is not current or current["status"] != "PENDING" or current["offerCreatorRole"] != "SELLER":
            return self._failure("acceptOffer", "OfferNotActionable", "Only a pending seller offer can be accepted.")
        accepted = dict(current)
        accepted["status"] = "ACCEPTED"
        accepted["updatedAt"] = _now()
        thread.offers[-1] = accepted
        self.simulation_events.append(NegotiationEvent("buyer", "offer_accepted", "Accepted in the demo Offer API. No purchase was made.", float(accepted["offerPrice"]["original"]["value"]), {"offerId": accepted["offerId"]}))
        # A real acceptOffer can create a purchase commitment. The demo keeps
        # purchaseReference null and performs no purchase or charge.
        return self._success("acceptOffer", "AcceptOfferSent", {"offer": dict(accepted), "purchaseReference": None})

    def declineOffer(self, input: dict[str, Any]) -> dict[str, Any]:
        found = self._find_offer(input.get("itemId"), input.get("offerId"))
        if not found:
            return self._reference_failure("declineOffer", ["itemId", "offerId"])
        if input.get("message") is not None and (not isinstance(input["message"], str) or len(input["message"]) > 250):
            return self._input_error("declineOffer", "Message must be at most 250 characters.")
        thread, current = found
        if thread.latest is not current or current["status"] != "PENDING" or current["offerCreatorRole"] != "SELLER":
            return self._failure("declineOffer", "OfferNotActionable", "Only a pending seller offer can be declined.")
        declined = dict(current)
        declined["status"] = "DECLINED"
        declined["updatedAt"] = _now()
        if input.get("message"):
            declined["message"] = input["message"]
        thread.offers[-1] = declined
        return self._success("declineOffer", "DeclineOfferSent", {"offer": dict(declined)})

    def buyerNegotiationHistory(self, input: dict[str, Any]) -> dict[str, Any]:
        filters = input.get("filters") or {}
        status_filter = filters.get("statusFilter", "ACTIONABLE")
        # Every thread created by this buyer is returned, even when its latest
        # offer was submitted by the seller.
        latest = list(self._threads)
        if status_filter == "ACTIONABLE":
            latest = [thread for thread in latest if thread.latest["status"] == "PENDING" and thread.latest["offerCreatorRole"] == "SELLER"]
        elif status_filter == "PENDING":
            latest = [thread for thread in latest if thread.latest["status"] == "PENDING"]
        elif status_filter == "COMPLETED":
            latest = [thread for thread in latest if thread.latest["status"] in {"ACCEPTED", "AUTO_ACCEPTED", "SELLER_ACCEPTED", "PAYMENT_PENDING", "DECLINED", "AUTO_DECLINED", "EXPIRED", "RETRACTED", "CANCELED", "ADMIN_ENDED"}]
        elif status_filter not in {"ALL"}:
            latest = [thread for thread in latest if thread.latest["status"] == status_filter]
        latest.sort(key=lambda thread: thread.latest["updatedAt"], reverse=True)
        item_buckets: dict[str, list[dict[str, Any]]] = {}
        for thread in latest:
            current = dict(thread.latest)
            target = {"__typename": "Item", "itemId": thread.item_id}
            negotiation = {
                "__typename": "Negotiation",
                "latestOffer": current,
                "negotiationId": thread.negotiation_id,
                "offerCapabilities": [{"negotiable": self.counteroffers_allowed}],
                "offers": [current],
                "target": target,
            }
            item_buckets.setdefault(thread.item_id, []).append(negotiation)
        buckets = [
            {"__typename": "ItemNegotiation", "item": {"__typename": "Item", "itemId": item_id}, "negotiations": negotiations}
            for item_id, negotiations in item_buckets.items()
        ]
        pagination = filters.get("pagination") or {}
        try:
            page_size = int(pagination.get("maxPageSize", 10))
        except (TypeError, ValueError):
            return self._input_error("buyerNegotiationHistory", "maxPageSize must be an integer.")
        if not 1 <= page_size <= 200:
            return self._input_error("buyerNegotiationHistory", "maxPageSize must be between 1 and 200.")
        try:
            # The mock issues opaque string cursors; values it did not issue are invalid.
            offset = max(0, int(pagination.get("pageCursor", "0")))
        except (TypeError, ValueError):
            return self._input_error("buyerNegotiationHistory", "pageCursor is invalid.")
        page = buckets[offset:offset + page_size]
        next_cursor = str(offset + page_size) if offset + page_size < len(buckets) else None
        previous_cursor = str(max(0, offset - page_size)) if offset > 0 else None
        return {
            "data": {
                "buyerNegotiationHistory": {
                    "__typename": "BuyerNegotiationHistorySuccess",
                    "itemNegotiations": page,
                    "pagination": {
                        "__typename": "Pagination",
                        "nextCursor": next_cursor,
                        "previousCursor": previous_cursor,
                    },
                }
            }
        }

    def simulateSellerResponse(self) -> dict[str, Any] | None:
        """Demo-only stand-in for a seller's later response to a pending offer."""

        thread = next((thread for thread in reversed(self._threads) if thread.latest["status"] == "PENDING" and thread.latest["offerCreatorRole"] == "BUYER"), None)
        if thread is None:
            return None
        current = thread.latest
        buyer_price = float(current["offerPrice"]["original"]["value"])
        response = self.seller_model.respond(
            self.listing,
            buyer_price,
            list(self.simulation_events),
        )
        if response.response_type == "countered":
            current["status"] = "COUNTERED"
            current["updatedAt"] = _now()
            next_offer = self._new_offer(
                item_id=thread.item_id,
                price=float(response.price or 0),
                role="SELLER",
                message=response.message,
                quantity=int(current["quantity"]),
            )
            thread.offers.append(next_offer)
            self.simulation_events.append(NegotiationEvent("seller", "countered", response.message, response.price, {"offerId": next_offer["offerId"]}))
        elif response.response_type == "accepted":
            accepted = dict(current)
            accepted["status"] = "SELLER_ACCEPTED"
            accepted["updatedAt"] = _now()
            thread.offers[-1] = accepted
            self.simulation_events.append(NegotiationEvent("seller", "accepted", response.message, response.price, {"offerId": accepted["offerId"]}))
        else:
            declined = dict(current)
            declined["status"] = "DECLINED"
            declined["updatedAt"] = _now()
            thread.offers[-1] = declined
            self.simulation_events.append(NegotiationEvent("seller", "declined", response.message, response.price, {"offerId": declined["offerId"]}))
        return {"response_type": response.response_type, "message": response.message, "price": response.price}

    @property
    def latest_offer(self) -> dict[str, Any] | None:
        return self._threads[-1].latest if self._threads else None

    @property
    def negotiation_id(self) -> str | None:
        return self._threads[-1].negotiation_id if self._threads else None

from __future__ import annotations

import json
from datetime import datetime, timezone

from agents import Model, ModelResponse, Usage
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText

from ebay_negotiation_agent.negotiate.seller import SellerResponse
from ebay_negotiation_agent.negotiate.state import (
    AuthorizedAction,
    CostEstimate,
    CostEstimateStatus,
    ListingAvailability,
    ListingFacts,
    Money,
    NegotiationContext,
)
from ebay_negotiation_agent.shared.models import Listing
from ebay_negotiation_agent.transaction.offer_api import MockOfferApi


class ScriptedModel(Model):
    """Offline model boundary for exercising the real Agents SDK Runner."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = 0

    async def get_response(self, *args, **kwargs):
        self.calls += 1
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        if step is None:
            output = [ResponseOutputMessage(
                id=f"msg-{self.calls}",
                type="message",
                role="assistant",
                status="completed",
                content=[ResponseOutputText(type="output_text", text="Done.", annotations=[])],
            )]
        else:
            name, arguments = step
            output = [ResponseFunctionToolCall(
                id=f"fc-{self.calls}",
                call_id=f"call-{self.calls}",
                type="function_call",
                status="completed",
                name=name,
                arguments=json.dumps(arguments),
            )]
        return ModelResponse(output=output, usage=Usage(), response_id=f"response-{self.calls}")

    async def stream_response(self, *args, **kwargs):
        if False:
            yield None
        raise NotImplementedError


class ScriptedSeller:
    def __init__(self, responses: list[SellerResponse]) -> None:
        self.responses = iter(responses)
        self.calls: list[float] = []

    def respond(self, listing, buyer_price, history):
        self.calls.append(buyer_price)
        return next(self.responses)


def make_context(
    *,
    target: str = "90.00",
    asking_price: str = "120.00",
    shipping: str | None = "10.00",
    tax: str | None = "5.00",
    availability: ListingAvailability = ListingAvailability.AVAILABLE,
    authorized: bool = True,
):
    currency = "USD"
    listing_facts = ListingFacts(
        item_id="jacket-1",
        title="Leather jacket",
        asking_price=Money(asking_price, currency),
        shipping=(
            CostEstimate(Money(shipping, currency), CostEstimateStatus.ESTIMATED)
            if shipping is not None else CostEstimate(None, CostEstimateStatus.UNKNOWN)
        ),
        tax=(
            CostEstimate(Money(tax, currency), CostEstimateStatus.ESTIMATED)
            if tax is not None else CostEstimate(None, CostEstimateStatus.UNKNOWN)
        ),
        availability=availability,
        availability_checked_at=datetime(2026, 12, 18, tzinfo=timezone.utc),
    )
    actions = frozenset(
        {
            AuthorizedAction.SEND_SIMULATED_OFFERS,
            AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET,
        }
    ) if authorized else frozenset()
    state = NegotiationContext(
        listing=listing_facts,
        target_total=Money(target, currency),
        approved_actions=actions,
        market_evidence=("similar-jacket-1", "similar-jacket-2"),
        observed_facts=("asking price is $120.00",),
        seller_claims=("seller says condition is excellent",),
    )
    listing = Listing(
        item_id="jacket-1",
        title="Leather jacket",
        price=float(asking_price),
        shipping=float(shipping or 0),
        condition="Used",
        description="Leather jacket",
    )
    seller = ScriptedSeller([])
    offer_api = MockOfferApi(listing, seller, currency=currency)
    return state, offer_api, seller

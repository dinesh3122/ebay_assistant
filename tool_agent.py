"""Tool-calling negotiation agent with deterministic safety tools."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from typing import Any

from .llm import _load_dotenv
from .market import DealAssessment, evaluate_deal, summarize_market
from .models import Listing, NegotiationEvent, NegotiationState
from .seller import SellerModel, SellerResponse


@dataclass(frozen=True)
class ToolAgentResult:
    state: NegotiationState
    message: str
    awaiting_user: bool = False


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "name": "get_negotiation_state",
        "description": "Read the current listing, budget, offer count, state, latest seller response, and approval limits.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "refresh_market_snapshot",
        "description": "Recalculate market statistics from the comparable listings and include observed seller prices.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "evaluate_offer",
        "description": "Evaluate a price against the latest market statistics, listing quality, and user budget.",
        "parameters": {
            "type": "object",
            "properties": {"price": {"type": "number", "description": "The price to evaluate."}},
            "required": ["price"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "extract_seller_signals",
        "description": "Extract structured negotiation signals from a seller message.",
        "parameters": {
            "type": "object",
            "properties": {"message": {"type": "string", "description": "The seller's message."}},
            "required": ["message"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_negotiation_history",
        "description": "Read the complete or recent negotiation audit trail.",
        "parameters": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "Maximum number of recent events to return."}},
            "required": ["limit"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "record_strategy_note",
        "description": "Persist a concise strategy note explaining how market data and seller signals affect the next step.",
        "parameters": {
            "type": "object",
            "properties": {"note": {"type": "string"}},
            "required": ["note"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "send_offer",
        "description": "Send a buyer offer to the seller. The offer must obey the hard price and offer-count rules.",
        "parameters": {
            "type": "object",
            "properties": {
                "price": {"type": "number"},
                "message": {"type": "string"},
            },
            "required": ["price", "message"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "accept_counteroffer",
        "description": "Accept the latest seller counteroffer only when it is within the approved budget ceiling.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "ask_user",
        "description": "Pause the negotiation and request a user decision when strategy is blocked or approval is needed.",
        "parameters": {
            "type": "object",
            "properties": {
                "reason": {"type": "string"},
                "recommendation": {"type": "string"},
                "proposed_price": {"type": ["number", "null"]},
            },
            "required": ["reason", "recommendation", "proposed_price"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "close_deal",
        "description": "Close the simulated negotiation after a seller acceptance or an accepted counteroffer.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "end_negotiation",
        "description": "End the negotiation when the seller declines or the user no longer wants to continue.",
        "parameters": {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
            "required": ["reason"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]


class ToolCallingNegotiationAgent:
    """LLM planner backed by local negotiation tools and hard policies."""

    DEFAULT_MODEL = "gpt-4o-mini"

    def __init__(
        self,
        listing: Listing,
        comparable_listings: list[Listing],
        target_price: float,
        budget_ceiling: float,
        seller_model: SellerModel,
        max_offers: int = 3,
        client: Any | None = None,
        model: str | None = None,
    ) -> None:
        if not comparable_listings:
            raise ValueError("Negotiation requires comparable market listings")
        if target_price > budget_ceiling:
            raise ValueError("Target price cannot exceed budget ceiling")
        self.listing = listing
        self.comparable_listings = list(comparable_listings)
        self.target_price = target_price
        self.budget_ceiling = budget_ceiling
        self.seller_model = seller_model
        self.max_offers = max_offers
        _load_dotenv()
        self.model = model or os.getenv("OPENAI_MODEL", self.DEFAULT_MODEL)
        self.client = client
        self.state = NegotiationState.AWAITING_APPROVAL
        self.history: list[NegotiationEvent] = []
        self.market_revision = 0
        self.observed_seller_prices: list[float] = []
        self.latest_seller_response: SellerResponse | None = None
        self.pending_user_question: str | None = None
        self._input_items: list[Any] = []

    @property
    def offers_sent(self) -> int:
        return sum(event.event_type == "offer_sent" for event in self.history)

    @property
    def market_summary(self):
        return summarize_market(self.comparable_listings)

    def _client(self) -> Any:
        if self.client is not None:
            return self.client
        _load_dotenv()
        try:
            from openai import OpenAI
        except ImportError as error:
            raise RuntimeError("Install dependencies with: pip install -r requirements.txt") from error
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("Set OPENAI_API_KEY in .env before starting the tool-calling agent")
        self.client = OpenAI(api_key=api_key)
        return self.client

    def start(self, user_approved: bool = False) -> ToolAgentResult:
        if not user_approved:
            raise RuntimeError("Negotiation cannot start without explicit user approval")
        if self.state != NegotiationState.AWAITING_APPROVAL:
            raise RuntimeError(f"Cannot start from state {self.state.value}")
        self.history.append(NegotiationEvent("user", "approval", "User approved the negotiation strategy."))
        self.state = NegotiationState.OFFER_SENT
        self._input_items = [
            {
                "role": "user",
                "content": "Begin the negotiation. Inspect state and market data before making the first offer.",
            }
        ]
        return self._run_model_loop()

    def resume_user(self, message: str) -> ToolAgentResult:
        if self.state != NegotiationState.USER_INPUT_REQUIRED:
            raise RuntimeError("The agent is not waiting for user input")
        self.history.append(NegotiationEvent("user", "user_response", message))
        self.pending_user_question = None
        self.state = NegotiationState.OFFER_SENT
        self._input_items.append({"role": "user", "content": message})
        return self._run_model_loop()

    def increase_budget(self, new_ceiling: float) -> None:
        if new_ceiling <= self.budget_ceiling:
            raise ValueError("New ceiling must be greater than the current ceiling")
        self.budget_ceiling = round(new_ceiling, 2)
        self.history.append(
            NegotiationEvent("user", "budget_increased", f"User increased the ceiling to ${new_ceiling:.2f}.", new_ceiling)
        )

    def execute_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute one model-requested tool. This is also the unit-test seam."""

        tools = {
            "get_negotiation_state": self._get_negotiation_state,
            "refresh_market_snapshot": self._refresh_market_snapshot,
            "evaluate_offer": self._evaluate_offer,
            "extract_seller_signals": self._extract_seller_signals,
            "get_negotiation_history": self._get_negotiation_history,
            "record_strategy_note": self._record_strategy_note,
            "send_offer": self._send_offer,
            "accept_counteroffer": self._accept_counteroffer,
            "ask_user": self._ask_user,
            "close_deal": self._close_deal,
            "end_negotiation": self._end_negotiation,
        }
        tool = tools.get(name)
        if tool is None:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        try:
            return tool(**arguments)
        except (TypeError, ValueError, RuntimeError) as error:
            return {"ok": False, "error": str(error)}

    def _get_negotiation_state(self) -> dict[str, Any]:
        latest_counter = None
        for event in reversed(self.history):
            if event.event_type == "countered":
                latest_counter = event.price
                break
        return {
            "ok": True,
            "state": self.state.value,
            "listing": asdict(self.listing),
            "target_price": self.target_price,
            "budget_ceiling": self.budget_ceiling,
            "minimum_offer": round(self.listing.price * 0.60, 2),
            "offers_sent": self.offers_sent,
            "max_offers": self.max_offers,
            "latest_counteroffer": latest_counter,
            "market_revision": self.market_revision,
        }

    def _refresh_market_snapshot(self) -> dict[str, Any]:
        self.market_revision += 1
        summary = self.market_summary
        return {
            "ok": True,
            "market_revision": self.market_revision,
            "summary": asdict(summary),
            "comparable_count": len(self.comparable_listings),
            "observed_seller_prices": self.observed_seller_prices[-10:],
            "note": "Observed seller prices are negotiation signals, not completed comparable sales.",
        }

    def _evaluate_offer(self, price: float) -> dict[str, Any]:
        assessment = evaluate_deal(
            price,
            self.comparable_listings,
            self.budget_ceiling,
            quality_score=self.listing.quality_score,
        )
        return {"ok": True, "assessment": asdict(assessment), "market_revision": self.market_revision}

    def _classify_seller_message(self, message: str) -> dict[str, Any]:
        text = message.lower()
        firm_terms = ("firm", "final", "lowest", "cannot", "can't", "won't", "no less")
        flexible_terms = ("flexible", "open", "reasonable", "make an offer", "motivated")
        urgency_terms = ("today", "quick sale", "need gone", "moving", "urgent")
        firmness = "high" if any(term in text for term in firm_terms) else "low" if any(term in text for term in flexible_terms) else "medium"
        urgency = "high" if any(term in text for term in urgency_terms) else "low"
        willingness = "high" if any(term in text for term in ("counter", "can do", "meet you", "offer")) else "medium"
        return {
            "firmness": firmness,
            "urgency": urgency,
            "willingness_to_negotiate": willingness,
            "condition_claims": [term for term in ("excellent condition", "clean interior", "untested", "as-is", "missing", "damaged") if term in text],
            "message": message,
        }

    def _extract_seller_signals(self, message: str) -> dict[str, Any]:
        signals = self._classify_seller_message(message)
        self.history.append(NegotiationEvent("buyer_agent", "seller_signals", json.dumps(signals), metadata=signals))
        return {"ok": True, "signals": signals}

    def _get_negotiation_history(self, limit: int) -> dict[str, Any]:
        if limit < 1:
            raise ValueError("limit must be positive")
        return {"ok": True, "events": [asdict(event) for event in self.history[-limit:]]}

    def _record_strategy_note(self, note: str) -> dict[str, Any]:
        self.history.append(NegotiationEvent("buyer_agent", "strategy_note", note))
        return {"ok": True, "recorded": note}

    def _send_offer(self, price: float, message: str) -> dict[str, Any]:
        price = round(float(price), 2)
        minimum_offer = round(self.listing.price * 0.60, 2)
        if price > self.budget_ceiling:
            return {
                "ok": False,
                "error": "buyer_offer_above_ceiling",
                "allowed_range": {"min": minimum_offer, "max": self.budget_ceiling},
                "instruction": "Revise the buyer offer. The seller's counteroffer remains active; it was not rejected.",
            }
        if price < minimum_offer:
            return {"ok": False, "error": "buyer_offer_below_60_percent_minimum", "minimum_offer": minimum_offer}
        if self.offers_sent >= self.max_offers:
            return {"ok": False, "error": "maximum_offer_count_reached", "max_offers": self.max_offers}

        self.history.append(NegotiationEvent("buyer_agent", "offer_sent", message, price))
        response = self.seller_model.respond(self.listing, price, list(self.history))
        self.latest_seller_response = response
        self.history.append(NegotiationEvent("seller", response.response_type, response.message, response.price))
        if response.price is not None:
            self.observed_seller_prices.append(response.price)
        if response.response_type == "accepted":
            self.state = NegotiationState.ACCEPTED
        elif response.response_type == "declined":
            self.state = NegotiationState.DECLINED
        else:
            self.state = NegotiationState.OFFER_SENT
        snapshot = self._refresh_market_snapshot()
        return {
            "ok": True,
            "buyer_offer": price,
            "seller_response": asdict(response),
            "seller_counter_is_above_ceiling": bool(response.price and response.price > self.budget_ceiling),
            "seller_message_signals": self._classify_seller_message(response.message),
            "market_snapshot": snapshot,
            "next_step": "Re-evaluate the seller response before deciding the next action.",
        }

    def _accept_counteroffer(self) -> dict[str, Any]:
        if self.latest_seller_response is None or self.latest_seller_response.response_type != "countered":
            return {"ok": False, "error": "No active seller counteroffer exists"}
        price = self.latest_seller_response.price
        if price is None:
            return {"ok": False, "error": "Latest counteroffer has no price"}
        if price > self.budget_ceiling:
            return {
                "ok": False,
                "error": "counteroffer_above_ceiling",
                "counteroffer": price,
                "budget_ceiling": self.budget_ceiling,
                "instruction": "Do not reject the negotiation automatically. Continue negotiating with a lower offer or ask the user.",
            }
        self.history.append(NegotiationEvent("buyer_agent", "counter_accepted", "Accepted seller counteroffer.", price))
        self.state = NegotiationState.ACCEPTED
        return {"ok": True, "accepted_price": price}

    def _ask_user(self, reason: str, recommendation: str, proposed_price: float | None) -> dict[str, Any]:
        self.pending_user_question = f"{reason}\nRecommendation: {recommendation}"
        self.history.append(NegotiationEvent("buyer_agent", "user_input_requested", self.pending_user_question, proposed_price))
        self.state = NegotiationState.USER_INPUT_REQUIRED
        return {
            "ok": True,
            "status": "awaiting_user",
            "question": self.pending_user_question,
            "proposed_price": proposed_price,
            "actions": ["reply with guidance", "increase budget explicitly", "stop negotiation"],
        }

    def _close_deal(self) -> dict[str, Any]:
        if self.state != NegotiationState.ACCEPTED:
            return {"ok": False, "error": "The deal has not been accepted"}
        self.history.append(NegotiationEvent("buyer_agent", "closed", "Simulation closed; no real purchase was made."))
        self.state = NegotiationState.CLOSED
        return {"ok": True, "state": self.state.value}

    def _end_negotiation(self, reason: str) -> dict[str, Any]:
        self.history.append(NegotiationEvent("buyer_agent", "ended", reason))
        self.state = NegotiationState.DECLINED
        return {"ok": True, "state": self.state.value, "reason": reason}

    @staticmethod
    def _serialize_output_item(item: Any) -> Any:
        if hasattr(item, "model_dump"):
            return item.model_dump(exclude_none=True)
        return item

    def _run_model_loop(self) -> ToolAgentResult:
        instructions = (
            "You are a buyer-side negotiation strategist. Use tools to inspect state and market data. "
            "After every seller response, refresh the market snapshot, read the seller message, extract signals, "
            "and evaluate the current price before choosing the next action. Seller counters above the buyer ceiling "
            "are not rejected automatically: continue negotiating down with offers that stay within the ceiling when "
            "offers remain. Never send an offer above the ceiling, never accept above the ceiling, and never change "
            "the ceiling without explicit user input. Use ask_user only when the strategy is blocked, the user must "
            "make a choice, or the negotiation needs a budget change. After acceptance, call close_deal."
        )
        response = self._client().responses.create(
            model=self.model,
            instructions=instructions,
            tools=TOOL_DEFINITIONS,
            tool_choice="auto",
            parallel_tool_calls=False,
            input=self._input_items,
            max_output_tokens=700,
        )

        for _ in range(12):
            calls = [item for item in response.output if getattr(item, "type", None) == "function_call"]
            if not calls:
                message = response.output_text or f"Negotiation state: {self.state.value}"
                return ToolAgentResult(self.state, message, self.state == NegotiationState.USER_INPUT_REQUIRED)
            self._input_items.extend(self._serialize_output_item(item) for item in response.output)
            should_pause = False
            for call in calls:
                arguments = json.loads(call.arguments)
                result = self.execute_tool(call.name, arguments)
                self._input_items.append(
                    {"type": "function_call_output", "call_id": call.call_id, "output": json.dumps(result)}
                )
                if result.get("status") == "awaiting_user":
                    should_pause = True
            if should_pause:
                return ToolAgentResult(
                    self.state,
                    self.pending_user_question or "User input required.",
                    awaiting_user=True,
                )
            response = self._client().responses.create(
                model=self.model,
                instructions=instructions,
                tools=TOOL_DEFINITIONS,
                tool_choice="auto",
                parallel_tool_calls=False,
                input=self._input_items,
                max_output_tokens=700,
            )
        return ToolAgentResult(self.state, "Tool-call limit reached; user review required.", awaiting_user=True)

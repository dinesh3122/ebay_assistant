"""Stateful negotiation agent driven by market research."""

from __future__ import annotations

from dataclasses import dataclass

from .market import DealAssessment, evaluate_deal, summarize_market
from .llm import BuyerDecisionModel
from .models import Listing, NegotiationEvent, NegotiationState
from .seller import SellerModel, SellerResponse


@dataclass(frozen=True)
class AgentResult:
    state: NegotiationState
    message: str
    assessment: DealAssessment | None = None


class NegotiationAgent:
    """Buyer agent with explicit approval and budget guardrails."""

    def __init__(
        self,
        listing: Listing,
        comparable_listings: list[Listing],
        target_price: float,
        budget_ceiling: float,
        seller_model: SellerModel,
        max_offers: int = 3,
        decision_model: BuyerDecisionModel | None = None,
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
        self.decision_model = decision_model
        self.state = NegotiationState.AWAITING_APPROVAL
        self.history: list[NegotiationEvent] = []
        self._last_assessment: DealAssessment | None = None

    @property
    def market_summary(self):
        return summarize_market(self.comparable_listings)

    def approve_and_start(self) -> AgentResult:
        if self.state != NegotiationState.AWAITING_APPROVAL:
            raise RuntimeError(f"Cannot start from state {self.state.value}")
        self.history.append(NegotiationEvent("user", "approval", "User approved negotiation."))
        first_offer = max(self.listing.price * 0.60, self.target_price * 0.90)
        return self._send_offer(round(first_offer, 2), "Opening offer based on market research.")

    def _send_offer(self, offer_price: float, rationale: str) -> AgentResult:
        if offer_price > self.budget_ceiling:
            raise ValueError("Offer exceeds the approved budget ceiling")
        if offer_price < self.listing.price * 0.60:
            raise ValueError("Offer violates the 60% minimum offer guardrail")
        if self._offer_count() >= self.max_offers:
            self.state = NegotiationState.CLOSED
            return AgentResult(self.state, "Maximum number of offers reached.", self._last_assessment)

        self.history.append(NegotiationEvent("buyer_agent", "offer_sent", rationale, offer_price))
        response = self.seller_model.respond(self.listing, offer_price, list(self.history))
        self.history.append(
            NegotiationEvent("seller_agent", response.response_type, response.message, response.price)
        )
        return self._process_response(response)

    def _offer_count(self) -> int:
        return sum(event.event_type == "offer_sent" for event in self.history)

    def _process_response(self, response: SellerResponse) -> AgentResult:
        if response.response_type == "accepted":
            self.state = NegotiationState.ACCEPTED
            return AgentResult(self.state, "Seller accepted the offer. User approval is required to close.")
        if response.response_type == "declined":
            self.state = NegotiationState.DECLINED
            return AgentResult(self.state, response.message)
        if response.response_type != "countered" or response.price is None:
            raise ValueError(f"Unsupported seller response: {response.response_type}")

        assessment = evaluate_deal(
            response.price,
            self.comparable_listings,
            self.budget_ceiling,
            quality_score=self.listing.quality_score,
        )
        self._last_assessment = assessment

        if self.decision_model is not None:
            return self._process_llm_decision(response, assessment)

        if response.price > self.budget_ceiling:
            self.state = NegotiationState.USER_INPUT_REQUIRED
            message = (
                f"Seller countered at ${response.price:.2f}, above your ${self.budget_ceiling:.2f} ceiling. "
                f"Market median is ${assessment.market_median:.2f}; this is a {assessment.recommendation} "
                f"with deal score {assessment.deal_score}/100. "
                "You may accept this counteroffer or increase the budget ceiling."
            )
            return AgentResult(self.state, message, assessment)

        if self._offer_count() >= self.max_offers:
            self.state = NegotiationState.USER_INPUT_REQUIRED
            return AgentResult(
                self.state,
                "The seller countered within budget, but the offer limit has been reached. User decision required.",
                assessment,
            )

        self.state = NegotiationState.OFFER_SENT
        next_offer = self._next_offer()
        return self._send_offer(next_offer, f"Counteroffer is within budget; advancing toward target price. {assessment.recommendation}.")

    def _process_llm_decision(self, response: SellerResponse, assessment: DealAssessment) -> AgentResult:
        """Ask the LLM for a proposal, then enforce policies in ordinary code."""

        minimum_offer = self.listing.price * 0.60
        try:
            decision = self.decision_model.decide(
                listing=self.listing,
                market_summary=self.market_summary,
                assessment=assessment,
                history=list(self.history),
                target_price=self.target_price,
                budget_ceiling=self.budget_ceiling,
                minimum_offer=minimum_offer,
                offers_sent=self._offer_count(),
                max_offers=self.max_offers,
            )
        except RuntimeError as error:
            self.history.append(NegotiationEvent("buyer_agent", "llm_error", str(error)))
            if response.price > self.budget_ceiling:
                self.state = NegotiationState.USER_INPUT_REQUIRED
                return AgentResult(
                    self.state,
                    f"The buyer model was unavailable and the seller countered above the ${self.budget_ceiling:.2f} ceiling. User decision required.",
                    assessment,
                )
            decision = None

        if decision is None:
            self.state = NegotiationState.OFFER_SENT
            return self._send_offer(
                self._next_offer(),
                f"LLM unavailable; deterministic fallback toward target price. {assessment.recommendation}.",
            )

        self.history.append(
            NegotiationEvent(
                "buyer_agent",
                "llm_decision",
                decision.message,
                decision.offer_price,
                {"action": decision.action, "reason": decision.reason},
            )
        )

        # The model cannot bypass the user ceiling, regardless of its output.
        if response.price > self.budget_ceiling or decision.action == "ask_user":
            self.state = NegotiationState.USER_INPUT_REQUIRED
            return AgentResult(
                self.state,
                f"{decision.message} Seller countered at ${response.price:.2f}; your ceiling is ${self.budget_ceiling:.2f}. User decision required.",
                assessment,
            )
        if decision.action == "accept_counter":
            self.state = NegotiationState.ACCEPTED
            return AgentResult(self.state, decision.message or "Buyer model recommends accepting the counteroffer.", assessment)
        if decision.action == "decline":
            self.state = NegotiationState.DECLINED
            return AgentResult(self.state, decision.message or "Buyer model recommends declining the counteroffer.", assessment)
        if decision.action != "send_offer" or decision.offer_price is None:
            self.state = NegotiationState.USER_INPUT_REQUIRED
            return AgentResult(self.state, "Buyer model returned no safe executable action. User decision required.", assessment)
        if decision.offer_price < minimum_offer or decision.offer_price > self.budget_ceiling:
            self.state = NegotiationState.USER_INPUT_REQUIRED
            return AgentResult(self.state, "Buyer model proposed an offer outside the allowed range. User decision required.", assessment)
        if self._offer_count() >= self.max_offers:
            self.state = NegotiationState.USER_INPUT_REQUIRED
            return AgentResult(self.state, "Offer limit reached. User decision required.", assessment)
        self.state = NegotiationState.OFFER_SENT
        return self._send_offer(decision.offer_price, decision.message or decision.reason)

    def _next_offer(self) -> float:
        offers = self._offer_count()
        if offers >= self.max_offers:
            return self.target_price
        if offers == 1:
            return round((max(self.listing.price * 0.60, self.target_price * 0.90) + self.target_price) / 2, 2)
        return self.target_price

    def accept_counter(self) -> AgentResult:
        if self.state != NegotiationState.USER_INPUT_REQUIRED:
            raise RuntimeError("There is no pending user decision")
        counter = next((event.price for event in reversed(self.history) if event.event_type == "countered"), None)
        if counter is None:
            raise RuntimeError("No counteroffer is awaiting approval")
        self.history.append(NegotiationEvent("user", "accept_counter", "User accepted the seller counteroffer.", counter))
        self.state = NegotiationState.ACCEPTED
        return AgentResult(self.state, f"Counteroffer of ${counter:.2f} accepted. Ready to close.", self._last_assessment)

    def increase_budget(self, new_ceiling: float) -> AgentResult:
        if self.state != NegotiationState.USER_INPUT_REQUIRED:
            raise RuntimeError("There is no pending budget decision")
        if new_ceiling <= self.budget_ceiling:
            raise ValueError("New ceiling must be greater than the current ceiling")
        counter = next((event.price for event in reversed(self.history) if event.event_type == "countered"), None)
        if counter is None or counter > new_ceiling:
            raise ValueError("New ceiling must cover the pending counteroffer")
        self.budget_ceiling = new_ceiling
        self.history.append(NegotiationEvent("user", "budget_increased", f"User increased ceiling to ${new_ceiling:.2f}.", new_ceiling))
        self.history.append(NegotiationEvent("user", "accept_counter", "User authorized acceptance after increasing the ceiling.", counter))
        self.state = NegotiationState.ACCEPTED
        return AgentResult(self.state, f"Budget updated to ${new_ceiling:.2f}; counteroffer of ${counter:.2f} accepted.", self._last_assessment)

    def decline_counter(self) -> AgentResult:
        """Decline a pending seller counteroffer after user escalation."""

        if self.state != NegotiationState.USER_INPUT_REQUIRED:
            raise RuntimeError("There is no pending user decision")
        self.history.append(NegotiationEvent("user", "decline_counter", "User declined the seller counteroffer."))
        self.state = NegotiationState.DECLINED
        return AgentResult(self.state, "Seller counteroffer declined.", self._last_assessment)

    def close(self) -> AgentResult:
        if self.state != NegotiationState.ACCEPTED:
            raise RuntimeError("Only an accepted negotiation can be closed")
        self.history.append(NegotiationEvent("buyer_agent", "closed", "Negotiation closed; no real purchase was made."))
        self.state = NegotiationState.CLOSED
        return AgentResult(self.state, "Negotiation closed in simulation.", self._last_assessment)

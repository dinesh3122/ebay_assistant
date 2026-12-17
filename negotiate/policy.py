"""Deterministic permission and offer-boundary policy."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from .state import AuthorizedAction, CENT, Money, NegotiationContext, OfferKind


class DecisionAction(str, Enum):
    CONTINUE = "continue"
    ASK_USER = "ask_user"
    ACCEPT = "accept"
    STOP = "stop"


@dataclass(frozen=True)
class PolicyDecision:
    action: DecisionAction
    reason_code: str
    rationale: str
    highest_permitted_item_offer: Money | None = None
    waiting_for_seller: bool = False
    recalculate_strategy: bool = False
    evidence: tuple[str, ...] = ()


class DeterministicNegotiationPolicy:
    """Choose an allowed action without consulting a language model."""

    def __init__(self, concession_slowdown_ratio: Decimal = Decimal("0.50")) -> None:
        if not Decimal("0") < concession_slowdown_ratio < Decimal("1"):
            raise ValueError("concession_slowdown_ratio must be between zero and one")
        self.concession_slowdown_ratio = concession_slowdown_ratio

    def evaluate(self, state: NegotiationContext) -> PolicyDecision:
        if AuthorizedAction.SEND_SIMULATED_OFFERS not in state.approved_actions:
            return PolicyDecision(
                DecisionAction.ASK_USER,
                "target_confirmation_required",
                "Confirm the all-in target before starting the local simulation.",
            )

        if state.listing.availability.value != "available":
            return PolicyDecision(
                DecisionAction.STOP,
                "listing_unavailable",
                "Listing availability is not confirmed; remove it from active results.",
                evidence=(f"availability:{state.listing.availability.value}",),
            )

        if state.waiting_for_seller:
            return PolicyDecision(
                DecisionAction.CONTINUE,
                "waiting_for_seller",
                "The buyer offer is pending; wait for the seller's response.",
                waiting_for_seller=True,
            )

        seller_event = state.latest_seller_event
        if seller_event is not None and seller_event.kind is OfferKind.DECLINED:
            return PolicyDecision(
                DecisionAction.STOP,
                "seller_declined",
                "The seller declined the latest buyer offer.",
                evidence=((f"offer:{seller_event.offer_id}",) if seller_event.offer_id else ()),
            )

        if seller_event is not None and seller_event.kind in {OfferKind.COUNTER, OfferKind.ACCEPTED}:
            total = seller_event.total_price or state.total_for_item_price(seller_event.item_price)
            comparison_price = total or seller_event.item_price
            if comparison_price.currency != state.target_total.currency:
                return PolicyDecision(
                    DecisionAction.ASK_USER,
                    "currency_mismatch",
                    "The seller's price uses a different currency from the target.",
                )
            if seller_event.kind is OfferKind.ACCEPTED:
                if comparison_price.amount < state.target_total.amount:
                    if total is None:
                        return PolicyDecision(
                            DecisionAction.ACCEPT,
                            "seller_accepted_below_item_price_target",
                            "The seller accepted an item price below target; the all-in total is unavailable.",
                        )
                    return PolicyDecision(
                        DecisionAction.ACCEPT,
                        "seller_accepted_buyer_offer_under_target",
                        "The seller accepted a buyer offer whose all-in total is below target.",
                    )
                return PolicyDecision(
                    DecisionAction.STOP,
                    "seller_accepted_outside_target" if total is not None else "seller_accepted_outside_item_price_target",
                    "The seller accepted an offer that does not satisfy the all-in target."
                    if total is not None
                    else "The seller accepted an item price at or above target; the all-in total is unavailable.",
                )
            if comparison_price.amount < state.target_total.amount:
                if AuthorizedAction.ACCEPT_COUNTER_BELOW_TARGET not in state.approved_actions:
                    return PolicyDecision(
                        DecisionAction.ASK_USER,
                        "acceptance_authority_required",
                        "The seller's counter is below target, but acceptance was not authorized.",
                        evidence=((f"offer:{seller_event.offer_id}",) if seller_event.offer_id else ()),
                    )
                return PolicyDecision(
                    DecisionAction.ACCEPT,
                    "seller_counter_under_target" if total is not None else "seller_counter_under_item_price_target",
                    "The seller's all-in counter is strictly below target."
                    if total is not None
                    else "The seller's item price is strictly below target; the all-in total is unavailable.",
                    evidence=((f"offer:{seller_event.offer_id}",) if seller_event.offer_id else ()),
                )

        if state.offers_remaining == 0:
            return PolicyDecision(
                DecisionAction.STOP,
                "offer_limit_reached",
                "The five-buyer-offer limit has been reached.",
            )

        target_item_limit = state.target_item_price_limit
        if target_item_limit is None:
            return PolicyDecision(
                DecisionAction.STOP,
                "no_positive_offer_under_target",
                "The target leaves no positive item offer below the known costs or item-price fallback.",
            )

        current_seller_price = state.current_seller_item_price
        if current_seller_price.currency != target_item_limit.currency:
            return PolicyDecision(
                DecisionAction.ASK_USER,
                "currency_mismatch",
                "The current seller price uses a different currency from the target.",
            )
        below_seller_price = current_seller_price.amount - CENT
        permitted_amount = min(target_item_limit.amount, below_seller_price)
        if permitted_amount <= 0:
            return PolicyDecision(
                DecisionAction.STOP,
                "no_positive_offer_below_seller_price",
                "No positive buyer offer remains below both the target and current seller price.",
            )

        return PolicyDecision(
            DecisionAction.CONTINUE,
            "permitted_offer_available",
            "A buyer offer remains below the target and the current seller price.",
            highest_permitted_item_offer=Money(permitted_amount, target_item_limit.currency),
            recalculate_strategy=(
                state.repeated_seller_counter_price
                or state.seller_concessions_materially_slowed(self.concession_slowdown_ratio)
            ),
            evidence=(
                f"target_total:{state.target_total.amount:.2f}",
                f"seller_item_price:{current_seller_price.amount:.2f}",
            ),
        )

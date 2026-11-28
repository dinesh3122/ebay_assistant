"""Run a mocked or interactive negotiation."""

import argparse

from .agent import NegotiationAgent
from .llm import OpenAIBuyerModel
from .mock_data import get_mock_listings
from .seller import InteractiveSellerModel, MockSellerModel


def _build_agent(seller_mode: str, buyer_mode: str) -> NegotiationAgent:
    listings = get_mock_listings()
    target = listings[8]
    comparables = [listing for listing in listings if listing.item_id != target.item_id]
    seller_model = (
        InteractiveSellerModel()
        if seller_mode == "human"
        else MockSellerModel(reservation_price=142.00)
    )
    decision_model = OpenAIBuyerModel() if buyer_mode == "llm" else None
    return NegotiationAgent(
        listing=target,
        comparable_listings=comparables,
        target_price=130.00,
        budget_ceiling=135.00,
        seller_model=seller_model,
        decision_model=decision_model,
    )


def _print_history(agent: NegotiationAgent) -> None:
    print("\nNegotiation history:")
    for event in agent.history:
        price = f" ${event.price:.2f}" if event.price is not None else ""
        print(f"- {event.actor}: {event.event_type}{price} — {event.message}")


def _run_human_seller_session(agent: NegotiationAgent) -> None:
    """Let the terminal user play the seller and, when needed, the buyer."""

    result = agent.approve_and_start()
    while True:
        print(f"\n[{result.state.value}] {result.message}")
        if result.state.value == "user_input_required":
            print("\nBuyer approval required because the seller countered outside the ceiling.")
            action = input("Buyer action [a]ccept, [i]ncrease ceiling, [d]ecline: ").strip().lower()
            if action in {"a", "accept"}:
                result = agent.accept_counter()
            elif action in {"i", "increase"}:
                while True:
                    try:
                        ceiling = float(input("New buyer budget ceiling: ").strip())
                        result = agent.increase_budget(ceiling)
                        break
                    except (ValueError, RuntimeError) as error:
                        print(f"Cannot update budget: {error}")
            elif action in {"d", "decline"}:
                result = agent.decline_counter()
            else:
                print("Choose a, i, or d.")
                continue
        elif result.state.value == "accepted":
            if input("Buyer: close this simulated deal? [y/N] ").strip().lower() == "y":
                result = agent.close()
            else:
                print("Deal remains accepted but open in the simulation.")
                break
        else:
            break

    _print_history(agent)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the eBay negotiation agent demo")
    parser.add_argument(
        "--seller",
        choices=("mock", "human"),
        default="mock",
        help="Use the scripted seller or let the terminal user respond as seller",
    )
    parser.add_argument(
        "--buyer",
        choices=("rules", "llm"),
        default="rules",
        help="Use deterministic buyer rules or an OpenAI buyer decision model",
    )
    args = parser.parse_args()
    agent = _build_agent(args.seller, args.buyer)
    summary = agent.market_summary
    print(f"Comparable listings: {summary.sample_size}")
    print(f"Market median: ${summary.median_price:.2f}")
    print(f"Target listing: ${agent.listing.total_price:.2f}")

    if args.seller == "human":
        _run_human_seller_session(agent)
        return

    result = agent.approve_and_start()
    print(f"\n[{result.state.value}] {result.message}")
    if result.state.value == "user_input_required":
        print("\nSimulated user action: increase ceiling to $145.00")
        result = agent.increase_budget(145.00)
        print(f"[{result.state.value}] {result.message}")
        result = agent.close()
        print(f"[{result.state.value}] {result.message}")
    _print_history(agent)


if __name__ == "__main__":
    main()

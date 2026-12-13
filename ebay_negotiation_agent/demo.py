"""Run the tool-calling negotiation agent against a mock or human seller."""

from __future__ import annotations

import argparse

from .shared.mock_data import get_mock_listings
from .negotiate.seller import InteractiveSellerModel, MockSellerModel
from .negotiate.agent import ToolCallingNegotiationAgent


def build_agent(seller_mode: str) -> ToolCallingNegotiationAgent:
    listings = get_mock_listings()
    target = listings[8]
    seller = InteractiveSellerModel() if seller_mode == "human" else MockSellerModel(reservation_price=142.00)
    return ToolCallingNegotiationAgent(
        listing=target,
        comparable_listings=[item for item in listings if item.item_id != target.item_id],
        target_price=130.00,
        budget_ceiling=135.00,
        seller_model=seller,
    )


def print_history(agent: ToolCallingNegotiationAgent) -> None:
    print("\nNegotiation history:")
    for event in agent.history:
        price = f" ${event.price:.2f}" if event.price is not None else ""
        print(f"- {event.actor}: {event.event_type}{price} — {event.message}")


def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seller", choices=("mock", "human"), default="human")
    args = parser.parse_args()
    agent = build_agent(args.seller)
    summary = agent.market_summary
    print(f"Comparable listings: {summary.sample_size}")
    print(f"Market median: ${summary.median_price:.2f}")
    print(f"Target listing: ${agent.listing.total_price:.2f}")
    input("Press Enter to approve the negotiation: ")

    try:
        result = agent.start(user_approved=True)
        while result.awaiting_user:
            print(f"\n[{result.state.value}] {result.message}")
            response = input("Buyer guidance (or 'increase <amount>', or 'stop'): ").strip()
            if response.lower().startswith("increase "):
                agent.increase_budget(float(response.split(maxsplit=1)[1]))
                response = f"The user explicitly increased the budget ceiling to ${agent.budget_ceiling:.2f}. Continue negotiating."
            if response.lower() == "stop":
                print("Negotiation stopped by user.")
                break
            result = agent.resume_user(response)
        print(f"\n[{result.state.value}] {result.message}")
    except RuntimeError as error:
        print(f"Agent could not run: {error}")
    print_history(agent)


if __name__ == "__main__":
    run()

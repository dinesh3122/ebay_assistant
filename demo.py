"""Run a complete mocked negotiation."""

from .agent import NegotiationAgent
from .mock_data import get_mock_listings
from .seller import MockSellerModel


def main() -> None:
    listings = get_mock_listings()
    target = listings[8]
    comparables = [listing for listing in listings if listing.item_id != target.item_id]
    agent = NegotiationAgent(
        listing=target,
        comparable_listings=comparables,
        target_price=130.00,
        budget_ceiling=135.00,
        seller_model=MockSellerModel(reservation_price=142.00),
    )

    summary = agent.market_summary
    print(f"Comparable listings: {summary.sample_size}")
    print(f"Market median: ${summary.median_price:.2f}")
    print(f"Target listing: ${target.total_price:.2f}")
    result = agent.approve_and_start()
    print(f"\n[{result.state.value}] {result.message}")
    if result.state.value == "user_input_required":
        print("\nSimulated user action: increase ceiling to $145.00")
        result = agent.increase_budget(145.00)
        print(f"[{result.state.value}] {result.message}")
        result = agent.close()
        print(f"[{result.state.value}] {result.message}")

    print("\nNegotiation history:")
    for event in agent.history:
        price = f" ${event.price:.2f}" if event.price is not None else ""
        print(f"- {event.actor}: {event.event_type}{price} — {event.message}")


if __name__ == "__main__":
    main()

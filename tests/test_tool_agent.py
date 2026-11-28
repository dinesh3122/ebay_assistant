import json
import unittest

from ebay_negotiation_agent.mock_data import get_mock_listings
from ebay_negotiation_agent.models import NegotiationState
from ebay_negotiation_agent.seller import MockSellerModel
from ebay_negotiation_agent.tool_agent import ToolCallingNegotiationAgent


class FakeCall:
    def __init__(self, name, arguments, call_id):
        self.type = "function_call"
        self.name = name
        self.arguments = json.dumps(arguments)
        self.call_id = call_id


class FakeResponse:
    def __init__(self, output, output_text=""):
        self.output = output
        self.output_text = output_text


class FakeResponses:
    def __init__(self):
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return FakeResponse([FakeCall("get_negotiation_state", {}, "call-1")])
        if self.calls == 2:
            return FakeResponse([FakeCall("refresh_market_snapshot", {}, "call-2")])
        return FakeResponse([], "Strategy inspection complete.")


class FakeClient:
    def __init__(self):
        self.responses = FakeResponses()


class ToolAgentTests(unittest.TestCase):
    def setUp(self):
        listings = get_mock_listings()
        self.target = listings[8]
        self.comparables = [item for item in listings if item.item_id != self.target.item_id]

    def make_agent(self, client=None):
        return ToolCallingNegotiationAgent(
            self.target,
            self.comparables,
            target_price=130.0,
            budget_ceiling=135.0,
            seller_model=MockSellerModel(reservation_price=142.0),
            client=client,
        )

    def test_tool_calling_loop_executes_function_calls(self):
        client = FakeClient()
        agent = self.make_agent(client)
        result = agent.start(user_approved=True)
        self.assertEqual(result.state, NegotiationState.OFFER_SENT)
        self.assertEqual(result.message, "Strategy inspection complete.")
        self.assertEqual(client.responses.calls, 3)

    def test_counter_above_ceiling_stays_active(self):
        agent = self.make_agent()
        result = agent.execute_tool("send_offer", {"price": 117.0, "message": "Opening offer."})
        self.assertTrue(result["ok"])
        self.assertTrue(result["seller_counter_is_above_ceiling"])
        self.assertEqual(agent.state, NegotiationState.OFFER_SENT)
        accept_result = agent.execute_tool("accept_counteroffer", {})
        self.assertFalse(accept_result["ok"])
        self.assertEqual(agent.state, NegotiationState.OFFER_SENT)

    def test_buyer_offer_above_ceiling_is_blocked_without_ending_negotiation(self):
        agent = self.make_agent()
        result = agent.execute_tool("send_offer", {"price": 140.0, "message": "Trying a higher offer."})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "buyer_offer_above_ceiling")
        self.assertEqual(agent.state, NegotiationState.AWAITING_APPROVAL)

    def test_market_refresh_includes_observed_seller_price(self):
        agent = self.make_agent()
        agent.execute_tool("send_offer", {"price": 117.0, "message": "Opening offer."})
        snapshot = agent.execute_tool("refresh_market_snapshot", {})
        self.assertEqual(snapshot["observed_seller_prices"], [142])
        self.assertEqual(snapshot["comparable_count"], 19)


if __name__ == "__main__":
    unittest.main()

import unittest

from ebay_negotiation_agent.agent import NegotiationAgent
from ebay_negotiation_agent.market import evaluate_deal, summarize_market
from ebay_negotiation_agent.llm import BuyerDecision
from ebay_negotiation_agent.mock_data import get_mock_listings
from ebay_negotiation_agent.models import NegotiationState
from ebay_negotiation_agent.seller import InteractiveSellerModel, MockSellerModel


class NegotiationAgentTests(unittest.TestCase):
    def setUp(self):
        self.listings = get_mock_listings()
        self.target = self.listings[8]

    def make_agent(self, ceiling=135.0):
        return NegotiationAgent(
            self.target,
            [item for item in self.listings if item.item_id != self.target.item_id],
            target_price=130.0,
            budget_ceiling=ceiling,
            seller_model=MockSellerModel(reservation_price=142.0),
        )

    def test_market_summary_uses_all_19_comparables(self):
        summary = summarize_market(self.listings)
        self.assertEqual(summary.sample_size, 20)
        self.assertGreater(summary.median_price, 100)
        self.assertLess(summary.median_price, 200)

    def test_deal_evaluator_is_shared_domain_logic(self):
        assessment = evaluate_deal(130.0, self.listings, 135.0)
        self.assertEqual(assessment.budget_status, "WITHIN_BUDGET")
        self.assertEqual(assessment.quality_score, 100)
        self.assertEqual(assessment.deal_score, assessment.price_score)
        self.assertGreaterEqual(assessment.deal_score, 0)
        self.assertLessEqual(assessment.deal_score, 100)

    def test_quality_score_reduces_final_deal_score(self):
        clean = evaluate_deal(130.0, self.listings, 135.0, quality_score=100)
        risky = evaluate_deal(130.0, self.listings, 135.0, quality_score=60)
        self.assertLess(risky.deal_score, clean.deal_score)

    def test_out_of_range_counter_escalates_to_user(self):
        agent = self.make_agent()
        result = agent.approve_and_start()
        self.assertEqual(result.state, NegotiationState.USER_INPUT_REQUIRED)
        self.assertIn("above your $135.00 ceiling", result.message)
        self.assertIsNotNone(result.assessment)

    def test_user_can_raise_ceiling_and_close(self):
        agent = self.make_agent()
        agent.approve_and_start()
        result = agent.increase_budget(145.0)
        self.assertEqual(result.state, NegotiationState.ACCEPTED)
        result = agent.close()
        self.assertEqual(result.state, NegotiationState.CLOSED)
        self.assertTrue(any(event.event_type == "closed" for event in agent.history))

    def test_agent_never_sends_offer_below_sixty_percent(self):
        agent = self.make_agent()
        agent.approve_and_start()
        sent = [event.price for event in agent.history if event.event_type == "offer_sent"]
        self.assertTrue(all(price >= self.target.price * 0.60 for price in sent))

    def test_interactive_seller_can_counter(self):
        answers = iter(["c", "141.50", "I can meet you at this price."])
        seller = InteractiveSellerModel(input_fn=lambda _: next(answers), output_fn=lambda _: None)
        response = seller.respond(self.target, 117.0, [])
        self.assertEqual(response.response_type, "countered")
        self.assertEqual(response.price, 141.50)

    def test_user_can_decline_out_of_range_counter(self):
        agent = self.make_agent()
        agent.approve_and_start()
        result = agent.decline_counter()
        self.assertEqual(result.state, NegotiationState.DECLINED)

    def test_llm_decision_is_recorded_and_validated(self):
        class FakeBuyerModel:
            def decide(self, **kwargs):
                return BuyerDecision(
                    action="send_offer",
                    offer_price=125.0,
                    message="Continue toward the target price.",
                    reason="The offer remains below the market median.",
                )

        agent = NegotiationAgent(
            self.target,
            [item for item in self.listings if item.item_id != self.target.item_id],
            target_price=130.0,
            budget_ceiling=135.0,
            seller_model=MockSellerModel(reservation_price=129.0),
            decision_model=FakeBuyerModel(),
        )
        result = agent.approve_and_start()
        self.assertIn(result.state, {NegotiationState.ACCEPTED, NegotiationState.USER_INPUT_REQUIRED})
        self.assertTrue(any(event.event_type == "llm_decision" for event in agent.history))


if __name__ == "__main__":
    unittest.main()

import asyncio
import json
import threading
from types import SimpleNamespace

from ebay_negotiation_agent.negotiate.seller import SellerResponse
from ebay_negotiation_agent.negotiate.state import ListingAvailability
from ebay_negotiation_agent.negotiate.tools import NegotiationToolContext, NegotiationToolbox, _ask_user_guardrail
from tests.negotiate.agent_test_helpers import ScriptedSeller, make_context


def build_toolbox(
    *,
    seller_responses=(),
    availability=lambda listing: listing.availability,
    delay=None,
    turn_delay_seconds=0,
):
    state, offer_api, seller = make_context()
    scripted = ScriptedSeller(list(seller_responses))
    offer_api.seller_model = scripted
    toolbox = NegotiationToolbox(
        NegotiationToolContext(
            state=state,
            offer_api=offer_api,
            availability_check=availability,
            delay=delay or (lambda _seconds: asyncio.sleep(0)),
            turn_delay_seconds=turn_delay_seconds,
        )
    )
    return toolbox, offer_api, scripted


def test_market_inspection_returns_report_evidence_and_separates_claims_from_facts():
    toolbox, _, _ = build_toolbox()

    result = asyncio.run(toolbox.inspect_market())

    assert result["reviewed"] is True
    assert result["seller_claims_unverified"] == ["seller says condition is excellent"]
    assert result["observed_facts"] == ["asking price is $120.00"]
    assert result["comparable_evidence"] == ["similar-jacket-1", "similar-jacket-2"]


def test_offer_is_blocked_until_market_is_reviewed_and_does_not_touch_mock_api():
    toolbox, offer_api, _ = build_toolbox(seller_responses=[SellerResponse("countered", "I can do 110.", 110)])

    result = asyncio.run(toolbox.submit_offer(50, "An opening offer."))

    assert result["allowed"] is False
    assert result["reason_code"] == "market_review_required"
    assert offer_api.latest_offer is None


def test_offer_rechecks_availability_immediately_before_submitting():
    toolbox, offer_api, scripted = build_toolbox(
        seller_responses=[SellerResponse("countered", "I can do 110.", 110)],
        availability=lambda _listing: ListingAvailability.UNAVAILABLE,
    )
    asyncio.run(toolbox.inspect_market())

    result = asyncio.run(toolbox.submit_offer(50, "An opening offer."))

    assert result["terminal"] is True
    assert result["reason_code"] == "listing_unavailable"
    assert offer_api.latest_offer is None
    assert scripted.calls == []


def test_stop_during_availability_check_prevents_offer_side_effect():
    check_started = threading.Event()
    release_check = threading.Event()

    def availability(_listing):
        check_started.set()
        assert release_check.wait(timeout=5)
        return ListingAvailability.AVAILABLE

    toolbox, offer_api, scripted = build_toolbox(
        seller_responses=[SellerResponse("countered", "I can do 110.", 110)],
        availability=availability,
    )
    asyncio.run(toolbox.inspect_market())
    result_box = {}

    def submit():
        result_box["result"] = asyncio.run(toolbox.submit_offer(50, "An opening offer."))

    worker = threading.Thread(target=submit)
    worker.start()
    try:
        assert check_started.wait(timeout=5)
        with toolbox.context._control_lock:
            toolbox.context.stop_requested = True
            toolbox.context.status = "stopped"
            toolbox.context.message = "You stopped the local simulation. No purchase was made."
            toolbox.context.decision_action = "stop"
            toolbox.context.decision_reason_code = "user_stopped"
            toolbox.context.decision_rationale = toolbox.context.message
    finally:
        release_check.set()
        worker.join(timeout=5)

    assert not worker.is_alive()
    assert result_box["result"]["terminal"] is True
    assert toolbox.context.state.buyer_offers_sent == 0
    assert offer_api.latest_offer is None
    assert scripted.calls == []


def test_stop_wins_over_a_user_pause_waiting_for_the_control_lock():
    toolbox, _, _ = build_toolbox()
    context = toolbox.context

    class StopBeforePauseLock:
        def __enter__(self):
            context.stop_requested = True
            context.status = "stopped"
            context.message = "You stopped the local simulation. No purchase was made."
            return self

        def __exit__(self, *_args):
            return False

    context._control_lock = StopBeforePauseLock()
    arguments = {
        "reason": "ambiguous_seller_message",
        "recommendation": "Choose how to proceed.",
        "proposed_price": None,
        "choices": ["continue", "stop"],
    }
    data = SimpleNamespace(
        context=SimpleNamespace(context=context, tool_arguments=json.dumps(arguments))
    )

    _ask_user_guardrail(data)

    assert context.status == "stopped"
    assert context.pending_question is None


def test_below_target_counter_is_automatically_accepted_and_marks_run_terminal():
    toolbox, offer_api, _ = build_toolbox(
        seller_responses=[SellerResponse("countered", "I can do 70.", 70)]
    )
    asyncio.run(toolbox.inspect_market())

    result = asyncio.run(toolbox.submit_offer(50, "An opening offer."))

    assert result["terminal"] is True
    assert result["decision_action"] == "accept"
    assert result["accepted_counter"] is True
    assert offer_api.latest_offer["status"] == "ACCEPTED"
    assert toolbox.context.state.buyer_offers_sent == 1


def test_repeated_seller_counter_forces_strategy_review_and_delay_is_injected_between_offers():
    sleeps = []
    toolbox, offer_api, _ = build_toolbox(
        seller_responses=[
            SellerResponse("countered", "I can do 110.", 110),
            SellerResponse("countered", "I can still do 110.", 110),
        ],
        delay=lambda seconds: (sleeps.append(seconds), asyncio.sleep(0))[1],
        turn_delay_seconds=10,
    )
    asyncio.run(toolbox.inspect_market())

    first = asyncio.run(toolbox.submit_offer(50, "Opening offer."))
    second = asyncio.run(toolbox.submit_offer(60, "A considered increase."))
    third = asyncio.run(toolbox.submit_offer(65, "Must wait for review."))

    assert first["terminal"] is False
    assert second["replan_required"] is True
    assert third["reason_code"] == "strategy_replan_required"
    assert toolbox.context.market_reviewed is False
    assert toolbox.context.state.buyer_offers_sent == 2
    assert len(offer_api.simulation_events) == 2
    assert sleeps == [10]

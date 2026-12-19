from __future__ import annotations

import asyncio

from ebay_negotiation_agent.negotiate.agent import NegotiationAgentService
from ebay_negotiation_agent.negotiate.seller import SellerResponse
from ebay_negotiation_agent.negotiate.tools import NegotiationToolContext
from tests.negotiate.agent_test_helpers import ScriptedModel, ScriptedSeller, make_context


def make_tool_context(seller_responses=(), *, delay=None):
    state, offer_api, _ = make_context()
    scripted = ScriptedSeller(list(seller_responses))
    offer_api.seller_model = scripted
    context = NegotiationToolContext(
        state=state,
        offer_api=offer_api,
        availability_check=lambda listing: listing.availability,
        delay=delay or (lambda _seconds: asyncio.sleep(0)),
        turn_delay_seconds=0,
    )
    return context, offer_api, scripted


def run(model, context, *, max_turns=12):
    return asyncio.run(NegotiationAgentService(model=model, max_turns=max_turns).run(context))


def test_sdk_agent_inspects_market_then_submits_and_chooses_next_action():
    model = ScriptedModel([
        ("inspect_market", {}),
        ("submit_offer", {"amount": 50, "message": "Would you consider this offer?"}),
        ("finish_negotiation", {"reason": "The seller has not moved enough to justify another offer."}),
        None,
    ])
    context, offer_api, seller = make_tool_context([
        SellerResponse("countered", "I can do 115.", 115),
    ])

    result = run(model, context)

    assert result.status == "stopped"
    assert context.market_reviewed is True
    assert context.state.buyer_offers_sent == 1
    assert [event.actor for event in context.state.offer_history] == ["buyer", "seller"]
    assert seller.calls == [50]
    assert offer_api.latest_offer["offerCreatorRole"] == "SELLER"


def test_sdk_agent_cannot_offer_before_market_review():
    model = ScriptedModel([
        ("submit_offer", {"amount": 50, "message": "Offer before research."}),
        ("finish_negotiation", {"reason": "No action taken."}),
        None,
    ])
    context, offer_api, seller = make_tool_context([
        SellerResponse("countered", "I can do 115.", 115),
    ])

    result = run(model, context)

    assert result.status == "stopped"
    assert context.state.buyer_offers_sent == 0
    assert offer_api.latest_offer is None
    assert seller.calls == []


def test_sdk_agent_auto_accepts_below_target_counter_before_model_gets_control_again():
    model = ScriptedModel([
        ("inspect_market", {}),
        ("submit_offer", {"amount": 50, "message": "Opening offer."}),
        ("finish_negotiation", {"reason": "Should not run."}),
    ])
    context, offer_api, _ = make_tool_context([
        SellerResponse("countered", "I can do 70.", 70),
    ])

    result = run(model, context)

    assert result.status == "completed"
    assert result.decision_action == "accept"
    assert offer_api.latest_offer["status"] == "ACCEPTED"
    assert model.calls == 2


def test_ask_user_tool_tripwire_halts_the_sdk_run_before_any_later_offer():
    model = ScriptedModel([
        ("inspect_market", {}),
        ("ask_user", {
            "reason": "seller_progress_slowed",
            "recommendation": "The seller has repeated the same counter. Continue or stop?",
            "proposed_price": None,
            "choices": ["continue", "stop"],
        }),
        ("submit_offer", {"amount": 60, "message": "This must not run."}),
    ])
    context, offer_api, seller = make_tool_context()

    result = run(model, context)

    assert result.status == "awaiting_user"
    assert context.pending_question["reason"] == "seller_progress_slowed"
    assert model.calls == 2
    assert offer_api.latest_offer is None
    assert seller.calls == []


def test_sdk_model_error_fails_closed_without_sending_an_offer():
    model = ScriptedModel([RuntimeError("provider failure")])
    context, offer_api, _ = make_tool_context()

    result = run(model, context)

    assert result.status == "error"
    assert result.message == "The negotiation agent failed safely. No further offer was sent."
    assert offer_api.latest_offer is None


def test_sdk_max_turn_exhaustion_fails_closed():
    model = ScriptedModel([
        ("inspect_market", {}),
        ("inspect_market", {}),
        ("inspect_market", {}),
    ])
    context, offer_api, _ = make_tool_context()

    result = run(model, context, max_turns=1)

    assert result.status == "error"
    assert result.message == "The negotiation agent failed safely. No further offer was sent."
    assert offer_api.latest_offer is None


def test_missing_openai_key_reports_configuration_failure_without_sending_an_offer(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    context, offer_api, _ = make_tool_context()

    result = asyncio.run(NegotiationAgentService(model="gpt-4o-mini").run(context))

    assert result.status == "error"
    assert result.reason_code == "openai_key_missing"
    assert "OPENAI_API_KEY is not configured" in result.message
    assert offer_api.latest_offer is None


def test_fail_closed_treats_a_pending_user_stop_as_authoritative():
    context, _, _ = make_tool_context()
    context.status = "awaiting_user"
    context.stop_requested = True
    context.pending_question = {
        "reason": "agent_needs_user",
        "recommendation": "A question was pending when stop arrived.",
        "proposed_price": None,
        "choices": ["continue", "stop"],
    }

    result = NegotiationAgentService._fail_closed(context)

    assert result.status == "stopped"
    assert context.pending_question is None
    assert context.decision_reason_code == "user_stopped"

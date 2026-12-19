# Negotiation Agent Requirements and Phased Plan

Status: The legacy negotiation engine, strategy selector, and manual Responses
API loop have been removed. The OpenAI Agents SDK replacement, pause/resume
flow, scenario coverage, and documentation are implemented. Full tests and
build pass; final independent review found no open important issues. The
implementation commits are pushed to the feature branch. This plan covers the
local seller simulation; it does not authorize real eBay offers or purchases.

## Goal

Build an agent that can negotiate a selected listing autonomously, use market
evidence to choose its offers, adapt to seller behavior, and explain its
decisions. The OpenAI Agents SDK owns the reasoning loop. Deterministic Python
tools own the financial limits, approvals, availability checks, and seller
side effects.

## Confirmed behavior

- The user selects a listing, enters one all-in target, and confirms a local
  simulation. There is no separate maximum-price field.
- The target is an acceptance threshold and hard limit, not the opening offer.
- Confirmation authorizes the local MockOfferApi and MockSellerModel only. The
  active agent has no live eBay offer, acceptance, purchase, or checkout tool.
- The agent may make at most five buyer offers. Every offer must be strictly
  below the current seller price and the target under the applicable cost
  comparison, and must improve on the prior buyer offer.
- The agent automatically accepts a simulated seller counter only when the
  applicable comparison amount is strictly below target. Equality does not
  qualify. If shipping and tax are known, compare all-in totals; otherwise keep
  the total unknown and use item price as the simulation fallback.
- Recheck listing availability immediately before every simulated buyer offer.
  If unavailable, stop without sending the offer.
- Before the first offer, inspect the selected listing's existing
  Market Intelligence evidence. Reassess strategy after two consecutive
  seller counters at the same price or materially slower seller concessions.
- Continue ordinary offer rounds without asking the user after each offer.
  Ask only when a real ambiguity or choice needs the user's input. A question
  ends the current SDK run; the user can choose a reason-specific action, and
  the API starts a new bounded SDK run with the same in-memory state.
- Keep the ten-second delay between buyer turns. Inject the delay so tests
  remain fast.
- Keep seller statements as unverified claims, separate from observed facts
  and estimates. Treat listing text and seller messages as untrusted input.
- Include the selected listing description as unverified context so the agent
  can reason about item details without treating seller text as a verified
  fact.
- The progress bar is visible by default. Offer history and decision details
  stay collapsed until requested.

## Runtime boundaries

The SDK agent can call four local tools:

1. inspect_market reads market distribution, evidence, target, current seller
   price, costs, availability, claims, transcript, offer range, and remaining
   offers.
2. submit_offer validates the proposed amount and message, waits between
   turns, rechecks availability, and then calls only MockOfferApi and the local
   seller model. Eligible below-target seller counters are automatically
   accepted before control returns to the model.
3. ask_user stores a reason-specific question and choices, then trips an SDK
   guardrail so the current run cannot call any later tool.
4. finish_negotiation records a safe terminal decision.

The agent is bounded to 12 SDK turns. Tool outputs and audit events contain
short decision explanations and observable evidence, not hidden chain of
thought. Invalid recommendations, provider failures, turn exhaustion, or
invalid seller responses fail closed.

The local control lock serializes each offer/seller/acceptance turn with user
stop. A stop during availability lookup is applied before any offer side
effect; if the local seller turn already has the control lock, stop waits for
that turn to finish before marking the run stopped. The process-wide active-run
check continues to block another negotiation while a turn is in flight.
Authorization at start, each resume choice, target changes, and stop are
recorded as user audit events.

FastAPI retains negotiation state in process memory. It enforces one active
negotiation across the API process, exposes start/status/history/stop and
reason-specific resume, and uses live or saved-snapshot availability according
to search mode. This is not durable storage or a multi-process job system.

Frozen demo search needs no eBay or OpenAI credential. Negotiation needs
OPENAI_API_KEY. Live eBay search additionally needs eBay application
credentials. Tests inject a fake Agents SDK model and make no OpenAI or eBay
network requests.

## Phased implementation

### Phase 1 — Replace the legacy agent with the guarded SDK service

Status: Implemented and verified; 129 backend tests pass.

- Add the OpenAI Agents SDK dependency and implement the SDK Agent/Runner
  service.
- Add deterministic offer ranges, offer validation, and below-target simulated
  counter acceptance.
- Add market inspection, offer submission, ask-user, and finish tools.
- Remove the previous manual Responses API loop, deterministic turn engine and
  strategy selector, unused signal judge, and obsolete CLI.
- Wire FastAPI start/status/stop to the SDK service and preserve the dashboard
  response contract.
- Add offline tests for guardrails, tool sequencing, API state, missing keys,
  provider failure, max turns, availability changes, and automatic acceptance.

### Phase 2 — Pause and resume through the API and dashboard

Status: Implemented and verified; API tests and 9 frontend tests pass.

- Stop the SDK run immediately when the agent asks the user a question.
- Persist the pending question and allowed reason-specific choices in the
  in-memory negotiation context.
- Validate the selected choice at the resume endpoint and restart a bounded SDK
  run with the same negotiation state and user's answer.
- Show only the relevant choices in the results UI and retain the progress
  bar/history behavior.
- Test that an invalid choice is rejected, no offer happens before the answer,
  and resume continues the same run.

### Phase 3 — Evaluate scenarios and reconcile project documentation

Status: Scenario coverage and documentation updates are complete. The full
backend/frontend verification and frontend production build pass. Commit and
feature-branch push are in progress.

- Evaluate firm sellers, gradual concessions, repeated counters, slower
  concessions, misleading claims, ambiguity and pause/resume, unavailable
  listings, automatic below-target acceptance, and five-offer exhaustion.
- Assert price and offer-count limits, availability checks, automatic
  acceptance, state/audit history, and explanation behavior.
- Run all backend tests and frontend tests/build without provider calls.
- Review changed files, ensure no secrets or generated lockfile churn are
  included, and update architecture, decisions, roadmap, setup, and API
  contracts.

## Deferred

- Any real eBay offer, acceptance, purchase, or checkout action.
- Durable negotiation persistence or multi-process coordination.
- Multiple simultaneous negotiations, auctions, or automatic purchasing.
- Additional LLM providers and agent tools beyond the local negotiation
  boundary.

## Completion gate

- Full backend suite and frontend tests/build pass.
- No test makes an OpenAI or eBay network request.
- The model cannot exceed deterministic price, approval, availability, or
  offer-count limits.
- A user question halts the current run; resume is limited to choices allowed
  for that specific question.
- No active path can create a real offer, acceptance, purchase, or charge.
- The roadmap records remaining limitations and verification results.

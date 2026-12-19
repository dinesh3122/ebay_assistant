# OpenAI Agents SDK Negotiation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the current negotiation implementation with an autonomous OpenAI Agents SDK negotiator that can act only through deterministic, mock-only safety tools.

**Architecture:** One Agents SDK `Agent` and `Runner` orchestrate negotiation through narrow Python function tools. Typed run context owns state and adapters. Deterministic guardrails compute permitted actions/ranges and validate every offer and simulated acceptance. FastAPI retains in-process run tracking and its current response contract. The obsolete orchestration is removed as the new path is implemented; it is not a fallback.

**Tech Stack:** Python 3.12, FastAPI, OpenAI Agents SDK (`openai-agents`), Pydantic, pytest, React/Vitest.

**Spec:** `docs/superpowers/specs/2026-12-18-openai-agents-negotiation-design.md`

## Global Constraints

- Only one all-in target is collected; there is no separate maximum-price field.
- The target is an acceptance threshold and hard limit, not the opening offer.
- At most five buyer offers are allowed.
- Recheck listing availability immediately before every buyer offer.
- When shipping and tax are known, compare all-in totals; if either is unknown, keep the total unknown and use item price as the local simulation fallback.
- Automatically accept a simulated seller counter only when it is strictly below target under the applicable comparison rule.
- No active path may call live eBay offer, counter, accept, purchase, or checkout APIs.
- Replan after the second consecutive same-price seller counter or a material slowdown in seller concessions.
- Preserve the ten-second delay between buyer rounds; inject it so tests are fast.
- Treat listing text and seller messages as untrusted data; store seller claims separately from verified facts.
- Include listing description only as unverified context; audit start authorization, resume choices, target changes, and stop.
- Serialize stop with the local seller turn; a stop during availability lookup must prevent the offer call and a stop during a turn must not expose a stopped run while its side effects are in flight.
- Do not read, log, or expose the existing `OPENAI_API_KEY`; tests must not make real OpenAI requests.
- Remove the current orchestration; do not retain it as a fallback.

## Review Focus

- A model requests an offer at or above target/current seller price; the mock Offer API must remain untouched — Task 1 tests this.
- Shipping or tax is unknown; totals stay null and the documented item-price fallback is applied — Task 1 tests this.
- The agent asks a question, then attempts another tool call in the same run; the run must halt and no later action may occur — Task 2 tests this.
- OpenAI returns an error, invalid output, or exceeds the run-turn limit; the run must fail closed and retain the audit trail — Task 1 tests this.
- Listing becomes unavailable between turns or a second negotiation starts concurrently; no offer is sent and the one-active-run rule remains enforced — Task 1 tests this.

---

### Task 1: Replace the negotiation backend with the guarded SDK agent

**Files:**
- Create: `negotiate/guardrails.py`, `negotiate/tools.py`
- Replace: `negotiate/agent.py`
- Modify: `requirements.txt`, `api.py`, `negotiate/policy.py` (replace or delete), `negotiate/seller.py`, `negotiate/__init__.py`, package `__init__.py`, `shared/models.py` only as needed
- Delete after writing replacement tests: `negotiate/engine.py`, `negotiate/strategy.py`, `negotiate/llm.py`, root `demo.py`
- Create: `tests/negotiate/test_guardrails.py`, `tests/negotiate/test_agent.py`, `tests/negotiate/test_tools.py`
- Replace/remove legacy tests: `tests/negotiate/test_engine.py`, `tests/negotiate/test_strategy.py`, `tests/negotiate/test_tool_agent.py`, and old action-policy tests in `tests/negotiate/test_state_and_policy.py`
- Modify: `tests/test_negotiation_api.py`

**Interfaces:**
- Consumes: `NegotiationContext`, `Money`, approvals/cost/availability types; the selected search's Market Intelligence report; `MockOfferApi`; `MockSellerModel`.
- Produces: `OfferRange(minimum: Money, maximum: Money)`, `GuardrailDecision(allowed: bool, reason_code: str, rationale: str)`, `permitted_offer_range(state) -> OfferRange | None`, `validate_offer(state, amount) -> GuardrailDecision`, and `validate_counter_acceptance(state, event) -> GuardrailDecision`.
- Produces `NegotiationToolContext` with typed state, mock offer adapter, availability checker, market evidence, pending user question, injectable delay, and audit callback.
- Produces `NegotiationAgentService.run(context) -> NegotiationRunResult`, implemented asynchronously with `Runner.run(starting_agent=..., input=..., context=..., max_turns=...)` and a bounded turn limit of 12.
- Tools read state/market evidence, submit one simulated offer round, pause for a user question, and stop. All mutation tools enforce Task 1 guardrails before touching `MockOfferApi`.

- [x] **Step 1: Write failing tests** for offer bounds (strictly below target and seller price), offer count exhaustion, unavailable/unknown listing, explicit authorization, known and unknown shipping/tax comparisons, and automatic acceptance only for a below-target simulated seller counter. Add agent/tool tests for market research before opening, opening below target, offer → seller response → next action, user-question halt, model error, max-turn exhaustion, in-flight stop, user-action audit events, listing description context, and process-wide one-active-run enforcement.
- [x] **Step 2: Run `PYTHONPATH=.. python -m pytest tests/negotiate/test_guardrails.py tests/negotiate/test_agent.py tests/negotiate/test_tools.py tests/test_negotiation_api.py -q -p no:cacheprovider` and confirm expected failures because the new modules/contracts are missing or the route is still engine-backed.**
- [x] **Step 3: Add the tested compatible `openai-agents` 0.27.x dependency. Remove the old manual Responses loop, deterministic engine/strategy, unused seller-signal judge, obsolete CLI and exports. Keep the typed `NegotiationContext`, `MockOfferApi`, `MockSellerModel`, and `NegotiationEvent` required by the new runtime. Do not add an old-agent fallback.**
- [x] **Step 4: Implement pure guardrails, SDK function tools, and `NegotiationAgentService`. The agent must inspect the existing Market Intelligence report before the first offer, receive market/seller movement and separate facts/estimates/claims, and choose permitted actions/prices within the deterministic range. Inject the SDK runner/model and ten-second delay for offline tests.**
- [x] **Step 5: Wire the existing API start/status/stop routes to the new service and delete all remaining imports of old orchestration. Preserve the response fields consumed by React. Check availability immediately before each offer. Automatically accept a simulated counter below target before giving control back to the model.**
- [x] **Step 6: Run the focused tests and confirm pass with no OpenAI/eBay network calls; run `rg` to confirm no legacy engine, strategy, manual agent, or obsolete export references remain.**
- [x] **Step 7: Run `PYTHONPATH=.. python -m pytest tests/negotiate tests/test_negotiation_api.py -q -p no:cacheprovider`; expected: all remaining negotiation/API tests pass.**
- [x] **Step 8: Commit this backend replacement:** `feat(negotiate): replace legacy engine with guarded Agents SDK agent`.

### Task 2: Reason-specific pause/resume in API and dashboard

**Files:**
- Modify: `api.py`
- Modify: `frontend/src/App.tsx`, `frontend/src/App.test.tsx`
- Modify: `tests/test_negotiation_api.py`

**Interfaces:**
- Consumes: Task 1 `NegotiationRunResult` pause and the saved typed negotiation context.
- Produces: `POST /api/negotiations/{negotiation_id}/resume` accepting only a choice allowed by the pending question; it starts a fresh bounded SDK run with the user's answer and the same state.

- [x] **Step 1: Write failing API/frontend tests** for reason-specific choices, rejection of answers outside the pending choice set, resuming the same run, no offer before the reply, and keeping progress visible while history/decision details remain collapsed by default.
- [x] **Step 2: Run focused backend/frontend tests and confirm the new resume behavior fails.**
- [x] **Step 3: Implement the resume endpoint. The SDK `ask_user` tripwire must terminate the current run immediately; catch it as a pause, and allow no later action from that run.**
- [x] **Step 4: Add minimal reason-specific UI controls that submit the selected answer and refresh the existing progress/history view.**
- [x] **Step 5: Run `PYTHONPATH=.. python -m pytest tests/test_negotiation_api.py -q -p no:cacheprovider` and `npm test -- --run` from `frontend/`; expected: all pass.**
- [x] **Step 6: Commit pause/resume integration:** `feat(frontend): resume paused agent negotiations`.

### Task 3: Scenario evaluations, documentation, and verification

**Files:**
- Create: `tests/negotiate/test_agent_scenarios.py`
- Modify: `AGENTS.md`, `notes for ai/NEGOTIATION_AGENT_PLAN.md`, `notes for ai/ARCHITECTURE.md`, `notes for ai/DECISIONS.md`, `notes for ai/ROADMAP.md`, `README.md`, `frontend/README.md`
- Review all files changed by Tasks 1–2.

**Interfaces:**
- Consumes: the complete guarded Agents SDK/API/UI flow.
- Produces: repeatable seller-scenario evaluation coverage and docs that distinguish credential-free snapshot search from OpenAI-key-required negotiation.

- [x] **Step 1: Add scripted scenarios** for a firm seller, gradual concessions, two same-price counters, material slowdown, misleading claims, ambiguous reply/pause/resume, unavailable listing, below-target acceptance, and offer-limit exhaustion. Assert all financial, availability, approval, offer-count, and audit invariants.
- [x] **Step 2: Run `PYTHONPATH=.. python -m pytest tests/negotiate/test_agent_scenarios.py -q -p no:cacheprovider`; expected: scenario tests pass without provider calls.**
- [x] **Step 3: Tune agent instructions or scenario-independent code only where a test reveals a policy violation; keep prices model-driven within the tested guardrails.**
- [x] **Step 4: Update project, roadmap, environment, and startup docs. Verify obsolete implementation claims and legacy entry points are gone.**
- [x] **Step 5: Run the full backend suite: `PYTHONPATH=.. python -m pytest tests -q -p no:cacheprovider`. Expected: all tests pass without live OpenAI/eBay calls.**
- [x] **Step 6: Run frontend verification: `npm test -- --run && npm run build` from `frontend/`. Expected: tests pass and the Vite production build succeeds.**
- [x] **Step 7: Run `git diff --check`, inspect every changed file, confirm no secret or `frontend/package-lock.json` churn is included, then commit:** `test(negotiate): evaluate guarded autonomous agent scenarios`.
- [x] **Step 8: Push the completed phase commits to the current feature branch; do not merge to `main` unless separately requested.**

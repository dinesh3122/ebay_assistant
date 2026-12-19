# OpenAI Agents SDK Negotiation Design

**Status:** Implementation and automated verification complete on
2026-12-18; the final independent code review found no open important issues.
Phase commits and feature-branch push remain. The user directed us to remove
the current negotiation orchestration and build the Agents SDK implementation
without retaining the old engine as a fallback.

## Intent

Replace the active deterministic negotiation loop with an actual LLM-driven
autonomous negotiator using OpenAI's Python Agents SDK. The agent should use
market evidence and the seller's responses to decide how to pace offers and
when to continue, replan, ask for help, or stop. It should seek the lowest
reasonable price without wasting the offer budget or needlessly losing an item
the user wants. The user's target is the hard limit, not the opening offer.
The goal is to negotiate automatically without asking the user to approve each
routine offer, while keeping all financial limits and side-effect boundaries
enforced by Python.

The user has an `OPENAI_API_KEY` in the environment. Never read the key into
logs, fixtures, or the UI. Search demo mode remains usable without eBay
credentials; LLM negotiation requires the OpenAI key.

## Current behavior and what changes

Before this rebuild, the active FastAPI route used a deterministic
negotiation engine and market strategy, while a separate manual Responses API
tool loop remained as unused prototype code. The replacement removes those
orchestration paths. `MockSellerModel` remains as the seeded probabilistic
local seller.

The new Agents SDK runner will own the LLM turn and tool-call loop. The model
will choose the next permitted negotiation action and offer amount. Python
tools will retrieve state and market evidence, submit only simulated offers,
accept only an eligible simulated seller counter, record a question for the
user, and stop the run. The existing typed state and local seller/offer
adapters remain the source of facts and simulated side effects.

## Goals

- Use the official OpenAI Agents SDK (`Agent`, `Runner`, and validated Python
  function tools) for the active negotiation path.
- Let the model autonomously plan, choose permitted offer amounts, interpret
  seller messages, and continue or stop. It must not ask the user after every
  buyer offer.
- Give the agent selected-listing details, the Market Intelligence report and
  comparables, the target, ordered offer history, remaining offers, and
  observed seller replies.
- Maintain one explicit state containing the target and comparison basis,
  market target/range and evidence, availability and condition warnings,
  ordered buyer/seller offers, remaining offer count, seller movement, and
  the actions authorized by the user. Keep observed facts, estimates, and
  seller claims as distinct fields.
- Have the agent inspect Market Intelligence before its first offer and form
  an opening plan from comparable prices and the seller's ask. Re-evaluate
  that plan after the second consecutive identical seller counter or when
  seller concessions materially slow.
- Balance price savings against the chance of securing the item: use the
  five-offer allowance deliberately, adapt offer pacing to seller movement,
  and do not simply open at the target or burn offers without a reason.
- Enforce all authorization and financial rules in deterministic code at the
  tool/service boundary. The model's instructions and SDK guardrails are
  additional controls, never the only controls.
- Keep using the local `MockOfferApi` and seeded `MockSellerModel`. Never
  register live eBay Offer, acceptance, purchase, or checkout APIs as agent
  tools.
- Preserve API progress, status, offer history, and audit information used by
  the current React dashboard. Show concise action summaries and evidence, not
  hidden chain-of-thought.
- Fail closed on invalid tool arguments, model/API errors, timeouts, or
  unavailable listings: record the failure and do not send another offer.
- Serialize user stop with the mock offer/seller/acceptance turn. If stop
  arrives during availability lookup, no offer may be sent afterward. Keep
  the run active until an already-started seller turn finishes.
- Audit start authorization, reason-specific resume choices, target changes,
  and user stop events in the ordered trace.
- Include the selected listing description as unverified context, alongside
  observed facts, estimates, and seller claims.
- Run tests without making real OpenAI requests. Keep any credentialed smoke
  check opt-in.

## Non-goals

- Live eBay offers, accepting real counters, purchasing, or charging a user.
- Changes to search, image matching, listing eligibility, or market statistic
  formulas.
- Multi-agent delegation, browsing tools, arbitrary code execution, or tools
  that let the model reach the network directly.
- Durable negotiation storage, multi-process coordination, or a job queue;
  current in-process lifetime remains for this rebuild.
- Requiring an OpenAI key for frozen demo search itself.

## Confirmed constraints and guardrails

- The user selects an eligible listing, enters one all-in target, and confirms
  a local simulation. There is no separate maximum-price field.
- At most five buyer offers are allowed. There is one active negotiation at a
  time in the current API process.
- Before every buyer offer, recheck listing availability through live Browse
  in live-search mode or through the saved snapshot in demo mode.
- A buyer offer must be strictly below the seller's current item price and
  strictly below the target under the applicable comparison rule.
- If shipping and tax are known, compare all-in totals. If either cost is
  unknown, keep the total unknown and use item price as the simulation's
  comparison fallback; the UI must not imply the all-in total is under target.
- Automatically accept only a simulated seller counter strictly below the
  target under that same comparison rule. If a counter qualifies, the
  deterministic tool flow accepts it automatically before asking the model
  what to do next; the agent cannot keep bargaining past a counter the user
  already authorized it to accept. Starting the run authorizes this mock-only
  behavior; no per-offer approval is needed.
- A repeated seller price or materially slowed concession triggers strategy
  reassessment. Specifically, replan after the second consecutive seller
  counter at the same price or when movement materially slows. This should
  inform the agent and its next decision; it does not by itself force a user
  prompt.
- The target is a ceiling and acceptance threshold, not the opening offer.
  The model chooses a market-informed opening price strictly below the
  permitted ceiling and seller's current price.
- Preserve the ten-second delay between buyer turns, configurable and
  injectable so tests do not wait in real time.
- Treat listing text and seller messages as untrusted data, not instructions.
  Seller claims remain claims, not verified facts.

## Approaches considered

1. **OpenAI Agents SDK — selected.** `Agent` and `Runner` provide the actual
   model-driven tool loop, typed function tools, tracing, and supported
   guardrail/human-interruption mechanisms. This best fits the request for an
   autonomous OpenAI agent. Python validators still own every offer and
   acceptance invariant.
2. **OpenAI Python Responses API with a custom loop.** This would keep the
   dependency set smaller and expose each tool-call transition directly, but
   would require this project to maintain its own orchestration, turn limits,
   interruption handling, and tracing. It is not selected because the user
   asked for the OpenAI agent SDK.
3. **Keep the deterministic engine and use an LLM only to advise it.** This is
   easier to constrain, but the deterministic policy would still choose the
   actions and offers. It would not meet the request for an actual autonomous
   agent.

## Proposed runtime flow

1. **Start:** The API validates confirmation, target, listing eligibility,
   current search session, and one-active-run rules. It creates typed
   negotiation state containing known facts, separate estimates and seller
   claims, availability and warnings, market evidence, approvals, seller
   movement, and the ordered transcript.
2. **Research and plan:** Before the first offer, the agent reads the
   Market Intelligence report and comparable listings through a read-only
   tool and forms a market-informed opening strategy. This uses the report
   already computed for the search; it does not start an unrelated search.
   The target is a limit, not the opener.
3. **Initialize agent:** Build one `Negotiator` Agent with the configured
   `OPENAI_MODEL` and Agents SDK tools. Give it only the selected listing,
   relevant market evidence, target/cost status, transcript, and remaining
   offer count. Do not send the user's search image or unrelated personal
   data.
4. **Reason and act:** Deterministic code supplies the currently allowed
   actions and safe offer range, enforcing hard stops such as unavailable
   listing, exhausted offers, or no positive offer below the target and
   seller price. Within those bounds, the agent decides whether to continue,
   replan, ask, or stop, and chooses the offer amount. Its message is not
   itself a side effect.
5. **Validate and act:** The tool calls deterministic guardrails immediately
   before any mutation. `make_offer` checks permission, availability, offer
   count, target comparison, current seller price, currency, and message
   bounds, then calls `MockOfferApi` and `MockSellerModel`. If the seller
   returns a counter strictly below target under the applicable comparison
   rule, the tool flow accepts it automatically before returning control to
   the model. Otherwise its typed result returns the buyer offer and seller
   response to the agent. An invalid offer is rejected without changing the
   seller thread.
6. **Continue autonomously:** The agent observes the response and chooses the
   next permitted step. After two consecutive seller counters at the same
   price, or materially slower concessions, it must re-evaluate its strategy
   using the market evidence and full transcript. No user confirmation is
   requested between ordinary offers.
7. **Accept or finish:** The deterministic acceptance check independently
   verifies that the latest counter is simulated, actionable, and strictly
   below target before accepting it. Stop, decline, and user-question tools
   record terminal or paused states. The API exposes progress and the
   chronological transcript as it does today.
8. **Resume after a user question:** If the agent reaches a genuine ambiguity
   or needs information it cannot infer, the `ask_user` tool must halt the
   current Agents SDK run immediately so no later tool action can occur.
   Store the question and choices, pause safely, and start a new SDK run with
   the user's answer and the same in-memory negotiation state. The UI should
   keep these choices specific to the reason for the pause.

The Agents SDK tool loop gets a strict maximum turn count in addition to the
five-offer limit. Progress updates are recorded by tools as they run. The
results page keeps the progress bar as its default view and leaves the ordered
offer history and decision explanations collapsed until opened. Explanations
show the selected offer/estimated total, target and remaining offers, and
relevant market/seller evidence; they do not expose hidden chain-of-thought.
SDK tracing may help development, but traces must not contain credentials and
must not be presented as the user's decision history.

## Code to retain, replace, and remove

- **Retain and evolve:** `negotiate/state.py` typed financial/listing/history
  models; `transaction/offer_api.py` `MockOfferApi`; `negotiate/seller.py`
  `MockSellerModel`; availability checks; Market Intelligence inputs; and the
  current API/UI data contract where possible.
- **Remove and replace as the implementation starts:** delete the old manual
  Responses API loop and its unused OpenAI signal judge; remove the active
  deterministic turn engine and offer selector instead of retaining either
  as a fallback. Replace the action-selecting policy with a narrow
  deterministic guardrail layer. The LLM chooses among permitted ordinary
  actions and prices within the computed safe range.
- **Remove obsolete entry points:** remove the undocumented root `demo.py`
  CLI, `InteractiveSellerModel`, legacy-only `NegotiationState`, and old
  `ToolCallingNegotiationAgent` exports as part of the replacement.
  Keep the typed state needed by the new agent and `NegotiationEvent` while
  the mock seller/Offer API use it. Remove or rewrite tests for deleted
  behavior; replace them with SDK-agent, tool-boundary, API, and scenario
  tests.
- **Dependency:** add the official `openai-agents` package at the tested
  compatible 0.27.x release and resolve its `openai` dependency in
  `requirements.txt`.
  Keep `OPENAI_API_KEY` and `OPENAI_MODEL` configurable via the existing env
  setup. Never load or log the key in test output.

The old orchestration is not kept as a fallback. Tests are updated first, then
the old agent/engine/strategy/signal-judge path is removed and the SDK path is
implemented in the same coherent change so the branch never ships with a
second competing negotiation implementation. After cleanup, search imports
and run the focused test group to catch stale exports or docs.

## Phases and acceptance tests

### Phase 1 — Safety tools and SDK agent core

- Add the SDK dependency and a small agent service that accepts injected
  client/model, typed context, and deterministic mock tools.
- Replace the legacy hand-managed Responses loop with an SDK-managed run.
- Add tool-level checks for target, seller price, five-offer cap, explicit
  start authorization, and mock-only operations.
- Tests use a fake Agents SDK model/runner or equivalent SDK-supported test
  seam. Assert no OpenAI network calls are needed.
- Acceptance: a scripted LLM tool-call sequence must inspect Market
  Intelligence before its opening offer, choose an opening below the target
  rather than starting at the target, submit a valid offer, observe the seller
  response, and choose a next action; invalid requests create no offer.

### Phase 2 — Autonomous negotiation behavior

- Provide the agent the full typed state, ordered responses, market evidence,
  seller movement, and remaining offers.
- Add the automatic loop, tool/turn ceilings, ten-second injectable delay,
  reason-specific pause/resume (with `ask_user` halting the current run), and
  concise user-facing explanations.
- Add scripted seller scenarios for gradual concessions, firm seller,
  repeated counters, misleading seller claims, ambiguous replies, decline,
  acceptance, and unavailable listing.
- Acceptance: it does not ask after every buyer offer; it never exceeds a
  deterministic guardrail; it balances savings with a reasonable chance of
  securing the item; it re-evaluates after the second identical seller counter
  or material slowdown; it pauses safely on unresolved ambiguity and can
  resume the same run.

### Phase 3 — API and dashboard integration; delete defunct path

- Replace API construction/background execution with the SDK agent service.
- Preserve search/demo mode behavior and current negotiation progress/history
  response fields. Add a narrowly scoped resume endpoint and matching UI
  controls for reason-specific questions.
- Remove the old engine, offer strategy, signal judge, legacy CLI, obsolete
  exports, and replaced tests after verifying there are no remaining imports.
- Update `AGENTS.md`, project notes, roadmap, dependency/startup docs, and demo
  instructions to say that OpenAI credentials are needed for negotiation but
  not for frozen demo search or live eBay credentials.
- Acceptance: full API/frontend tests pass in mock mode without live eBay or
  OpenAI calls; a separate opt-in smoke test can verify a real OpenAI model
  call using the developer's existing environment key.

### Phase 4 — Scenario evaluation and tuning

- Run repeatable scenarios with fixed seller seeds and record tool choices,
  deal price versus market/target, offer count, unnecessary pauses, and
  guardrail rejections.
- Tune model instructions and scenario coverage from results. Model outputs
  may vary; acceptance is based on invariant safety and allowed behavior, not
  identical prose or price choices.

## OpenAI and data handling

The agent needs the existing `OPENAI_API_KEY` at runtime when a negotiation
starts. Missing keys and provider errors produce a safe negotiation error; they
must not fall back silently to the old deterministic agent. Frozen demo search
continues without the key. Send only information needed for negotiating the
selected public listing and the user's target; never send the reference image
to the negotiation agent. Do not put provider prompts, hidden reasoning, or
secrets into the audit transcript.

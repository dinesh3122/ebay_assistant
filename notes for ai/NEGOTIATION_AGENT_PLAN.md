# Negotiation Agent Requirements and Phased Plan

Status: Active rebuild plan, updated 2026-12-16 from the user's latest pricing
decision. Work starts from the clean package checkpoint; the agent code in the
preserved stash is requirements reference only. This plan authorizes local
mock-only implementation and does not authorize live eBay actions.

## Goal

Build a dependable demo negotiator that makes bounded offers through the local
seller model, explains its choices, and asks the user when a decision is outside
the authority already granted. The deterministic rules own prices, limits,
approvals, availability, and state transitions. A language model may interpret
seller text and write messages, but it cannot grant itself permission.

## Requirements currently treated as settled

### User decisions for this restart

- Remove the maximum-price field. The user enters one all-in target total,
  including available shipping and tax estimates. This target is the sole
  financial limit for the simulated negotiation.
- Accept a seller counter only when its verifiable all-in total is strictly
  below the target. A counter equal to the target is not acceptable.
- Keep the automatic negotiation loop in the local demo. Confirmation at start
  authorizes simulation only; it does not authorize a live offer, acceptance,
  purchase, or charge.
- Buyer offers must remain below both the target and the current seller price
  (listing ask before a counter, latest seller counter afterward). This prevents
  the seller from accepting a buyer offer above the user's target.
- Keep unknown shipping and tax visibly unknown. If the total for an action
  cannot be verified against the target, pause instead of inventing a total.
- These decisions supersede older references below to a separate maximum,
  auto-purchase mode, or manual acceptance mode.

### Product and integration boundary

- The first negotiation flow operates against the local seller behavior model
  through the API-shaped `MockOfferApi` adapter. It must make no live eBay offer,
  counter, acceptance, or purchase call.
- The user selects an eligible listing and starts one negotiation for that
  search. No parallel negotiations or auction bidding are included.
- The user supplies one target total before any offer. Market Intelligence
  informs the opening offer but does not replace the user's target. Treat all
  amounts as totals; show unknown amounts as `+ shipping/tax`.
- The agent may make at most five buyer offers. Check listing availability
  immediately before each offer. An unavailable listing ends the negotiation
  and is shown as unavailable in the results UI.
- The agent automates buyer offer and counteroffer rounds in the local mock. A
  buyer offer awaiting a seller response is a wait state, not a user pause.
- A buyer offer must never exceed the seller's current price: use the listing
  asking price before a seller counter exists, then the latest seller counter.
  Compare item prices to item prices and total prices to total prices. If no
  positive offer remains below both seller price and target, stop or ask at
  that boundary.
- Keep the ordered offer transcript and audit events, including approvals,
  failures, policy decisions, and seller claims. Seller claims remain claims,
  not verified facts.
- No live purchase action is implemented. Any future live action that could
  create a purchase or charge requires its own design and explicit approval.
- The interface defaults to the progress bar. Decision detail and chronological
  offer history are available in expandable controls. User choices are scoped
  to the pause reason that prompted them.
- Preserve the requested ten-second delay between agent turns in the demo. Make
  the delay injectable so tests do not wait ten seconds in real time.

### Updated target semantics

The user sets one all-in target. A seller counter below it is accepted by the
mock agent automatically; equality does not qualify. The target guides offer
strategy and is also the hard ceiling for buyer offers, so a seller cannot
accept an offer above the user's limit. If shipping or tax is unavailable, keep
the amount unknown and pause whenever the policy cannot prove the resulting
total is below target. The local adapter never creates a purchase. This design
does not enable live eBay offers or acceptances.

## Requirements that remain provisional

- The progress detector needs a definition of “substantially slowed.” The first
  seller counter establishes a baseline; subsequent seller concessions are
  compared with prior movement and the market-informed strategy step. Use a
  configurable threshold and tune it with scenarios instead of treating two
  non-decreasing replies as a final rule.
- The market opener at the first quartile and later increments at one quarter
  of the interquartile range are heuristics. They need scenario evidence before
  becoming fixed product behavior.
- Re-evaluate the strategy after the second consecutive seller counter at the
  same price is received. Also re-evaluate when seller concessions materially
  slow, even if counters are not identical. This interprets “offer received” as
  a seller counter; revise it if needed.
- Use available shipping and tax estimates in the computed all-in total, while
  preserving their estimated status for the UI. If either cost is unknown and
  no explicit all-in seller total is available, ask rather than inventing a
  total. Automatic acceptance remains strictly below the target using the
  available all-in total.

## End-to-end behavior contract

1. **Start:** validate listing eligibility and availability; collect the user's
   target total; show available and unknown costs separately; record that the
   user confirmed a local simulation.
2. **Research:** obtain comparable active-listing evidence from Market
   Intelligence and store the resulting market estimate and evidence in state.
3. **Check:** the deterministic policy evaluates the full state and returns one
   action: Continue, Ask user, Accept, or Stop. It also returns an allowed offer
   range for Continue.
4. **Plan and act:** only after Continue is permitted, the strategy chooses a
   price in that range; validate it immediately before calling the mock Offer
   API. Enforce the target, current seller price, availability, and offer count.
5. **Wait and observe:** after a buyer offer, wait for the seller response; do
   not ask the user to continue just because the latest offer is from the buyer.
   Preserve the requested ten-second delay between simulated turns, then append
   the seller response and evidence to state.
6. **Repeat automatically:** rerun policy after every seller response. Continue
   automatically while a permitted, worthwhile offer remains. Re-evaluate the
   strategy after the second same-price seller counter or substantial slowdown.
   The LLM cannot skip a policy check or make a direct Offer API call.
7. **Pause:** show a reason-specific question and choices. A choice records a
   one-turn approval for only the displayed action.
8. **Finish:** stop on unavailable/ended listing, exhausted offers, user stop,
   or a policy decision that no worthwhile permitted offer remains. Accept a
   seller counter only when its verifiable total is strictly below target. The
   demo uses only the local adapter.

## Proposed strategy: save money without wasting the opportunity

The strategy should optimize for a good chance of securing a wanted item at a
good price, rather than always minimizing the next offer or always spending all
five offers. The user's target is the sole hard all-in spending limit.

### Inputs to each offer decision

- Target total and available shipping/tax information.
- Market comparable distribution, sample count, and confidence. Use the
  distribution to set a fair-price range, not as a promise of seller behavior.
- Current listing ask or latest seller counter, plus the full ordered offer
  history.
- Remaining buyer offers and seller movement since the last response.
- An optional user preference: **Balanced** (default) or **Prioritize securing
  this item**. This changes offer pacing, never the target.

### Offer pacing

1. **Open credibly:** Anchor the first offer in the market range and listing
   price. Avoid repeating an offer or making an opener that leaves no useful
   room to respond. If the listing is already priced at or below the desired
   target, use a modest counter instead of an aggressive low anchor.
2. **Read the seller:** After each counter, measure the seller's concession and
   the remaining gap. Continue automatically when a worthwhile bounded offer
   remains. Seller movement toward the buyer supports smaller buyer concessions
   to preserve savings; a firm or slowing seller triggers strategy
   recalculation.
3. **Re-plan on stagnation:** Recalculate after the second same-price seller
   counter, or earlier when concession size materially slows relative to the
   previous movement and market-based step. Recalculation changes the next
   offer; it does not itself ask the user or stop the negotiation.
4. **Spend offers deliberately:** Treat five as a maximum, not a quota. Never
   send the same price twice. Reserve one offer for a closing move when the
   seller has shown movement or the user's priority is to secure the item. Do
   not spend the reserve on a seller who remains firm when no meaningful
   improvement is possible below the target.
5. **Close within authority:** Every offer must be strictly below the current
   seller price and strictly below the user's target total after available
   costs. In Balanced mode, preserve a meaningful discount when the evidence
   supports it. In Prioritize mode, move more quickly toward the target when the
   seller is responsive or the deal is still within the market's reasonable
   range.
6. **Stop asking after every turn:** Continue without a user prompt when a
   permitted offer remains. Ask only when material information conflicts,
   costs prevent checking the target, or the strategy cannot safely proceed.

The first version should use transparent deterministic signals, not invented
acceptance probabilities. Strategy tests and seller scenarios should tune the
meaningful-concession threshold, offer reserve, and opening range before those
values become defaults. The user preference is optional; if it adds too much
friction, keep Balanced as the only mode until evaluation shows a need.

### Success measures

- No buyer offer reaches or exceeds the target or the current seller price.
- No user prompt appears between a valid buyer offer and its seller response.
- The agent does not repeat the same buyer price or spend offers without a
  material strategy reason.
- Compared with the asking price and comparable market range, the agent secures
  deals at reasonable savings while reducing avoidable failed negotiations.
- Scenario results compare Balanced and Prioritize modes, including firm and
  gradually conceding sellers.

## Reconciled implementation plan and test gates

### How the basic flow and intelligent features fit together

The current basic product flow remains the foundation: the user selects a
listing, the agent negotiates through the local `MockOfferApi`, the seller model
responds, and the UI shows progress and history. First make that loop reliable
and deterministic. Then add market-aware strategy to choose better offers. Add
LLM assistance last, where it can interpret and explain but cannot authorize or
execute actions.

Market Intelligence supplies evidence; Negotiation owns offer strategy and
policy; the Offer API adapter executes only a validated action; React presents
state and user choices. Every live-changing decision stays deterministic and
inside the user's recorded authority. All phase tests use the local seller,
mock Offer API, fixed market fixtures, and an injected clock/sleeper.

### Phase 0 — Reproduce failures and freeze the contracts

**Goal:** Establish a reproducible baseline before changing negotiation rules.

**Work:** Trace the current path from `Start negotiation` through the request,
agent decision, mock Offer API, seller reply, and UI update. Capture the two
reported failures: asking the user to continue after a buyer offer, and making
a buyer offer above the seller's latest offer. Record the existing API/state
contracts and isolate unrelated worktree changes.

**Tests:** Add focused regression tests that fail on those behaviors. Verify
that a buyer offer awaiting a seller reply is a wait state and that the next
buyer offer is below the listing ask or latest seller counter, below the
target, and not a duplicate price. Use fake time; do not call eBay or sleep in
real time.

**Exit:** Both failures reproduce in focused tests, and the expected behavior
is written down.

### Phase 1 — Complete state and deterministic policy

**Goal:** Make permission and state transitions correct without an LLM.

**Work:** Complete one explicit negotiation state containing:

- Target all-in total; known and estimated shipping/tax.
- Market target/evidence and condition warnings.
- Availability and check time; observed facts separate from seller claims.
- Chronological buyer offers, seller counters, statuses, and messages.
- Buyer offers remaining and seller progress/concession measurements.
- User confirmation for the local simulation and the resulting audit history.

Implement the pure Continue / Ask user / Accept / Stop policy. Accept a seller
counter only when its verifiable all-in total is strictly below target. The
policy enforces target, availability, and the five-offer ceiling
deterministically. This local-only simulation cannot create a purchase.

**Tests:**

- The target converts to an item-price limit with available costs and the
  currency is consistent throughout.
- A pending buyer offer waits for the seller; it never triggers a “continue?”
  prompt.
- A seller counter strictly below target is accepted; a counter equal to or
  above target is never accepted.
- No buyer offer reaches or exceeds the listing ask/latest seller counter or
  target. Stale availability, offer limit, one-active-negotiation, and
  action-scoped approvals are enforced.
- Unknown cost estimates remain visibly unknown; automatic acceptance is
  blocked if the all-in target cannot be checked.
- Claims, observed facts, market estimates, and seller messages remain distinct.

**Exit:** Table-driven policy tests cover every action and pause without a model
or network dependency.

**Implementation status (2026-12-16): Complete.** The rebuild branch has the
typed target-only state and deterministic policy in `negotiate/state.py` and
`negotiate/policy.py`. All 18 focused state/policy tests pass, including strict
below-target acceptance, explicit action authority, estimated and unknown
costs, seller movement, offer limits, and pending-response handling. The two
reported regressions now have coverage on the active deterministic engine.

### Phase 2 — Restore a basic deterministic negotiation loop

**Goal:** Complete a simple negotiation end to end before optimizing offer
pacing.

**Work:** Connect state, policy, a bounded baseline offer selector, availability
validation, and `MockOfferApi`. Run one seller response after each buyer offer;
wait the configured ten seconds between simulated turns through an injectable
sleeper. After every seller response, re-evaluate policy and continue
automatically when the policy selects Continue. Keep the LLM out of the loop.

**Tests:** Use scripted seller fixtures for acceptance, counter, decline, firm
seller, gradual concessions, unavailable listing, target boundary, and five
buyer offers. Assert chronological transcript, decision reasons, no repeated
buyer price, no prompt after each offer, no offer at or above seller price or
target, correct below-target acceptance, one-active-negotiation, and no network
or real-time wait.

**Exit:** A user can complete the local demo negotiation with deterministic
behavior and all price/approval checks at the Offer API boundary.

**Implementation status (2026-12-16): Complete.** `negotiate/engine.py` runs
the local mock Offer API through deterministic policy, waits ten seconds
between turns through an injectable sleeper, and refreshes availability
immediately before each buyer offer. Its 11 focused integration tests cover
seller responses, strict target and seller-price bounds, unavailable listings,
invalid responses, stop conditions, and the five-offer ceiling.

### Phase 3 — Add market-informed, opportunity-aware offer strategy

**Goal:** Balance savings against the chance of securing an item without wasting
offers.

**Work:** Call Market Intelligence before the first offer and use comparable
total-price distribution, sample count, and confidence to set the reference
range. Use the user's target as the preferred deal point and hard all-in cap.
The strategy also consumes seller counters, concession
size and direction, match/condition evidence, and offers remaining.

Start with a transparent deterministic ladder: make a credible market-informed
opening; make smaller concessions when the seller is moving toward the buyer;
re-evaluate after the second same-price seller counter or when concessions
materially slow; and reserve a closing offer when the seller has shown movement
or the user prioritizes securing the item. Five offers is a ceiling, not a
quota. Never repeat the same buyer price or cross the seller's current price or
target. Keep **Balanced** as the default; evaluate an optional
**Prioritize securing this item** preference without changing the hard cap.

**Tests:** Fixed market fixtures cover low/median/high spread, sparse samples,
listing ask below target, seller counters at/above target, gradual concessions,
firm and repeated counters, and near-stalled movement. Assert each offer is
bounded, monotone when appropriate, non-duplicative, reason-coded, and
responsive to the user priority. Compare the number of offers used and final
price against a simple baseline.

**Exit:** Strategy tests pass independently of the agent loop; formulas and
thresholds remain configurable until the scenario evaluation phase.

**Implementation status (2026-12-16): Implemented.**
`negotiate/strategy.py` is connected to the loop and uses market distribution,
sample confidence, condition warnings, seller movement, and offers remaining.
All six strategy tests pass. The opener, concession, slowdown, and closing
heuristics remain provisional until Phase 6 scenario evaluation.

### Phase 4 — Add constrained language-model assistance

**Goal:** Improve interpretation and messages without giving the model policy
or transaction authority.

**Work:** Let the model interpret seller text, identify possible claims or
ambiguity, explain the strategy, and draft buyer messages. The deterministic
policy sets the action and legal range first. Validate all model output before
it reaches the Offer API. Fall back to deterministic wording or a user pause
when model output is malformed or information conflicts.

**Tests:** Fake-model cases cover correct and malformed outputs, seller claims
that contradict observed facts, out-of-range recommendations, attempted
unauthorized acceptance, tool calls during Ask/Stop, timeouts, and missing
signals. Assert the model cannot change authorization, the target, offer count,
availability, or policy action.

**Exit:** Model failures are contained; the deterministic Phase 2/3 path still
runs without the model.

### Phase 5 — Connect the API and explain decisions in the UI

**Goal:** Make the verified backend behavior understandable and easy to
control.

**Work:** Connect start, automatic running/wait, safety pause, and stop states
to FastAPI and React. Collect the single target total and show total-cost
uncertainty. Default to the progress bar; put decision details, trace, and
chronological offer history behind collapsed controls. Show offer price/total,
the target, remaining offers, current seller price, market evidence, and why
the agent chose its action. Do not show a confirmation prompt between offers
or before a below-target simulated acceptance. If the policy cannot proceed
safely, show the reason and let the user stop; the user can correct search or
cost information and start a new simulation.

**Tests:** API and frontend interaction tests cover target-only start,
progress-only default, expanded history/trace, automatic buyer-pending wait,
cost-related pause explanation and safe stop, unavailable removal, and
acceptance within/outside authorization. Verify the frontend cannot change
policy or exceed the target. Automatic retries must not duplicate offers.

**Exit:** The full mock negotiation works in the UI through FastAPI, with no
business rules duplicated in React.

**Implementation status (2026-12-16): Complete for the current local-demo
scope.** FastAPI accepts one target total, returns engine state/history/audit
trace, and exposes stop. React submits the target, shows progress by default,
keeps decision details, the decision trace, and offer history collapsed, and
explains cost-related pauses with a safe stop action. Six frontend tests, five
API tests, and the production frontend build pass. The complete Python suite
passes with 103 tests. Broader seller-scenario and asynchronous polling
evaluation remains in Phase 6.

### Phase 6 — Evaluate scenarios and tune defaults

**Goal:** Establish that the agent saves money without needlessly losing wanted
items or spending offers without purpose.

**Work:** Run repeatable scenarios for firm seller, gradual concessions,
repeated counters, materially slowing concessions, misleading condition claims,
unclear condition, unavailable listing, and seller acceptance. Compare Balanced
and Prioritize modes, market openers, re-evaluation thresholds, and reserved
closing-offer behavior. Record expected versus actual actions and rationale for
each selected default.

**Measures and tests:** Full negotiation and frontend suites plus scenario
assertions for target compliance, valid local-start confirmation, seller-price
bounds, deal success, savings versus market range/ask, unnecessary declines,
offers spent without meaningful progress, number of user pauses, and accurate
explanations. Keep fixtures deterministic and repeatable.

**Exit:** Defaults are supported by scenario results; unresolved cases stay
explicit. No live eBay offer or purchase action is part of this plan.

## Project completion gate

- All phase acceptance criteria pass in focused tests; the complete Python and
  frontend suites pass after integration.
- Target, availability, offer-count, and approval checks run at the action
  boundary, immediately before every mock offer action.
- The LLM cannot create or approve an action; local simulated acceptance is
  limited to seller totals strictly below the target.
- Scenario results and known limitations are recorded in the roadmap.
- The demo uses only local seller/Offer API components. Any future live offer
  integration needs its own design, user-account authorization, tests, and
  explicit user approval before implementation or use.

## Deferred product choice

- The optional **Prioritize securing this item** setting can be evaluated after
  the single Balanced strategy is tested. It cannot change the target limit.

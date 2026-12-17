# Roadmap

The project is developed in execution order. Each phase must have passing tests and a reviewable result before the next phase begins.

## Negotiation agent rebuild status (2026-12-16)

The detailed, controlling plan for the current negotiation rebuild is
[`NEGOTIATION_AGENT_PLAN.md`](NEGOTIATION_AGENT_PLAN.md). Its phase numbers are
separate from the broader product phases below. It supersedes older agent
requirements in this roadmap that describe a separate maximum budget or let an
LLM direct offers.

- Phase 0, reproduce and freeze the reported failures: complete. Equivalent
  regression coverage now targets the active deterministic engine.
- Phase 1, complete target-only state and deterministic policy: complete.
- Phase 2, automatic local seller-model loop: complete, including the
  ten-second injectable turn delay and fresh availability check before offers.
- Phase 3, market-informed offer strategy: implemented; its pacing thresholds
  remain provisional pending scenario evaluation.
- Phase 4, constrained LLM assistance: deferred; the active path does not need
  an LLM to choose or authorize actions.
- Phase 5, API and UI integration: complete for the current local-demo scope;
  the target-only start/status/stop flow and pause explanation are tested.
  Broader asynchronous polling and seller-scenario evaluation belongs to Phase 6.
- Phase 6, scenario evaluation and strategy tuning: not started.

The current flow takes one all-in target, accepts a simulated seller counter
only when its known total is strictly below that target, and performs no live
eBay offer, acceptance, purchase, or charge.

## Phase 0A — Sandbox application authorization

### Goal

Enable the backend to authenticate read-only eBay Sandbox API requests without exposing eBay credentials or tokens to the frontend.

### Scope

- Generate application tokens using the client-credentials grant.
- Use Sandbox credentials by default, with an explicit configuration option for production credentials.
- Cache the application token in memory until shortly before expiry.
- Return safe typed authentication errors without attempting unauthenticated requests.
- Keep credentials in environment variables and out of logs, fixtures, and frontend responses.

### Exit criteria

- Application tokens refresh without user interaction.
- Tokens never appear in frontend responses or logs.
- Auth tests cover token reuse, expiry refresh, malformed responses, and authentication failures.

User login, user tokens, refresh-token encryption, and eBay account identity are deferred. Production application credentials are supported, but Sandbox remains the default for development.

## Phase 0B — Search service

Status: Complete (2026-12-13). Pagination, retry/rate-limit handling,
unavailable-listing representation, size normalization, price estimates,
sanitized fixtures, and the Search test suite are verified. A read-only
production Browse request also succeeded.

### Goal

Establish reliable direct eBay US read APIs and a deterministic search flow.

### Scope

- Define typed service interfaces and normalized response models.
- Connect text search for jackets.
- Connect image search.
- Retrieve listing details and product descriptions.
- Retrieve shipping and tax information when available.
- Define size normalization and cross-system size correlation.
- Handle pagination, rate limits, retries, unavailable listings, and API errors.
- Store sanitized API response fixtures for deterministic tests.
- Require postal code and persist the search image and query context for autonomous search.

### Exit criteria

- Search and image-search adapters have tests.
- Live read operations work against the eBay US marketplace.
- Responses normalize into stable internal models.
- Search results include hydrated listing descriptions and ranking evidence.
- Tests run repeatably using saved fixtures without calling live APIs.

## Phase 0C — Matching service

Status: Complete (2026-12-13). Matching uses full hydrated text and search
attributes, combines BM25, configured Cohere and ResNet signals with RRF,
preserves weak/no-evidence listings, and has deterministic coverage for the
text-only, image-only, combined, duplicate, and provider-failure cases.

### Goal

Rank hydrated eBay listings by how well they match the user's natural-language description, image, required size, and optional attributes.

### Scope

- Accept hydrated listings and the original search context from Search.
- Compare the user description with listing titles, short descriptions, full descriptions, and localized aspects.
- Combine text-search and image-search evidence.
- Account for size, garment type, brand, color, condition preference, gender, and keywords.
- Return match scores, match labels, matched terms, and ranking evidence.
- Preserve weak matches rather than silently discarding them.
- Keep match relevance separate from market-value and deal scoring.

### Exit criteria

- Matching contracts and ranking behavior have deterministic tests.
- Text-only, image-only, and combined-input cases are tested.
- Strong, weak, duplicate, and insufficient-evidence cases are tested.
- Ranking evidence explains why a listing received its score.
- Matching consumes Search outputs without making direct eBay API calls.

## Phase 0D — Market Intelligence service

### Goal

Analyze active search listings deterministically and produce understandable market recommendations.

### Scope

- Receive normalized active listings from Search.
- Build a price distribution from comparable listings.
- Require at least 32 comparable items where possible.
- Broaden retrieval using similar items when fewer than 32 are found.
- Use high-raw-score listings as seeds and call Search for expansion before any filter relaxation.
- Add condition and damage analysis.
- Apply condition findings to warnings and recommendation scores.
- Use condition instead of z-score when standard deviation is zero.
- Represent insufficient data explicitly.
- Persist no-match query context for future retry support; the twice-daily autonomous-search job is deferred.

### Exit criteria

- Market statistics have deterministic tests.
- Recommendation scoring and condition warnings have deterministic tests.
- Minimum-sample and zero-standard-deviation behavior are tested.
- No-match query-context persistence is tested; autonomous scheduling remains deferred.
- Seed-first Search expansion and the Search → Matching → Market Intelligence handoff are tested.
- Market Intelligence accepts Search contracts without calling eBay directly.

## Phase 1 — React user interface

### Goal

Make the deterministic search and market-intelligence flow fully clickable.

### Scope

- Build the React dashboard against FastAPI contracts.
- Add image/text search inputs, required size, and jacket filters.
- Display the interpreted query, active listings, price distribution, scores, and warnings.
- Add no-match and weak-match states.
- Add the negotiation start screen and single all-in target prompt.
- Display deterministic seller-model progress, with decision details and offer history available on demand.

### Exit criteria

- A user can click through the deterministic search experience.
- The UI communicates with FastAPI rather than duplicating product logic.
- Frontend tests cover inputs, results, warnings, empty states, and negotiation status.

## Phase 2 — Tool wrappers

### Goal

Expose approved service capabilities through validated agent tools.

### Scope

- Define tool schemas around Search, Market Intelligence, Negotiate, and Transaction.
- Wrap listing retrieval, market evidence, condition findings, offers, and approvals where appropriate.
- Validate tool inputs and outputs at the boundary.
- Keep target checks, approvals, offer counts, and state transitions deterministic.

### Exit criteria

- Every tool has schema and validation tests.
- Tools cannot bypass service-owned safety rules.

## Phase 3 — Negotiation service

### Goal

Create the Negotiate service around the existing negotiation prototype.

### Scope

- Use Market Intelligence and Transaction through internal service interfaces.
- Support seller acceptance, rejection, counters, and negotiation state transitions.
- Enforce the five-buyer-offer and one-active-negotiation rules.
- Preserve the negotiation transcript and audit trail.
- Use the existing seller model; an LLM seller simulator is not needed.

### Exit criteria

- The service completes deterministic negotiations with the existing seller model.
- Budget, approval, offer-count, and listing-availability tests pass.

## Phase 4 — Connect the negotiation agent to tools

### Goal

Connect the negotiation agent to validated tools without weakening deterministic safeguards.

### Scope

- Connect the agent to the tool wrappers.
- Validate tool selection and argument construction.
- Surface tool calls, approvals, counters, and failures in the transcript.
- Keep live eBay side effects disabled until explicitly approved and verified.

### Exit criteria

- The agent completes bounded negotiations using the approved tools.
- The agent cannot bypass target, approval, offer-count, or one-active-negotiation rules.

## Phase 5 — Negotiation evaluations

### Goal

Evaluate the connected negotiation agent against repeatable seller and safety scenarios.

### Scope

- Evaluate acceptance, rejection, seller counters, target checks, offer limits, unavailable listings, and required approvals.
- Use the existing seller model.
- Measure tool-selection correctness, policy compliance, negotiation completion, and unnecessary user interruptions.
- Record evaluation results and regressions.

### Exit criteria

- Evaluation results are recorded and reviewed before live side effects are enabled.

## Deferred

- Bidding and auctions
- Parallel negotiations
- Separate vision model
- Listing grouping
- Continuous monitoring
- Advanced uncertainty workflows

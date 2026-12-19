# Roadmap

The project is developed in execution order. Each phase must have passing tests and a reviewable result before the next phase begins.

## Negotiation agent rebuild status (2026-12-18)

The current implementation plan is in
[`NEGOTIATION_AGENT_PLAN.md`](NEGOTIATION_AGENT_PLAN.md). Its phase numbers are
separate from the broader product phases below. The active negotiation path
uses the OpenAI Agents SDK. The previous manual Responses API agent,
deterministic negotiation engine/strategy, and seller-signal judge have been
removed. The model selects routine actions and offers; deterministic tools
enforce target, availability, acceptance, approval, and offer-count rules.

- SDK service, market-inspection tool, local offer tool, guardrails, API wiring,
  and API/UI reason-specific resume are implemented.
- Scenario tests cover firm sellers, gradual concessions, repeated and slowing
  counters, misleading claims, ambiguous pauses, unavailability, below-target
  acceptance, five-offer exhaustion, stop during availability checks, and
  user-action audit events.
- Full verification passes: 129 backend tests, 9 frontend tests, and the
  production frontend build. Scenario tests inject a fake SDK model, so they
  validate tools and safety rules without measuring live model quality. Final
  independent review found no open important issues; the completed commits are
  pushed to the feature branch.

Frozen demo search needs no eBay credentials. Agent negotiation requires
`OPENAI_API_KEY`; live search additionally requires eBay application
credentials. Negotiation runs use only `MockOfferApi` and the local seller, so
no live eBay offer, acceptance, purchase, or charge is made.

## Local search demo mode (2026-12-17)

Status: Implemented for the local dashboard. `EBAY_DEMO_MODE=true` replays the
saved 40-listing eBay Browse snapshot without credentials or eBay API calls;
the browser may load photos from the public eBay image CDN. The results page
discloses the captured query and ZIP. Set the variable to `false` to select the
existing live Browse path. The negotiation service and its local seller
simulation are identical in both modes.

## Phase 0A — Sandbox application authorization

Status: Complete for read-only application-token authorization. The original
plan below says Sandbox should be the development default, but the active API
currently defaults to production; set `EBAY_ENVIRONMENT=sandbox` to select
Sandbox. The user-login and user-token work remains deferred.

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

User login, user tokens, refresh-token encryption, and eBay account identity are deferred. Production application credentials are supported and are the active API default; Sandbox is selected explicitly.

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
- Require postal code for shipping/tax estimates. No-match query context is
  persisted under Phase 0D for future retry support; autonomous retries are
  deferred.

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

Status: Core deterministic analysis is implemented and tested. Market
statistics, keyword-based condition flags, insufficient-sample reporting,
seed-based expansion, and no-match query persistence exist. Current gaps:
seed-expanded listings can affect the market report without appearing as
selectable result cards, controlled filter relaxation is absent, and no
scheduled no-match retry runs. The deterministic condition check does not use
an LLM or inspect images for damage.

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

Status: Implemented for the current local dashboard. It connects to FastAPI,
shows search results, market summary and histogram, scores, flags, filters,
sorting, and negotiation progress/history. It displays reason-specific agent
pause choices and resumes the same in-memory run through a new SDK call. The UI
always submits an image (uploaded or bundled), so text-only search is
available through the API but not exposed as a UI-only input path.

### Goal

Make the deterministic search and market-intelligence flow fully clickable.

### Scope

- Build the React dashboard against FastAPI contracts.
- Add image/text search inputs, required size, and jacket filters.
- Display the interpreted query, active listings, price distribution, scores, and warnings.
- Add no-match and weak-match states.
- Add the negotiation start screen and single all-in target prompt.
- Display negotiation progress, with decision details and offer history available on demand. The SDK agent chooses routine actions and offers; deterministic tools enforce limits. Seller replies use the seeded probabilistic mock model.

### Exit criteria

- A user can click through the deterministic search experience.
- The UI communicates with FastAPI rather than duplicating product logic.
- Frontend tests cover inputs, results, warnings, empty states, and negotiation status.

## Phase 2 — Tool wrappers

Status: Negotiation wrappers are implemented as validated OpenAI Agents SDK
tools. Search, Market Intelligence, and Transaction do not yet expose general
agent tool wrappers; the live Transaction boundary remains deferred.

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

Status: Implemented as an in-process OpenAI Agents SDK agent with deterministic
tool guardrails, the local MockOfferApi, and the seeded probabilistic mock
seller.
There is no separate deployed Negotiate service or live Transaction adapter.
The API allows one active negotiation across the process.

### Goal

Create the Negotiate service around the existing negotiation prototype.

### Scope

- Use Market Intelligence and Transaction through internal service interfaces.
- Support seller acceptance, rejection, counters, and negotiation state transitions.
- Enforce the five-buyer-offer and one-active-negotiation rules.
- Preserve the negotiation transcript and audit trail.
- Use the existing seller model; an LLM seller simulator is not needed.

### Exit criteria

- The service completes bounded, replayable negotiations with the existing seeded seller model.
- Budget, approval, offer-count, and listing-availability tests pass.

## Phase 4 — Connect the negotiation agent to tools

Status: Implemented for the local negotiation tools. The active agent is the
OpenAI Agents SDK service; the older manual Responses API prototype has been
removed.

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

Status: Scenario coverage has been added for core agent decisions and safety
boundaries. The full backend/frontend suites and production build pass using
offline fake SDK models. These tests do not measure live model decision
quality; a credentialed behavior evaluation remains before relying on model
quality beyond the deterministic tool boundaries.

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

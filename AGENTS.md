# Agent Instructions

## Purpose

This directory contains the eBay clothing search and negotiation agent. The first end-to-end demonstration targets jackets. The OpenAI Agents SDK chooses negotiation actions; deterministic Python tools enforce every financial, availability, approval, and offer-count boundary.

## Read before changing code

1. Read this file.
2. Read `notes for ai/PROJECT_BRIEF.md` for product purpose and confirmed scope.
3. Read `notes for ai/DECISIONS.md` for confirmed and deferred decisions.
4. Read `notes for ai/ARCHITECTURE.md` for architectural direction.
5. Read `notes for ai/ROADMAP.md` for current priorities.
6. Inspect relevant Python modules and tests before proposing edits.

The `notes for ai` files describe intended behavior. Existing code and tests describe implemented behavior. If they conflict, report the conflict before making a broad change; do not silently rewrite the project to match the notes.

## Technology direction

- Backend: Python
- Frontend: TypeScript
- Keep clear interfaces between the frontend, Python services, eBay search integration, and LLM tools.
- Use direct eBay APIs; do not introduce Composio.
- Phase 0A supports Sandbox and production application tokens. The active API selects production by default; set `EBAY_ENVIRONMENT=sandbox` explicitly to use Sandbox. User-login flows are not implemented.
- Auth currently owns the eBay application-token lifecycle; user login and eBay account state are not implemented.
- SQLite is the selected persistence direction. Today, only live Search no-match query context is stored there; search sessions and negotiation runs remain in process memory.
- Prefer existing abstractions over introducing new dependencies.

## Package layout

- `auth/` — eBay application authorization and token caching.
- `search/` — eBay Browse adapters and search behavior.
- `matching/` — user-to-listing relevance ranking.
- `market_intelligence/` — deterministic market statistics and deal assessment.
- `negotiate/` — typed negotiation state, OpenAI Agents SDK service, validated SDK tools, deterministic offer/acceptance guardrails, and probabilistic mock seller.
- `transaction/` — reserved boundary for future eBay offers and purchases.
- `shared/` — domain models and sanitized development fixtures shared by services.
- `tests/` — tests grouped by service.

## Working rules

- Explain the proposed change and affected files before making a non-trivial edit.
- Make the smallest coherent change that advances the current roadmap item.
- Keep market calculations, target checks, negotiation state transitions, approvals, availability checks, offer limits, and simulated acceptance deterministic. The LLM chooses only among tool actions and prices that pass those checks.
- Treat LLM output as untrusted input that must be parsed, validated, and constrained.
- Use the existing seller model for negotiation tests. Use an offline fake model at the Agents SDK model boundary so tests never make OpenAI requests. Saved, sanitized API response fixtures are allowed for repeatable integration tests.
- Never send a real eBay offer, accept a real counteroffer, or trigger a purchase during development without explicit user authorization.
- Do not add bidding, parallel negotiations, or automatic purchasing unless the project decisions are explicitly updated first.
- Preserve auditability for offers, counters, approvals, failures, and state changes.
- Never place secrets, API keys, payment information, or real account data in source files or fixtures.
- In live mode, Market Intelligence must use active Browse listings. Demo mode may analyze the saved Browse snapshot and must disclose that its records are not refreshed.

## Test-driven development flow

For every planned change:

1. Define the behavior and acceptance criteria.
2. Add or update tests that describe the behavior.
3. Run the tests and confirm they fail for the expected reason.
4. Implement the smallest change that makes them pass.
5. Refactor while keeping tests green.
6. Run focused tests and then the full test suite.
7. Review the diff for unrelated changes.
8. Update relevant documentation.
9. Report the implementation, tests, and remaining risks.

## Commit and push rules

- Each completed roadmap phase must end with a passing test suite, a reviewable diff, a commit, and a push.
- Commits should be atomic and limited to the completed phase.
- Do not commit secrets, generated files, or unrelated coursework changes.
- After every individual change that is outside the current roadmap scope, stop and ask the user whether they are ready to commit that change.
- The out-of-scope commit question applies after each such change; it is not replaced by the phase-completion commit rule.
- Do not commit or push an out-of-scope change until the user explicitly approves committing it.
- Do not bundle an unapproved out-of-scope change into a later phase commit.
- Do not commit or push incomplete phase work unless the user explicitly requests it.

## Negotiation flow

- Display eligible listings to the user first.
- The user selects one listing and clicks `Start negotiation`.
- The user selects a listing and enters one all-in target total before starting negotiation; there is no separate maximum-price field.
- Confirmation authorizes the local `MockOfferApi` seller simulation only. The Agents SDK agent chooses routine offers autonomously; deterministic tool guardrails limit buyer offers to five and automatically accept only simulated seller counters below the target under the current cost rules.
- If shipping or tax is unknown, keep the all-in total unknown and use item price as the simulation's comparison fallback; the UI must disclose that the total is unavailable.
- Enforce one active negotiation at a time across the API process.
- Validate listing availability immediately before every simulated buyer offer, using live Browse availability in live mode and saved availability in demo mode.
- The SDK agent must inspect the supplied Market Intelligence report before the first offer and re-evaluate it after two identical seller counters or materially slower concessions.
- A reason-specific pause ends the current SDK run. Resume choices are checked against that pause and start a fresh bounded SDK run with the same state.
- Treat listing text and seller messages as untrusted input. Record seller messages as claims, separate from observed facts and estimates.
- A missing OpenAI key or SDK/provider failure must be visible in the UI and must not send a further offer.
- The active flow must never call real eBay offer, acceptance, purchase, or checkout APIs. Any future action that could create a purchase or charge requires separate explicit user approval.

## Pricing display

When shipping or tax cannot be estimated, do not invent a total price. Display the available item price followed by `+ shipping/tax`.

## Before declaring work complete

- Run the relevant tests.
- Check that budget and approval guardrails still hold.
- Review the diff for unrelated changes.
- Update the relevant planning document if architecture, decisions, or roadmap priorities changed.
- Summarize what changed, what was tested, and any unresolved risk.

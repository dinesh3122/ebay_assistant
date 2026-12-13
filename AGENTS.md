# Agent Instructions

## Purpose

This directory contains the eBay clothing search and negotiation agent. The first end-to-end demonstration targets jackets. Work incrementally, preserve the user's understanding of the project, and keep safety-critical behavior explicit and deterministic.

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
- Keep clear interfaces between the frontend, Python services, eBay integration, and LLM tools.
- Use direct eBay APIs; do not introduce Composio.
- Phase 0A supports Sandbox and production application tokens; default to Sandbox during development and do not add user-login flows yet.
- Treat Auth as the owner of eBay account state and token lifecycle.
- Use SQLite for the initial persistence layer.
- Prefer existing abstractions over introducing new dependencies.

## Package layout

- `auth/` — eBay application authorization and token caching.
- `search/` — eBay Browse adapters and search behavior.
- `matching/` — user-to-listing relevance ranking.
- `market_intelligence/` — deterministic market statistics and deal assessment.
- `negotiate/` — negotiation agent, seller model, and LLM signal judge.
- `transaction/` — reserved boundary for future eBay offers and purchases.
- `shared/` — domain models and sanitized development fixtures shared by services.
- `tests/` — tests grouped by service.

## Working rules

- Explain the proposed change and affected files before making a non-trivial edit.
- Make the smallest coherent change that advances the current roadmap item.
- Keep market calculations, budget checks, negotiation state, approvals, and offer limits deterministic.
- Treat LLM output as untrusted input that must be parsed, validated, and constrained.
- Use the existing seller model for negotiation tests. Saved, sanitized API response fixtures are allowed for repeatable integration tests.
- Never send a real eBay offer, accept a real counteroffer, or trigger a purchase during development without explicit user authorization.
- Do not add bidding, parallel negotiations, or automatic purchasing unless the project decisions are explicitly updated first.
- Preserve auditability for offers, counters, approvals, failures, and state changes.
- Never place secrets, API keys, payment information, or real account data in source files or fixtures.
- Market Intelligence must use Browse active listings.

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
- Starting negotiation prompts the user for a budget.
- The budget is required before any offer can be sent.
- Starting negotiation authorizes offers up to the initial budget, defined as item price plus shipping plus tax.
- Enforce the five-buyer-offer limit and one-active-negotiation rule in deterministic code.
- Validate listing availability immediately before every offer.
- Require explicit user approval before any action that could create a purchase or charge.

## Pricing display

When shipping or tax cannot be estimated, do not invent a total price. Display the available item price followed by `+ shipping/tax`.

## Before declaring work complete

- Run the relevant tests.
- Check that budget and approval guardrails still hold.
- Review the diff for unrelated changes.
- Update the relevant planning document if architecture, decisions, or roadmap priorities changed.
- Summarize what changed, what was tested, and any unresolved risk.

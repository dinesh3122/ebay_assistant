# Architecture

The application has five domain services and one shared platform service:

1. Search
2. Matching
3. Market Intelligence
4. Negotiate
5. Transaction
6. Auth

The services are logical Python boundaries in the initial implementation, not separately deployed microservices.

The Python package mirrors these boundaries: `auth/`, `search/`, `matching/`,
`market_intelligence/`, `negotiate/`, and `transaction/`. Shared domain types
live in `shared/`; the transaction package is currently a boundary placeholder.

## Runtime shape

```text
React frontend
      |
      v
FastAPI application boundary
      |
      +--> Auth service
      +--> Search service ----> eBay Browse search / search by image APIs
      +--> Matching service
      +--> Market Intelligence
      +--> Negotiate service
      +--> Transaction service ----> eBay offer / purchase APIs
      |
      v
    SQLite
```

### FastAPI

FastAPI is the backend HTTP boundary and backend-for-frontend. It should:

- Validate frontend requests.
- Authenticate the application session.
- Call the Python services directly.
- Serialize typed response models for React.
- Never expose eBay access or refresh tokens.
- Provide search, listing, market-analysis, auth, and negotiation endpoints.

### React

React is the presentation layer. It owns UI state and interaction state, but not eBay API calls, market calculations, target checks, or negotiation policy.

## Auth service

Auth owns eBay account connection state and token lifecycle.

- Browse search, image search, and item retrieval use an application access token from the client-credentials grant.
- User-owned operations use a user access token from the authorization-code grant.
- Refresh tokens are encrypted and stored only by Auth.
- Access tokens may be cached server-side until expiry.
- React receives application session state, not eBay tokens. User login is deferred for the initial read-only and seller-model phases.
- Auth stores eBay user identity, granted scopes, token expiry, connection status, and environment.

## Search service

Search finds candidate jacket listings matching the user's text, image, required size, and optional filters.

Responsibilities:

- Convert text into a strong eBay query.
- Call `GET /buy/browse/v1/item_summary/search`.
- Call `POST /buy/browse/v1/item_summary/search_by_image`.
- Apply eBay category, aspect, buying-option, pagination, and delivery filters.
- Retrieve detailed listings when descriptions or shipping data are needed.
- Hydrate candidate listings with `GET /buy/browse/v1/item/{item_id}` before final ranking.
- Compare the user's unbounded natural-language description with listing title, short description, full description, and aspects.
- Combine and deduplicate text and image results.
- Preserve weak matches.
- Recommend expanded parameters when no results are found.

Search returns hydrated listings and match evidence, including description-match evidence. It does not score market value or initiate transactions.

## Matching service

Matching ranks how well each hydrated listing matches the user's request. It
receives Search results plus the original natural-language description, image
match evidence, and normalized user attributes.

Responsibilities:

- Compare the user description with listing title, short description, full description, and aspects.
- Combine text-match and image-match evidence.
- Account for required size and optional brand, color, condition, gender, and keywords.
- Return a match score, match label, matched terms, and ranking evidence.
- Preserve weak matches rather than silently discarding them.
- Rerank the visual-search candidate pool with BM25, Cohere semantic embeddings, and ResNet-10 image similarity using reciprocal rank fusion.
- Preserve each component's rank and score in match evidence for debugging and later evaluation.

Matching does not evaluate market value, condition damage penalties, negotiation,
or transaction eligibility.

## Market Intelligence service

Market Intelligence receives matched active listings and their prices from Matching. It creates a price distribution and records the active-listing evidence source.

Responsibilities:

- Normalize listing details, descriptions, images, prices, shipping, tax, condition, and size.
- Account for condition, visual similarity, description similarity, and price.
- Produce a similarity score and recommendation/deal score.
- Produce condition warnings, especially potential damage warnings.
- Explain the evidence behind scores and warnings.
- Call OpenAI for condition review or structured interpretation where appropriate.
- Represent insufficient data explicitly.
- Use raw Matching RRF scores to select comparable listings with the initial threshold `raw_score >= 0.50 * top_raw_score`.
- Use item price plus shipping for the active-market price distribution; exclude tax.
- Return per-listing z-scores, price scores, condition assessments, recommendation scores from 0–100, and expansion seeds when the sample is too small.
- Request seed-first expansion before controlled filter relaxation when fewer than 32 priced comparables are available.

Market Intelligence uses the Browse active-listing adapter.

Market analysis requires at least 32 comparable items. If fewer are available, Search broadens retrieval using similar items. If no items are found, an autonomous-search job persists the query and checks eBay twice daily. If standard deviation is zero, condition findings determine the recommendation score instead of the z-score.

## Negotiate service

Negotiate owns typed negotiation state, deterministic policy, and market-informed offer strategy. The active FastAPI route runs against the local `MockOfferApi` and seller model.

Responsibilities:

- Read listing and Market Intelligence evidence.
- Decide Continue, Ask user, Accept, or Stop with deterministic policy.
- Select an offer only inside the policy-approved range, using market evidence and seller concession history.
- Interpret seller responses and counters; keep seller claims distinct from observed facts.
- Track one target total, negotiation state, and the five-buyer-offer limit.
- Enforce the one-active-negotiation rule.
- Request user attention when required.
- Preserve the transcript and audit trail.

Deterministic policy—not an LLM—controls actions, target checks, offer count, availability, and approvals. An optional future LLM may interpret seller messages or draft wording only after policy has chosen the action and allowed range; its output must be validated before use. The local mock accepts a seller counter only when the verifiable all-in total is strictly below the user's target. It cannot make a purchase.

## Transaction service

Transaction is the only service allowed to perform purchase-related eBay actions.

Responsibilities:

- Send eligible offers.
- Retrieve or receive seller counters and offer status.
- Accept, decline, or counter offers when the authorized eBay API supports it.
- Make purchases only after explicit user approval.
- Check listing availability before side-effecting actions.
- Enforce authorization, target, idempotency, and safety checks.
- Record every attempted and completed action.

Transaction accepts typed commands, never free-form model instructions.

## Service communication

Services communicate through direct Python calls inside the FastAPI process initially. Each service exposes typed Python interfaces. Network service boundaries can be introduced later if scaling or independent deployment requires them.

## Sync versus async

### Synchronous

- Auth login callback and token refresh
- Text/image search request
- Listing retrieval
- Market Intelligence analysis for a completed search
- Transaction validation immediately before an action
- Listing availability validation immediately before every offer

### Asynchronous or job-based

- Long-running negotiation runs
- Seller-response waiting
- Notification processing
- Search monitoring, if added later
- Fixture capture and bulk data processing

FastAPI should return a negotiation run ID for long-running negotiation work. React can poll or subscribe to status updates while the negotiation service persists state.

## Persistence

SQLite is the initial database. Service ownership is logical within one database:

- Auth owns account connections, scopes, token metadata, and connection status.
- Search owns search sessions, interpreted queries, raw references, and normalized listings.
- Market Intelligence owns market snapshots, comparison sets, scores, and warnings.
- Negotiate owns negotiations, events, transcripts, approvals, and agent runs.
- Transaction owns transaction attempts, idempotency keys, results, and side-effect audit records.

## OpenAI ownership

- Market Intelligence calls OpenAI for condition review and structured listing interpretation.
- Negotiation may call OpenAI for seller-message interpretation and explanation only after deterministic policy has selected the permitted action and price range. Model output cannot authorize or execute an offer or acceptance. This capability remains a later plan phase.
- Search should remain deterministic after input interpretation and should not use an agent to select or execute transactions.

## Existing prototype alignment

The active HTTP negotiation path uses `negotiate/state.py`, `negotiate/policy.py`, `negotiate/strategy.py`, and `negotiate/engine.py`. The older tool-calling agent remains a prototype and is not used by the active API flow. See `notes for ai/NEGOTIATION_AGENT_PLAN.md` for rebuild phases and status.

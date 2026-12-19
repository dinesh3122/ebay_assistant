# Decisions

## Confirmed product decisions

- Initial marketplace: eBay US (`EBAY_US`).
- Search defaults to eBay category `11450` (Clothing, Shoes & Accessories); initial test descriptions focus on jackets within that broad category.
- Backend: Python with FastAPI.
- Frontend: React with TypeScript.
- Initial persistence: SQLite.
- Direct eBay API adapters are preferred over Composio.
- Matching is a separate service from Search. Search retrieves and hydrates listings; Matching ranks user-to-listing relevance; Market Intelligence evaluates deal quality.
- Current Matching v2 reranks the visual-search candidate pool with weighted RRF over BM25, Cohere text embeddings, and an open-source ResNet-10 image encoder. The weights are BM25 `0.25`, Cohere `0.25`, and ResNet-10 `0.50`. The baseline factory is `timm/resnet10t.c3_in1k`, using its pooled pre-classifier feature vector and model-provided evaluation transforms. Missing signals are allowed and do not remove a listing.
- BM25 uses the original description plus required size and supplied brand, color, condition, gender, and keywords. Cohere receives the original description as `search_query` and full hydrated listing text as `search_document`. The Cohere model and ResNet-10 checkpoint/preprocessing are configuration, not hard-coded business logic.
- Weighted RRF uses `weight / (k + rank)` with `k=60`; individual ranks and scores are preserved for explainability.
- A zero or negative provider score is not positive match evidence and contributes no RRF rank. Candidates with no positive evidence remain visible with zero score and a weak-match label.
- Phase 0A supports eBay Sandbox and production application authorization. The earlier Sandbox-default plan was superseded when production credentials became the active development keyset: the API currently defaults to production, and Sandbox is selected explicitly with `EBAY_ENVIRONMENT=sandbox`. User login is deferred.
- Phase 0A caches application tokens in memory and uses safe typed errors for authentication failures.
- Size is required when a search is submitted.
- Postal code is required when a search is submitted so shipping and tax estimates can be requested.
- Negotiation uses one user-entered target total, including known item price, shipping, and tax estimates. There is no separate maximum-price input.
- When shipping and tax are available, each buyer offer's all-in total must remain strictly below the target, and its item price must remain below the current seller price. A seller counter is accepted only when its all-in total is strictly below the target.
- The local seller-model counter is accepted automatically only when its all-in total is strictly below target, or, when costs are unknown, its item price is strictly below target. A counter equal to the comparison target is not accepted.
- Unknown shipping or tax remains unknown and is never represented as zero. The local simulation uses item price as a fallback comparison so it can proceed, while the UI keeps the all-in total unavailable; this fallback does not guarantee the eventual all-in price is below target.
- Initial listing types: Buy It Now and Make Offer.
- One active negotiation across the API process.
- Maximum of five buyer offers.
- Starting negotiation authorizes only the local simulated offer loop and simulated acceptance below target. It does not call live eBay offer or acceptance APIs and does not authorize a purchase or charge.
- The existing probabilistic mock seller is sufficient for negotiation evaluation; an LLM seller simulator is not needed.
- The buyer-side negotiator uses the OpenAI Agents SDK (`Agent` and `Runner`) as an autonomous agent. It chooses routine actions and item-price offers through validated tools; deterministic Python guardrails enforce target, current seller price, approval, availability, acceptance, and offer-count rules.
- Negotiation must inspect the provided Market Intelligence evidence before the first offer. Repeated same-price seller counters and materially slower concessions require a fresh market review before the next offer.
- The OpenAI key is required only for the LLM negotiation flow. Frozen demo search needs no eBay or OpenAI credentials; live search additionally requires eBay application credentials.
- An agent question ends the current SDK run. The UI displays only reason-specific choices, and resume starts a fresh bounded SDK run with the same in-memory state.
- The local seller simulation uses one gradual profile with a private reservation price capped at the listing ask, since the ask itself is an available purchase price. It accepts at or above that effective reservation, has a 20% acceptance chance from 95% up to (but not including) the reservation, and otherwise counters except for a decline chance that grows from 1% by 1.5 percentage points per prior seller response up to 8%. The first counter repeats the listing ask; later counters move 10–20% of the remaining gap toward the reservation. Monetary thresholds use cents. Each API run seeds this behavior from its negotiation ID so a run can be replayed.
- The seller model should mirror the eBay offer/counter/accept/reject state and response shapes closely enough that the Transaction service can later swap in the real eBay adapter.
- The API should accept any eBay category; initial automated tests will focus on jackets.
- Saved, sanitized API fixtures are allowed for repeatable tests.
- Kōbō Labs' garment-measurements dataset is the initial size-reference source. Its MIT license and provenance were reviewed; the initial implementation uses its women's and men's tops conversion baseline and preserves original seller sizes.
- `EBAY_DEMO_MODE=true` selects a frozen 40-listing saved eBay Browse snapshot and requires no eBay credentials or eBay API calls. The browser may load saved listing photos from eBay's public image CDN. The API discloses the captured query and ZIP; submitted search fields do not change the fixture results.
- `EBAY_DEMO_MODE=false` selects the existing live Browse service and requires eBay application credentials. Demo mode switches the listing and availability source; Market Intelligence analyzes whichever listings that source returns. Negotiation uses the same OpenAI Agents SDK and seeded probabilistic mock seller in either mode.

## Current implementation notes (2026-12-18)

These notes describe the active code path and distinguish it from the product
decisions above:

- The original equal-weight RRF decision has been superseded by the weighted
  Matching v2 implementation described above.
- Demo mode is selected only when `EBAY_DEMO_MODE` is set to a true value. The
  supplied `.env.example` sets it to `true`; when unset or false, the API uses
  live Browse search and defaults to the production environment. Live mode
  needs `EBAY_APP_ID` and `EBAY_CERT_ID`.
- The React dashboard always sends an image (the uploaded file or bundled
  reference image), along with description, size, and ZIP. The API also accepts
  text-only requests and structured brand, color, condition, gender, keyword,
  category, and size-system fields that the dashboard does not currently
  expose. The results view hides listings below a 50/100 match score.
- Condition assessment is currently a deterministic keyword check over listing
  condition and text fields. The active service does not call an LLM or inspect
  listing images for damage.
- Live Market Intelligence performs seed-based retrieval expansion when it
  has a Search service and the comparable sample is below 32. Demo mode analyzes
  the saved snapshot and does not retrieve more listings; its records are not
  refreshed to confirm current availability. Controlled filter relaxation and
  scheduled no-match searches are not implemented.
- Interactive search sessions and negotiation runs are held in process memory.
  The API permits one active negotiation across the running process and
  rejects a second start with HTTP 409.
- The OpenAI Agents SDK agent is the active FastAPI negotiation path. Tests
  inject a fake SDK model and never call OpenAI. Missing-key, model, tool, and
  turn-limit failures fail closed and send no later offer.
- The negotiation UI exposes reason-specific resume choices. Resume validates
  the selected choice, then starts a new bounded run over the same state.
- If either shipping or tax is unknown, the active negotiation tools compare
  item price with the target and leaves the all-in total unavailable. An
  under-target item price therefore does not establish that the eventual
  all-in total is below target.

## Authentication strategy

eBay has two relevant token types:

Reference: [eBay access token types](https://developer.ebay.com/api-docs/static/oauth-token-types.html) and [Browse API authorization](https://developer.ebay.com/develop/api/buy/browse_api).

### Application access token

Use the client-credentials grant for application-owned, read-only operations:

- Browse text search
- Browse image search
- Browse item retrieval
- Public taxonomy and listing metadata

This token belongs to the application, not an individual eBay user. Auth should cache it server-side until expiry and refresh it without involving the user.

### User access token

Use the authorization-code grant for operations that access or modify a user's eBay account:

- eBay account identity
- User-specific offers
- Purchases and checkout
- User-specific notifications or account data

The Auth service owns the OAuth callback, granted scopes, encrypted refresh token, access-token refresh, eBay user identity, and connection status. React must never receive eBay tokens.

### Auth questions to resolve during Phase 0

- Exact eBay OAuth scopes for offers, checkout, identity, and notifications.
- Whether the initial app uses only production or both sandbox and production keysets.
- Exact encrypted storage mechanism for refresh tokens.
- Session mechanism between React and FastAPI.

## Market intelligence decisions

- Market Intelligence uses active Browse listings only for the current product.
- It creates a price distribution from at least 32 comparable active items where possible.
- The market-price basis is item price plus shipping. Tax is excluded because it depends on the buyer's location and may not be reliably available for every listing.
- Comparable listings use the raw Matching RRF score, never the human-facing 0–100 score. The initial comparable threshold is `raw_score >= 0.50 * top_raw_score` within the search result set.
- The 0–100 match score is for human interpretation and display; it is not used to calculate deal quality.
- It accounts for visual similarity, description similarity, condition, and price.
- It produces similarity scores, recommendation/deal scores, and condition warnings.
- If “students distribution” meant “size distribution,” it belongs in size-reference research. If it meant Student's t-distribution, it belongs in small-sample statistical uncertainty handling.

### Comparable-list expansion

- First broaden retrieval with controlled filter relaxation while preserving category and required size whenever possible.
- Use high-raw-score listings as seeds for additional similar-item retrieval only after the controlled broadening step; do not use seed expansion as the sole source because it can reinforce an initially biased result set.
- Continue broadening/expanding until 32 comparable active listings are available or the available search space is exhausted.

### Deal recommendation output

- Market Intelligence returns a numerical recommendation score from 0–100.
- Confirmed damage receives the strongest condition penalty.
- Ambiguous or missing condition information receives a smaller penalty.
- Match quality is used to select comparable listings, not directly as a deal-score multiplier.

## Size-reference research

Candidate public sources:

- [Kobo Labs garment-measurements](https://github.com/kobo-labs-open-source/garment-measurements): selected as the initial reference for machine-readable measurement points, regional size charts, conversions, and grade rules; includes outerwear-related measurement points.
- [ShirtMath garment measurement dataset](https://shirtmath.com/data/): brand-published flat garment measurements with provenance; useful as a measurement-format reference, though its initial release is T-shirt focused.
- [SIZER dataset](https://github.com/garvita-tiwari/sizer_dataset): clothing size labels with body/garment scans; useful for research, but access and licensing need review before use.
- [Clothing Fit Data catalogue](https://data.urbandatacentre.ca/en/catalogue/clothing-fit-data): ModCloth and RentTheRunway fit-feedback data; license status needs review.

No dataset should be treated as a universal size truth. Preserve the original seller size, store normalized equivalents separately, and show confidence.

## Service and persistence decisions

- Services communicate through direct Python calls inside one FastAPI process initially.
- FastAPI is the HTTP boundary and backend-for-frontend.
- React owns presentation and interaction state, not business logic.
- Search owns search sessions and listings.
- Market Intelligence owns market snapshots and assessments.
- Negotiate owns negotiation state and transcripts.
- Transaction owns transaction attempts and side-effect audit records.
- Auth owns account connections and token metadata.
- Search and market analysis are synchronous for interactive requests.
- Long-running negotiation runs and seller waiting are job-based/asynchronous.
- Market Intelligence and Negotiate may call OpenAI.

## Deferred

- Bidding and auctions
- Parallel negotiations
- Separate vision model
- Listing grouping
- Continuous monitoring

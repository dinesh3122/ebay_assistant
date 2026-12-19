# Architecture

## Runtime status

This document separates the current implementation from planned service boundaries. As of 2026-12-18, the application runs as one React frontend and one FastAPI process. The Python package directories are in-process modules, not separately deployed services.

Implemented API routes:

- GET /health
- POST /api/search
- POST /api/negotiations
- GET /api/negotiations/{negotiation_id}
- POST /api/negotiations/{negotiation_id}/resume
- POST /api/negotiations/{negotiation_id}/stop

There is no user-login route or live transaction route.

## Runtime shape

~~~text
React frontend
      |
      v
FastAPI application (api.py)
      |
      +--> Search mode selection
      |      +--> DemoSearchService --> saved 40-listing Browse snapshot
      |      +--> SearchService --> Auth application token --> eBay Browse
      |                              |
      |                              +--> MatchingService
      |
      +--> MarketIntelligenceService
      |
      +--> local negotiation API
             +--> NegotiationAgentService --> OpenAI Agents SDK Runner
                    +--> inspect_market / submit_offer / ask_user / finish_negotiation
                    +--> deterministic guardrails --> MockOfferApi --> MockSellerModel

Process memory:
  search sessions and negotiation runs

SQLite:
  live Search no-match query context only
~~~

Search, Matching, Market Intelligence, and Negotiate are logical module boundaries called directly within the FastAPI process. The transaction package contains a local mock adapter; it does not perform live eBay actions.

## FastAPI and search modes

FastAPI validates requests, selects the search mode, calls the Python modules, and builds JSON responses for React. It does not authenticate a user session. It does not return eBay tokens or raw Browse payloads.

A truthy EBAY_DEMO_MODE value selects DemoSearchService. Otherwise, api.py constructs the live SearchService and requires eBay application credentials. The demo service loads the saved snapshot at frontend/src/data/ebay_image_search_snapshot.json. It returns the same 40 listings and saved matching evidence for every valid search request; submitted description, image, size, ZIP, and refinements do not change the captured result set. The response identifies the captured query and ZIP. The browser can load the snapshot's public eBay image URLs.

The live path uses the direct eBay Browse API. Search uses image search when an image is supplied and text search when no image is supplied. If both text and image are supplied, image search supplies the candidate pool; the original description and attributes are still passed to Matching. Candidate items are hydrated through Browse item details before ranking.

The live SearchService records a query in SQLite only when it returns no listings and a NoMatchQueryStore is configured. The demo path does not use this store. See Data Contracts for exact request, response, and snapshot fields.

### Live environment selection

The live API path currently sets EBAY_ENVIRONMENT to production when the variable is unset. Set EBAY_ENVIRONMENT=sandbox explicitly to use Sandbox. This is the active API default documented in AGENTS.md and the run instructions.

## Module ownership in the current runtime

### Auth

The auth module supplies application-token configuration and client-credentials authentication for live Browse requests. The application token is cached in memory for reuse. Demo mode does not construct Auth or the eBay client.

There is no eBay user-login flow, user token, stored eBay account identity, refresh-token persistence, or frontend auth session. Auth currently owns the application token lifecycle needed by the live read path, not account connection state.

### Search

Search builds a bounded text query from the description, normalized size, brand, color, gender, and keywords; it limits the eBay query text to 100 characters. It sends the postal code and category to Browse, retrieves item details, normalizes price, size, availability, descriptions, images, and allowlisted listing metadata, and then calls Matching.

Search does not own market scoring or negotiation policy. In live mode it re-fetches an item's availability before each simulated buyer offer. In demo mode it reads availability from the same saved snapshot.

### Matching

Matching reranks the Search candidate pool. BM25 is always available. Cohere embeddings are enabled when COHERE_API_KEY is configured. ResNet-10 image similarity is configured by default and can be disabled or replaced with RESNET10_ENCODER_FACTORY. Image similarity is used only when a query image is present.

The current implementation uses weighted reciprocal-rank fusion: BM25 0.25, embedding 0.25, and ResNet 0.50, with k=60. Missing provider signals do not remove listings. The public score is normalized to 0-100 against the top fused result; the raw weighted RRF score and component ranks/scores are retained as evidence. DECISIONS.md records the same current weights and notes that an earlier equal-weight decision was superseded.

Demo mode uses the match scores and evidence saved with the snapshot; it does not invoke the live matching providers.

### Market Intelligence

MarketIntelligenceService runs in-process after Search. It consumes active SearchListing values and MatchResult values. Market calculations and condition findings are deterministic; condition findings are keyword heuristics over listing condition, title, short description, and description, not an LLM or image review.

The service selects active comparable listings using raw Matching scores and the threshold raw_score >= 0.50 * top_raw_score. Market price is item price plus shipping; tax is excluded. A comparable must have both item price and shipping known. The default minimum sample is 32. If the sample is still small and the live Search service supports it, Market Intelligence asks Search for one seed-based expansion using up to ten high-ranked listings. It does not relax filters.

The expansion affects the Market Intelligence report and its market statistics. The current /api/search response still builds its top-level listings array from the initial SearchResult, so newly expanded listings are not added to the visible listing cards. DemoSearchService has no expansion methods and never fetches additional listings.

A zero standard deviation makes the condition score the recommendation score. Otherwise, the service derives a price score from the z-score and scales it by the condition score. Unknown shipping prevents a listing from entering the priced comparable sample.

### Negotiate

The active route uses `negotiate/agent.py`, `tools.py`, `guardrails.py`, and `state.py`. `NegotiationAgentService` creates one OpenAI Agents SDK `Agent` and runs it through the SDK `Runner`, with a bounded 12-turn limit. The model chooses actions and item-price offers through four SDK function tools. It must call `inspect_market` before its first offer; that tool exposes the Market Intelligence summary and comparable prices, target, current seller price, cost status, offer count, market warnings, separate facts and claims, and ordered history.

`submit_offer` is the only tool that mutates the seller thread. Deterministic guardrails check authorization, positive price, currency, strict target and current-seller limits, improvement over the prior buyer price, offer count, and current availability immediately before calling `MockOfferApi`. No real eBay offer, acceptance, purchase, or charge endpoint is registered as an agent tool.

The user submits one `target_total` and explicit `confirmed=true`. When both shipping and tax are known, the tools compare all-in totals with the target. If either is unknown, the tools use item price as a simulation comparison fallback while the displayed estimated total stays null; this does not establish that the eventual all-in amount is below target. A seller counter strictly below target is automatically accepted by the local adapter before control returns to the model. There is no separate maximum-price input.

The tool requires a fresh market review after two consecutive equal seller counters or materially slower concessions. A user question trips the SDK run immediately. `POST /resume` validates the selected reason-specific choice, updates the same in-memory state when needed, and starts a new bounded SDK run. A stop choice ends the run. The API permits one active negotiation across the FastAPI process. Negotiation state is not durable.

Negotiation requires `OPENAI_API_KEY`; demo search does not. Missing-key and SDK failures return a safe user-visible error, preserve audit history, and send no further offer. Tests use a fake SDK model at the provider boundary and never make live OpenAI requests.

### Transaction

transaction/offer_api.py currently provides MockOfferApi, an in-memory, contract-shaped simulator. It can create mock offers and accept mock seller counters, but it performs no network requests and creates no purchase. There is no Transaction service wired to live eBay offer or purchase APIs.

## Process lifetime and persistence

The API stores search sessions and negotiation runs in module-level Python dictionaries. A search_id is valid only in the process that created it. Negotiation events, transcripts, approvals, and run status are also in memory and are lost when the process restarts. FastAPI BackgroundTasks starts the SDK run after the start response; there is no durable job queue, worker, or cross-process coordination. Pausing and resuming also remain in process memory.

The only current SQLite use is Search's no-match query store. It records the original text and image input, size, postal code, category, and remaining request filters for future retry support. No retry worker or twice-daily search job is implemented. The demo snapshot itself is a checked-in JSON file, not a database record.

## Planned architecture, not current runtime

The package layout reserves boundaries for future work:

- Transaction may later own authorized live eBay offers and purchase-related operations.
- Auth may later add user login and account state.
- Durable SQLite persistence may later cover search sessions, negotiations, and audit history.
- Background workers, notifications, and autonomous search are roadmap items, not active runtime components.
- The legacy manual Responses API loop, deterministic negotiation engine/strategy, and seller-signal judge have been removed. The OpenAI Agents SDK agent is the active negotiation path; deterministic Python tools continue to enforce hard action limits.
- Market Intelligence does not call OpenAI or another condition-review LLM.

Keep these items labeled as planned until an implementation and API contract exist.

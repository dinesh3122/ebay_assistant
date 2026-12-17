# Architecture

## Runtime status

This document separates the current implementation from planned service boundaries. As of 2026-12-17, the application runs as one React frontend and one FastAPI process. The Python package directories are in-process modules, not separately deployed services.

Implemented API routes:

- GET /health
- POST /api/search
- POST /api/negotiations
- GET /api/negotiations/{negotiation_id}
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
             +--> DeterministicNegotiationEngine
                    +--> deterministic policy and market-aware strategy
                    +--> MockOfferApi --> MockSellerModel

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

The active negotiation route uses negotiate/state.py, policy.py, strategy.py, and engine.py. It creates a DeterministicNegotiationEngine with a MarketAwareOfferStrategy, a MockOfferApi, and a seeded MockSellerModel. The engine records offer history and an audit trace in its in-memory state.

The user submits one target_total and explicit confirmed=true to start. That confirmation authorizes only simulated buyer offers and simulated acceptance of a seller counter below the target. Every buyer offer is checked against the target comparison limit, the current seller item price, the five-offer limit, and fresh listing availability. No real offer, acceptance, purchase, or charge is made.

When both shipping and tax are known, the simulation compares all-in totals with the target. If either is unknown, the simulation falls back to item price alone; the displayed estimated total stays null. This fallback does not establish that the eventual all-in amount is below target.

The current API permits only one active negotiation across the FastAPI process, which is stricter than one active negotiation per search. Negotiation state is not durable.

When a run enters `awaiting_user`, React displays the reason and stop/restart guidance. There is no endpoint to submit a reason-specific approval or resume that run.

### Transaction

transaction/offer_api.py currently provides MockOfferApi, an in-memory, contract-shaped simulator. It can create mock offers and accept mock seller counters, but it performs no network requests and creates no purchase. There is no Transaction service wired to live eBay offer or purchase APIs.

## Process lifetime and persistence

The API stores search sessions and negotiation runs in module-level Python dictionaries. A search_id is valid only in the process that created it. Negotiation events, transcripts, approvals, and run status are also in memory and are lost when the process restarts. FastAPI BackgroundTasks starts the local engine after the start response; there is no durable job queue, worker, or cross-process coordination.

The only current SQLite use is Search's no-match query store. It records the original text and image input, size, postal code, category, and remaining request filters for future retry support. No retry worker or twice-daily search job is implemented. The demo snapshot itself is a checked-in JSON file, not a database record.

## Planned architecture, not current runtime

The package layout reserves boundaries for future work:

- Transaction may later own authorized live eBay offers and purchase-related operations.
- Auth may later add user login and account state.
- Durable SQLite persistence may later cover search sessions, negotiations, and audit history.
- Background workers, notifications, autonomous search, and tool wrappers are roadmap items, not active runtime components.
- The older tool-calling negotiation agent and its LLM helpers are not used by the active FastAPI negotiation route. No LLM chooses or authorizes current negotiation actions.
- Market Intelligence does not call OpenAI or another condition-review LLM.

Keep these items labeled as planned until an implementation and API contract exist.

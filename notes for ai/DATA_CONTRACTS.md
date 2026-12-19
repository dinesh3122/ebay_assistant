# Data Contracts

This document records the current HTTP and in-process contracts as of 2026-12-17. Examples in the Runtime sections match api.py and the Python dataclasses. Proposed contracts that are not emitted by the current API are called out at the end.

The live eBay adapter uses the direct [Browse API](https://developer.ebay.com/develop/api/buy/browse_api) and its [OpenAPI specification](https://developer.ebay.com/develop/api/spec/browse_api.json). Raw eBay responses are consumed internally and are not returned to the frontend.

## Implemented HTTP endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | /health | Process health |
| POST | /api/search | Search and market report |
| POST | /api/negotiations | Start a local seller-model simulation |
| GET | /api/negotiations/{negotiation_id} | Read the current in-memory run |
| POST | /api/negotiations/{negotiation_id}/stop | Request or stop a local simulation |

## Search request

POST /api/search accepts this JSON shape. Extra fields are rejected.

~~~json
{
  "text_description": "black leather cropped jacket with silver hardware",
  "image_base64": null,
  "size": "M",
  "postal_code": "02139",
  "category_id": "11450",
  "brand": null,
  "color": "black",
  "condition": null,
  "gender": null,
  "size_system": "US",
  "keywords": [],
  "limit": 40
}
~~~

- At least one of text_description or image_base64 is required. Supplied image_base64 must be valid base64.
- size is required. size_system accepts US, EU, UK, or AU and defaults to US.
- postal_code is a required US ZIP code in 5-digit or ZIP+4 form.
- category_id defaults to 11450. limit defaults to 40 and must be between 1 and 200.
- brand, color, condition, gender, and keywords are optional. There is no budget or new_or_used field in this API request.
- In live Search, the text query is built from the description, size, brand, color, gender, and keywords, then limited to 100 characters. Condition is passed to Matching as context but is not part of build_query.
- When an image is supplied, it selects image search as the live candidate source. If text and image are both supplied, the text still informs Matching, but Search does not also issue a base text-search request.

## Search response

The route returns a generated search_id, the effective query, the data mode, the initial Search candidate count, warnings, listing cards, and a Market Intelligence report.

~~~json
{
  "search_id": "opaque-process-local-id",
  "query": "black leather cropped jacket with silver hardware M black",
  "data_mode": "live",
  "searched_by": ["text"],
  "total_candidates": 1,
  "warnings": ["INSUFFICIENT_COMPARABLES", "NO_PRICED_LISTINGS"],
  "listings": [
    {
      "id": "v1|123456789|0",
      "title": "Jacket title",
      "url": "https://www.ebay.com/itm/123456789",
      "image_urls": ["https://i.ebayimg.com/example.jpg"],
      "price": "89.99",
      "shipping": null,
      "tax": null,
      "display_price_label": "$89.99 + shipping/tax",
      "market_price": null,
      "currency": "USD",
      "condition": "USED",
      "buying_options": ["FIXED_PRICE", "BEST_OFFER"],
      "aspects": {"Size": "M"},
      "availability": "AVAILABLE",
      "size_normalization": null,
      "listing_metadata": {},
      "description": "Listing description",
      "short_description": null,
      "match": {
        "score": 100.0,
        "label": "STRONG_MATCH",
        "raw_score": 0.0041,
        "evidence": {
          "bm25_rank": 1,
          "embedding_rank": null,
          "resnet_rank": null,
          "bm25_score": 1.4,
          "embedding_score": null,
          "resnet_score": null,
          "rrf_score": 0.0041,
          "matched_terms": ["black", "jacket", "leather", "m"],
          "ranking_version": "matching-rrf-v2"
        }
      },
      "market": null
    }
  ],
  "market": {
    "source": "ACTIVE_LISTINGS",
    "market_summary": null,
    "comparable_listing_ids": ["v1|123456789|0"],
    "sample_size": 0,
    "minimum_sample_size": 32,
    "sample_sufficient": false,
    "assessments": [],
    "expansion_needed": true,
    "expansion_performed": true,
    "seed_listing_ids": ["v1|123456789|0"],
    "warnings": ["INSUFFICIENT_COMPARABLES", "NO_PRICED_LISTINGS"]
  }
}
~~~

The example values are illustrative; the live response uses the normalized Browse results. Each listing's market field is a per-listing assessment or null. The top-level market object is the serialized MarketIntelligenceReport. SearchListing raw_summary and raw_detail fields are internal and omitted.

A per-listing match object contains score (0-100), label, raw_score, and evidence. Evidence contains component ranks and scores, rrf_score, matched_terms, and ranking_version. The ranking version is currently matching-rrf-v2. Candidates without positive provider evidence remain visible with a zero score and WEAK_MATCH.

### Demo snapshot response semantics

Set EBAY_DEMO_MODE to a truthy value to select the credential-free snapshot path. It always replays the same 40 saved listings and match evidence, regardless of the validated request's description, image, size, ZIP, or refinements. The current snapshot metadata is:

~~~json
{
  "data_mode": "demo",
  "query": "orange Nike polo shirt M",
  "searched_by": ["image"],
  "total_candidates": 40,
  "demo_snapshot": {
    "id": "ebay-image-search-orange-nike-polo-2026-12-12",
    "retrieved_at": "2026-12-13T03:11:07+00:00",
    "fixed_query": "orange Nike polo shirt M",
    "postal_code_context": "02139"
  }
}
~~~

Demo mode uses the saved query and ZIP as the session context for negotiation availability checks. It makes no eBay API or runtime matching-provider calls. Listing photos may still be fetched by the browser from public eBay image URLs. When EBAY_DEMO_MODE is false or unset, api.py selects the live path; the current API code defaults EBAY_ENVIRONMENT to production unless sandbox is explicitly selected.

## Internal Search and matching types

Search uses the internal SearchRequest, SearchListing, and SearchResult dataclasses. SearchListing contains string prices, listing identity and display fields, internal raw Browse summary/detail values, and allowlisted metadata. The HTTP response does not expose raw Browse data.

Live Matching consumes hydrated SearchListing values plus MatchContext. BM25 scores original description text with required size and supplied brand, color, condition, gender, and keywords. Cohere receives the description as the query and hydrated listing text as the document when configured. ResNet-10 can compare the query image with listing images. Zero or negative provider scores contribute no rank.

The current weighted RRF values are BM25 0.25, embedding 0.25, and ResNet 0.50, with k=60. RRF contributions are provider weight / (60 + one-based rank). The raw_score is the resulting weighted RRF score. match.score is normalized against the highest fused score in the result set. Missing provider signals are allowed.

The current weights match DECISIONS.md. That file notes that an earlier equal-weight RRF decision was superseded; the weighted configuration above is what the code applies.

## Market Intelligence contract

Market Intelligence consumes SearchListing and MatchResult values directly; there is no separate persisted ActiveMarketRecord type. It considers listings active unless normalized availability is UNAVAILABLE, OUT_OF_STOCK, TEMPORARILY_OUT_OF_STOCK, SOLD_OUT, ENDED, or DELETED.

Comparable selection uses raw MatchResult scores and keeps active listings at or above 50% of the highest raw score. The sample size counts comparable listings with both item price and shipping known. Market price is item price plus shipping; tax is excluded. The minimum sample size defaults to 32.

When fewer than 32 priced comparables are available, Market Intelligence returns expansion_needed and high-scoring seed_listing_ids. If a search_service and search_request are supplied and the Search implementation supports seed expansion, it performs one expansion using up to ten high-ranked seeds and then recalculates the report. The demo service does not support expansion.

The serialized report has these fields:

- source, market_summary, comparable_listing_ids
- sample_size, minimum_sample_size, sample_sufficient
- assessments, expansion_needed, expansion_performed, seed_listing_ids, warnings

market_summary is null when there are no priced comparables. Otherwise it has sample_size, average_price, median_price, minimum_price, maximum_price, standard_deviation, first_quartile, and third_quartile. Each assessment has item_id, market_price, raw_match_score, z_score, price_score, condition, recommendation_score, budget_status, and recommendation. The current search API does not accept a budget, so budget_status is NOT_PROVIDED.

Condition findings are deterministic text heuristics over the listing condition, title, short description, and description. Damage-related words can produce POTENTIAL_DAMAGE with score 25. Uncertain wording or an unknown condition can produce CONDITION_UNCERTAIN with score 60. Otherwise the result is NO_FLAG with score 100. The service does not inspect images or call an LLM for condition review. With a positive market standard deviation, recommendation_score combines the z-score-derived price score with the condition score. With zero standard deviation, condition score alone is used.

The report may include seed-expanded listings that do not appear in the top-level listings array: api.py serializes listing cards from the original SearchResult, while Market Intelligence can build its report from the expanded working set. Those expanded listings are also absent from the stored search session and cannot be selected for negotiation with that search_id. This is the current API behavior.

## Price representation

- SearchListing item, shipping, and tax values are decimal-like strings or null.
- The HTTP listing fields price, shipping, and tax preserve those strings or null.
- display_price_label includes a total only when item price, shipping, and tax are all known. If an item price is known but either shipping or tax is unknown, it shows the item price followed by + shipping/tax. If item price is unavailable, it shows Price unavailable.
- market_price is a number for item price plus shipping only when both are known; it is null otherwise. Tax is never part of market_price.
- Negotiation target and offer prices are serialized as JSON numbers, not decimal strings. Internal negotiation Money values use Decimal and USD unless the listing currency says otherwise.

Not every API money value is represented as a decimal string.

## Auth and persistence

There is no frontend Auth session contract. The live Browse client obtains an eBay application token with client credentials and caches it in memory. User tokens and eBay account state are not implemented or returned to React.

A search_id references process-local state in api.py. The SearchResult, market report, and ZIP used by a search are held in a Python dictionary. Negotiation runs and their traces are held in Python dictionaries and disappear when the process restarts.

In live mode, Search's NoMatchQueryStore may persist searches that returned no listings to SQLite. It stores text_description, image_base64, size, postal_code, category_id, and a JSON object of the remaining request filters. SEARCH_DB_PATH selects the database path and defaults to search.sqlite3. No scheduled retry worker is implemented. Demo mode uses its checked-in JSON snapshot and does not write no-match records.

## Negotiation API

### Start request

POST /api/negotiations requires this target-only payload. Extra fields are rejected.

~~~json
{
  "search_id": "opaque-process-local-id",
  "listing_id": "v1|123456789|0",
  "target_total": 100.0,
  "confirmed": true
}
~~~

target_total must be greater than zero and no more than 1,000,000. confirmed must be true or the route rejects the request. The listing must belong to the in-memory search session and include BEST_OFFER in its buying_options.

The confirmation authorizes only simulated buyer offers and simulated acceptance of a seller counter below the applicable comparison target. The route constructs MockOfferApi and MockSellerModel; it does not call eBay offer, acceptance, purchase, or payment APIs. The FastAPI process allows one active negotiation globally, not one per search. A second active start returns HTTP 409; the API tests cover attempts to start across different search sessions.

### Negotiation status response

GET /api/negotiations/{negotiation_id} and POST /api/negotiations/{negotiation_id}/stop return the serialized run state. Key fields include:

~~~json
{
  "negotiation_id": "opaque-process-local-id",
  "search_id": "opaque-process-local-id",
  "listing_id": "v1|123456789|0",
  "status": "running",
  "state": "continue",
  "message": "Starting the seller-model negotiation.",
  "error": null,
  "target_total": 100.0,
  "currency": "USD",
  "shipping_estimate_missing": false,
  "tax_estimate_missing": false,
  "offers_sent": 0,
  "max_offers": 5,
  "offers_remaining": 5,
  "decision_action": "continue",
  "decision_reason_code": "permitted_offer_available",
  "decision_rationale": "A buyer offer remains below the target and the current seller price.",
  "decision_evidence": [],
  "latest_buyer_offer": null,
  "market_evidence": null,
  "offer_history": [],
  "pending_question": null,
  "trace": []
}
~~~

At initial start, `decision_evidence` contains the target and current seller item price, and `trace` contains the local-simulation authorization event; those values are abbreviated as empty arrays in this shape-only example. The response also includes a `market_evidence` object when a market distribution is available. `status` is running, completed, awaiting_user, stopped, or error. `state` repeats the latest decision action (continue, ask_user, accept, or stop); it is not a separate negotiation-state enum. Each `offer_history` item contains offer_id, actor, price, estimated_total, currency, message, created_at, and status. `estimated_total` is null if shipping or tax is unknown. While status is `awaiting_user`, `pending_question` contains the pause reason, recommendation, optional proposed price, and the allowed choices. Each trace entry contains actor, event_type, message, created_at, and evidence.

Internal negotiation state uses Money, CostEstimate, ListingFacts, NegotiationContext, OfferEvent, and NegotiationAuditEvent. The five-offer limit, one-active-run process limit, and target/currency checks are enforced by deterministic code. Live availability is fetched again before every offer; demo availability is checked against the snapshot.

If both shipping and tax are known, the buyer offer and seller counter are compared using item price plus those costs. If either cost is unknown, the local simulation uses item price alone for target comparison and leaves estimated_total null. This fallback can continue the simulation but does not prove the eventual all-in price is below the target. Buyer offers must also remain below the current seller item price. Seller counters are automatically accepted only when the applicable comparison amount is strictly below target.

Starting or resuming a negotiation runs the bounded Agents SDK service through FastAPI BackgroundTasks. The state and transcript remain in process memory; this is not a durable job or persisted audit log.

POST `/api/negotiations/{negotiation_id}/resume` accepts only a choice listed in the current `pending_question`. A changed target is required for `change_target`. Valid resume choices clear the pending question and start a fresh bounded SDK run using the same in-memory state; `stop` ends the simulation. POST `/api/negotiations/{negotiation_id}/stop` stops an active or paused local simulation.

The ordered trace records the user's local-simulation authorization, each
reason-specific resume choice, any target change, and a user stop. It also
records agent actions and tool guardrail decisions; it does not expose hidden
model chain-of-thought.

## Error behavior

The API uses FastAPI validation responses and route-specific HTTPException details rather than one common error object. Search can return validation errors, a safe auth error detail with code/message, or a generic eBay failure detail. Negotiation routes return details for missing sessions/listings, unsupported offers, confirmation, and conflicts. There is no runtime error_id, raw_reference, or stable API error envelope.

## External Browse data

The live Search adapter uses GET /buy/browse/v1/item_summary/search, POST /buy/browse/v1/item_summary/search_by_image, and GET /buy/browse/v1/item/{item_id}. It sends the eBay marketplace header for EBAY_US and uses application authorization. Browse search summaries are hydrated through item details before Matching. Browse summaries/details are normalized into SearchListing. Fields vary by eBay response; the adapter keeps raw data internal and exports only normalized listing fields and allowlisted listing_metadata.

## Contracts that are not implemented

The following schemas from earlier design drafts are not current HTTP response contracts or persisted runtime objects:

- Auth connection/session objects containing user identity, scopes, and refresh-token state
- Separate MarketRecord and model-generated ConditionFinding records
- A generic approval object or AWAITING_USER_APPROVAL negotiation state enum
- Durable negotiation state that survives API process restarts
- Transaction requests that send live offers, accept eBay offers, or create purchases
- A standardized API error object with error_id and raw_reference
- Generic fixture metadata records

Add or revise these contracts only when an implementation exposes them.

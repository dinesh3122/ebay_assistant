# Data Contracts

This document defines the stable internal contracts between the React frontend,
FastAPI backend, direct eBay API adapters, market intelligence, condition
review, and later agent tools.

The eBay-specific contracts are based on the official [Browse API guide](https://developer.ebay.com/develop/api/buy/browse_api) and [Browse API OpenAPI specification](https://developer.ebay.com/develop/api/spec/browse_api.json).

## Principles

- Preserve raw eBay responses for debugging and fixture generation.
- Normalize external responses before business logic or UI use.
- Do not expose eBay response objects directly to the frontend or agent.
- Use decimal strings for money at API boundaries.
- Preserve source, marketplace, retrieval time, and freshness metadata.
- Represent missing data explicitly; never invent shipping, tax, or condition data.
- Validate all external and LLM-produced data at the boundary.

## Phase 1 API scope

Initial marketplace: `EBAY_US`. Initial operations are read-only.

| Purpose | Method | Endpoint |
|---|---|---|
| Text/category search | `GET` | `/buy/browse/v1/item_summary/search` |
| Image search | `POST` | `/buy/browse/v1/item_summary/search_by_image` |
| Listing details | `GET` | `/buy/browse/v1/item/{item_id}` |

Browse API calls use an application access token obtained through the client-credentials flow. Send `X-EBAY-C-MARKETPLACE-ID: EBAY_US`. Support `X-EBAY-C-ENDUSERCTX` and contextual location for improved shipping estimates.

## Search request

```json
{
  "text_description": "black leather cropped jacket with silver hardware",
  "image": {"content_type": "image/jpeg", "base64": "..."},
  "size": {"value": "M", "system": "US", "category": "adult_womens"},
  "garment_type": "jacket",
  "brand": null,
  "color": "black",
  "condition": null,
  "new_or_used": null,
  "gender": null,
  "include_keywords": [],
  "exclude_keywords": [],
  "delivery_country": "US",
  "delivery_postal_code": "02139",
  "budget": null,
  "page": 0,
  "page_size": 50
}
```

Rules:

- `text_description` or `image` is required.
- `size` is required for the jacket search flow.
- `budget` is optional during search and required when negotiation starts.
- `delivery_country` is `US` for the initial product.
- `delivery_postal_code` is required for the initial product so shipping and tax estimates can be requested.
- The adapter controls pagination, marketplace, and safety-related filters.

## Interpreted search query

```json
{
  "query_text": "black leather cropped jacket silver hardware",
  "category_id": "11450",
  "aspect_filters": {
    "Brand": [],
    "Color": ["Black"],
    "Size": ["M"]
  },
  "filters": {
    "buying_options": ["FIXED_PRICE", "BEST_OFFER"],
    "conditions": []
  },
  "excluded_terms": [],
  "source": ["text", "image"],
  "warnings": []
}
```

The eBay `q` parameter is limited to 100 characters. Keep the full internal query for auditability, but enforce the API limit before sending the request.

## Auth session

Auth state is owned by the Auth service and is never returned to React or the agent:

```json
{
  "connection_id": "connection-id",
  "ebay_user_id": "optional-user-id",
  "environment": "production",
  "marketplace": "EBAY_US",
  "granted_scopes": ["scope-name"],
  "application_token_expires_at": "2026-12-12T00:00:00Z",
  "user_token_expires_at": "2026-12-12T00:00:00Z",
  "status": "CONNECTED",
  "last_error": null
}
```

Refresh tokens are encrypted at rest and represented only by an internal reference in application logs and service responses.

## Raw eBay search response

```json
{
  "href": "https://api.ebay.com/buy/browse/v1/item_summary/search?...",
  "total": 1234,
  "limit": 50,
  "offset": 0,
  "next": "https://api.ebay.com/...&offset=50",
  "prev": null,
  "item_summaries": [],
  "refinements": {},
  "warnings": []
}
```

Treat `next` and `prev` as opaque links. The frontend must not construct eBay pagination URLs.

## Raw listing summary

Preserve these fields when returned:

```json
{
  "item_id": "v1|123456789|0",
  "legacy_item_id": "123456789",
  "title": "Jacket title",
  "image": {"image_url": "https://..."},
  "additional_images": [{"image_url": "https://..."}],
  "item_web_url": "https://www.ebay.com/itm/...",
  "price": {"value": "89.99", "currency": "USD"},
  "buying_options": ["FIXED_PRICE", "BEST_OFFER"],
  "condition": "USED",
  "condition_id": "3000",
  "category_id": "optional",
  "category_path": "...",
  "localized_aspects": [{"name": "Brand", "value": "..."}],
  "item_location": {},
  "seller": {},
  "shipping_options": [],
  "item_origin_date": "2026-12-12T00:00:00.000Z"
}
```

Search summaries may not contain full descriptions or complete shipping details. Retrieve the detailed item when those fields are required.

## Normalized listing

```json
{
  "listing_id": "v1|123456789|0",
  "legacy_listing_id": "123456789",
  "title": "Jacket title",
  "description": null,
  "short_description": null,
  "listing_url": "https://www.ebay.com/itm/...",
  "marketplace": "EBAY_US",
  "images": ["https://..."],
  "garment_type": "jacket",
  "brand": null,
  "color": null,
  "condition": "USED",
  "condition_description": null,
  "size": {
    "original_value": "M",
    "original_system": "US",
    "normalized_value": "M",
    "normalized_system": "US",
    "category": "adult_womens",
    "equivalents": [],
    "confidence": null
  },
  "buying_options": ["FIXED_PRICE", "BEST_OFFER"],
  "price": {
    "item": {"amount": "89.99", "currency": "USD", "source": "ebay"},
    "shipping": {"amount": null, "currency": "USD", "source": "ebay"},
    "tax": {"amount": null, "currency": "USD", "source": "ebay"},
    "total": null,
    "display_label": "$89.99 + shipping/tax",
    "as_of": "2026-12-12T00:00:00Z"
  },
  "availability": "AVAILABLE",
  "listing_metadata": {
    "category_id": "57988",
    "category_path": "Clothing, Shoes & Accessories|Coats, Jackets & Vests",
    "category_id_path": "11450|57988",
    "categories": [{"category_id": "57988", "category_name": "Coats, Jackets & Vests"}],
    "item_location": {"city": "Boston", "state_or_province": "MA", "country": "US"},
    "seller": {"username": "seller-name", "feedback_score": 123, "feedback_percentage": "99.8"},
    "condition_description": "Pre-owned in good condition.",
    "item_creation_date": "2026-01-01T00:00:00.000Z",
    "item_end_date": "2026-12-31T00:00:00.000Z",
    "listing_marketplace_id": "EBAY_US",
    "product": {"epid": "product-id", "brand": "Example Brand", "gtins": []},
    "shipping_options": [],
    "estimated_availabilities": [],
    "return_terms": {"returns_accepted": true, "return_period": {"value": 30, "unit": "DAY"}},
    "condition_descriptors": []
  },
  "shipping": {},
  "seller": {},
  "source": {
    "api": "browse",
    "retrieved_at": "2026-12-12T00:00:00Z",
    "fixture_id": null
  }
}
```

Search must preserve the user's original natural-language description separately
from the bounded eBay `q` query. Candidate listings should be hydrated through
`GET /buy/browse/v1/item/{item_id}` and passed to Matching so it can use the
full listing description, short description, title, and localized aspects. The
normalized listing should retain the full description after sanitization rather
than reducing it to a title. Search calls Matching after hydration and returns
the listings in match order. Each result also exposes the corresponding
`MatchResult` with a 0–100 `match_score`, label, and ranking evidence.

Search also preserves an allowlisted `listing_metadata` object from Browse
item details: category path/IDs, product identifiers and brand, item location
(city/state/country), public seller username and feedback fields, condition
description/descriptors, creation/end dates, marketplace, shipping options and
delivery estimates, estimated availability, return terms, marketing price, and
item-group identifiers. Raw Browse payloads remain internal. Search marks an
item `ENDED` when its `itemEndDate` is in the past. Seller feedback is captured
as listing metadata only; seller-rating analysis remains deferred.

Matching owns the following contract:

```json
{
  "raw_score": 0.0489,
  "match_score": 82.0,
  "match_label": "STRONG_MATCH",
  "match_evidence": {
    "text_match_score": 82.0,
    "image_match": true,
    "matched_terms": ["cropped", "leather", "black"],
    "description_references": ["silver hardware", "zipper closure"],
    "ranking_version": "matching-v1"
  }
}
```

The current implementation adds component-level evidence for hybrid ranking:

```json
{
  "match_score": 82.0,
  "match_label": "STRONG_MATCH",
  "evidence": {
    "bm25_rank": 1,
    "embedding_rank": 2,
    "resnet_rank": 1,
    "bm25_score": 3.14,
    "embedding_score": 0.91,
    "resnet_score": 0.87,
    "rrf_score": 0.0489,
    "matched_terms": ["black", "cropped", "leather", "m"],
    "ranking_version": "matching-rrf-v1"
  }
}
```

RRF contributions are `1 / (60 + rank)` with one-based ranks. A provider may
omit a candidate when it cannot score it; the candidate remains in the final
result and receives contributions from the other providers. `match_score` is
the normalized public score on a 0–100 scale; the raw RRF score remains in
`raw_score` and is duplicated in `evidence.rrf_score` for evidence consumers.
BM25 receives the original description plus required size and supplied brand,
color, condition, gender, and keyword context. Cohere receives the original
description as `search_query` and full hydrated listing text as
`search_document`. `matched_terms` records query tokens shared with the
hydrated listing. Zero or negative provider scores provide no RRF evidence;
results with no positive signals remain visible with a zero score and
`WEAK_MATCH` label.

Market Intelligence consumes hydrated active listings and Matching results:

```json
{
  "source": "ACTIVE_LISTINGS",
  "sample_size": 32,
  "minimum_sample_size": 32,
  "sample_sufficient": true,
  "comparable_listing_ids": ["listing-id"],
  "market_summary": {
    "average_price": 84.12,
    "median_price": 79.99,
    "standard_deviation": 22.4
  },
  "assessments": [
    {
      "item_id": "listing-id",
      "market_price": 61.99,
      "raw_match_score": 0.048,
      "z_score": -1.0,
      "price_score": 75,
      "condition": {
        "status": "NO_FLAG",
        "score": 100,
        "warnings": [],
        "evidence": []
      },
      "recommendation_score": 75,
      "budget_status": "NOT_PROVIDED",
      "recommendation": "reasonable_deal"
    }
  ],
  "expansion_needed": false,
  "expansion_performed": false,
  "seed_listing_ids": [],
  "warnings": []
}
```

`market_price` is item price plus shipping and excludes tax. Comparable
selection uses raw RRF scores with `raw_score >= 0.50 * top_raw_score`; the
human-facing 0–100 match score is not used. If fewer than 32 priced
comparables are available, `expansion_needed` is true and
`seed_listing_ids` identifies high-raw-score listings for seed-first search
expansion before filter relaxation. The current core product performs the
seed-first expansion through Search; filter relaxation remains deferred.

### Price rules

- Money values retain their currency and use decimal strings.
- Shipping and tax may be null.
- Populate `total` only when all required components are trustworthy.
- If shipping or tax is unavailable, use `$X + shipping/tax` for `display_label`.
- Initial currency is USD.

The Browse adapter must leave unavailable shipping and tax as null; do not
interpret missing shipping as free. Search-result price labels use the
available item price plus `+ shipping/tax` if either amount is unknown. Browse
item search supplies location-aware shipping estimates when available; tax
remains null unless an explicit estimate is returned.

When a search returns no listings, Search persists the original description,
image, size, postal code, category, and remaining request filters in SQLite.
This preserves the query context for a future retry worker; scheduling and
retry execution remain deferred.

For Market Intelligence, the comparable-market price is `item price + shipping`.
Tax is excluded from the distribution because it is buyer-location-dependent.
The Matching `raw_score` is used to select comparables with a relative threshold
of `raw_score >= 0.50 * top_raw_score` for the current result set. The public
0–100 `match_score` is display-only for Market Intelligence and must not be
used as a deal-score multiplier.

## Size normalization

Preserve the seller's original size and store normalized equivalents separately:

```json
{
  "original_value": "42",
  "original_system": "EU",
  "normalized_value": "L",
  "normalized_system": "US",
  "category": "adult_mens",
  "equivalents": [
    {"system": "UK", "value": "42"},
    {"system": "US", "value": "L"}
  ],
  "confidence": 0.85,
  "source": "size-normalization-table"
}
```

Size conversion must be category- and gender-aware. A conversion must never
overwrite the original listing value. The first reference mapping is the
MIT-licensed Kōbō Labs garment-measurements baseline for women's and men's tops.
Numeric cross-system sizes normalize only when the source system and
gender/category are known and the mapping is unambiguous. Ambiguous or missing
context remains unresolved with its original value preserved. See
`THIRD_PARTY_NOTICES.md` for attribution and license.

## Active market records

Market data comes from Browse active listings. The provider must return `source: ACTIVE_LISTINGS`.

```json
{
  "record_id": "source-specific-id",
  "source": "approved-market-source",
  "status": "ACTIVE",
  "listing_id": "optional",
  "observed_at": "2026-12-12T00:00:00Z",
  "title": "Jacket title",
  "normalized_attributes": {
    "garment_type": "jacket",
    "brand": null,
    "size": null,
    "condition": "USED"
  },
  "price": {"amount": "89.99", "currency": "USD"},
  "shipping": {"amount": null, "currency": "USD"},
  "total": null,
  "images": [],
  "description": null
}
```

`status` is `ACTIVE` for Browse records.

## Condition finding

```json
{
  "listing_id": "v1|123456789|0",
  "status": "POTENTIAL_DAMAGE",
  "damage_types": ["stain", "tear", "missing_component"],
  "evidence": [
    {"source": "description", "quote_or_reference": "small tear near left cuff"}
  ],
  "severity": "MINOR",
  "requires_user_review": true,
  "model": "condition-judge-model",
  "created_at": "2026-12-12T00:00:00Z"
}
```

Allowed statuses:

- `NO_EXPLICIT_DAMAGE_FOUND`
- `POTENTIAL_DAMAGE`
- `DAMAGE_CONFIRMED_FROM_DESCRIPTION`
- `NOT_EVALUATED`

## Market recommendation

```json
{
  "comparison_set_id": "comparison-set-id",
  "listing_id": "v1|123456789|0",
  "sample_size": 25,
  "active_count": 25,
  "price_statistics": {
    "mean": {"amount": "120.00", "currency": "USD"},
    "median": {"amount": "115.00", "currency": "USD"},
    "standard_deviation": {"amount": "25.00", "currency": "USD"}
  },
  "listing_price": {"amount": "89.99", "currency": "USD"},
  "price_z_score": -1.0,
  "condition_penalty": 0,
  "recommendation_score": 82,
  "confidence": 0.72,
  "insufficient_sample": false,
  "explanation": "Price is below the comparable active-jacket market and no explicit damage was found."
}
```

At least 32 comparable items should be used where possible. If fewer are found, Search should broaden retrieval using similar items. If no items are found, the user may create an autonomous-search job. Insufficient data must be represented explicitly rather than producing a misleading z-score. If standard deviation is zero, condition findings determine the recommendation score.

## Negotiation and approval

```json
{
  "negotiation_id": "negotiation-id",
  "listing_id": "v1|123456789|0",
  "budget": {"amount": "100.00", "currency": "USD"},
  "buyer_offer_count": 0,
  "max_buyer_offers": 5,
  "state": "AWAITING_FIRST_OFFER",
  "approval": {
    "required": true,
    "status": "NOT_REQUESTED",
    "action": "SEND_OFFER"
  },
  "events": []
}
```

Negotiation states include:

- `AWAITING_BUDGET`
- `AWAITING_FIRST_OFFER`
- `OFFER_PENDING`
- `COUNTEROFFER_RECEIVED`
- `AWAITING_USER_APPROVAL`
- `ACCEPTED`
- `DECLINED`
- `EXPIRED`
- `LISTING_UNAVAILABLE`
- `STOPPED`

## API error

```json
{
  "error_id": "request-id",
  "source": "ebay_browse",
  "http_status": 400,
  "code": "EBAY_ERROR_CODE",
  "message": "Safe user-facing summary",
  "retryable": false,
  "field_errors": [],
  "raw_reference": "fixture-or-log-reference",
  "created_at": "2026-12-12T00:00:00Z"
}
```

Never expose access tokens, client secrets, authorization headers, payment information, or private addresses in errors.

## Fixture metadata

```json
{
  "fixture_id": "browse-search-jacket-001",
  "api": "browse",
  "operation": "item_summary_search",
  "marketplace": "EBAY_US",
  "request_fingerprint": "sha256:...",
  "captured_at": "2026-12-12T00:00:00Z",
  "sanitized": true,
  "raw_response_file": "response.json"
}
```

Fixtures must not contain API credentials, payment information, private addresses, or unreviewed personal data.

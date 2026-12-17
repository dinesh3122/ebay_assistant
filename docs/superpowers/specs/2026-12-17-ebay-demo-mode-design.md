# Credential-Free eBay Demo Mode

## Intent

Let someone run the web app and demonstrate search results and simulated negotiation without eBay API credentials. Use the repository's existing 40-listing production Browse snapshot rather than making a new API request or creating invented listing data.

## Goals

- Add a backend configuration switch, `EBAY_DEMO_MODE`, for choosing demo or live eBay data.
- In demo mode, bypass eBay authorization and backend eBay API requests and serve the saved snapshot.
- Clearly label the search results as a fixed demo snapshot. The same saved query and results are shown even if the submitted search inputs differ.
- Use saved availability for the demo negotiation's listing checks.
- Preserve the existing negotiation service behavior: policy, target checks, seller responses, offer count, approval behavior, and local-only effects do not change.
- Make the documented local setup work with demo mode and no eBay keys.

## Approaches

1. **Replay the normalized 40-listing snapshot in FastAPI (selected).** Reuse `frontend/src/data/ebay_image_search_snapshot.json`, which already contains the captured search context, listing details, match evidence, market summary, and condition warnings. This provides a complete, deterministic demo and avoids eBay credentials, optional model APIs, and network requests from the backend. The result set is tied to the captured orange Nike polo search.
2. **Replay raw Browse summaries and item details through the normal Search pipeline.** This exercises more of the Search implementation, but the repository does not have a 40-item raw Browse fixture. It would require more captured data and could invoke optional matching providers.
3. **Serve the snapshot from React only.** This leaves backend negotiation availability connected to the real eBay client, so the app still would not run without credentials.

The fixed snapshot is chosen because it is already the complete frozen production result set and meets the credential-free demo goal with the fewest moving parts.

## Runtime behavior

- `EBAY_DEMO_MODE=true` selects the snapshot-backed path. This path must not instantiate or call `EbayAuthConfig`, `EbayClient`, or optional matching providers.
- `EBAY_DEMO_MODE=false` selects the existing live Browse path and requires the existing eBay configuration.
- The provided local `.env.example` enables demo mode so the documented setup can run without eBay keys.
- The API response identifies demo mode and the snapshot ID. The frontend displays that information so frozen data cannot be mistaken for live search.
- Demo search stores listing and market data in the same session boundary used by negotiation. Its availability check reads the saved listing availability; the negotiation engine and mock seller remain unchanged.

## Non-goals and limits

- Demo mode does not perform a new or query-specific search. It always replays the captured 40-listing response, regardless of edited search inputs.
- Demo mode does not change or bypass negotiation policy; it only changes the source of search data and the read-only availability answer.
- This is not an air-gapped offline mode. Listing images still use their captured public image URLs and need internet access to load.
- No live offer, acceptance, purchase, or charge is enabled.

## Acceptance criteria

- With eBay credentials absent and `EBAY_DEMO_MODE=true`, the app returns the full saved result set, market summary, warnings, and a visible demo indicator.
- The demo search and negotiation availability paths make no eBay auth or Browse requests.
- A simulated negotiation can start from a demo result and uses the existing deterministic engine/policy and seeded probabilistic mock seller.
- With `EBAY_DEMO_MODE=false`, the existing live service construction remains in effect.
- Tests cover both mode selection and the no-eBay-call guarantee; documentation explains setup and the fixed-query limitation.

## Implementation status (2026-12-17)

The demo path is implemented in `search/demo.py` and selected at the API
boundary in `api.py`; the frontend labels the mode and discloses the captured
query and ZIP. Current implementation and test sources of truth are those
files, `tests/search/test_demo.py`, `tests/test_demo_mode.py`, and the demo
dashboard coverage in `frontend/src/App.test.tsx`. The dated requirements
above remain the design record. Later negotiation policy changes, including
the item-price fallback for unknown shipping or tax, are tracked separately in
`notes for ai/DECISIONS.md` and the negotiation code/tests.

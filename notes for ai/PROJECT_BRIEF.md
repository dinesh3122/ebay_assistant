# Project Brief

## Product

Intended product: an eBay clothing assistant that initially focuses on jackets, finds visually or textually similar clothing, compares prices with the market, flags possible damage, and simulates bounded negotiations for eligible listings. See [Current implementation](#current-implementation-2026-12-17) for what the prototype currently supports.

## User and problem

The user has seen clothing they like—possibly in an Instagram post—but may not know the exact product name or eBay terminology. They want to find the item quickly, determine whether a listing is a good deal, and avoid spending time repeatedly browsing listings or negotiating with sellers.

The minimum input is an image or a text description plus the user's size. The user may provide both image and text. Text should be interpreted and rewritten into a stronger eBay clothing search query.

## Inputs

Required:

- An image or text description
- Size

Optional search refinements:

- Garment type
- Brand
- Color
- Condition preference
- New versus used
- Gender or department
- Country
- Include or exclude keywords

There is no deadline input in the current product scope.

A target total is required after the user clicks `Start negotiation` and before any simulated offer can be sent. When shipping and tax estimates are available, the agent checks offers against the all-in target. If either estimate is unknown, the local simulation compares item price with the target so it can continue, while keeping the all-in total unavailable in the interface. This fallback does not mean the eventual all-in price is below target. A postal code is required so shipping and tax estimates can be requested.

## Intended core experience

1. The user submits an image, text description, or both.
2. The application preserves the full natural-language description and extracts useful clothing attributes from it.
3. The extracted attributes are converted into a bounded eBay query.
4. The application searches eBay for Buy It Now and Make Offer clothing listings.
5. Listing details and descriptions are retrieved and used to rank matches against the user's original description.
6. Weak matches remain visible rather than being silently discarded.
7. If there are no matches, the application recommends which search parameters to expand.
8. Prices are displayed with shipping and estimated tax when available; otherwise display the item price followed by `+ shipping/tax`.
9. Visually similar active Browse listings returned for the same search provide market context.
10. An LLM judge reads listing descriptions and images for potential clothing damage.
11. Listings with possible damage receive a prominent warning and ask the user whether they want to review the item.
12. Listings receive a recommendation score. The initial deal concept favors a low price z-score and penalizes condition issues.
13. The user can click `Start negotiation` for one listing and provide one all-in target total.
14. Confirmation authorizes only the local seller-model simulation. The agent sends offers below the target and automatically accepts a simulated seller counter only when its comparison amount is strictly below target: all-in when shipping and tax are known, item price when either is unknown. In the latter case, the total remains unknown and may exceed target after shipping or tax.
15. A negotiation can contain up to five buyer offers, with seller counters supported after each offer.
16. The user can open a negotiation transcript and see the current negotiation status directly on the listing.

## Current implementation (2026-12-17)

The experience above describes product goals. The current dashboard and API
have these limits and behaviors:

- The dashboard exposes a description, reference image, size, and ZIP. It
  always sends an image: the uploaded file or its bundled starter image. The
  backend accepts text-only searches, but the current dashboard does not expose
  that path. The API accepts structured brand, color, condition, gender,
  keyword, category, and size-system fields that the dashboard does not expose;
  not every refinement listed above is implemented as an API field.
- `EBAY_DEMO_MODE=true` selects a fixed 40-listing eBay Browse snapshot and
  needs no eBay credentials or backend eBay API calls. The supplied
  `.env.example` enables demo mode; when the variable is unset or false, the
  API selects live Browse search, which requires eBay application credentials
  and defaults to the production environment. Demo results ignore submitted
  search fields. The API returns the captured query and ZIP, which the results
  page discloses. The browser may load listing photos from eBay's public image
  CDN.
- Live search uses eBay Browse and ranks its returned candidates. The dashboard
  filters out listings with a match score below 50/100. Its no-results message
  offers a general suggestion to broaden the description or try another image;
  it does not recommend specific search parameters.
- Current damage and condition warnings come from deterministic keyword checks
  over listing condition and text fields. There is no LLM or image-based damage
  review in the active service, and a warning does not open a separate review
  prompt. Scheduled twice-daily no-match searches are not implemented.
- In live mode, Market Intelligence analyzes active Browse results and tries
  seed-based expansion when the comparable sample is below 32. Demo mode
  analyzes the saved snapshot and does not retrieve more listings; its records
  are not refreshed to confirm current availability. The service reports when
  data is insufficient. Controlled filter relaxation is not implemented.
- Negotiation uses the local deterministic engine and seeded probabilistic
  mock seller in both
  search modes. The user confirms one target before the local run; no live eBay
  offer, acceptance, purchase, or charge is made. When either shipping or tax
  is unknown, policy compares item price with the target and keeps the all-in
  total unavailable, so that fallback does not prove the eventual total is
  under target. The engine caps buyer offers at five and checks availability
  before each offer. The API starts negotiations only for listings with the
  `BEST_OFFER` buying option; the mock seller supports accept, counter, and
  decline responses, but not seller questions. Demo availability comes from the
  saved snapshot; live availability is re-fetched through Browse. The API
  currently allows one active negotiation across the running process, rather
  than one per search.
- If the negotiation reaches `awaiting_user`, the UI explains the pause and
  tells the user to stop and review the listing or search before starting
  again. There is not yet an API or UI flow for reason-specific approval and
  resuming the same negotiation.
- Search sessions and negotiation runs are held in API process memory. SQLite
  remains the selected persistence direction, but these active flows do not
  currently persist their state there.

## The “wow” moment

The user supplies an image and target total, and the agent finds a promising clothing item and simulates an automatic negotiation without requiring the user to browse listings or exchange messages manually.

## Intended dashboard experience

The application is a web dashboard. It should display:

- Search inputs and interpreted query
- Summary statistics above the listing results
- Listing cards with images, total displayed price, match information, recommendation score, and condition warnings
- Current negotiation status directly on each listing
- A clickable negotiation transcript
- Attention-required listings moved to the top of the results

Attention states include:

- Seller counteroffer received
- Seller asks a question
- Potential damage detected
- A cost estimate is unavailable and the agent needs the user to resolve it
- Fifth buyer offer reached
- Listing is no longer available

For an unavailable listing, show a clear message such as: “This listing is no longer available.” General condition uncertainty is not an attention state in v1.

## Intended market intelligence

Market Intelligence uses active Browse listings only.

The initial deal concept is:

- Lower price z-score is better.
- The minimum market sample size is 32.
- If fewer than 32 comparable items are found, the system broadens the search using similar items.
- If no items are found, the user can start an autonomous search that persists the query and checks eBay twice daily.
- If standard deviation is zero, condition determines the recommendation score instead of the z-score.
- Condition problems reduce the score.
- Potential damage is more important than other condition considerations.
- Uncertainty handling beyond explicit potential damage is deferred.

Seller rating and authenticity risk are out of scope for the initial scoring model. Visual search results are assumed to be relevant for v1; a separate vision model may supplement the eBay search model later.

## Intended negotiation and safety

- Only Buy It Now and Make Offer listings are supported initially.
- Bidding is deferred.
- The agent may send simulated buyer offers automatically. Their known all-in total must be strictly below the user's target, and the item price must be below the current seller price. If shipping or tax is unknown, the current simulation compares item price and leaves the all-in total unavailable; this does not prove the all-in price is below target.
- The local seller model's counter is accepted automatically only when the applicable comparison amount is strictly below the target: all-in total when costs are known, item price when either cost is unknown. Equality is not enough.
- Starting the simulation does not call eBay offer or acceptance APIs and does not authorize a purchase or charge.
- The agent continues automatically after each seller response when a permitted offer remains.
- There is no minimum discount requirement.
- A maximum of five buyer offers is supported.
- Seller counters are tracked and handled within the negotiation state.
- Only one listing may be negotiated at a time for a single search.
- Parallel negotiations are not supported because an accepted eBay offer may trigger a purchase.
- The user must receive a clear warning before beginning a negotiation.
- The application must never exceed the user's approved target. Any future live action that could create a charge or purchase commitment requires separate explicit user approval.
- Before every offer, the system re-fetches or validates listing availability.

## Product success criteria

- A user can search clothing using only an image or only a text description.
- Text is converted into a useful eBay query.
- Results show total price including shipping and estimated tax.
- Users can distinguish strong matches, weak matches, potential damage, and unavailable listings.
- Market statistics are understandable and based on comparable active listings from the same search.
- The agent can complete a bounded local negotiation without making an offer at or above the target or current seller price.
- The user sees negotiation progress by default and can expand the decision trace and offer history.
- No purchase-related action occurs without the required user approval.

## Deliberately deferred

- Bidding and auction strategy
- Parallel negotiations for one search
- Grouping similar listings into department-store-style racks
- A separate vision model to supplement eBay visual search
- Advanced visual-match grading
- Historical-sales market intelligence
- User input to resolve general condition uncertainty
- Seller-rating analysis
- Authenticity-risk analysis
- Deadline-based search behavior

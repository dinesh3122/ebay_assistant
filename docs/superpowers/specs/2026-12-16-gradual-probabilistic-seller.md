# Gradual Probabilistic Seller

## Goal

Give the local seller simulation varied, gradual responses so seller counters can move over several turns instead of repeating one fixed reservation price.

## Behavior

- Keep one seller profile with a private reservation price supplied to `MockSellerModel`.
- Cap the effective reservation price at the listing's asking price: the seller model must accept an offer at the listed Buy It Now price.
- Accept an offer at or above the reservation price.
- For offers from 95% up to (but not including) the reservation price, accept with 20% probability.
- Otherwise, decline with probability `min(8%, 1% + 1.5% per prior seller response)`; counter on the remaining outcomes.
- Start the first counter at the listing price. Each later counter moves 10–20% of the remaining gap toward the reservation price, chosen from the model's seeded random generator.
- Compare offer and reservation amounts in integer cents so the 95% acceptance boundary is inclusive and not affected by floating-point representation.
- Keep a counter at or above the reservation price and at least one cent above the buyer's offer.
- Accept an optional seed on `MockSellerModel`. The API seeds each run from its negotiation ID; tests supply fixed seeds.
- Keep the model local to `MockOfferApi`; it must not invoke real eBay offer or acceptance operations.

## Boundaries

The deterministic negotiation policy remains responsible for buyer offer limits, target checks, approvals, and listing availability. Seller randomness only chooses the mock seller's response and counter price.

## Implementation status (2026-12-17)

Implemented in the local seller model. Current implementation and test sources
of truth are `negotiate/seller.py`, `api.py`,
`tests/negotiate/test_seller.py`, and the seller-seeding coverage in
`tests/test_negotiation_api.py`. The API seeds each mock seller with its
negotiation ID; the model remains local to `MockOfferApi`. The requirements
above are retained as the dated design record.

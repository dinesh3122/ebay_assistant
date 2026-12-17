# Gradual Probabilistic Seller Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the fixed repeated seller counter with gradual seeded probabilistic responses in the local negotiation simulation.

**Architecture:** `MockSellerModel` owns one seeded `random.Random` instance and uses prior seller responses to track concession progress and patience. The API seeds each seller from the negotiation ID, while tests construct the model with explicit seeds. The deterministic buyer policy and mock Offer API contract remain unchanged.

**Tech Stack:** Python standard library `random`, pytest, existing React/TypeScript UI.

**Spec:** `docs/superpowers/specs/2026-12-16-gradual-probabilistic-seller.md`

**Status (2026-12-17):** Implementation is present in the local seller model,
API wiring, and tests named below. The checked steps record completion of this
plan; current implementation behavior is authoritative in those code and test
files. The plan records no commit, and no live eBay action is enabled.

## Global Constraints

- Keep the seller model local to the existing `MockOfferApi` simulation.
- Keep buyer budget, target, approval, offer-count, and availability checks deterministic.
- Never send a real eBay offer, accept a real counteroffer, or trigger a purchase.
- Keep unknown shipping and tax unknown in the negotiation state and display.

## Review Focus

- Equal seeds must reproduce the same seller response sequence.
- Different seeds near the reservation threshold should produce both acceptance and counter outcomes.
- Seller counters must descend gradually without falling below reservation or at/below the buyer's offer.
- Early low offers should usually receive counters, while decline probability grows with prior seller turns.
- API wiring must use the per-negotiation seed without changing the real eBay API boundary.

---

### Task 1: Seeded gradual seller behavior

**Files:**
- Modify: `negotiate/seller.py`
- Modify: `api.py`
- Modify: `notes for ai/DECISIONS.md`
- Create: `tests/negotiate/test_seller.py`
- Modify: `tests/negotiate/test_offer_api.py`
- Modify: `tests/negotiate/test_tool_agent.py`
- Modify: `tests/test_negotiation_api.py`

**Interfaces:**
- `MockSellerModel(reservation_price: float = 142.0, *, seed: int | str | None = None)` uses the seed for all stochastic choices in one seller run.
- `api.start_negotiation` creates the run ID before the seller and passes that ID as the seed.

- [x] **Step 1: Write failing seller-model tests**
  - `test_same_seed_replays_gradual_seller_sequence`: identical offers and history with the same seed yield identical responses.
  - `test_near_reservation_offer_has_seeded_accept_and_counter_outcomes`: fixed seeds exercise both 20% acceptance and counter branches.
  - `test_low_offers_get_gradually_lower_counters`: a fixed seed yields several counters that descend toward, but never cross, reservation.
  - `test_early_declines_are_rare_and_patience_declines_later`: seeded examples exercise the low early decline chance and increased late chance.
- [x] **Step 2: Run the seller tests and verify they fail for missing seeded behavior.**
- [x] **Step 3: Implement the seeded probabilistic response and gradual concession logic in `negotiate/seller.py`.**
- [x] **Step 4: Run the seller tests and verify they pass.**
- [x] **Step 5: Seed API runs from their negotiation IDs and fix existing seller-dependent tests to use fixed seeds.**
- [x] **Step 6: Update the confirmed decision note with the seller probabilities and verify the API still uses only `MockOfferApi`.**
- [x] **Step 7: Run the full backend suite, full frontend suite, frontend build, and `git diff --check`.**

**Review follow-up:** The first counter repeats the listing ask before concessions begin. The 95% acceptance boundary uses integer cents, and tests cover its inclusive boundary. The effective reservation is capped at the listing ask.

**Commit:** Do not commit as part of this task. The worktree contains previously approved uncommitted changes outside this feature, and this task does not complete a roadmap phase.

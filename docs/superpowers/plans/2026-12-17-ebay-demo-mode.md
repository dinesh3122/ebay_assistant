# Credential-Free eBay Demo Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the search dashboard and local simulated negotiation without eBay API credentials by replaying the existing saved 40-listing snapshot.

**Architecture:** Add a snapshot-backed `DemoSearchService` that returns the saved `SearchResult` and answers read-only availability checks from the same data. `api._services()` selects it when `EBAY_DEMO_MODE=true`, without constructing eBay auth/client or optional matching providers; live mode remains the current path. Search responses carry the selected mode and snapshot metadata so React can identify fixed demo results.

**Tech Stack:** Python, FastAPI, existing dataclasses, React, TypeScript, pytest, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-17-ebay-demo-mode-design.md`

**Status (2026-12-17):** Demo-mode implementation and the plan's listed
verification steps are recorded as complete in this worktree. The final
commit-approval item remains open. Current implementation and test sources of
truth are the files listed below and in the spec; this dated plan preserves the
original acceptance criteria and verification record.

## Global Constraints

- Use the repository's existing 40-listing production Browse snapshot; do not make a new eBay request or create invented listing data.
- Demo mode must bypass eBay authorization, eBay Browse calls, and optional matching providers.
- The same saved query and results are shown even if the submitted search inputs differ; the UI must disclose this.
- Demo availability comes from the saved listing data.
- Negotiation policy, target checks, seller behavior, offer count, approvals, and local-only effects do not change.
- `EBAY_DEMO_MODE=false` uses the existing live Browse path and requires the existing eBay configuration.
- Do not make live eBay offers, accept live counters, purchase, or charge.

## Review Focus

- Demo selection must happen before any eBay credential validation or matching provider construction; test with credentials absent and constructors set to fail if called.
- The snapshot must preserve all 40 listings, their IDs, prices, and saved match evidence; test count, ordering, and representative fields.
- A search using a different description or ZIP must still show the captured query and captured postal context; test that the UI discloses fixed results.
- Negotiation availability must come from the saved snapshot and must not reach a live Browse client; test known and unknown listing IDs.
- `EBAY_DEMO_MODE=false` must retain live client construction; test explicit mode selection.

---

### Task 1: Load the saved snapshot as typed Search data

**Files:**
- Create: `search/demo.py`
- Create: `tests/search/test_demo.py`

**Interfaces:**
- `load_demo_snapshot(path: Path | None = None) -> DemoSnapshot` reads the normalized snapshot at `frontend/src/data/ebay_image_search_snapshot.json` by default.
- `DemoSnapshot` contains `snapshot_id`, `retrieved_at`, `fixed_query`, `postal_code_context`, and the saved `SearchResult`.
- `DemoSearchService(snapshot: DemoSnapshot | None = None)` exposes `search(request: SearchRequest) -> SearchResult` and `check_availability(item_id: str, *, postal_code: str) -> str`.
- `DemoSearchService.search` returns the unchanged saved result regardless of request fields. `check_availability` returns saved status for known IDs and `UNKNOWN` for unknown IDs.

- [x] **Step 1: Write failing loader and service tests**
  - `test_load_demo_snapshot_preserves_40_listings_and_saved_search_context`: assert the snapshot ID, captured orange-Nike-polo query, ZIP `02139`, all 40 IDs in saved order, and representative image, prices, match score, and evidence.
  - `test_demo_search_replays_snapshot_for_different_search_inputs`: pass a different description, size, and ZIP and assert the saved query/listings remain unchanged.
  - `test_demo_availability_comes_from_snapshot`: assert a known ID is `AVAILABLE` and an unknown ID is `UNKNOWN`.
  - `test_invalid_snapshot_fails_clearly`: assert malformed or incomplete snapshot data raises a safe `ValueError`.
- [x] **Step 2: Run `PYTHONPATH=.. python -m pytest tests/search/test_demo.py -q -p no:cacheprovider` and confirm the new tests fail because the loader/service are missing.**
- [x] **Step 3: Implement the typed snapshot loader and `DemoSearchService` in `search/demo.py`.** Convert saved listings to `SearchListing`, saved ranking values to `MatchResult` and `MatchEvidence`, and retain the snapshot's fixed query and ZIP. Do not construct Search, Matching, or eBay clients here.
- [x] **Step 4: Run the focused test and confirm the 40 saved listings and availability behavior pass.**

### Task 2: Select demo or live data in the API boundary

**Files:**
- Modify: `api.py`
- Create or modify: `tests/test_demo_mode.py`

**Interfaces:**
- `_demo_mode_enabled() -> bool` reads `EBAY_DEMO_MODE`, treating `1`, `true`, `yes`, and `on` case-insensitively as enabled; absent or false values select live mode.
- `_services()` returns `DemoSearchService` plus the existing deterministic `MarketIntelligenceService` in demo mode, before calling `EbayAuthConfig.from_env`, constructing `EbayClient`, or building matching providers.
- `/api/search` adds `data_mode` (`demo` or `live`) and, only in demo mode, `demo_snapshot` with `id`, `retrieved_at`, `fixed_query`, and `postal_code_context`.
- At the time of this plan, demo negotiations used the then-current deterministic engine. The 2026-12-18 Agents SDK rebuild replaced that engine; the current implementation is documented in `notes for ai/NEGOTIATION_AGENT_PLAN.md`. Demo search sessions still store the snapshot's postal context, and the availability callback reads the fixture through the same `DemoSearchService`.

- [x] **Step 1: Add failing API tests**
  - `test_demo_services_do_not_require_ebay_credentials_or_build_live_dependencies`: enable demo mode, remove eBay key variables, and replace auth/client/matching constructors with fail-fast stubs; assert service construction and a 40-listing search succeed.
  - `test_demo_search_response_identifies_fixed_snapshot`: assert mode, snapshot ID/context, 40 results, and the saved query are returned.
  - `test_demo_negotiation_availability_uses_saved_status_without_live_ebay_calls`: start a local simulated negotiation from a snapshot listing with live dependencies patched to fail; assert the existing local negotiation path starts and the saved availability is used.
  - `test_explicit_live_mode_constructs_existing_ebay_service`: set `EBAY_DEMO_MODE=false` and assert live service construction remains selected.
- [x] **Step 2: Run `PYTHONPATH=.. python -m pytest tests/test_demo_mode.py -q -p no:cacheprovider` and confirm the new tests fail on current service selection.**
- [x] **Step 3: Add mode selection before live dependency creation in `api._services`, include data-mode metadata in search responses, and store the fixture ZIP for demo negotiations.** Keep negotiation policy and engine code unchanged.
- [x] **Step 4: Run the focused API tests and confirm both demo and live selection pass.**

### Task 3: Label the demo and document credential-free setup

**Files:**
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/App.test.tsx`
- Modify: `.env.example`
- Modify: `README.md`
- Modify: `notes for ai/DECISIONS.md`
- Modify: `notes for ai/PROJECT_BRIEF.md`
- Modify: `notes for ai/ROADMAP.md`

**Interfaces:**
- React's `SearchResponse` accepts `data_mode` and the optional `demo_snapshot` metadata returned by Task 2.
- The results header identifies `Demo snapshot` or `Live eBay search`; demo results also disclose that the fixed captured query and its original ZIP are used regardless of edited inputs.
- `.env.example` sets `EBAY_DEMO_MODE=true` and documents that eBay keys are needed only after setting it to `false`.

- [x] **Step 1: Add a failing frontend test** that returns `data_mode: "demo"` and snapshot metadata, submits a search, and asserts the results show a demo label and fixed-query notice. Keep a live-mode response test to confirm the live label remains.
- [x] **Step 2: Run `npm test -- --run` in `frontend/` and confirm the demo-label assertion fails.**
- [x] **Step 3: Render the response's mode and fixed snapshot context in `frontend/src/App.tsx`; update `.env.example`, README setup, and product decision/brief/roadmap notes for demo and live modes.**
- [x] **Step 4: Run `npm test -- --run` and `npm run build` in `frontend/` and confirm both pass.**

### Final verification

- [x] Run `PYTHONPATH=.. python -m pytest tests -q -p no:cacheprovider` from the package root.
- [x] Run `npm test -- --run` and `npm run build` from `frontend/`.
- [x] Run `git diff --check` and review the diff to confirm existing unrelated edits were not staged or overwritten.
- [ ] Ask before committing this out-of-scope roadmap extension; do not include the pre-existing worktree changes.

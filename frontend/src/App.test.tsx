import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const marketSummary = {
  sample_size: 2,
  average_price: 95,
  median_price: 95,
  minimum_price: 90,
  maximum_price: 100,
  standard_deviation: 5,
  first_quartile: 92.5,
  third_quartile: 97.5,
};

function searchResponse(listings: unknown[] = [listing()]) {
  return {
    search_id: "search-1",
    query: "black leather jacket",
    searched_by: ["image"],
    total_candidates: listings.length,
    warnings: [],
    listings,
    market: { market_summary: marketSummary, sample_size: 2, warnings: [] },
  };
}

function listing(overrides: Record<string, unknown> = {}) {
  return {
    id: "listing-1",
    title: "Black leather jacket",
    url: "https://example.test/item",
    image_urls: [],
    price: "80.00",
    shipping: "10.00",
    tax: "5.00",
    market_price: 90,
    currency: "USD",
    match: { score: 91, label: "STRONG_MATCH" },
    availability: "AVAILABLE",
    market: {
      recommendation_score: 82,
      recommendation: "excellent_deal",
      condition: { warnings: ["POTENTIAL_DAMAGE"] },
    },
    ...overrides,
  };
}

function negotiationResponse(overrides: Record<string, unknown> = {}) {
  return {
    negotiation_id: "negotiation-1",
    search_id: "search-1",
    listing_id: "listing-1",
    status: "awaiting_user",
    state: "user_input_required",
    message: "Choose how to proceed.",
    error: null,
    budget_total: 150,
    item_offer_ceiling: 135,
    tax_estimate_missing: false,
    offers_sent: 1,
    max_offers: 5,
    offers_remaining: 4,
    budget_remaining: 25,
    decision_action: "ask_user",
    decision_reason_code: "counter_requires_user_choice",
    decision_rationale: "The seller's counter is within the target. Choose whether to accept it or make one lower offer.",
    permitted_offer_range: null,
    decision_evidence: ["seller-offer-1"],
    latest_buyer_offer: { price: 100, estimated_total: 115, currency: "USD", status: "COUNTERED" },
    market_evidence: marketSummary,
    offer_history: [
      { offer_id: "buyer-offer-1", actor: "buyer", price: 100, estimated_total: 115, currency: "USD", message: "Opening offer", created_at: "2026-12-14T10:00:00+00:00", status: "COUNTERED" },
      { offer_id: "seller-offer-1", actor: "seller", price: 120, estimated_total: 135, currency: "USD", message: "I can do $120", created_at: "2026-12-14T10:01:00+00:00", status: "PENDING" },
    ],
    can_continue: false,
    can_accept_counter: true,
    can_continue_after_counter: true,
    can_continue_after_no_progress: false,
    can_change_budget: true,
    transcript: [],
    ...overrides,
  };
}

function installFetch(searchPayload = searchResponse(), negotiationPayload?: Record<string, unknown>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/search") {
      return new Response(JSON.stringify(searchPayload), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url === "/api/negotiations" && init?.method === "POST") {
      return new Response(JSON.stringify(negotiationPayload ?? negotiationResponse()), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.endsWith("/budget")) {
      return new Response(JSON.stringify(negotiationPayload ?? negotiationResponse({ status: "running" })), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.endsWith("/respond")) {
      return new Response(JSON.stringify(negotiationPayload ?? negotiationResponse({ status: "active" })), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return new Response(new Blob(["reference image"], { type: "image/png" }), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

async function submitSearch(user = userEvent.setup()) {
  render(<App />);
  await user.clear(screen.getByLabelText("Describe the item"));
  await user.type(screen.getByLabelText("Describe the item"), "black leather jacket");
  await user.selectOptions(screen.getByLabelText("Your size"), "M");
  await user.clear(screen.getByLabelText("Shipping ZIP code"));
  await user.type(screen.getByLabelText("Shipping ZIP code"), "02139");
  await user.click(screen.getByRole("button", { name: /See the results/i }));
  return user;
}

beforeEach(() => {
  window.scrollTo = vi.fn();
});

describe("search dashboard", () => {
  it("submits search inputs and displays result scores and condition warnings", async () => {
    const fetchMock = installFetch();
    await submitSearch();

    expect(await screen.findByText("Black leather jacket")).toBeTruthy();
    expect(screen.getByText("potential damage")).toBeTruthy();
    const searchCall = fetchMock.mock.calls.find(([url]) => String(url) === "/api/search");
    const request = JSON.parse(String(searchCall?.[1]?.body));
    expect(request).toMatchObject({ text_description: "black leather jacket", size: "M", postal_code: "02139", limit: 40 });
    expect(screen.getByText(/91/)).toBeTruthy();
    expect(screen.getByText(/82/)).toBeTruthy();
  });

  it("shows an empty-results state when search returns no listings", async () => {
    installFetch(searchResponse([]));
    await submitSearch();

    expect(await screen.findByText("No listings came back for this search. Try a broader description or a different image.")).toBeTruthy();
  });

  it("marks unavailable results and lets the user dismiss them", async () => {
    installFetch(searchResponse([listing({ availability: "UNKNOWN", market: { recommendation_score: 50, recommendation: "fair", condition: { warnings: [] } } })]));
    const user = await submitSearch();

    expect(await screen.findByText("This listing is no longer available.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Remove Black leather jacket from results" }));
    expect(screen.getByText("You removed the unavailable listings from these results.")).toBeTruthy();
  });

  it("shows negotiation status, offer history, and reason-specific actions", async () => {
    const fetchMock = installFetch();
    const user = await submitSearch();
    await user.click(await screen.findByRole("button", { name: /Start negotiation/i }));
    await user.type(screen.getByLabelText("Target total price"), "120");
    await user.type(screen.getByLabelText("Maximum total price"), "150");
    await user.click(screen.getByLabelText(/I confirm both price limits/i));
    await user.click(screen.getByRole("button", { name: /Confirm & start/i }));

    expect(await screen.findByText("Agent decision", { exact: true })).toBeTruthy();
    expect(screen.getByText(/seller's counter is within the target/i)).toBeTruthy();
    expect(screen.getByText("Latest seller counter: $120.00 (estimated total $135.00).")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Continue with a lower offer" })).toBeTruthy();
    const historySummary = screen.getByText("Offer history (2)");
    fireEvent.click(historySummary);
    expect(historySummary.closest("details")?.open).toBe(true);
    expect(await screen.findByText(/Your offer/)).toBeTruthy();
    expect(screen.getByText(/Seller counter/)).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Continue with a lower offer" }));
    await waitFor(() => {
      const respondCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/respond"));
      expect(JSON.parse(String(respondCall?.[1]?.body))).toEqual({ message: "continue_after_counter" });
    });
  });

  it("requires the user to submit a confirmed total-budget change", async () => {
    installFetch();
    const user = await submitSearch();
    await user.click(await screen.findByRole("button", { name: /Start negotiation/i }));
    await user.type(screen.getByLabelText("Target total price"), "120");
    await user.type(screen.getByLabelText("Maximum total price"), "150");
    await user.click(screen.getByLabelText(/I confirm both price limits/i));
    await user.click(screen.getByRole("button", { name: /Confirm & start/i }));

    await user.click(await screen.findByRole("button", { name: "Change budget" }));
    const budgetInput = screen.getByLabelText("New maximum total budget");
    await user.clear(budgetInput);
    await user.type(budgetInput, "200");
    await user.click(screen.getByRole("button", { name: "Confirm budget" }));

    await waitFor(() => {
      const call = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith("/budget"));
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({ budget: 200, confirmed: true });
    });
  });
});

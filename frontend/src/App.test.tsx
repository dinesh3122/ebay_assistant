import { fireEvent, render, screen } from "@testing-library/react";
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
    data_mode: "live",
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
    status: "completed",
    state: "accept",
    message: "The seller's all-in counter is strictly below target.",
    error: null,
    target_total: 100,
    currency: "USD",
    shipping_estimate_missing: false,
    tax_estimate_missing: false,
    offers_sent: 2,
    max_offers: 5,
    offers_remaining: 3,
    decision_action: "accept",
    decision_reason_code: "seller_counter_under_target",
    decision_rationale: "The seller's all-in counter is strictly below target.",
    decision_evidence: ["seller-offer-1"],
    latest_buyer_offer: { price: 60, estimated_total: 75, currency: "USD" },
    market_evidence: { sample_size: 40, median_price: 90, first_quartile: 80, third_quartile: 120, standard_deviation: 20, confidence: 0.9, source: "ACTIVE_LISTINGS", currency: "USD" },
    offer_history: [
      { offer_id: "buyer-offer-1", actor: "buyer", price: 60, estimated_total: 75, currency: "USD", message: "Opening offer", created_at: "2026-12-14T10:00:00+00:00", status: "COUNTERED" },
      { offer_id: "seller-offer-1", actor: "seller", price: 69, estimated_total: 84, currency: "USD", message: "I can do $69", created_at: "2026-12-14T10:01:00+00:00", status: "ACCEPTED" },
    ],
    trace: [
      { actor: "policy", event_type: "accept", message: "seller_counter_under_target: accepted below target", created_at: "2026-12-14T10:01:00+00:00", evidence: ["seller-offer-1"] },
    ],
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
    if (url.endsWith("/resume")) {
      return new Response(JSON.stringify(negotiationResponse()), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.endsWith("/stop")) {
      return new Response(JSON.stringify(negotiationResponse({ status: "stopped", message: "You stopped the local simulation." })), { status: 200, headers: { "Content-Type": "application/json" } });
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
  it("labels fixed demo results and discloses their captured query and ZIP", async () => {
    const demoResponse = searchResponse();
    demoResponse.data_mode = "demo";
    Object.assign(demoResponse, {
      demo_snapshot: {
        id: "ebay-image-search-orange-nike-polo-2026-12-12",
        retrieved_at: "2026-12-13T03:11:07+00:00",
        fixed_query: "orange Nike polo shirt M",
        postal_code_context: "02139",
      },
    });
    installFetch(demoResponse);
    await submitSearch();

    expect(await screen.findAllByText("Demo snapshot")).toHaveLength(2);
    expect(screen.getByText(/captured eBay results for “orange Nike polo shirt M” \(ZIP 02139\)/i)).toBeTruthy();
    expect(screen.getByText(/fixed dataset does not change when you edit the search inputs/i)).toBeTruthy();
    expect(screen.queryByText("Live eBay search")).toBeNull();
  });

  it("submits search inputs and displays result scores and condition warnings", async () => {
    const fetchMock = installFetch();
    await submitSearch();

    expect(await screen.findByText("Black leather jacket")).toBeTruthy();
    expect(screen.getAllByText("Live eBay search")).toHaveLength(2);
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

  it("starts with a single target and keeps decision details and history collapsed", async () => {
    const fetchMock = installFetch();
    const user = await submitSearch();
    await user.click(await screen.findByRole("button", { name: /Start negotiation/i }));
    await user.type(screen.getByLabelText("Target total (item + shipping + tax)"), "100");
    await user.click(screen.getByLabelText(/I confirm this target/i));
    await user.click(screen.getByRole("button", { name: /Confirm & start/i }));

    expect(await screen.findByRole("progressbar", { name: "Negotiation offer progress" })).toBeTruthy();
    const decisionDetails = screen.getByText("Agent decision details");
    const historySummary = screen.getByText("Offer history (2)");
    expect(decisionDetails.closest("details")?.open).toBe(false);
    expect(historySummary.closest("details")?.open).toBe(false);

    const requestCall = fetchMock.mock.calls.find(([url, init]) => String(url) === "/api/negotiations" && init?.method === "POST");
    expect(JSON.parse(String(requestCall?.[1]?.body))).toEqual({
      search_id: "search-1",
      listing_id: "listing-1",
      target_total: 100,
      confirmed: true,
    });

    await user.click(decisionDetails);
    expect(decisionDetails.closest("details")?.open).toBe(true);
    expect(screen.getAllByText(/strictly below target/i)).toHaveLength(2);
    fireEvent.click(historySummary);
    expect(historySummary.closest("details")?.open).toBe(true);
    expect(await screen.findByText(/Your offer/)).toBeTruthy();
    expect(screen.getByText(/Seller counter/)).toBeTruthy();
  });

  it("lets the user stop a running local simulation", async () => {
    const fetchMock = installFetch(searchResponse(), negotiationResponse({ status: "running", state: "continue", message: "Negotiating." }));
    const user = await submitSearch();
    await user.click(await screen.findByRole("button", { name: /Start negotiation/i }));
    await user.type(screen.getByLabelText("Target total (item + shipping + tax)"), "100");
    await user.click(screen.getByLabelText(/I confirm this target/i));
    await user.click(screen.getByRole("button", { name: /Confirm & start/i }));

    await user.click(await screen.findByRole("button", { name: "Stop simulation" }));

    const stopCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/stop"));
    expect(stopCall?.[0]).toBe("/api/negotiations/negotiation-1/stop");
    expect(await screen.findByText(/Seller-model negotiation · stopped/)).toBeTruthy();
  });

  it("shows reason-specific pause choices and resumes only after the user chooses", async () => {
    const paused = negotiationResponse({
      status: "awaiting_user",
      state: "ask_user",
      message: "The seller repeated the same counter.",
      pending_question: {
        reason: "seller_progress_slowed",
        recommendation: "The seller repeated the same counter. Continue or stop?",
        proposed_price: null,
        choices: ["continue", "stop"],
      },
    });
    const fetchMock = installFetch(searchResponse(), paused);
    const user = await submitSearch();
    await user.click(await screen.findByRole("button", { name: /Start negotiation/i }));
    await user.type(screen.getByLabelText("Target total (item + shipping + tax)"), "100");
    await user.click(screen.getByLabelText(/I confirm this target/i));
    await user.click(screen.getByRole("button", { name: /Confirm & start/i }));

    expect(await screen.findByRole("button", { name: "Continue negotiation" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop negotiation" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept this simulated counter" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Continue negotiation" }));

    const resumeCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/resume"));
    expect(resumeCall?.[0]).toBe("/api/negotiations/negotiation-1/resume");
    expect(JSON.parse(String(resumeCall?.[1]?.body))).toEqual({ choice: "continue" });
  });

  it("lets the user change the all-in target when the pause offers that choice", async () => {
    const paused = negotiationResponse({
      status: "awaiting_user",
      state: "ask_user",
      pending_question: {
        reason: "target_change_requested",
        recommendation: "A target change is needed.",
        proposed_price: null,
        choices: ["change_target", "stop"],
      },
    });
    const fetchMock = installFetch(searchResponse(), paused);
    const user = await submitSearch();
    await user.click(await screen.findByRole("button", { name: /Start negotiation/i }));
    await user.type(screen.getByLabelText("Target total (item + shipping + tax)"), "100");
    await user.click(screen.getByLabelText(/I confirm this target/i));
    await user.click(screen.getByRole("button", { name: /Confirm & start/i }));

    await user.type(await screen.findByLabelText("Change all-in target"), "120");
    await user.click(screen.getByRole("button", { name: "Update target" }));

    const resumeCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/resume"));
    expect(JSON.parse(String(resumeCall?.[1]?.body))).toEqual({ choice: "change_target", target_total: 120 });
  });

  it("keeps the simulation running and explains the item-price fallback when costs are unknown", async () => {
    const running = negotiationResponse({
      status: "completed",
      state: "accept",
      message: "The seller's item price is below target; the all-in total remains unavailable.",
      shipping_estimate_missing: true,
      tax_estimate_missing: true,
      offers_sent: 1,
      offers_remaining: 4,
      latest_buyer_offer: { price: 40, estimated_total: null, currency: "USD" },
      offer_history: [
        { offer_id: "buyer-offer-1", actor: "buyer", price: 40, estimated_total: null, currency: "USD", message: "Opening offer", created_at: "2026-12-14T10:00:00+00:00", status: "COUNTERED" },
      ],
      trace: [],
    });
    const user = userEvent.setup();
    installFetch(searchResponse(), running);
    await submitSearch(user);
    await user.click(await screen.findByRole("button", { name: /Start negotiation/i }));
    await user.type(screen.getByLabelText("Target total (item + shipping + tax)"), "100");
    await user.click(screen.getByLabelText(/I confirm this target/i));
    await user.click(screen.getByRole("button", { name: /Confirm & start/i }));

    expect(await screen.findByRole("progressbar", { name: "Negotiation offer progress" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    const details = screen.getByText("Agent decision details");
    expect(details.closest("details")?.open).toBe(false);
    await user.click(details);
    expect(screen.getByText(/simulation compares item price with the target/)).toBeTruthy();
  });
});

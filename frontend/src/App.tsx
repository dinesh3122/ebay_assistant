import { ChangeEvent, FormEvent, useEffect, useState } from "react";
import referenceImage from "./assets/search-reference.png";
import snapshot from "./data/ebay_image_search_snapshot.json";

type SearchListingView = {
  id: string;
  title: string;
  url: string | null;
  image_url: string | null;
  price: string | null;
  shipping: string | null;
  tax: string | null;
  market_price: number | null;
  currency: string;
  match_score: number | null;
  recommendation_score: number | null;
  availability: string;
  flags: string[];
};

type SearchForm = {
  description: string;
  size: string;
  postalCode: string;
  image: File | null;
};

type MarketSummary = {
  sample_size: number;
  average_price: number;
  median_price: number;
  minimum_price: number;
  maximum_price: number;
  standard_deviation: number;
  first_quartile: number;
  third_quartile: number;
};

type ApiListing = {
  id: string;
  title: string;
  url: string | null;
  image_urls: string[];
  price: string | null;
  shipping: string | null;
  tax: string | null;
  market_price: number | null;
  currency: string | null;
  match: { score: number; label: string } | null;
  availability: string;
  market: {
    recommendation_score: number;
    recommendation: string;
    condition: { warnings: string[] };
  } | null;
};

type SearchResponse = {
  search_id: string;
  query: string | null;
  searched_by: string[];
  total_candidates: number;
  warnings: string[];
  listings: ApiListing[];
  market: { market_summary: MarketSummary | null; sample_size: number; warnings: string[] };
};

type NegotiationEventView = {
  actor: string;
  event_type: string;
  message: string;
  price: number | null;
};

type NegotiationOfferView = {
  offer_id: string;
  actor: "buyer" | "seller";
  price: number;
  estimated_total: number;
  currency: string;
  message: string | null;
  created_at: string;
  status: string;
};

type NegotiationView = {
  negotiation_id: string;
  search_id: string;
  listing_id: string;
  status: "running" | "active" | "awaiting_user" | "completed" | "declined" | "stopped" | "error";
  state: string;
  message: string;
  error: string | null;
  budget_total: number;
  target_total: number;
  item_offer_ceiling: number;
  tax_estimate_missing: boolean;
  offers_sent: number;
  max_offers: number;
  offers_remaining: number;
  budget_remaining: number;
  decision_action: string;
  decision_reason_code: string;
  decision_rationale: string;
  permitted_offer_range: { minimum: number; maximum: number; currency: string } | null;
  decision_evidence: string[];
  latest_buyer_offer: { price: number; estimated_total: number; currency: string; status: string } | null;
  offer_strategy: {
    recommended_item_price: number;
    recommended_total_price: number;
    market_summary: MarketSummary;
    adjustment_step: number;
    revision_reason: string;
  } | null;
  market_evidence: MarketSummary | null;
  offer_history: NegotiationOfferView[];
  can_continue: boolean;
  can_accept_counter: boolean;
  can_continue_after_counter: boolean;
  can_continue_after_no_progress: boolean;
  can_change_budget: boolean;
  transcript: NegotiationEventView[];
};

const currency = (amount: string | number | null | undefined, code = "USD") => {
  if (amount === null || amount === undefined || amount === "") return "Price unavailable";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: code,
    maximumFractionDigits: 2,
  }).format(Number(amount));
};

type PriceBin = { label: string; count: number };
const MATCH_SCORE_FLOOR = 50;

async function blobToBase64(blob: Blob): Promise<string> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = "";
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  }
  return btoa(binary);
}

function buildPriceHistogram(items: SearchListingView[]): PriceBin[] {
  const prices = items
    .map((item) => item.market_price)
    .filter((price): price is number => price !== null && Number.isFinite(price))
    .sort((left, right) => left - right);
  if (prices.length === 0) return [];

  const currencyCode = items.find((item) => item.currency)?.currency ?? "USD";
  const formatBoundary = (value: number) => new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: currencyCode,
    maximumFractionDigits: 0,
  }).format(value);
  const minimum = prices[0];
  const maximum = prices[prices.length - 1];
  if (minimum === maximum) return [{ label: formatBoundary(minimum), count: prices.length }];

  const mean = prices.reduce((total, price) => total + price, 0) / prices.length;
  const standardDeviation = Math.sqrt(
    prices.reduce((total, price) => total + (price - mean) ** 2, 0) / prices.length,
  );
  if (standardDeviation === 0) return [{ label: formatBoundary(mean), count: prices.length }];

  const cutoffs = [-2, -1, 0, 1, 2]
    .map((deviations) => mean + deviations * standardDeviation)
    .filter((cutoff) => cutoff > 0);
  const counts = Array.from({ length: cutoffs.length + 1 }, () => 0);

  prices.forEach((price) => {
    const cutoffIndex = cutoffs.findIndex((cutoff) => price < cutoff);
    const index = cutoffIndex === -1 ? counts.length - 1 : cutoffIndex;
    counts[index] += 1;
  });

  return counts.map((count, index) => {
    const label = cutoffs.length === 0
      ? `All prices`
      : index === 0
        ? `Below ${formatBoundary(cutoffs[0])}`
        : index === counts.length - 1
          ? `Above ${formatBoundary(cutoffs[cutoffs.length - 1])}`
          : `${formatBoundary(cutoffs[index - 1])}–${formatBoundary(cutoffs[index])}`;
    return { label, count };
  });
}

function App() {
  const [page, setPage] = useState<"search" | "results">("search");
  const [form, setForm] = useState<SearchForm>({
    description: snapshot.search.description,
    size: snapshot.search.size,
    postalCode: snapshot.search.postal_code_context,
    image: null,
  });
  const [previewUrl, setPreviewUrl] = useState(referenceImage);
  const [listings, setListings] = useState<SearchListingView[]>([]);
  const [hasDismissedListing, setHasDismissedListing] = useState(false);
  const [searchId, setSearchId] = useState<string | null>(null);
  const [marketSummary, setMarketSummary] = useState<MarketSummary | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchedBy, setSearchedBy] = useState<string[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [likedIds, setLikedIds] = useState<Set<string>>(() => new Set());
  const [negotiationListing, setNegotiationListing] = useState<SearchListingView | null>(null);
  const [budgetDraft, setBudgetDraft] = useState("");
  const [targetDraft, setTargetDraft] = useState("");
  const [budgetConfirmed, setBudgetConfirmed] = useState(false);
  const [negotiationBusy, setNegotiationBusy] = useState(false);
  const [negotiationError, setNegotiationError] = useState("");
  const [activeNegotiations, setActiveNegotiations] = useState<Record<string, NegotiationView>>({});

  const openNegotiation = (listing: SearchListingView) => {
    setNegotiationListing(listing);
    setBudgetDraft("");
    setTargetDraft("");
    setBudgetConfirmed(false);
    setNegotiationError("");
  };

  const confirmNegotiation = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!negotiationListing || !budgetConfirmed || !searchId) return;
    const budget = Number(budgetDraft);
    const targetPrice = Number(targetDraft);
    if (!Number.isFinite(budget) || budget <= 0 || !Number.isFinite(targetPrice) || targetPrice <= 0) return;
    setNegotiationBusy(true);
    setNegotiationError("");
    try {
      const response = await fetch("/api/negotiations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          search_id: searchId,
          listing_id: negotiationListing.id,
          budget,
          target_total: targetPrice,
          confirmed: true,
        }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = payload.detail;
        throw new Error(typeof detail === "string" ? detail : detail?.message || `Could not start negotiation (${response.status}).`);
      }
      const run = payload as NegotiationView;
      setActiveNegotiations((current) => ({ ...current, [negotiationListing.id]: run }));
      setNegotiationListing(null);
    } catch (error) {
      setNegotiationError(error instanceof Error ? error.message : "Could not start the seller-model simulation.");
    } finally {
      setNegotiationBusy(false);
    }
  };

  const runNegotiationAction = async (
    listingId: string,
    action: "continue" | "accept-counter" | "stop" | "respond" | "budget",
    message?: string,
  ) => {
    const current = activeNegotiations[listingId];
    if (!current) return;
    setActiveNegotiations((items) => ({ ...items, [listingId]: { ...items[listingId], status: "running" } }));
    try {
      const body = action === "budget"
        ? JSON.stringify({ budget: Number(message), confirmed: true })
        : message ? JSON.stringify({ message }) : undefined;
      const response = await fetch(`/api/negotiations/${current.negotiation_id}/${action}`, {
        method: "POST",
        ...(body ? { headers: { "Content-Type": "application/json" }, body } : {}),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = payload.detail;
        throw new Error(typeof detail === "string" ? detail : detail?.message || `Negotiation action failed (${response.status}).`);
      }
      setActiveNegotiations((items) => ({ ...items, [listingId]: payload as NegotiationView }));
    } catch (error) {
      setActiveNegotiations((items) => ({
        ...items,
        [listingId]: {
          ...items[listingId],
          status: current.status,
          error: error instanceof Error ? error.message : "Negotiation action failed.",
        },
      }));
    }
  };

  useEffect(() => {
    if (!form.image) {
      setPreviewUrl(referenceImage);
      return;
    }
    const nextUrl = URL.createObjectURL(form.image);
    setPreviewUrl(nextUrl);
    return () => URL.revokeObjectURL(nextUrl);
  }, [form.image]);

  const onImageChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0] ?? null;
    setForm((current) => ({ ...current, image: file }));
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!form.size || !form.postalCode.trim()) return;
    setIsSearching(true);
    setSearchError("");
    try {
      let image: Blob;
      if (form.image) {
        image = form.image;
      } else {
        const response = await fetch(referenceImage);
        if (!response.ok) throw new Error("The reference image could not be loaded.");
        image = await response.blob();
      }
      if (image.size > 5_500_000) throw new Error("Choose an image smaller than 5.5 MB.");
      const imageBase64 = await blobToBase64(image);
      const response = await fetch("/api/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text_description: form.description.trim() || null,
          image_base64: imageBase64,
          size: form.size,
          postal_code: form.postalCode.trim(),
          size_system: "US",
          limit: 40,
        }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = payload.detail;
        const message = typeof detail === "string" ? detail : detail?.message;
        throw new Error(message || `Search failed (${response.status}). Please try again.`);
      }
      const result = payload as SearchResponse;
      setSearchId(result.search_id);
      setHasDismissedListing(false);
      setActiveNegotiations({});
      setListings(result.listings.map((item) => ({
        id: item.id,
        title: item.title,
        url: item.url,
        image_url: item.image_urls[0] ?? null,
        price: item.price,
        shipping: item.shipping,
        tax: item.tax,
        market_price: item.market_price,
        currency: item.currency ?? "USD",
        match_score: item.match?.score ?? null,
        recommendation_score: item.market?.recommendation_score ?? null,
        availability: item.availability,
        flags: [...new Set([
          ...(item.market?.condition.warnings ?? []),
          ...(result.warnings ?? [])
            .filter((warning) =>
              (warning.startsWith("POTENTIAL_DAMAGE:") || warning.startsWith("CONDITION_UNCERTAIN:"))
              && warning.endsWith(`:${item.id}`),
            )
            .map((warning) => warning.slice(0, warning.indexOf(":"))),
        ])],
      })));
      setMarketSummary(result.market.market_summary);
      setSearchQuery(result.query ?? form.description.trim());
      setSearchedBy(result.searched_by ?? []);
      setPage("results");
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (error) {
      setSearchError(error instanceof Error ? error.message : "Search could not be completed. Please try again.");
    } finally {
      setIsSearching(false);
    }
  };

  useEffect(() => {
    const pending = Object.entries(activeNegotiations).filter(([, run]) => run.status === "running");
    if (pending.length === 0) return;
    const timeout = window.setTimeout(() => {
      Promise.all(pending.map(async ([listingId, run]) => {
        try {
          const response = await fetch(`/api/negotiations/${run.negotiation_id}`);
          if (!response.ok) return null;
          return [listingId, await response.json() as NegotiationView] as const;
        } catch {
          return null;
        }
      })).then((updates) => {
        setActiveNegotiations((current) => {
          const next = { ...current };
          for (const update of updates) {
            if (update) next[update[0]] = update[1];
          }
          return next;
        });
      });
    }, 1000);
    return () => window.clearTimeout(timeout);
  }, [activeNegotiations]);

  return (
    <div className="app-shell">
      <header className="topbar">
        <button className="brand" onClick={() => setPage("search")} aria-label="Go to search">
          <span className="brand-mark">2</span>
          <span>second look</span>
        </button>
        <div className="topbar-right">
          <span className="snapshot-indicator"><i /> Live eBay search</span>
          <span className="avatar">D</span>
        </div>
      </header>

      <main>
        {isSearching ? (
          <SearchLoadingScreen previewUrl={previewUrl} description={form.description} />
        ) : page === "search" ? (
          <SearchPage
            form={form}
            previewUrl={previewUrl}
            onImageChange={onImageChange}
            onDescriptionChange={(description) => setForm((current) => ({ ...current, description }))}
            onSizeChange={(size) => setForm((current) => ({ ...current, size }))}
            onPostalCodeChange={(postalCode) => setForm((current) => ({ ...current, postalCode }))}
            onSubmit={submit}
            error={searchError}
          />
        ) : (
          <ResultsPage
            form={form}
            previewUrl={previewUrl}
            listings={listings}
            hasDismissedListing={hasDismissedListing}
            marketSummary={marketSummary}
            searchQuery={searchQuery}
            searchedBy={searchedBy}
            likedIds={likedIds}
            onDismissListing={(id) => {
              setHasDismissedListing(true);
              setListings((current) => current.filter((listing) => listing.id !== id));
              setLikedIds((current) => {
                const next = new Set(current);
                next.delete(id);
                return next;
              });
            }}
            activeNegotiations={activeNegotiations}
            onNegotiationAction={runNegotiationAction}
            onToggleLike={(id) => setLikedIds((current) => {
              const next = new Set(current);
              if (next.has(id)) next.delete(id);
              else next.add(id);
              return next;
            })}
            onStartNegotiation={openNegotiation}
            onBack={() => {
              setPage("search");
              window.scrollTo({ top: 0, behavior: "smooth" });
            }}
          />
        )}
      </main>

      {negotiationListing && (
        <NegotiationNotice
          listing={negotiationListing}
          budget={budgetDraft}
          targetPrice={targetDraft}
          confirmed={budgetConfirmed}
          onBudgetChange={setBudgetDraft}
          onTargetPriceChange={setTargetDraft}
          onConfirmedChange={setBudgetConfirmed}
          onSubmit={confirmNegotiation}
          busy={negotiationBusy}
          error={negotiationError}
          onClose={() => setNegotiationListing(null)}
        />
      )}

      <footer className="footer">
        <span>Second Look</span>
        <span>Clothing search, with a little more context.</span>
      </footer>
    </div>
  );
}

function SearchLoadingScreen({ previewUrl, description }: { previewUrl: string; description: string }) {
  return (
    <section className="loading-page" aria-label="Searching eBay">
      <div className="loading-card" role="status" aria-live="polite">
        <div className="loading-image-wrap">
          <img src={previewUrl} alt="Your search image" className="loading-image" />
          <span className="loading-spinner" aria-hidden="true" />
        </div>
        <p className="eyebrow"><span className="eyebrow-line" /> SEARCH IN PROGRESS</p>
        <h1>Looking for<br /><em>your next find.</em></h1>
        <p className="loading-description">
          {description.trim() || "Searching from your reference image"}
        </p>
        <p className="loading-detail">Searching eBay and comparing listings. This may take a little while.</p>
      </div>
    </section>
  );
}

type SearchPageProps = {
  form: SearchForm;
  previewUrl: string;
  onImageChange: (event: ChangeEvent<HTMLInputElement>) => void;
  onDescriptionChange: (value: string) => void;
  onSizeChange: (value: string) => void;
  onPostalCodeChange: (value: string) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void | Promise<void>;
  error: string;
};

function SearchPage({
  form,
  previewUrl,
  onImageChange,
  onDescriptionChange,
  onSizeChange,
  onPostalCodeChange,
  onSubmit,
  error,
}: SearchPageProps) {
  return (
    <section className="search-page page-width">
      <div className="search-intro">
        <p className="eyebrow"><span className="eyebrow-line" /> A better way to browse</p>
        <h1>Find the piece<br />you <em>pictured.</em></h1>
        <p className="intro-copy">Bring a photo, tell us what you’re looking for, and find the listings worth a closer look.</p>
      </div>

      <form className="search-panel" onSubmit={onSubmit}>
        <div className="form-heading">
          <div>
            <span className="step-label">YOUR SEARCH</span>
            <h2>What are you looking for?</h2>
          </div>
          <span className="step-count">01 <span>/ 02</span></span>
        </div>

        <div className="image-field">
          <div className="field-title-row">
            <label htmlFor="search-image">Reference image</label>
            <span className="optional-label">OPTIONAL</span>
          </div>
          <label htmlFor="search-image" className="image-dropzone">
            <img src={previewUrl} alt="Selected clothing reference" className="reference-preview" />
            <span className="upload-copy">
              <span className="upload-icon" aria-hidden="true">↥</span>
              <strong>{form.image ? form.image.name : "Choose an image"}</strong>
              <small>PNG, JPG or WEBP · click to replace</small>
            </span>
            <span className="change-image">Browse files <span aria-hidden="true">↗</span></span>
          </label>
          <input id="search-image" type="file" accept="image/png,image/jpeg,image/webp" onChange={onImageChange} />
        </div>

        <div className="form-row">
          <div className="description-field">
            <label htmlFor="description">Describe the item</label>
            <textarea
              id="description"
              value={form.description}
              onChange={(event) => onDescriptionChange(event.target.value)}
              placeholder="e.g. vintage leather jacket with a relaxed fit"
              rows={3}
            />
            <span className="field-hint">A few details help narrow the search.</span>
          </div>
          <div className="size-field">
            <label htmlFor="size">Your size</label>
            <select id="size" value={form.size} onChange={(event) => onSizeChange(event.target.value)}>
              <option value="XS">XS</option>
              <option value="S">S</option>
              <option value="M">M</option>
              <option value="L">L</option>
              <option value="XL">XL</option>
              <option value="XXL">XXL</option>
              <option value="Other">Other</option>
            </select>
            <span className="field-hint">Choose the size you usually wear.</span>
          </div>
        </div>

        <div className="postal-field">
          <label htmlFor="postal-code">Shipping ZIP code</label>
          <input
            id="postal-code"
            type="text"
            inputMode="numeric"
            autoComplete="postal-code"
            pattern="[0-9]{5}(-[0-9]{4})?"
            maxLength={10}
            required
            value={form.postalCode}
            onChange={(event) => onPostalCodeChange(event.target.value)}
            placeholder="02139"
          />
          <span className="field-hint">Used to request shipping and tax estimates.</span>
        </div>

        <div className="form-submit-row">
          <span className="snapshot-note"><span className="info-dot">i</span> Searches current eBay listings</span>
          <button type="submit" className="primary-button">See the results <span aria-hidden="true">→</span></button>
        </div>
        {error && <p className="search-error" role="alert">{error}</p>}
      </form>

      <div className="search-footnote">
        <span className="footnote-icon">✳</span>
        <span><strong>Good finds take a little context.</strong> Match and deal scores are here to help you compare, not decide for you.</span>
      </div>
    </section>
  );
}

type ResultsPageProps = {
  form: SearchForm;
  previewUrl: string;
  listings: SearchListingView[];
  hasDismissedListing: boolean;
  marketSummary: MarketSummary | null;
  searchQuery: string;
  searchedBy: string[];
  likedIds: Set<string>;
  onDismissListing: (id: string) => void;
  activeNegotiations: Record<string, NegotiationView>;
  onNegotiationAction: (listingId: string, action: "continue" | "accept-counter" | "stop" | "respond" | "budget", message?: string) => void;
  onToggleLike: (id: string) => void;
  onStartNegotiation: (listing: SearchListingView) => void;
  onBack: () => void;
};

function ResultsPage({ form, previewUrl, listings: results, hasDismissedListing, marketSummary, searchQuery, searchedBy, likedIds, onDismissListing, activeNegotiations, onNegotiationAction, onToggleLike, onStartNegotiation, onBack }: ResultsPageProps) {
  const [filter, setFilter] = useState<"all" | "liked" | "strong" | "deals">("all");
  const [sort, setSort] = useState<"match" | "deal" | "price_low" | "price_high">("match");
  const eligibleListings = results.filter((item) => (item.match_score ?? 0) >= MATCH_SCORE_FLOOR);
  const strongCount = eligibleListings.filter((item) => (item.match_score ?? 0) >= 80).length;
  const dealCount = eligibleListings.filter((item) => (item.recommendation_score ?? 0) >= 70).length;
  const visibleListings = [...eligibleListings]
    .filter((item) => {
      if (filter === "liked") return likedIds.has(item.id);
      if (filter === "strong") return (item.match_score ?? 0) >= 80;
      if (filter === "deals") return (item.recommendation_score ?? 0) >= 70;
      return true;
    })
    .sort((left, right) => {
      if (sort === "deal") return (right.recommendation_score ?? 0) - (left.recommendation_score ?? 0);
      const leftTotal = left.market_price ?? Number(left.price ?? Infinity);
      const rightTotal = right.market_price ?? Number(right.price ?? Infinity);
      if (sort === "price_low") return leftTotal - rightTotal;
      if (sort === "price_high") return rightTotal - leftTotal;
      return (right.match_score ?? 0) - (left.match_score ?? 0);
    });
  const priceHistogram = buildPriceHistogram(eligibleListings);
  const largestBin = Math.max(...priceHistogram.map((band) => band.count), 1);
  const activeNegotiationExists = Object.values(activeNegotiations).some((run) =>
    ["running", "active", "awaiting_user"].includes(run.status),
  );

  return (
    <section className="results-page page-width">
      <button className="back-link" onClick={onBack}><span aria-hidden="true">←</span> Edit search</button>

      <div className="results-heading">
        <div>
          <p className="eyebrow"><span className="eyebrow-line" /> YOUR DISCOVERY</p>
          <h1>Good things,<br className="mobile-break" /> <em>in your size.</em></h1>
          <p className="results-subtitle">A first look at pieces that might be right for you.</p>
        </div>
        <div className="result-count"><strong>{eligibleListings.length}</strong><span>matching listings</span></div>
      </div>

      <div className="search-summary">
        <img src={previewUrl} alt="Search reference" />
        <div className="summary-details">
          <span className="summary-label">SEARCHING FOR</span>
          <strong>{searchQuery || form.description.trim() || "Clothing you have in mind"}</strong>
          <span className="summary-size">Size {form.size} · ZIP {form.postalCode}</span>
        </div>
        <span className="frozen-label"><span>●</span> Live eBay search</span>
      </div>

      <section className="market-overview" aria-label="Market summary">
        <div className="market-summary-card">
          <div className="market-card-heading">
            <div><span className="summary-label">MARKET SUMMARY</span><strong>How these listings compare</strong></div>
            <span className="summary-source">{searchedBy.length ? `Searched by ${searchedBy.join(" + ")}` : "Active listings"}</span>
          </div>
          <div className="market-summary-layout">
            <div className="distribution-card">
              <div className="distribution-heading">
                <div><span className="summary-label">PRICE DISTRIBUTION</span><strong>Listings by price band</strong></div>
                <span className="distribution-total">{eligibleListings.filter((item) => item.market_price !== null).length} listings</span>
              </div>
              <div
                className="distribution-bars"
                style={{ gridTemplateColumns: `repeat(${priceHistogram.length}, minmax(0, 1fr))` }}
                role="img"
                aria-label={`Price histogram, item plus shipping: ${priceHistogram.map((band) => `${band.label}: ${band.count} listings`).join(", ")}`}
              >
                {priceHistogram.map((band, index) => (
                  <div className="distribution-bin" key={`${index}-${band.label}`} title={`${band.label}: ${band.count} listings`}>
                    <span className="distribution-count">{band.count}</span>
                    <div className="distribution-track">
                      <span style={{ height: `${band.count ? Math.max(8, (band.count / largestBin) * 100) : 0}%` }} />
                    </div>
                    <span className="distribution-range">{band.label}</span>
                  </div>
                ))}
              </div>
              <p className="market-note">Bands at ±1σ and ±2σ from the mean, clipped at $0; tails contain outliers. Item + shipping, tax excluded.</p>
            </div>
            <div className="market-summary-stats">
              <div><span>COMPARABLES</span><strong>{marketSummary?.sample_size ?? 0}</strong></div>
              <div><span>MEDIAN PRICE</span><strong>{marketSummary ? currency(marketSummary.median_price) : "—"}</strong><small>Item + shipping, before tax</small></div>
              <div><span>TYPICAL RANGE</span><strong>{marketSummary ? `${currency(marketSummary.first_quartile)}–${currency(marketSummary.third_quartile)}` : "—"}</strong><small>Middle 50% of listings</small></div>
            </div>
          </div>
        </div>
      </section>

      <div className="results-toolbar">
        <div className="quick-filters" role="group" aria-label="Quick filters">
          <button type="button" className={filter === "all" ? "filter-chip active" : "filter-chip"} onClick={() => setFilter("all")}>All <span>{eligibleListings.length}</span></button>
          <button type="button" className={filter === "liked" ? "filter-chip active" : "filter-chip"} onClick={() => setFilter("liked")}>Liked <span>{eligibleListings.filter((item) => likedIds.has(item.id)).length}</span></button>
          <button type="button" className={filter === "strong" ? "filter-chip active" : "filter-chip"} onClick={() => setFilter("strong")}>Strong matches <span>{strongCount}</span></button>
          <button type="button" className={filter === "deals" ? "filter-chip active" : "filter-chip"} onClick={() => setFilter("deals")}>Great deals <span>{dealCount}</span></button>
        </div>
        <label className="sort-control">Sort by
          <select value={sort} onChange={(event) => setSort(event.target.value as typeof sort)}>
            <option value="match">Best match</option>
            <option value="deal">Best deal</option>
            <option value="price_low">Price: low to high</option>
            <option value="price_high">Price: high to low</option>
          </select>
        </label>
      </div>

      <p className="visible-count">Showing {visibleListings.length} of {eligibleListings.length} matching listings</p>

      <div className="listing-grid">
        {visibleListings.map((listing, index) => (
          <ListingCard
            key={listing.id}
            listing={listing}
            index={index}
            liked={likedIds.has(listing.id)}
            onDismiss={() => onDismissListing(listing.id)}
            negotiation={activeNegotiations[listing.id]}
            anotherNegotiationActive={activeNegotiationExists && !activeNegotiations[listing.id]}
            onToggleLike={() => onToggleLike(listing.id)}
            onStartNegotiation={() => onStartNegotiation(listing)}
            onNegotiationAction={(action, message) => onNegotiationAction(listing.id, action, message)}
          />
        ))}
      </div>
      {visibleListings.length === 0 && (
        <div className="empty-filter-state">{results.length === 0
          ? hasDismissedListing
            ? "You removed the unavailable listings from these results."
            : "No listings came back for this search. Try a broader description or a different image."
          : eligibleListings.length === 0
            ? `No listings reached the ${MATCH_SCORE_FLOOR}/100 match floor. Try a broader description or another photo.`
            : "No listings match this filter yet. Like a listing to see it here."}</div>
      )}
    </section>
  );
}

function ListingCard({
  listing,
  index,
  liked,
  onDismiss,
  negotiation,
  anotherNegotiationActive,
  onToggleLike,
  onStartNegotiation,
  onNegotiationAction,
}: {
  listing: SearchListingView;
  index: number;
  liked: boolean;
  onDismiss: () => void;
  negotiation?: NegotiationView;
  anotherNegotiationActive: boolean;
  onToggleLike: () => void;
  onStartNegotiation: () => void;
  onNegotiationAction: (action: "continue" | "accept-counter" | "stop" | "respond" | "budget", message?: string) => void;
}) {
  const [imageFailed, setImageFailed] = useState(false);
  const [userGuidance, setUserGuidance] = useState("");
  const [budgetDraft, setBudgetDraft] = useState("");
  const [showBudgetForm, setShowBudgetForm] = useState(false);
  const matchScore = Math.round(listing.match_score ?? 0);
  const dealScore = listing.recommendation_score ?? 0;
  const image = listing.image_url && !imageFailed ? listing.image_url : null;
  const unavailable = ["UNKNOWN", "UNAVAILABLE", "OUT_OF_STOCK", "TEMPORARILY_OUT_OF_STOCK", "SOLD_OUT", "ENDED", "DELETED"]
    .includes(listing.availability.toUpperCase());
  const negotiationActive = Boolean(negotiation && ["running", "active", "awaiting_user"].includes(negotiation.status));
  const progress = negotiation
    ? negotiation.status === "completed" ? 100 : Math.round((negotiation.offers_sent / negotiation.max_offers) * 100)
    : 0;
  const scoreTone = (score: number) => score >= 70 ? "score-high" : score >= 45 ? "score-mid" : "score-low";

  return (
    <article className="listing-card" style={{ animationDelay: `${Math.min(index, 12) * 35}ms` }}>
      <div className="listing-image-wrap">
        {image ? (
          <img src={image} alt={listing.title} className="listing-image" loading={index > 5 ? "lazy" : "eager"} onError={() => setImageFailed(true)} />
        ) : (
          <div className="image-placeholder"><span>Image unavailable</span></div>
        )}
        <button
          type="button"
          className={`like-button${liked ? " is-liked" : ""}`}
          onClick={onToggleLike}
          aria-label={liked ? "Remove from liked listings" : "Like this listing"}
          aria-pressed={liked}
          title={liked ? "Unlike listing" : "Like listing"}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.8 8.8c0 5.2-8.8 10.1-8.8 10.1S3.2 14 3.2 8.8A4.4 4.4 0 0 1 12 6.9a4.4 4.4 0 0 1 8.8 1.9Z" /></svg>
        </button>
      </div>
      <div className="listing-content">
        {unavailable && (
          <div className="listing-availability-banner" role="status">
            <span>This listing is no longer available.</span>
            <button
              type="button"
              onClick={onDismiss}
              aria-label={`Remove ${listing.title} from results`}
              title="Remove from results"
            >×</button>
          </div>
        )}
        <div className="listing-card-topline">
          <div className="score-metrics">
            <div className="score-metric">
              <span className="score-label">MATCH SCORE</span>
              <strong className={`match-value ${scoreTone(matchScore)}`}>{matchScore}<small>/100</small></strong>
            </div>
            <div className="score-metric">
              <span className="score-label">DEAL SCORE</span>
              <strong className={`match-value ${scoreTone(dealScore)}`}>{dealScore}<small>/100</small></strong>
            </div>
          </div>
        </div>
        <h2>{listing.title}</h2>
        {listing.flags.length > 0 && (
          <div className="listing-flags" aria-label="Listing flags">
            {listing.flags.map((flag) => (
              <span className="listing-flag" key={flag}>{flag.replace(/_/g, " ").toLowerCase()}</span>
            ))}
          </div>
        )}
        <div className="listing-bottom-row">
          <div className="price-block">
            <strong>{currency(listing.market_price ?? listing.price, listing.currency)}</strong>
            <p className="shipping-line">
              {listing.market_price !== null
                ? `Includes ${currency(listing.shipping, listing.currency)} shipping`
                : "+ shipping unavailable"}
              {listing.tax !== null
                ? ` · + ${currency(listing.tax, listing.currency)} estimated tax`
                : " · tax unavailable"}
            </p>
          </div>
          <div className="listing-actions">
            {listing.url && <a className="ebay-link" href={listing.url} target="_blank" rel="noreferrer" aria-label={`View ${listing.title} on eBay`}>View on eBay <span aria-hidden="true">↗</span></a>}
            <button type="button" className="negotiation-button" onClick={onStartNegotiation} disabled={unavailable || negotiationActive || anotherNegotiationActive}>
              {unavailable ? "Unavailable" : negotiationActive ? "In negotiation" : anotherNegotiationActive ? "One at a time" : "Start negotiation"} <span aria-hidden="true">→</span>
            </button>
          </div>
        </div>
        {negotiation && (
          <div className="negotiation-progress">
            <div className="progress-heading">
              <span>Seller-model negotiation · {negotiation.status.replace(/_/g, " ")}</span>
              <strong>{currency(negotiation.budget_total)} total budget</strong>
            </div>
            <div
              className="progress-track"
              role="progressbar"
              aria-label="Negotiation offer progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={progress}
              aria-valuetext={`${negotiation.offers_sent} of ${negotiation.max_offers} offers sent`}
            >
              <span style={{ width: `${progress}%` }} />
            </div>
            <details className="negotiation-trace">
              <summary>Agent decision details</summary>
              <p className="seller-model-message">{negotiation.error || negotiation.message}</p>
              {negotiation.tax_estimate_missing && <span className="progress-note">Tax was unavailable, so the item offer ceiling subtracts known shipping only. No real offer or purchase is made.</span>}
              <section className="negotiation-decision" aria-label="Negotiation decision details">
              <p>Target total price: {currency(negotiation.target_total, listing.currency)} · Maximum total price: {currency(negotiation.budget_total, listing.currency)}</p>
              <div className="decision-heading">
                <span>Agent decision</span>
                <strong>{negotiation.decision_action.replace(/_/g, " ")}</strong>
              </div>
              <p>{negotiation.decision_rationale}</p>
              <div className="decision-metrics">
                <div><span>Latest buyer offer</span><strong>{negotiation.latest_buyer_offer ? currency(negotiation.latest_buyer_offer.price, negotiation.latest_buyer_offer.currency) : "Not sent yet"}</strong></div>
                <div><span>Estimated total</span><strong>{negotiation.latest_buyer_offer ? `${currency(negotiation.latest_buyer_offer.estimated_total, negotiation.latest_buyer_offer.currency)}${negotiation.tax_estimate_missing ? " + tax" : ""}` : "—"}</strong></div>
                <div><span>Budget remaining</span><strong>{currency(negotiation.budget_remaining, listing.currency)}</strong></div>
                <div><span>Offers remaining</span><strong>{negotiation.offers_remaining}/{negotiation.max_offers}</strong></div>
              </div>
              {negotiation.permitted_offer_range && (
                <p className="decision-range">Next permitted offer: {currency(negotiation.permitted_offer_range.minimum, negotiation.permitted_offer_range.currency)}–{currency(negotiation.permitted_offer_range.maximum, negotiation.permitted_offer_range.currency)}</p>
              )}
              <div className="decision-evidence">
                <span>Evidence</span>
                {negotiation.offer_strategy && <p>Market strategy: recommend {currency(negotiation.offer_strategy.recommended_total_price, listing.currency)} total from {negotiation.offer_strategy.market_summary.sample_size} comparable listings (median {currency(negotiation.offer_strategy.market_summary.median_price, listing.currency)}). {negotiation.offer_strategy.revision_reason}</p>}
                {negotiation.market_evidence && <p>Comparable market median {currency(negotiation.market_evidence.median_price, listing.currency)} from {negotiation.market_evidence.sample_size} listings.</p>}
                {negotiation.offer_history.filter((offer) => offer.actor === "seller").slice(-1).map((offer) => <p key={offer.offer_id}>Latest seller counter: {currency(offer.price, offer.currency)} (estimated total {currency(offer.estimated_total, offer.currency)}).</p>)}
                {negotiation.decision_evidence.length > 0 && <p>Offer record: {negotiation.decision_evidence.join(", ")}</p>}
              </div>
              </section>
            </details>
            <span className="progress-note">{negotiation.offers_sent}/{negotiation.max_offers} simulated buyer offers · no eBay offer was sent</span>
            {negotiation.status === "active" && negotiation.can_continue && (
              <button type="button" className="negotiation-step-button" onClick={() => onNegotiationAction("continue")}>Continue negotiation</button>
            )}
            {negotiation.status === "awaiting_user" && negotiation.can_accept_counter && (
              <button type="button" className="negotiation-step-button accept-counter-button" onClick={() => onNegotiationAction("respond", "accept_counter")}>Accept simulated counter</button>
            )}
            {negotiation.status === "awaiting_user" && negotiation.can_continue_after_counter && (
              <button type="button" className="negotiation-step-button" onClick={() => onNegotiationAction("respond", "continue_after_counter")}>Continue with a lower offer</button>
            )}
            {negotiation.status === "awaiting_user" && negotiation.can_continue_after_no_progress && (
              <button type="button" className="negotiation-step-button" onClick={() => onNegotiationAction("respond", "continue_after_no_progress")}>Try one more offer</button>
            )}
            {negotiation.status === "awaiting_user" && (
              <>
                {negotiation.can_change_budget && !showBudgetForm && <button type="button" className="negotiation-step-button" onClick={() => { setBudgetDraft(negotiation.budget_total.toFixed(2)); setShowBudgetForm(true); }}>Change budget</button>}
                {showBudgetForm && (
                  <form className="budget-change-form" onSubmit={(event) => {
                    event.preventDefault();
                    if (Number(budgetDraft) > 0) onNegotiationAction("budget", budgetDraft);
                    setBudgetDraft("");
                    setShowBudgetForm(false);
                  }}>
                    <label htmlFor={`new-budget-${listing.id}`}>New maximum total budget</label>
                    <div className="budget-change-row">
                      <input id={`new-budget-${listing.id}`} type="number" min="0.01" step="0.01" required value={budgetDraft} onChange={(event) => setBudgetDraft(event.target.value)} placeholder={negotiation.budget_total.toFixed(2)} />
                      <button type="submit" className="negotiation-step-button" disabled={!budgetDraft || Number(budgetDraft) <= 0}>Confirm budget</button>
                    </div>
                    <p>Confirming changes the total budget and recalculates the item-price ceiling after known shipping and tax.</p>
                  </form>
                )}
                <form className="seller-guidance-form" onSubmit={(event) => {
                  event.preventDefault();
                  if (userGuidance.trim()) onNegotiationAction("respond", userGuidance.trim());
                  setUserGuidance("");
                }}>
                  <label htmlFor={`guidance-${listing.id}`}>Other guidance</label>
                  <input id={`guidance-${listing.id}`} value={userGuidance} onChange={(event) => setUserGuidance(event.target.value)} placeholder="Add a note for the agent" />
                  <button type="submit" className="negotiation-step-button" disabled={!userGuidance.trim()}>Send</button>
                </form>
              </>
            )}
            {negotiationActive && negotiation.status !== "running" && (
              <button type="button" className="negotiation-stop-button" onClick={() => onNegotiationAction("stop")}>Stop simulation</button>
            )}
            <details className="negotiation-transcript">
              <summary>Offer history ({negotiation.offer_history.length})</summary>
              <ol>
                {negotiation.offer_history.map((offer) => (
                  <li key={offer.offer_id}>
                    <span>{offer.actor === "buyer" ? "Your offer" : "Seller counter"} · {offer.status.replace(/_/g, " ").toLowerCase()}</span>
                    <strong>{currency(offer.price, offer.currency)}</strong>
                    <p>Estimated total: {currency(offer.estimated_total, offer.currency)}{negotiation.tax_estimate_missing ? " + tax" : ""} · {new Date(offer.created_at).toLocaleString()}</p>
                    {offer.message && <p>{offer.message}</p>}
                  </li>
                ))}
                {negotiation.offer_history.length === 0 && <li><p>No offers have been sent yet.</p></li>}
              </ol>
            </details>
          </div>
        )}
      </div>
    </article>
  );
}

function NegotiationNotice({
  listing,
  budget,
  targetPrice,
  confirmed,
  busy,
  error,
  onBudgetChange,
  onTargetPriceChange,
  onConfirmedChange,
  onSubmit,
  onClose,
}: {
  listing: SearchListingView;
  budget: string;
  targetPrice: string;
  confirmed: boolean;
  busy: boolean;
  error: string;
  onBudgetChange: (value: string) => void;
  onTargetPriceChange: (value: string) => void;
  onConfirmedChange: (value: boolean) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void | Promise<void>;
  onClose: () => void;
}) {
  return (
    <div className="dialog-backdrop" role="presentation" onClick={onClose}>
      <section
        className="negotiation-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="negotiation-dialog-title"
        onClick={(event) => event.stopPropagation()}
      >
        <button type="button" className="dialog-close" onClick={onClose} aria-label="Close">×</button>
        <span className="dialog-icon">↗</span>
        <p className="eyebrow">SELLER-MODEL SIMULATION</p>
        <h2 id="negotiation-dialog-title">Set your target and maximum.</h2>
        <p className="dialog-listing-title">{listing.title}</p>
        <p className="dialog-message">Choose a target total the agent can negotiate within on its own, and a maximum total it should bring back to you for approval. Both include known shipping and tax.</p>
        <form className="budget-form" onSubmit={onSubmit}>
          <label htmlFor="negotiation-target">Target total price</label>
          <div className="budget-input-wrap">
            <span>$</span>
            <input id="negotiation-target" type="number" min="0.01" step="0.01" required value={targetPrice} onChange={(event) => onTargetPriceChange(event.target.value)} placeholder="0.00" autoFocus />
          </div>
          <label htmlFor="negotiation-budget">Maximum total price</label>
          <div className="budget-input-wrap">
            <span>$</span>
            <input
              id="negotiation-budget"
              type="number"
              min="0.01"
              step="0.01"
              required
              value={budget}
              onChange={(event) => onBudgetChange(event.target.value)}
              placeholder="0.00"
            />
          </div>
          <label className="budget-confirmation">
            <input type="checkbox" checked={confirmed} onChange={(event) => onConfirmedChange(event.target.checked)} />
            <span>I confirm both price limits and want to start the simulated negotiation.</span>
          </label>
          <p className="demo-disclaimer">The existing mock seller model will respond to simulated offers. This does not call eBay negotiation APIs or make a purchase.</p>
          {error && <p className="search-error" role="alert">{error}</p>}
          <div className="dialog-actions">
            <button type="button" className="secondary-button" onClick={onClose} disabled={busy}>Cancel</button>
            <button type="submit" className="primary-button dialog-button" disabled={busy || !budget || Number(budget) <= 0 || !targetPrice || Number(targetPrice) <= 0 || Number(targetPrice) > Number(budget) || !confirmed}>{busy ? "Starting…" : "Confirm & start"}</button>
          </div>
        </form>
      </section>
    </div>
  );
}

export default App;

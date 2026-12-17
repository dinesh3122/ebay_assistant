from ebay_negotiation_agent.market_intelligence import MarketIntelligenceService
from ebay_negotiation_agent.matching.service import MatchResult
from ebay_negotiation_agent.search.models import SearchListing


def listing(item_id: str, price: str, shipping: str = "10.00", description: str = "clean jacket"):
    return SearchListing(
        item_id=item_id,
        title="Leather jacket",
        description=description,
        short_description=None,
        item_url=None,
        image_urls=(),
        item_price=price,
        shipping_price=shipping,
        currency="USD",
        condition="USED",
        buying_options=("FIXED_PRICE",),
        aspects={"Size": "M"},
        availability="AVAILABLE",
        raw_summary={},
    )


def match(item):
    return MatchResult(
        listing=item,
        raw_score=0.04,
        match_score=100.0,
        match_label="STRONG_MATCH",
        evidence=None,
    )


def test_market_intelligence_uses_item_plus_shipping_and_raw_match_threshold():
    listings = [listing("high", "80.00"), listing("low", "30.00"), listing("weak", "10.00")]
    matches = [
        match(listings[0]),
        MatchResult(listings[1], 0.03, 75.0, "POSSIBLE_MATCH", None),
        MatchResult(listings[2], 0.01, 25.0, "WEAK_MATCH", None),
    ]
    report = MarketIntelligenceService(minimum_sample_size=2).analyze(listings, matches)
    assert report.comparable_listing_ids == ("high", "low")
    assert report.market_summary.minimum_price == 40.0
    assert report.market_summary.maximum_price == 90.0
    assert report.expansion_needed is False


def test_market_intelligence_penalizes_damage_and_returns_raw_score():
    listings = [
        listing("damaged", "50.00", description="jacket has a large tear"),
        listing("clean", "50.00"),
    ]
    matches = [match(item) for item in listings]
    report = MarketIntelligenceService(minimum_sample_size=2).analyze(listings, matches)
    damaged = next(item for item in report.assessments if item.item_id == "damaged")
    assert damaged.raw_match_score == 0.04
    assert damaged.condition.status == "POTENTIAL_DAMAGE"
    assert damaged.recommendation_score < 100


def test_zero_standard_deviation_uses_condition_score():
    listings = [
        listing("uncertain", "50.00", description="as-is, see photos"),
        listing("clean", "50.00"),
    ]
    report = MarketIntelligenceService(minimum_sample_size=2).analyze(
        listings, [match(item) for item in listings]
    )
    uncertain = next(item for item in report.assessments if item.item_id == "uncertain")
    assert uncertain.z_score is None
    assert uncertain.price_score is None
    assert uncertain.recommendation_score == 60


class FakeSearchExpansionService:
    def __init__(self, expanded_listing):
        self.expanded_listing = expanded_listing
        self.seed_ids = ()

    def expand_from_seeds(self, request, seeds):
        self.seed_ids = tuple(seed.item_id for seed in seeds)
        return type(
            "ExpandedResult",
            (),
            {"listings": (self.expanded_listing,)},
        )()

    def rank_listings(self, request, listings):
        return tuple(
            MatchResult(item, 0.04 - index * 0.001, 100.0, "STRONG_MATCH", None)
            for index, item in enumerate(listings)
        )


def test_insufficient_sample_triggers_seed_first_search_expansion():
    initial = [listing("first", "50.00"), listing("second", "60.00")]
    expanded_listing = listing("expanded", "70.00")
    search_service = FakeSearchExpansionService(expanded_listing)
    report = MarketIntelligenceService(minimum_sample_size=3).analyze(
        initial,
        [match(item) for item in initial],
        search_service=search_service,
        search_request=object(),
    )
    assert search_service.seed_ids == ("first", "second")
    assert report.expansion_performed is True
    assert report.sample_size == 3
    assert report.expansion_needed is False


def test_default_market_sample_size_is_32():
    assert MarketIntelligenceService().minimum_sample_size == 32


def test_insufficient_sample_is_explicit_and_returns_high_score_seed_ids():
    listings = [listing("high", "50.00"), listing("low", "60.00")]
    matches = [
        MatchResult(listings[0], 0.08, 95.0, "STRONG_MATCH", None),
        MatchResult(listings[1], 0.04, 70.0, "POSSIBLE_MATCH", None),
    ]

    report = MarketIntelligenceService(minimum_sample_size=3).analyze(listings, matches)

    assert report.sample_size == 2
    assert report.sample_sufficient is False
    assert report.expansion_needed is True
    assert report.expansion_performed is False
    assert report.seed_listing_ids == ("high", "low")
    assert "INSUFFICIENT_COMPARABLES" in report.warnings


def test_no_priced_listings_are_reported_without_inventing_market_statistics():
    unpriced = listing("unpriced", "50.00", shipping=None)
    unpriced = SearchListing(**{**unpriced.__dict__, "item_price": None})

    report = MarketIntelligenceService(minimum_sample_size=1).analyze([unpriced], [match(unpriced)])

    assert report.market_summary is None
    assert report.assessments == ()
    assert report.sample_size == 0
    assert "NO_PRICED_LISTINGS" in report.warnings
    assert "INSUFFICIENT_COMPARABLES" in report.warnings

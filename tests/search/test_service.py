import json
from pathlib import Path
import unittest

from ebay_negotiation_agent.matching.service import MatchingService
from ebay_negotiation_agent.market_intelligence import MarketIntelligenceService
from ebay_negotiation_agent.search import EbayApiError, EbayClient, SearchRequest, SearchService
from ebay_negotiation_agent.search.models import SearchListing
from ebay_negotiation_agent.search.pricing import display_price_label

FIXTURES = Path(__file__).with_name("fixtures")


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakeResponse:
    def __init__(self, payload, status=200):
        self.status = status
        self.body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


class SearchTransport:
    def __init__(self):
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if request.full_url.endswith("/oauth2/token"):
            return FakeResponse({"access_token": "search-token", "expires_in": 7200})
        if request.method == "POST" and "search_by_image" in request.full_url:
            return FakeResponse({"itemSummaries": [{"itemId": "image-1", "title": "Image match"}]})
        if "item_summary/search?" in request.full_url:
            return FakeResponse(
                {
                    "itemSummaries": [
                        {
                            "itemId": "text-1",
                            "title": "Text match",
                            "price": {"value": "90.00", "currency": "USD"},
                            "shippingOptions": [{"shippingCost": {"value": "10.00"}}],
                        },
                        {"itemId": "image-1", "title": "Duplicate match"},
                    ]
                }
            )
        return FakeResponse(
            {
                "itemId": request.full_url.rsplit("/", 1)[-1],
                "title": "Hydrated jacket",
                "description": "Black cropped leather jacket with silver hardware.",
                "shortDescription": "Cropped leather jacket",
                "price": {"value": "90.00", "currency": "USD"},
                "shippingOptions": [{"shippingCost": {"value": "10.00"}}],
                "buyingOptions": ["FIXED_PRICE", "BEST_OFFER"],
                "condition": "USED",
                "image": {"imageUrl": "https://example.com/jacket.jpg"},
                "localizedAspects": [{"name": "Size", "value": "M"}],
            }
        )


class SearchServiceTests(unittest.TestCase):
    def test_image_search_retrieves_candidates_and_description_ranks_them(self):
        transport = SearchTransport()
        service = SearchService(EbayClient("app", "cert", opener=transport))

        result = service.search(
            SearchRequest(
                text_description="black cropped leather jacket with silver hardware",
                image_base64="aW1hZ2U=",
                size="M",
                postal_code="02139",
            )
        )

        self.assertEqual(result.searched_by, ("image",))
        self.assertEqual(result.total_candidates, 1)
        self.assertEqual(len(result.listings), 1)
        self.assertEqual(result.listings[0].description, "Black cropped leather jacket with silver hardware.")
        self.assertEqual(result.listings[0].shipping_price, "10.00")
        self.assertEqual(len(result.matches), 1)
        self.assertEqual(result.listings[0].item_id, result.matches[0].listing.item_id)
        self.assertGreaterEqual(result.matches[0].match_score, 0)
        self.assertLessEqual(result.matches[0].match_score, 100)
        self.assertEqual(result.matches[0].evidence.bm25_rank, 1)
        self.assertIn("leather", result.matches[0].evidence.matched_terms)
        self.assertIn("zip%3d02139", transport.requests[1].headers["X-ebay-c-enduserctx"].lower())

    def test_hydration_normalizes_size_and_keeps_shipping_and_tax_estimates(self):
        class FixtureEbay:
            def search_text_summaries(self, *args, **kwargs):
                return fixture("item_search_response.json")["itemSummaries"]

            def search_image_summaries(self, *args, **kwargs):
                return []

            def get_item(self, item_id, *, postal_code):
                return fixture("item_detail_response.json")

        request = SearchRequest(
            "black leather jacket", None, "6", "02139", size_system="US", gender="Women"
        )
        result = SearchService(FixtureEbay(), matching=MatchingService()).search(request)

        listing = result.listings[0]
        self.assertEqual(listing.item_price, "90.00")
        self.assertEqual(listing.shipping_price, "8.00")
        self.assertEqual(listing.tax_price, "6.12")
        self.assertEqual(listing.description, "Black leather jacket with silver hardware.")
        self.assertEqual(listing.size_normalization["original_value"], "38")
        self.assertEqual(listing.size_normalization["normalized_value"], "6/8")
        self.assertEqual(listing.aspects["Size"], "38")  # preserve seller-provided value
        self.assertEqual(listing.availability, "IN_STOCK")
        self.assertEqual(listing.listing_metadata["category_id"], "57988")
        self.assertEqual(listing.listing_metadata["category_path"], "Clothing, Shoes & Accessories|Coats, Jackets & Vests")
        self.assertEqual(listing.listing_metadata["category_id_path"], "11450|57988")
        self.assertEqual(listing.listing_metadata["categories"][0]["category_name"], "Coats, Jackets & Vests")
        self.assertEqual(listing.listing_metadata["seller"]["username"], "fixture_seller")
        self.assertEqual(listing.listing_metadata["item_location"]["city"], "Boston")
        self.assertEqual(listing.listing_metadata["product"]["brand"], "Example Brand")
        self.assertEqual(listing.listing_metadata["return_terms"]["returns_accepted"], True)
        self.assertEqual(listing.listing_metadata["shipping_options"][0]["shipping_service_code"], "USPSPriority")
        self.assertEqual(listing.listing_metadata["estimated_availabilities"][0]["estimated_remaining_quantity"], 1)

    def test_unavailable_detail_is_preserved_as_an_explicit_result_warning(self):
        class UnavailableEbay:
            def search_text_summaries(self, *args, **kwargs):
                return fixture("item_search_response.json")["itemSummaries"]

            def search_image_summaries(self, *args, **kwargs):
                return []

            def get_item(self, item_id, *, postal_code):
                raise EbayApiError("not found", status_code=404)

        result = SearchService(UnavailableEbay(), matching=MatchingService()).search(
            SearchRequest("black leather jacket", None, "M", "02139")
        )

        self.assertEqual(len(result.listings), 1)
        self.assertEqual(result.listings[0].availability, "UNAVAILABLE")
        self.assertIn("LISTING_UNAVAILABLE:fixture-item-001", result.warnings)
        self.assertIsNone(result.listings[0].raw_detail)

    def test_past_item_end_date_marks_listing_ended(self):
        class ExpiredEbay:
            def search_text_summaries(self, *args, **kwargs):
                return fixture("item_search_response.json")["itemSummaries"]

            def search_image_summaries(self, *args, **kwargs):
                return []

            def get_item(self, item_id, *, postal_code):
                return {
                    "itemId": item_id,
                    "title": "Jacket",
                    "estimatedAvailabilityStatus": "IN_STOCK",
                    "itemEndDate": "2000-01-01T00:00:00.000Z",
                }

        result = SearchService(ExpiredEbay(), matching=MatchingService()).search(
            SearchRequest("jacket", None, "M", "02139")
        )

        assert result.listings[0].availability == "ENDED"
        assert "LISTING_UNAVAILABLE:fixture-item-001" in result.warnings

    def test_missing_shipping_and_tax_stay_unknown(self):
        class UnknownCostsEbay:
            def search_text_summaries(self, *args, **kwargs):
                summary = dict(fixture("item_search_response.json")["itemSummaries"][0])
                summary.pop("shippingOptions", None)
                return [summary]

            def search_image_summaries(self, *args, **kwargs):
                return []

            def get_item(self, item_id, *, postal_code):
                return {
                    "itemId": item_id,
                    "title": "Jacket",
                    "price": {"value": "90.00", "currency": "USD"},
                }

        result = SearchService(UnknownCostsEbay(), matching=MatchingService()).search(
            SearchRequest("jacket", None, "M", "02139")
        )
        listing = result.listings[0]
        self.assertIsNone(listing.shipping_price)
        self.assertIsNone(listing.tax_price)

    def test_price_display_does_not_invent_unknown_shipping_or_tax(self):
        self.assertEqual(
            display_price_label("90.00", "8.00", None),
            "$90.00 + shipping/tax",
        )
        self.assertEqual(display_price_label("90.00", None, None), "$90.00 + shipping/tax")
        self.assertEqual(display_price_label("90.00", "8.00", "6.12"), "$104.12 total")

    def test_search_output_can_feed_market_intelligence(self):
        transport = SearchTransport()
        search = SearchService(EbayClient("app", "cert", opener=transport))
        result = search.search(
            SearchRequest(
                text_description="black cropped leather jacket",
                image_base64=None,
                size="M",
                postal_code="02139",
            )
        )

        report = MarketIntelligenceService(minimum_sample_size=1).analyze(
            result.listings,
            result.matches,
        )

        assert report.source == "ACTIVE_LISTINGS"
        assert report.assessments
        assert report.assessments[0].raw_match_score is not None

    def test_seed_expansion_uses_top_listing_terms_and_returns_ranked_hydrated_results(self):
        class SeedExpansionEbay:
            def __init__(self):
                self.queries = []

            def search_text_summaries(self, query, *args, **kwargs):
                self.queries.append(query)
                return [{"itemId": "expanded-1", "title": "Black leather jacket size M"}]

            def search_image_summaries(self, *args, **kwargs):
                return []

            def get_item(self, item_id, *, postal_code):
                return {
                    "itemId": item_id,
                    "title": "Black leather jacket size M",
                    "description": "Black leather jacket, gently worn.",
                    "price": {"value": "70.00", "currency": "USD"},
                    "shippingOptions": [{"shippingCost": {"value": "8.00", "currency": "USD"}}],
                    "condition": "USED",
                    "localizedAspects": [{"name": "Size", "value": "M"}],
                }

        ebay = SeedExpansionEbay()
        service = SearchService(ebay, matching=MatchingService())
        request = SearchRequest("black leather jacket", None, "M", "02139")
        seed = SearchListing(
            item_id="seed-1",
            title="Black leather jacket",
            description="Black leather jacket",
            short_description=None,
            item_url=None,
            image_urls=(),
            item_price="80.00",
            shipping_price="8.00",
            currency="USD",
            condition="USED",
            buying_options=("FIXED_PRICE",),
            aspects={"Size": "M"},
            availability="AVAILABLE",
            raw_summary={},
        )

        expanded = service.expand_from_seeds(request, [seed])

        assert ebay.queries == ["Black leather jacket Size M"]
        assert [item.item_id for item in expanded.listings] == ["expanded-1"]
        assert expanded.matches[0].listing.item_id == "expanded-1"
        assert expanded.listings[0].description == "Black leather jacket, gently worn."

    def test_requires_text_or_image_size_and_postal_code(self):
        with self.assertRaises(ValueError):
            SearchRequest(None, None, "M", "02139")
        with self.assertRaises(ValueError):
            SearchRequest("jacket", None, "", "02139")
        with self.assertRaises(ValueError):
            SearchRequest("jacket", None, "M", "")


if __name__ == "__main__":
    unittest.main()

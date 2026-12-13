import json
import unittest

from ebay_negotiation_agent.matching.service import MatchingService
from ebay_negotiation_agent.market_intelligence import MarketIntelligenceService
from ebay_negotiation_agent.search import EbayClient, SearchRequest, SearchService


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
    def test_combines_text_and_image_results_and_hydrates_once(self):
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

        self.assertEqual(result.searched_by, ("text", "image"))
        self.assertEqual(result.total_candidates, 2)
        self.assertEqual(len(result.listings), 2)
        self.assertEqual(result.listings[0].description, "Black cropped leather jacket with silver hardware.")
        self.assertEqual(result.listings[0].shipping_price, "10.00")
        self.assertEqual(len(result.matches), 2)
        self.assertEqual(result.listings[0].item_id, result.matches[0].listing.item_id)
        self.assertGreaterEqual(result.matches[0].match_score, 0)
        self.assertLessEqual(result.matches[0].match_score, 100)
        self.assertIn("zip%3d02139", transport.requests[1].headers["X-ebay-c-enduserctx"].lower())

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

    def test_requires_text_or_image_size_and_postal_code(self):
        with self.assertRaises(ValueError):
            SearchRequest(None, None, "M", "02139")
        with self.assertRaises(ValueError):
            SearchRequest("jacket", None, "", "02139")
        with self.assertRaises(ValueError):
            SearchRequest("jacket", None, "M", "")


if __name__ == "__main__":
    unittest.main()

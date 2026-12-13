import json
import unittest

from ebay_negotiation_agent.search.ebay_api import EbayClient


class FakeResponse:
    def __init__(self, payload, status=200):
        self.status = status
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body


class FakeTransport:
    def __init__(self):
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if request.full_url.endswith("/oauth2/token"):
            return FakeResponse({"access_token": "test-token", "expires_in": 7200})
        return FakeResponse(
            {
                "itemSummaries": [
                    {
                        "itemId": "active-1",
                        "title": "Active jacket",
                        "itemWebUrl": "https://www.ebay.com/itm/active-1",
                        "price": {"value": "100.00"},
                        "shippingOptions": [{"shippingCost": {"value": "12.00"}}],
                        "condition": "USED",
                    }
                ]
            }
        )


class EbayClientTests(unittest.TestCase):
    def test_active_listings_are_the_product_market_source(self):
        transport = FakeTransport()
        client = EbayClient("app", "cert", opener=transport)

        result = client.search_market_data("leather jacket")

        print("\nNormalized eBay response:", result)
        self.assertEqual(result.source, "active_listings")
        self.assertEqual(result.listings[0].item_id, "active-1")
        self.assertEqual(result.listings[0].item_url, "https://www.ebay.com/itm/active-1")
        self.assertIn("category_ids=11450", transport.requests[1].full_url)

if __name__ == "__main__":
    unittest.main()

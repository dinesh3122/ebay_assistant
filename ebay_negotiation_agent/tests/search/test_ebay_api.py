import json
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, urlparse
import unittest

from ebay_negotiation_agent.search.ebay_api import EbayApiError, EbayClient

FIXTURES = Path(__file__).with_name("fixtures")


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakeResponse:
    def __init__(self, payload, status=200, headers=None):
        self.status = status
        self.headers = headers or {}
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return self._body


class FakeTransport:
    def __init__(self):
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if request.full_url.endswith("/oauth2/token"):
            return FakeResponse({"access_token": "test-token", "expires_in": 7200})
        return FakeResponse(fixture("item_search_response.json"))


class PagingTransport:
    def __init__(self):
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if request.full_url.endswith("/oauth2/token"):
            return FakeResponse({"access_token": "test-token", "expires_in": 7200})
        offset = int(parse_qs(urlparse(request.full_url).query)["offset"][0])
        sample = fixture("item_search_response.json")["itemSummaries"][0]
        if offset == 0:
            page = [{**sample, "itemId": f"fixture-item-{index:03d}"} for index in range(50)]
        else:
            page = [{**sample, "itemId": "fixture-item-051"}]
        return FakeResponse({"total": 51, "itemSummaries": page})


class RateLimitTransport:
    def __init__(self):
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if request.full_url.endswith("/oauth2/token"):
            return FakeResponse({"access_token": "test-token", "expires_in": 7200})
        if len(self.requests) == 2:
            return FakeResponse({"errors": [{"message": "rate limited"}]}, 429, {"Retry-After": "0"})
        return FakeResponse(fixture("item_search_response.json"))


class ImageSearchTransport:
    def __init__(self):
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if request.full_url.endswith("/oauth2/token"):
            return FakeResponse({"access_token": "test-token", "expires_in": 7200})
        return FakeResponse(fixture("image_search_response.json"))


class EbayClientTests(unittest.TestCase):
    def test_active_listings_are_the_product_market_source(self):
        transport = FakeTransport()
        client = EbayClient("app", "cert", opener=transport)

        result = client.search_market_data("leather jacket")

        self.assertEqual(result.source, "active_listings")
        self.assertEqual(result.listings[0].item_id, "fixture-item-001")
        self.assertEqual(result.listings[0].item_url, "https://www.ebay.com/itm/fixture-item-001")
        self.assertIn("category_ids=11450", transport.requests[1].full_url)

    def test_search_paginates_to_requested_candidate_count(self):
        transport = PagingTransport()
        client = EbayClient("app", "cert", opener=transport)

        result = client.search_text_summaries("jacket", postal_code="02139", limit=51)

        self.assertEqual(len(result), 51)
        self.assertEqual([parse_qs(urlparse(r.full_url).query)["offset"][0]
                          for r in transport.requests[1:]], ["0", "50"])

    def test_image_search_posts_base64_image_and_uses_saved_response_fixture(self):
        transport = ImageSearchTransport()
        client = EbayClient("app", "cert", opener=transport)

        result = client.search_image_summaries(
            "c2FuaXRpemVkLWltYWdl", postal_code="02139", limit=1
        )

        request = transport.requests[1]
        self.assertEqual(request.method, "POST")
        self.assertIn("search_by_image", request.full_url)
        self.assertEqual(json.loads(request.data), {"image": "c2FuaXRpemVkLWltYWdl"})
        self.assertIn("zip%3d02139", request.headers["X-ebay-c-enduserctx"].lower())
        self.assertEqual(result[0]["itemId"], "fixture-image-match-001")

    def test_rate_limit_retries_using_retry_after(self):
        transport = RateLimitTransport()
        delays = []
        client = EbayClient("app", "cert", opener=transport, sleeper=delays.append, max_retries=1)

        result = client.search_active("jacket", limit=1)

        self.assertEqual(result[0].item_id, "fixture-item-001")
        self.assertEqual(len(transport.requests), 3)  # token, 429, success
        self.assertEqual(delays, [0.0])

    def test_retries_transient_network_errors(self):
        class FlakyTransport:
            def __init__(self):
                self.requests = []

            def __call__(self, request, timeout):
                self.requests.append(request)
                if request.full_url.endswith("/oauth2/token"):
                    return FakeResponse({"access_token": "test-token", "expires_in": 7200})
                if len([r for r in self.requests if not r.full_url.endswith("/oauth2/token")]) == 1:
                    raise URLError("temporary")
                return FakeResponse(fixture("item_search_response.json"))

        transport = FlakyTransport()
        delays = []
        client = EbayClient("app", "cert", opener=transport, sleeper=delays.append, max_retries=1)

        result = client.search_active("jacket", limit=1)

        self.assertEqual(len(result), 1)
        self.assertEqual(delays, [0.5])

    def test_non_retryable_errors_keep_status_code(self):
        class MissingItemTransport:
            def __call__(self, request, timeout):
                if request.full_url.endswith("/oauth2/token"):
                    return FakeResponse({"access_token": "test-token", "expires_in": 7200})
                return FakeResponse({"errors": []}, 404)

        client = EbayClient("app", "cert", opener=MissingItemTransport(), max_retries=0)

        with self.assertRaises(EbayApiError) as raised:
            client.get_item("missing", postal_code="02139")

        self.assertEqual(raised.exception.status_code, 404)

    def test_search_limit_is_bounded_by_browse_pagination_contract(self):
        client = EbayClient("app", "cert", opener=FakeTransport())
        with self.assertRaises(ValueError):
            client.search_active("jacket", limit=201)

if __name__ == "__main__":
    unittest.main()

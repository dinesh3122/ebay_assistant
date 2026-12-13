import json
import os
import unittest
from unittest.mock import patch

from ebay_negotiation_agent.auth import EbayApplicationAuth, EbayAuthConfig, EbayAuthError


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


class TokenTransport:
    def __init__(self, payload=None, status=200):
        self.calls = []
        self.payload = payload or {"access_token": "token-1", "expires_in": 120}
        self.status = status

    def __call__(self, request, timeout):
        self.calls.append(request)
        return FakeResponse(self.payload, self.status)


class AuthTests(unittest.TestCase):
    def test_token_is_cached_until_expiry(self):
        now = [100.0]
        transport = TokenTransport()
        auth = EbayApplicationAuth(
            EbayAuthConfig("app", "cert", "sandbox"),
            opener=transport,
            clock=lambda: now[0],
        )

        self.assertEqual(auth.get_application_token(), "token-1")
        self.assertEqual(auth.get_application_token(), "token-1")
        self.assertEqual(len(transport.calls), 1)

        now[0] = 161.0
        self.assertEqual(auth.get_application_token(), "token-1")
        self.assertEqual(len(transport.calls), 2)

    def test_environment_selects_correct_base_url(self):
        self.assertIn("sandbox", EbayAuthConfig("a", "c", "sandbox").base_url)
        self.assertEqual(EbayAuthConfig("a", "c", "production").base_url, "https://api.ebay.com")

    def test_missing_credentials_are_safe(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(EbayAuthError, "not configured"):
                EbayAuthConfig.from_env()

    def test_invalid_environment_is_rejected(self):
        with patch.dict(
            os.environ,
            {"EBAY_APP_ID": "app", "EBAY_CERT_ID": "cert", "EBAY_ENVIRONMENT": "staging"},
            clear=True,
        ):
            with self.assertRaisesRegex(EbayAuthError, "sandbox or production"):
                EbayAuthConfig.from_env()

    def test_malformed_token_response_does_not_expose_response(self):
        transport = TokenTransport(payload={"error": "invalid_client", "client_secret": "do-not-leak"})
        auth = EbayApplicationAuth(EbayAuthConfig("app", "cert"), opener=transport)

        with self.assertRaisesRegex(EbayAuthError, "rejected application authorization") as error:
            auth.get_application_token()
        self.assertNotIn("do-not-leak", str(error.exception))


if __name__ == "__main__":
    unittest.main()

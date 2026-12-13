"""eBay application-token authorization for Phase 0A."""

from __future__ import annotations

import base64
import json
import os
import ssl
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.request import Request, urlopen

import certifi


class EbayAuthError(RuntimeError):
    """Safe, user-facing authorization failure without credential details."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class EbayAuthConfig:
    app_id: str
    cert_id: str
    environment: str = "sandbox"

    @property
    def base_url(self) -> str:
        return (
            "https://api.sandbox.ebay.com"
            if self.environment == "sandbox"
            else "https://api.ebay.com"
        )

    @classmethod
    def from_env(cls) -> "EbayAuthConfig":
        app_id = os.getenv("EBAY_APP_ID", "")
        cert_id = os.getenv("EBAY_CERT_ID", "")
        environment = os.getenv("EBAY_ENVIRONMENT", "sandbox").strip().lower()
        if not app_id or not cert_id:
            raise EbayAuthError("MISSING_CREDENTIALS", "eBay application credentials are not configured")
        if environment not in {"sandbox", "production"}:
            raise EbayAuthError("INVALID_ENVIRONMENT", "eBay environment must be sandbox or production")
        return cls(app_id=app_id, cert_id=cert_id, environment=environment)


class EbayApplicationAuth:
    """Client-credentials auth with an in-memory token cache."""

    def __init__(
        self,
        config: EbayAuthConfig,
        *,
        opener: Callable[..., Any] = urlopen,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self._opener = opener
        self._clock = clock
        self._token: str | None = None
        self._expires_at = 0.0

    def get_application_token(self) -> str:
        if self._token and self._clock() < self._expires_at:
            return self._token

        credentials = base64.b64encode(
            f"{self.config.app_id}:{self.config.cert_id}".encode()
        ).decode()
        request = Request(
            f"{self.config.base_url}/identity/v1/oauth2/token",
            data=b"grant_type=client_credentials&scope=https%3A%2F%2Fapi.ebay.com%2Foauth%2Fapi_scope",
            headers={
                "Authorization": f"Basic {credentials}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with self._open(request) as response:
                status = getattr(response, "status", 200)
                payload = json.loads(response.read())
        except Exception as exc:
            raise EbayAuthError("AUTH_REQUEST_FAILED", "Unable to reach eBay authorization") from exc

        token = payload.get("access_token") if isinstance(payload, dict) else None
        if status >= 400 or not token:
            raise EbayAuthError("AUTH_REJECTED", "eBay rejected application authorization")

        expires_in = payload.get("expires_in", 7200)
        try:
            lifetime = max(1, int(expires_in) - 60)
        except (TypeError, ValueError):
            raise EbayAuthError("AUTH_INVALID_RESPONSE", "eBay returned an invalid token lifetime")
        self._token = str(token)
        self._expires_at = self._clock() + lifetime
        return self._token

    def _open(self, request: Request) -> Any:
        kwargs: dict[str, Any] = {"timeout": 20}
        if self._opener is urlopen:
            kwargs["context"] = ssl.create_default_context(cafile=certifi.where())
        return self._opener(request, **kwargs)

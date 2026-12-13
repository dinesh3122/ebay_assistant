"""Direct eBay Browse API adapter for active market listings."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from ..auth.auth import EbayApplicationAuth, EbayAuthConfig
from ..shared.models import Listing
from .models import DEFAULT_CLOTHING_CATEGORY_ID


class EbayApiError(RuntimeError):
    """An eBay request failed or returned an unusable response."""


@dataclass(frozen=True)
class MarketData:
    listings: list[Listing]
    source: str
    fallback_reason: str | None = None


class EbayClient:
    """Minimal client for active eBay listing search."""

    def __init__(
        self,
        app_id: str,
        cert_id: str,
        *,
        production: bool = True,
        opener: Callable[..., Any] = urlopen,
        clock: Callable[[], float] = time.time,
        auth: EbayApplicationAuth | None = None,
    ) -> None:
        if not app_id or not cert_id:
            raise ValueError("app_id and cert_id are required")
        environment = "production" if production else "sandbox"
        self.auth = auth or EbayApplicationAuth(
            EbayAuthConfig(app_id, cert_id, environment), opener=opener, clock=clock
        )
        self.base_url = self.auth.config.base_url
        self._opener = opener
        self._clock = clock

    @classmethod
    def from_env(cls, *, opener: Callable[..., Any] = urlopen, clock: Callable[[], float] = time.time) -> "EbayClient":
        config = EbayAuthConfig.from_env()
        return cls(
            config.app_id,
            config.cert_id,
            production=config.environment == "production",
            opener=opener,
            clock=clock,
        )

    def search_market_data(
        self, query: str, category_id: str = DEFAULT_CLOTHING_CATEGORY_ID, *, limit: int = 50
    ) -> MarketData:
        """Return active Browse listings used by the current product path."""

        return MarketData(
            listings=self.search_active(query, category_id, limit=limit),
            source="active_listings",
        )

    def search_active(
        self, query: str, category_id: str = DEFAULT_CLOTHING_CATEGORY_ID, *, limit: int = 50
    ) -> list[Listing]:
        params = {
            "q": query,
            "filter": "buyingOptions:{FIXED_PRICE|BEST_OFFER}",
            "limit": str(limit),
        }
        if category_id:
            params["category_ids"] = category_id
        payload = self._get(
            "/buy/browse/v1/item_summary/search",
            params,
        )
        return self._parse_listings(payload)

    def search_text_summaries(
        self,
        query: str,
        category_id: str = DEFAULT_CLOTHING_CATEGORY_ID,
        *,
        postal_code: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        params = {
            "q": query,
            "filter": "buyingOptions:{FIXED_PRICE|BEST_OFFER}",
            "limit": str(limit),
        }
        if category_id:
            params["category_ids"] = category_id
        payload = self._get_json(
            "/buy/browse/v1/item_summary/search",
            params,
            postal_code=postal_code,
        )
        return list(payload.get("itemSummaries", []))

    def search_image_summaries(
        self,
        image_base64: str,
        category_id: str = DEFAULT_CLOTHING_CATEGORY_ID,
        *,
        postal_code: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        params = {"limit": str(limit)}
        if category_id:
            params["category_ids"] = category_id
        payload = self._post_json(
            "/buy/browse/v1/item_summary/search_by_image",
            params,
            {"image": image_base64},
            postal_code=postal_code,
        )
        return list(payload.get("itemSummaries", []))

    def get_item(self, item_id: str, *, postal_code: str) -> dict[str, Any]:
        return self._get_json(
            f"/buy/browse/v1/item/{quote(item_id, safe='')}",
            {},
            postal_code=postal_code,
        )

    def _get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        return self._get_json(path, params)

    def _get_json(
        self, path: str, params: dict[str, str], *, postal_code: str | None = None
    ) -> dict[str, Any]:
        query = urlencode(params)
        return self._request_json(path, f"?{query}" if query else "", None, postal_code=postal_code, method="GET")

    def _post_json(
        self,
        path: str,
        params: dict[str, str],
        body: dict[str, Any],
        *,
        postal_code: str | None = None,
    ) -> dict[str, Any]:
        query = urlencode(params)
        return self._request_json(
            path,
            f"?{query}" if query else "",
            json.dumps(body).encode(),
            postal_code=postal_code,
            method="POST",
        )

    def _request_json(
        self,
        path: str,
        query: str,
        body: bytes | None,
        *,
        postal_code: str | None,
        method: str,
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.auth.get_application_token()}",
            "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
            "Accept": "application/json",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        if postal_code:
            headers["X-EBAY-C-ENDUSERCTX"] = f"contextualLocation=country%3DUS%2Czip%3D{quote(postal_code)}"
        request = Request(f"{self.base_url}{path}{query}", headers=headers, data=body, method=method)
        try:
            with self._open(request) as response:
                status = getattr(response, "status", 200)
                body = response.read()
            if status >= 400:
                raise EbayApiError(f"eBay request {path} returned HTTP {status}: {body[:200]!r}")
            return json.loads(body)
        except EbayApiError:
            raise
        except Exception as exc:
            raise EbayApiError(f"eBay request failed: {exc}") from exc

    def _open(self, request: Request) -> Any:
        kwargs: dict[str, Any] = {"timeout": 20}
        if self._opener is urlopen:
            import certifi
            import ssl
            kwargs["context"] = ssl.create_default_context(cafile=certifi.where())
        return self._opener(request, **kwargs)

    @staticmethod
    def _parse_listings(payload: dict[str, Any]) -> list[Listing]:
        raw_items = payload.get("itemSales") or payload.get("itemSummaries") or []
        listings: list[Listing] = []
        for item in raw_items:
            price = item.get("price") or {}
            shipping = item.get("shippingOptions", [{}])[0].get("shippingCost") or {}
            listings.append(
                Listing(
                    item_id=str(item.get("itemId", "")),
                    title=item.get("title", ""),
                    price=float(price.get("value", 0)),
                    shipping=float(shipping.get("value", 0)),
                    condition=item.get("condition", "UNKNOWN"),
                    description=item.get("shortDescription", ""),
                    item_url=item.get("itemWebUrl"),
                )
            )
        return listings

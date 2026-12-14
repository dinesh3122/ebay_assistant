"""Direct eBay Browse API adapter for active market listings."""

from __future__ import annotations

import email.utils
import json
from datetime import datetime, timezone
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote, urlencode
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..auth.auth import EbayApplicationAuth, EbayAuthConfig
from ..shared.models import Listing
from .models import DEFAULT_CLOTHING_CATEGORY_ID


class EbayApiError(RuntimeError):
    """An eBay request failed or returned an unusable response."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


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
        sleeper: Callable[[float], None] = time.sleep,
        max_retries: int = 3,
        retry_backoff_seconds: float = 0.5,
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
        self._sleeper = sleeper
        self.max_retries = max(0, max_retries)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)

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
        }
        if category_id:
            params["category_ids"] = category_id
        items = self._search_pages("/buy/browse/v1/item_summary/search", params, limit)
        return self._parse_listings({"itemSummaries": items})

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
        }
        if category_id:
            params["category_ids"] = category_id
        return self._search_pages(
            "/buy/browse/v1/item_summary/search", params, limit, postal_code=postal_code
        )

    def search_image_summaries(
        self,
        image_base64: str,
        category_id: str = DEFAULT_CLOTHING_CATEGORY_ID,
        *,
        postal_code: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {}
        if category_id:
            params["category_ids"] = category_id
        return self._search_pages(
            "/buy/browse/v1/item_summary/search_by_image",
            params,
            limit,
            postal_code=postal_code,
            body={"image": image_base64},
        )

    def _search_pages(
        self,
        path: str,
        params: dict[str, str],
        target_count: int,
        *,
        postal_code: str | None = None,
        body: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if not 1 <= target_count <= 200:
            raise ValueError("search limit must be between 1 and 200")
        page_size = min(50, target_count)
        offset = 0
        collected: dict[str, dict[str, Any]] = {}
        while len(collected) < target_count and offset <= 9999:
            page_params = {**params, "limit": str(page_size), "offset": str(offset)}
            payload = (
                self._post_json(path, page_params, body, postal_code=postal_code)
                if body is not None
                else self._get_json(path, page_params, postal_code=postal_code)
            )
            page = payload.get("itemSummaries", [])
            if not isinstance(page, list):
                raise EbayApiError("eBay search returned an invalid itemSummaries field")
            for item in page:
                if not isinstance(item, dict) or not item.get("itemId"):
                    continue
                collected.setdefault(str(item["itemId"]), item)
            total = payload.get("total")
            try:
                total_count = int(total) if total is not None else None
            except (TypeError, ValueError):
                total_count = None
            next_offset = offset + page_size
            if len(page) < page_size or (total_count is not None and next_offset >= total_count):
                break
            offset = next_offset
        return list(collected.values())[:target_count]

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
        url = f"{self.base_url}{path}{query}"
        for attempt in range(self.max_retries + 1):
            request = Request(url, headers=headers, data=body, method=method)
            try:
                with self._open(request) as response:
                    status = getattr(response, "status", 200)
                    response_body = response.read()
                    response_headers = getattr(response, "headers", {})
            except HTTPError as exc:
                status = exc.code
                response_body = exc.read(200)
                response_headers = exc.headers or {}
            except (URLError, TimeoutError, OSError) as exc:
                if attempt < self.max_retries:
                    self._sleeper(self.retry_backoff_seconds * (2 ** attempt))
                    continue
                raise EbayApiError("eBay request failed after retrying a network error") from exc
            except Exception as exc:
                raise EbayApiError("eBay request failed due to an unexpected transport error") from exc

            if status in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                delay = self._retry_after_seconds(response_headers, attempt)
                self._sleeper(delay)
                continue
            if status >= 400:
                raise EbayApiError(f"eBay request {path} returned HTTP {status}", status_code=status)
            try:
                return json.loads(response_body)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise EbayApiError("eBay returned an invalid JSON response") from exc
        raise EbayApiError("eBay request failed after retrying transient errors")

    def _retry_after_seconds(self, headers: Any, attempt: int) -> float:
        retry_after = headers.get("Retry-After") if hasattr(headers, "get") else None
        if retry_after:
            try:
                return min(30.0, max(0.0, float(retry_after)))
            except (TypeError, ValueError):
                try:
                    retry_at = email.utils.parsedate_to_datetime(str(retry_after))
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    return min(30.0, max(0.0, retry_at.timestamp() - self._clock()))
                except (TypeError, ValueError, OverflowError):
                    pass
        return min(30.0, self.retry_backoff_seconds * (2 ** attempt))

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

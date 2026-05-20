"""Google Custom Search Engine provider — 100 free queries/day, perpetual."""

from __future__ import annotations

import logging

import httpx

from price_crawler.core.constants import TIMEOUTS
from price_crawler.search.base import QuotaExhaustedError, SearchProvider
from price_crawler.search.google_playwright import build_query, parse_google_api_items

logger = logging.getLogger(__name__)


class GoogleCSEProvider(SearchProvider):
    """Wraps the existing Google CSE logic behind the SearchProvider interface."""

    def __init__(self, api_key: str | None, cse_cx: str | None) -> None:
        self._api_key = api_key
        self._cse_cx = cse_cx
        self._quota_hit = False

    @property
    def name(self) -> str:
        return "Google CSE"

    def is_available(self) -> bool:
        return bool(self._api_key and self._cse_cx) and not self._quota_hit

    async def search(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        query = build_query(keyword, domain)
        params = {
            "key": self._api_key,
            "cx": self._cse_cx,
            "q": query,
            "num": min(limit, 10),
            "hl": "vi",
            "gl": "vn",
        }
        logger.info("Google CSE query=%s limit=%s", query, limit)

        async with httpx.AsyncClient(timeout=TIMEOUTS.http_client_s) as client:
            resp = await client.get(
                "https://www.googleapis.com/customsearch/v1",
                params=params,
            )

        if resp.status_code == 429:
            self._quota_hit = True
            raise QuotaExhaustedError("Google CSE daily quota (100) reached")
        if resp.status_code == 403:
            error_body = resp.text.lower()
            if "quota" in error_body or "limit" in error_body or "rate" in error_body:
                self._quota_hit = True
                raise QuotaExhaustedError(f"Google CSE quota error: {resp.status_code}")
        resp.raise_for_status()

        urls = parse_google_api_items(resp.json(), domain=domain, limit=limit)
        logger.info("Google CSE returned %d URLs", len(urls))
        return urls

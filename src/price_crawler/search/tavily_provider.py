"""Tavily search provider — 1 000 free credits/month/key, multi-key rotation."""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlparse

import httpx

from price_crawler.search.base import QuotaExhaustedError, SearchProvider

logger = logging.getLogger(__name__)

TAVILY_API_URL = "https://api.tavily.com/search"
_QUOTA_STATUS_CODES = frozenset({401, 403, 429})

# Domains that are blogs/forums/media — not e-commerce product pages.
_EXCLUDED_DOMAINS = frozenset({
    "tinhte.vn",
    "vnreview.vn",
    "genk.vn",
    "fptshop.com.vn",   # often returns blog articles, not products
    "youtube.com",
    "reddit.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "wikipedia.org",
    "quora.com",
    "24h.com.vn",
    "vnexpress.net",
    "dantri.com.vn",
    "kenh14.vn",
    "voz.vn",
})


def _is_product_url(url: str) -> bool:
    """Filter out blog/review/social URLs — keep only likely product pages."""
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return False
    host = host.lower().removeprefix("www.")
    if host in _EXCLUDED_DOMAINS:
        return False
    # Shopee product URLs must contain "/product/" or item pattern "i.xxx.yyy"
    if "shopee.vn" in host:
        path = urlparse(url).path
        if ".i." not in url and "/product/" not in path:
            return False
    return True


class TavilyProvider(SearchProvider):
    """Rotates through multiple Tavily API keys.

    When a key returns 401/403/429 it is marked as exhausted and the
    next key is tried automatically.  When *all* keys are exhausted,
    ``QuotaExhaustedError`` is raised so the chain falls through.
    """

    def __init__(self, api_keys: list[str]) -> None:
        self._keys = [k.strip() for k in api_keys if k.strip()]
        self._exhausted: set[int] = set()
        self._current = 0
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # SearchProvider interface
    # ------------------------------------------------------------------

    @property
    def name(self) -> str:
        avail = len(self._keys) - len(self._exhausted)
        return f"Tavily ({avail}/{len(self._keys)} keys)"

    def is_available(self) -> bool:
        return bool(self._keys) and len(self._exhausted) < len(self._keys)

    async def search(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        async with self._lock:
            return await self._search_with_rotation(keyword, domain=domain, limit=limit)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _next_key(self) -> str | None:
        """Return the next non-exhausted key, or None."""
        for _ in range(len(self._keys)):
            if self._current not in self._exhausted:
                return self._keys[self._current]
            self._current = (self._current + 1) % len(self._keys)
        return None

    def _mark_current_exhausted(self) -> None:
        idx = self._current
        self._exhausted.add(idx)
        self._current = (self._current + 1) % len(self._keys)
        remaining = len(self._keys) - len(self._exhausted)
        logger.warning(
            "Tavily key #%d exhausted. %d/%d keys remaining.",
            idx,
            remaining,
            len(self._keys),
        )

    async def _search_with_rotation(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        """Try keys one-by-one until one succeeds or all are exhausted."""
        while True:
            key = self._next_key()
            if key is None:
                raise QuotaExhaustedError("All Tavily API keys exhausted")

            # Search in both Vietnamese and English for broader coverage
            body: dict = {
                "api_key": key,
                "query": f'"{keyword}" mua giá bán price buy',
                "search_depth": "basic",
                "max_results": min(limit + 5, 15),  # over-fetch to compensate for filtering
            }
            if domain:
                body["include_domains"] = [domain]

            try:
                async with httpx.AsyncClient(timeout=20) as client:
                    resp = await client.post(TAVILY_API_URL, json=body)

                if resp.status_code in _QUOTA_STATUS_CODES:
                    logger.warning(
                        "Tavily key #%d → HTTP %d, rotating key",
                        self._current,
                        resp.status_code,
                    )
                    self._mark_current_exhausted()
                    continue

                resp.raise_for_status()
                data = resp.json()

                urls: list[str] = []
                for result in data.get("results", []):
                    url = result.get("url", "")
                    if not url.startswith(("http://", "https://")):
                        continue
                    if not _is_product_url(url):
                        logger.debug("Filtered non-product URL: %s", url)
                        continue
                    urls.append(url)
                    if len(urls) >= limit:
                        break

                # Round-robin to next key for even distribution
                self._current = (self._current + 1) % len(self._keys)
                logger.info("Tavily returned %d URLs for '%s'", len(urls), keyword)
                return urls

            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in _QUOTA_STATUS_CODES:
                    self._mark_current_exhausted()
                    continue
                raise

    # ------------------------------------------------------------------
    # Credit usage check
    # ------------------------------------------------------------------

    async def check_credits(self) -> list[dict]:
        """Check remaining credits for all API keys.

        Returns a list of dicts:
            [{"key_index": 0, "key_hint": "tvly-...abc",
              "used": 120, "limit": 1000, "remaining": 880}, ...]
        """
        results = []
        async with httpx.AsyncClient(timeout=15) as client:
            for idx, key in enumerate(self._keys):
                hint = key[:8] + "..." + key[-3:] if len(key) > 12 else key
                try:
                    resp = await client.get(
                        "https://api.tavily.com/usage",
                        headers={"Authorization": f"Bearer {key}"},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        used = data.get("total_credits_used", data.get("used", 0))
                        limit = data.get("total_credits_limit", data.get("limit", 1000))
                        remaining = limit - used
                        exhausted = idx in self._exhausted
                        results.append({
                            "key_index": idx,
                            "key_hint": hint,
                            "used": used,
                            "limit": limit,
                            "remaining": remaining,
                            "exhausted_in_session": exhausted,
                        })
                        logger.info(
                            "Tavily key #%d (%s): %d/%d used, %d remaining%s",
                            idx, hint, used, limit, remaining,
                            " [EXHAUSTED this session]" if exhausted else "",
                        )
                    else:
                        results.append({
                            "key_index": idx,
                            "key_hint": hint,
                            "error": f"HTTP {resp.status_code}",
                        })
                except Exception as exc:
                    results.append({
                        "key_index": idx,
                        "key_hint": hint,
                        "error": str(exc),
                    })
        return results


async def check_tavily_credits(api_keys: list[str]) -> list[dict]:
    """Standalone helper — check credits without building a full provider."""
    provider = TavilyProvider(api_keys)
    return await provider.check_credits()


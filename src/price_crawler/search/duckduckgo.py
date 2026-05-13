"""DuckDuckGo search provider — unlimited, no API key, always-on backup."""

from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import urlparse

from price_crawler.search.base import SearchProvider

logger = logging.getLogger(__name__)

# Delay between consecutive DDG queries to avoid rate-limiting.
_INTER_QUERY_DELAY = 3.5

# Domains that are blogs/forums/media — not e-commerce product pages.
_EXCLUDED_DOMAINS = frozenset({
    "tinhte.vn",
    "vnreview.vn",
    "genk.vn",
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
    """Filter out blog/review/social URLs."""
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return False
    return host.lower().removeprefix("www.") not in _EXCLUDED_DOMAINS


class DuckDuckGoProvider(SearchProvider):
    """Free, unlimited DuckDuckGo search via the ``duckduckgo_search`` library.

    This provider never raises ``QuotaExhaustedError`` — it retries with
    exponential back-off on rate-limit and acts as the final safety net
    in the chain.
    """

    def __init__(self) -> None:
        self._ok = True
        try:
            from duckduckgo_search import DDGS  # noqa: F401
        except ImportError:
            logger.warning("duckduckgo_search is not installed — provider disabled")
            self._ok = False

    @property
    def name(self) -> str:
        return "DuckDuckGo"

    def is_available(self) -> bool:
        return self._ok

    async def search(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        # Bilingual query: Vietnamese + English for broader coverage
        query = f'"{keyword}" mua giá price buy'
        if domain:
            query += f" site:{domain}"

        raw_urls = await asyncio.to_thread(self._blocking_search, query, limit + 5)
        # Filter out non-product URLs
        urls = [u for u in raw_urls if _is_product_url(u)][:limit]
        # Throttle to stay under rate-limit radar
        await asyncio.sleep(_INTER_QUERY_DELAY)
        logger.info("DuckDuckGo returned %d URLs for '%s'", len(urls), keyword)
        return urls

    # ------------------------------------------------------------------

    @staticmethod
    def _blocking_search(query: str, limit: int) -> list[str]:
        from duckduckgo_search import DDGS

        max_attempts = 3
        backoff = 4.0

        for attempt in range(1, max_attempts + 1):
            try:
                with DDGS() as ddgs:
                    results = ddgs.text(
                        query,
                        region="vn-vi",
                        max_results=min(limit, 15),
                    )
                return [r["href"] for r in results if r.get("href")]

            except Exception as exc:
                is_ratelimit = "ratelimit" in type(exc).__name__.lower()
                if is_ratelimit and attempt < max_attempts:
                    wait = backoff * attempt
                    logger.warning(
                        "DuckDuckGo rate-limited (attempt %d/%d), waiting %.1fs",
                        attempt,
                        max_attempts,
                        wait,
                    )
                    time.sleep(wait)
                    continue
                if is_ratelimit:
                    logger.error("DuckDuckGo rate-limited after %d attempts", max_attempts)
                    return []
                logger.exception("DuckDuckGo unexpected error")
                return []
        return []

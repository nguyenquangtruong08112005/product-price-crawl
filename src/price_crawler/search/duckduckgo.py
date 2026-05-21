"""DuckDuckGo search provider — unlimited, no API key, always-on backup."""

from __future__ import annotations

import asyncio
import logging
import time

from price_crawler.search.base import SearchProvider
from price_crawler.search.domain_filter import is_product_url as _is_product_url

logger = logging.getLogger(__name__)

# Delay between consecutive DDG queries to avoid rate-limiting.
_INTER_QUERY_DELAY = 3.5


class DuckDuckGoProvider(SearchProvider):
    """Free, unlimited DuckDuckGo search via the ``ddgs`` library.

    This provider never raises ``QuotaExhaustedError`` — it retries with
    exponential back-off on rate-limit and acts as the final safety net
    in the chain.
    """

    def __init__(self) -> None:
        self._ok = True
        try:
            from ddgs import DDGS  # noqa: F401
        except ImportError:
            logger.warning("ddgs is not installed — provider disabled")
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
        query = f'{keyword} giá'
        if domain:
            query += f" site:{domain}"

        # Request more results to account for filtering drops
        raw_urls = await asyncio.to_thread(self._blocking_search, query, limit * 2)
        # Filter out non-product URLs
        urls = [u for u in raw_urls if _is_product_url(u)][:limit]
        # Throttle to stay under rate-limit radar
        await asyncio.sleep(_INTER_QUERY_DELAY)
        logger.info("DuckDuckGo returned %d URLs for '%s'", len(urls), keyword)
        return urls

    # ------------------------------------------------------------------

    @staticmethod
    def _blocking_search(query: str, limit: int) -> list[str]:
        from ddgs import DDGS

        max_attempts = 3
        backoff = 4.0

        for attempt in range(1, max_attempts + 1):
            try:
                with DDGS() as ddgs:
                    results = ddgs.text(
                        query,
                        region="vn-vi",
                        max_results=min(limit, 30),
                    )

                # Check for prices in DDG snippets
                try:
                    from price_crawler.search.base import SerpPriceRegistry
                    from price_crawler.search.cloak_google import _extract_price_from_snippet
                    for r in results:
                        url = r.get("href")
                        if not url:
                            continue
                        body = r.get("body", "")
                        title = r.get("title", "")
                        combined = f"{title} | {body}"
                        price = _extract_price_from_snippet(combined)
                        if price:
                            SerpPriceRegistry.set(url, price, f"DuckDuckGo SERP: {price} ₫")
                            logger.info(
                                "DuckDuckGo: extracted price %s from snippet for %s",
                                price,
                                url,
                            )
                except Exception:
                    logger.debug(
                        "Failed to extract price from DDG result",
                        exc_info=True,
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

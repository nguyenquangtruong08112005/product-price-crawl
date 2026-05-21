"""CloakBrowser-based page fetcher for extraction.

When httpx fails (Cloudflare, JS-rendered pages), this module uses
CloakBrowser stealth Chromium to fetch the fully-rendered HTML,
then passes it through the extraction pipeline.

Reuses a single browser instance across calls for efficiency.
Supports domain sessions for page reuse across multiple keywords.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Any

from price_crawler.core.constants import (
    BLOCKED_RESOURCE_TYPES,
    BROWSER,
    MAX_PAGES_PER_BROWSER,
    SOFT_404_PHRASES,
    TIMEOUTS,
)
from price_crawler.extractors.debug_dump import dump_html
from price_crawler.extractors.pipeline import extract_price_from_html

logger = logging.getLogger(__name__)


# HTTP status codes indicating the page does not exist.
_ERROR_STATUS_CODES = range(400, 600)


def _is_error_page(html: str) -> bool:
    """Detect soft-404 pages that return HTTP 200 but show error content."""
    lower = html[:5000].lower()
    # Check <title> tag first (most reliable)
    if "<title>" in lower:
        title_start = lower.index("<title>") + 7
        title_end = lower.find("</title>", title_start)
        if title_end > title_start:
            title = lower[title_start:title_end].strip()
            if "404" in title or "not found" in title or "không tìm thấy" in title:
                return True
    # Check body text patterns
    hits = sum(1 for p in SOFT_404_PHRASES if p in lower)
    return hits >= 1


class DomainPage:
    """A reusable browser page for sequential navigation within a domain.

    Instead of opening/closing a new tab for every keyword, this keeps
    one tab alive and navigates it to different URLs. Benefits:
    - Cookies persist across searches (lower bot-detection risk)
    - No tab open/close overhead per keyword
    - Behaves like a real user browsing a site
    """

    def __init__(self, page) -> None:
        self._page = page
        self._nav_count = 0

    @property
    def nav_count(self) -> int:
        return self._nav_count

    @property
    def page(self):
        """Expose the underlying Playwright page for domain discovery helpers."""
        return self._page

    async def fetch_listing_html(self, url: str) -> str | None:
        """Navigate to search/listing URL and return rendered HTML.

        Includes SPA wait + scroll to trigger lazy-loaded product cards.
        """
        try:
            logger.info("DomainPage: fetching listing %s", url)
            response = await self._page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=TIMEOUTS.navigation_ms,
            )

            # Check HTTP status — abort on 4xx/5xx
            if response and response.status in _ERROR_STATUS_CODES:
                logger.info(
                    "DomainPage: HTTP %d for %s — skipping",
                    response.status,
                    url,
                )
                self._nav_count += 1
                return None

            # Wait for SPA search results to render (React/Vue/Angular)
            await self._page.wait_for_timeout(TIMEOUTS.spa_render_wait_ms)
            # Scroll down to trigger lazy-loaded product cards
            await self._page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
            await self._page.wait_for_timeout(TIMEOUTS.scroll_wait_ms)

            html = await self._page.content()
            self._nav_count += 1

            # Check for challenge page
            lower = html[:3000].lower()
            if "just a moment" in lower or "cf_chl_opt" in lower:
                logger.info("DomainPage: blocked at %s", url)
                return None

            # Check for soft-404 (server returns 200 but page is error)
            if _is_error_page(html):
                logger.info("DomainPage: soft-404 detected at %s", url)
                return None

            return html

        except Exception:
            logger.exception("DomainPage: listing fetch failed for %s", url)
            return None

    async def extract_price(
        self, url: str, keyword: str = "", metadata: dict[str, Any] | None = None
    ) -> str | None:
        """Navigate to product URL and extract price.

        Lighter wait than listing pages since product pages are
        simpler and don't need scroll-triggered lazy loading.
        """
        try:
            logger.info("DomainPage: extracting price from %s", url)
            response = await self._page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=TIMEOUTS.navigation_ms,
            )

            # Check HTTP status — abort on 4xx/5xx
            if response and response.status in _ERROR_STATUS_CODES:
                logger.info(
                    "DomainPage: HTTP %d for %s — skipping",
                    response.status,
                    url,
                )
                self._nav_count += 1
                return None

            await self._page.wait_for_timeout(TIMEOUTS.post_nav_wait_ms)

            html = await self._page.content()
            self._nav_count += 1

            # Check for challenge page
            lower = html[:3000].lower()
            if "just a moment" in lower or "cf_chl_opt" in lower:
                logger.info("DomainPage: blocked at %s", url)
                dump_html(url, html, reason="domain_page_blocked")
                return None

            # Check for soft-404
            if _is_error_page(html):
                logger.info("DomainPage: soft-404 at %s", url)
                return None

            price = extract_price_from_html(html, url=url, keyword=keyword, metadata=metadata)
            if price:
                logger.info("DomainPage: price=%s url=%s", price, url)
            else:
                dump_html(url, html, reason="domain_page_no_price")
            return price

        except Exception:
            logger.exception("DomainPage: price extraction failed for %s", url)
            return None


class CloakExtractor:
    """Fetch + extract prices using CloakBrowser stealth browser."""

    def __init__(self) -> None:
        self._browser = None
        self._context = None
        self._page_count = 0
        self._lock = asyncio.Lock()
        self._available = True

        try:
            import cloakbrowser  # noqa: F401
        except ImportError:
            logger.warning("cloakbrowser not installed — CloakExtractor disabled")
            self._available = False

    @property
    def available(self) -> bool:
        return self._available

    # ------------------------------------------------------------------
    # Domain session (page reuse for batch processing)
    # ------------------------------------------------------------------

    @asynccontextmanager
    async def domain_session(self):
        """Context manager that provides a reusable DomainPage.

        Usage::

            async with cloak.domain_session() as session:
                # session is a DomainPage (or None if cloak unavailable)
                for keyword in keywords:
                    html = await session.fetch_listing_html(search_url)
                    price = await session.extract_price(product_url)

        The same browser tab is reused for all navigations within the
        session. The tab is closed when the context manager exits.
        """
        if not self._available:
            yield None
            return

        # Briefly acquire lock to ensure browser is ready
        async with self._lock:
            await self._ensure_browser()

        assert self._context is not None
        page = await self._context.new_page()
        session = DomainPage(page)
        try:
            yield session
        finally:
            self._page_count += session.nav_count
            try:
                await page.close()
            except Exception:
                pass
            logger.info(
                "DomainPage session closed. navigations=%d total_pages=%d",
                session.nav_count,
                self._page_count,
            )

    # ------------------------------------------------------------------
    # Single-shot methods (kept for backward compatibility / fallback)
    # ------------------------------------------------------------------

    async def extract_price(
        self,
        url: str,
        timeout_s: float | None = None,
        keyword: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> str | None:
        """Fetch URL with stealth browser and extract price.

        Returns price string or None on failure.
        """
        if not self._available:
            return None

        async with self._lock:
            return await self._do_extract(
                url, timeout_s=timeout_s, keyword=keyword, metadata=metadata
            )

    async def fetch_html(self, url: str) -> str | None:
        """Fetch URL with stealth browser and return rendered HTML.

        Unlike ``extract_price``, this does NOT run the extraction
        pipeline — it simply returns the raw rendered HTML for external
        processing (e.g. listing page parsing).
        """
        if not self._available:
            return None

        async with self._lock:
            return await self._do_fetch(url)

    # ------------------------------------------------------------------
    # Browser lifecycle
    # ------------------------------------------------------------------

    async def _ensure_browser(self) -> None:
        """Launch or recycle browser."""
        if self._browser and self._page_count < MAX_PAGES_PER_BROWSER:
            return

        await self._close()

        from cloakbrowser import launch_async

        headless_env = os.getenv("PRICE_CRAWLER_HEADLESS", "true")
        headless = headless_env.lower() in ("true", "1", "yes")

        self._browser = await launch_async(
            headless=headless,
            locale=BROWSER.locale,
            timezone=BROWSER.timezone,
            humanize=False,  # Speed over stealth for extraction
        )
        self._context = await self._browser.new_context(
            viewport={"width": BROWSER.viewport_width, "height": BROWSER.viewport_height},
            locale=BROWSER.locale,
        )
        # Block heavy resources to speed up loading
        await self._context.route(
            "**/*",
            lambda route: (
                route.abort()
                if route.request.resource_type in BLOCKED_RESOURCE_TYPES
                else route.continue_()
            ),
        )
        self._page_count = 0
        logger.info("CloakExtractor: browser launched (headless=%s)", headless)

    async def _close(self) -> None:
        """Safely close browser."""
        for obj in (self._context, self._browser):
            try:
                if obj:
                    await obj.close()
            except Exception:
                pass
        self._browser = None
        self._context = None

    async def close(self) -> None:
        """Public shutdown method."""
        async with self._lock:
            await self._close()

    # ------------------------------------------------------------------
    # Single-shot internals
    # ------------------------------------------------------------------

    async def _do_extract(
        self,
        url: str,
        timeout_s: float | None = None,
        keyword: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> str | None:
        """Fetch a single URL and extract the price."""
        await self._ensure_browser()
        assert self._context is not None

        nav_timeout = int(timeout_s * 1000) if timeout_s else TIMEOUTS.navigation_ms
        page = await self._context.new_page()
        try:
            logger.info("CloakExtractor: fetching %s", url)
            response = await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=nav_timeout,
            )

            if response and response.status in _ERROR_STATUS_CODES:
                logger.info(
                    "CloakExtractor: HTTP %d for %s — skipping",
                    response.status,
                    url,
                )
                self._page_count += 1
                return None

            # Brief wait for late JS
            await page.wait_for_timeout(TIMEOUTS.post_nav_wait_ms)

            html = await page.content()
            self._page_count += 1

            # Check for challenge page
            lower = html[:3000].lower()
            if "just a moment" in lower or "cf_chl_opt" in lower:
                logger.info("CloakExtractor: still blocked at %s", url)
                dump_html(url, html, reason="cloak_blocked")
                return None

            if _is_error_page(html):
                logger.info("CloakExtractor: soft-404 at %s", url)
                return None

            # Run extraction pipeline on the rendered HTML
            price = extract_price_from_html(html, url=url, keyword=keyword, metadata=metadata)
            if price:
                logger.info("CloakExtractor: price=%s url=%s", price, url)
            else:
                dump_html(url, html, reason="cloak_no_price")
            return price

        except Exception:
            logger.exception("CloakExtractor: failed for %s", url)
            return None
        finally:
            try:
                await page.close()
            except Exception:
                pass

    async def _do_fetch(self, url: str) -> str | None:
        """Fetch a single URL and return rendered HTML content."""
        await self._ensure_browser()
        assert self._context is not None

        page = await self._context.new_page()
        try:
            logger.info("CloakExtractor: fetching HTML %s", url)
            response = await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=TIMEOUTS.navigation_ms,
            )

            if response and response.status in _ERROR_STATUS_CODES:
                logger.info(
                    "CloakExtractor: HTTP %d for %s — skipping",
                    response.status,
                    url,
                )
                self._page_count += 1
                return None

            # Wait for SPA search results to render (React/Vue/Angular)
            await page.wait_for_timeout(TIMEOUTS.spa_render_wait_ms)
            # Scroll down to trigger lazy-loaded product cards
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
            await page.wait_for_timeout(TIMEOUTS.scroll_wait_ms)

            html = await page.content()
            self._page_count += 1

            # Check for challenge page
            lower = html[:3000].lower()
            if "just a moment" in lower or "cf_chl_opt" in lower:
                logger.info("CloakExtractor: blocked at %s", url)
                return None

            if _is_error_page(html):
                logger.info("CloakExtractor: soft-404 at %s", url)
                return None

            return html

        except Exception:
            logger.exception("CloakExtractor: fetch failed for %s", url)
            return None
        finally:
            try:
                await page.close()
            except Exception:
                pass

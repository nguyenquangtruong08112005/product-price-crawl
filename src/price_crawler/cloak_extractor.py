"""CloakBrowser-based page fetcher for extraction.

When httpx fails (Cloudflare, JS-rendered pages), this module uses
CloakBrowser stealth Chromium to fetch the fully-rendered HTML,
then passes it through the extraction pipeline.

Reuses a single browser instance across calls for efficiency.
"""

from __future__ import annotations

import asyncio
import logging
import os

from price_crawler.debug_dump import dump_html
from price_crawler.extract_pipeline import extract_price_from_html

logger = logging.getLogger(__name__)

# Max pages to process before recycling the browser.
_MAX_PAGES_PER_BROWSER = 50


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

    async def extract_price(self, url: str) -> str | None:
        """Fetch URL with stealth browser and extract price.

        Returns price string or None on failure.
        """
        if not self._available:
            return None

        async with self._lock:
            return await self._do_extract(url)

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

    async def _ensure_browser(self) -> None:
        """Launch or recycle browser."""
        if self._browser and self._page_count < _MAX_PAGES_PER_BROWSER:
            return

        await self._close()

        from cloakbrowser import launch_async

        headless_env = os.getenv("PRICE_CRAWLER_HEADLESS", "true")
        headless = headless_env.lower() in ("true", "1", "yes")

        self._browser = await launch_async(
            headless=headless,
            locale="vi-VN",
            timezone="Asia/Ho_Chi_Minh",
            humanize=False,  # Speed over stealth for extraction
        )
        self._context = await self._browser.new_context(
            viewport={"width": 1366, "height": 768},
            locale="vi-VN",
        )
        # Block heavy resources to speed up loading
        await self._context.route(
            "**/*",
            lambda route: (
                route.abort()
                if route.request.resource_type in ("image", "media", "font")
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

    async def _do_extract(self, url: str) -> str | None:
        """Fetch a single URL and extract the price."""
        await self._ensure_browser()
        assert self._context is not None

        page = await self._context.new_page()
        try:
            logger.info("CloakExtractor: fetching %s", url)
            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=25_000,
            )
            # Brief wait for late JS
            await page.wait_for_timeout(800)

            html = await page.content()
            self._page_count += 1

            # Check for challenge page
            lower = html[:3000].lower()
            if "just a moment" in lower or "cf_chl_opt" in lower:
                logger.info("CloakExtractor: still blocked at %s", url)
                dump_html(url, html, reason="cloak_blocked")
                return None

            # Run extraction pipeline on the rendered HTML
            price = extract_price_from_html(html, url=url)
            if price:
                logger.info(
                    "CloakExtractor: price=%s url=%s", price, url
                )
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
            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=25_000,
            )
            # Wait for SPA search results to render (React/Vue/Angular)
            await page.wait_for_timeout(2000)
            # Scroll down to trigger lazy-loaded product cards
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
            await page.wait_for_timeout(1500)

            html = await page.content()
            self._page_count += 1

            # Check for challenge page
            lower = html[:3000].lower()
            if "just a moment" in lower or "cf_chl_opt" in lower:
                logger.info("CloakExtractor: blocked at %s", url)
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

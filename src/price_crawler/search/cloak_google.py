"""Google SERP scraper using CloakBrowser stealth browser.

Instead of using Google's API (limited quota) or third-party search APIs,
this provider opens Google Search directly in a stealth Chromium browser
(CloakBrowser) that bypasses bot detection.  It parses the SERP HTML to
extract organic result URLs.

Requires:  pip install cloakbrowser
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import time
from urllib.parse import (
    parse_qs,
    quote_plus,
    unquote,
    urlencode,
    urlparse,
    urlunparse,
)

from price_crawler.search.base import SearchProvider

logger = logging.getLogger(__name__)

# Domains that are blogs/forums/social — not product pages.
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

# Delay range between searches (randomized to look human).
_MIN_SEARCH_DELAY = 3.0
_MAX_SEARCH_DELAY = 7.0

# How long to keep one browser instance alive before recycling.
# Lower = less chance of CAPTCHA accumulating.
_MAX_SEARCHES_PER_BROWSER = 15

# Cooldown period (seconds) after hitting CAPTCHA before retrying.
_CAPTCHA_COOLDOWN = 90.0

# How many CAPTCHA hits before giving up entirely for this session.
_MAX_CAPTCHA_STRIKES = 3


def _is_product_url(url: str) -> bool:
    """Filter out blog/review/social URLs."""
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return False
    return host.lower().removeprefix("www.") not in _EXCLUDED_DOMAINS


def _extract_real_url(href: str) -> str | None:
    """Unwrap Google redirect URLs like /url?q=https://example.com&..."""
    if not href:
        return None
    if href.startswith("/url?"):
        parsed = parse_qs(urlparse(href).query)
        actual = parsed.get("q", [None])[0]
        if actual and actual.startswith(("http://", "https://")):
            return _normalize_url(unquote(actual))
        return None
    if href.startswith(("http://", "https://")):
        # Skip google.com internal links
        host = urlparse(href).hostname or ""
        if "google." in host:
            return None
        return _normalize_url(href)
    return None


# Tracking params injected by Google or ad platforms.
_TRACKING_PARAMS = frozenset({
    "srsltid", "ved", "usg", "sa", "ei", "source", "uact",
    "utm_source", "utm_medium", "utm_campaign", "utm_term",
    "utm_content", "gclid", "fbclid", "ref",
})


def _normalize_url(url: str) -> str:
    """Strip tracking params to deduplicate URLs."""
    try:
        parsed = urlparse(url)
        if not parsed.query:
            return url
        params = parse_qs(parsed.query, keep_blank_values=True)
        clean = {
            k: v for k, v in params.items()
            if k.lower() not in _TRACKING_PARAMS
        }
        if clean:
            new_query = urlencode(clean, doseq=True)
        else:
            new_query = ""
        return urlunparse(parsed._replace(query=new_query))
    except Exception:
        return url


class CloakGoogleProvider(SearchProvider):
    """Scrape Google Search results using CloakBrowser stealth Chromium.

    This provider:
    - Launches a single CloakBrowser instance and reuses it across searches
    - Uses human-like behavior (natural mouse/keyboard) to avoid detection
    - Parses Google SERP HTML to extract organic result URLs
    - Automatically recycles the browser after N searches
    - Falls back gracefully if CloakBrowser is not installed
    """

    def __init__(self, *, headless: bool = True) -> None:
        self._headless = headless
        self._browser = None
        self._context = None
        self._search_count = 0
        self._lock = asyncio.Lock()
        self._installed = True
        self._captcha_strikes = 0
        self._cooldown_until = 0.0  # timestamp when cooldown expires

        try:
            import cloakbrowser  # noqa: F401
        except ImportError:
            logger.warning("cloakbrowser not installed — CloakGoogle disabled")
            self._installed = False

    @property
    def name(self) -> str:
        return "CloakGoogle"

    def is_available(self) -> bool:
        if not self._installed:
            return False
        if self._captcha_strikes >= _MAX_CAPTCHA_STRIKES:
            return False
        # If in cooldown, check if it has expired
        if self._cooldown_until > 0 and time.monotonic() < self._cooldown_until:
            return False
        return True

    async def search(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        async with self._lock:
            return await self._do_search(keyword, domain=domain, limit=limit)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def _ensure_browser(self) -> None:
        """Launch or recycle the CloakBrowser instance."""
        if self._browser and self._search_count < _MAX_SEARCHES_PER_BROWSER:
            return

        # Close old browser if exists
        await self._close_browser()

        from cloakbrowser import launch_async

        headless_env = os.getenv("PRICE_CRAWLER_HEADLESS", "true")
        headless = headless_env.lower() in ("true", "1", "yes")

        logger.info("Launching CloakBrowser (headless=%s)", headless)
        self._browser = await launch_async(
            headless=headless,
            locale="vi-VN",
            timezone="Asia/Ho_Chi_Minh",
            humanize=True,
        )
        self._context = await self._browser.new_context(
            viewport={"width": 1366, "height": 768},
            locale="vi-VN",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/145.0.0.0 Safari/537.36"
            ),
        )
        self._search_count = 0
        logger.info("CloakBrowser launched successfully")

    async def _close_browser(self) -> None:
        """Safely close the browser."""
        try:
            if self._context:
                await self._context.close()
        except Exception:
            pass
        try:
            if self._browser:
                await self._browser.close()
        except Exception:
            pass
        self._browser = None
        self._context = None

    async def close(self) -> None:
        """Public method to cleanly shut down."""
        async with self._lock:
            await self._close_browser()

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    async def _do_search(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        """Perform a Google search and parse organic results."""
        await self._ensure_browser()
        assert self._context is not None

        # Build Google search query — keep it simple for broader results
        query = f"{keyword} giá"
        if domain:
            query += f" site:{domain}"

        page = await self._context.new_page()
        try:
            google_url = f"https://www.google.com/search?q={_url_encode(query)}&hl=vi&gl=vn&num=15"
            logger.info("CloakGoogle: searching '%s'", keyword)

            await page.goto(google_url, wait_until="domcontentloaded", timeout=30_000)

            # Wait a moment for any JS to settle
            await page.wait_for_timeout(1500)

            # Check for CAPTCHA / consent page
            content = await page.content()
            lower = content[:3000].lower()
            if "unusual traffic" in lower or "captcha" in lower:
                self._captcha_strikes += 1
                cooldown = _CAPTCHA_COOLDOWN * self._captcha_strikes
                self._cooldown_until = time.monotonic() + cooldown
                logger.warning(
                    "CloakGoogle: CAPTCHA detected (strike %d/%d), "
                    "cooldown %.0fs, recycling browser",
                    self._captcha_strikes,
                    _MAX_CAPTCHA_STRIKES,
                    cooldown,
                )
                # Recycle browser to get fresh fingerprint
                await self._close_browser()
                return []

            # Handle Google consent page if it appears
            try:
                consent_btn = page.locator(
                    'button:has-text("Accept"), '
                    'button:has-text("Đồng ý"), '
                    'button:has-text("I agree")'
                )
                if await consent_btn.count() > 0:
                    await consent_btn.first.click()
                    await page.wait_for_timeout(1000)
            except Exception:
                pass

            # Extract URLs from search results
            urls = await self._parse_serp(page, limit)

            self._search_count += 1
            logger.info(
                "CloakGoogle: %d URLs for '%s' (search #%d)",
                len(urls), keyword, self._search_count,
            )

            # Human-like randomized delay between searches
            delay = random.uniform(_MIN_SEARCH_DELAY, _MAX_SEARCH_DELAY)
            await asyncio.sleep(delay)
            return urls

        except Exception:
            logger.exception("CloakGoogle: search failed for '%s'", keyword)
            return []
        finally:
            try:
                await page.close()
            except Exception:
                pass

    async def _parse_serp(self, page, limit: int) -> list[str]:
        """Parse Google SERP to extract organic result URLs."""
        urls: list[str] = []
        seen_base: set[str] = set()  # dedup by scheme+host+path

        def _add_url(url: str | None) -> bool:
            """Add URL if unique. Returns True if added."""
            if not url or not _is_product_url(url):
                return False
            # Dedup by base (ignore query differences)
            base = urlparse(url)._replace(
                query="", fragment=""
            )
            base_key = urlunparse(base)
            if base_key in seen_base:
                return False
            seen_base.add(base_key)
            urls.append(url)
            return True

        # Method 1: Title links — the main heading <a> in each result
        #   Google wraps the title in <h3> inside <a data-ved>
        title_links = page.locator(
            '#search a[data-ved]:has(h3), '
            '#rso a[data-ved]:has(h3)'
        )
        count = await title_links.count()
        for i in range(count):
            if len(urls) >= limit:
                break
            try:
                href = await title_links.nth(i).get_attribute(
                    "href"
                )
                _add_url(_extract_real_url(href))
            except Exception:
                continue

        # Method 2: Broader — first <a> inside each div.g
        if len(urls) < limit:
            result_divs = page.locator('div.g')
            div_count = await result_divs.count()
            for i in range(div_count):
                if len(urls) >= limit:
                    break
                try:
                    link = result_divs.nth(i).locator(
                        'a[href]'
                    ).first
                    if await link.count():
                        href = await link.get_attribute("href")
                        _add_url(_extract_real_url(href))
                except Exception:
                    continue

        # Method 3: Regex on raw HTML — last resort
        if len(urls) < limit:
            html = await page.content()
            pattern = r'href="(/url\?q=[^"]+)"'
            for match in re.finditer(pattern, html):
                if len(urls) >= limit:
                    break
                _add_url(_extract_real_url(match.group(1)))

        return urls


def _url_encode(text: str) -> str:
    """Simple URL encoding for query string."""
    return quote_plus(text)

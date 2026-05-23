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

from bs4 import BeautifulSoup

from price_crawler.core.constants import (
    BROWSER,
    CAPTCHA_COOLDOWN_S,
    MAX_CAPTCHA_STRIKES,
    MAX_SEARCH_DELAY_S,
    MAX_SEARCHES_PER_BROWSER,
    MIN_SEARCH_DELAY_S,
    TIMEOUTS,
)
from price_crawler.search.base import SearchProvider, SerpPriceRegistry
from price_crawler.search.domain_filter import is_product_url as _is_product_url

logger = logging.getLogger(__name__)
_GOOGLE_SERP_PAGE_SIZE = 10
_DEFAULT_GOOGLE_SERP_PAGES = 1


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
_TRACKING_PARAMS = frozenset(
    {
        "srsltid",
        "ved",
        "usg",
        "sa",
        "ei",
        "source",
        "uact",
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "gclid",
        "fbclid",
        "ref",
    }
)


def _normalize_url(url: str) -> str:
    """Strip tracking params to deduplicate URLs."""
    try:
        parsed = urlparse(url)
        if not parsed.query:
            return url
        params = parse_qs(parsed.query, keep_blank_values=True)
        clean = {k: v for k, v in params.items() if k.lower() not in _TRACKING_PARAMS}
        if clean:
            new_query = urlencode(clean, doseq=True)
        else:
            new_query = ""
        return urlunparse(parsed._replace(query=new_query))
    except Exception:
        return url


def _google_serp_page_count() -> int:
    """Return how many Google result pages CloakGoogle may fetch per keyword.

    Default is one page so open-search prioritizes the real first SERP page:
    top 5 first, then positions 6-10 only when earlier links fail. Larger
    values are an explicit advanced override for internal/debug runs.
    """
    raw = os.getenv("PRICE_CRAWLER_GOOGLE_SERP_PAGES", "").strip()
    if not raw:
        return _DEFAULT_GOOGLE_SERP_PAGES
    try:
        return max(1, min(3, int(raw)))
    except ValueError:
        return _DEFAULT_GOOGLE_SERP_PAGES


def _extract_price_from_snippet(keyword: str, html_content: str) -> str | None:
    """Extract numeric price string from Google result snippet HTML.

    Scans for typical Vietnamese price formats such as 4.089.000 ₫, 3.990.000đ.
    """
    if not html_content:
        return None
    # Normalize HTML entities and spaces
    html_content = html_content.replace("&nbsp;", " ").replace("\xa0", " ")
    soup = BeautifulSoup(html_content, "lxml")

    # Vietnamese price pattern (e.g., 4.089.000 ₫)
    price_pattern = re.compile(
        r"\b([1-9]\d{0,2}(?:[.,]\d{3})+)\s*(?:₫|đ|vnđ|vnd|đ\.)",
        re.IGNORECASE
    )

    text = soup.get_text(" ")
    text = re.sub(r"\s+", " ", text)

    # Normalize keyword and text for comparison (remove accents & lowercase)
    from price_crawler.services.url_filter import remove_accents

    norm_keyword = remove_accents(keyword).lower()
    norm_text = remove_accents(text).lower()
    model_tokens = [
        token
        for token in re.findall(r"\b[\w-]+\b", norm_keyword)
        if any(c.isdigit() for c in token)
    ]
    if model_tokens and not any(token in norm_text for token in model_tokens):
        return None

    # Lọc nhiễu phụ kiện máy in: Nếu snippet chứa các từ khóa phụ kiện ("mực", "toner", "drum")
    # mà keyword của người dùng KHÔNG chứa chúng, thì loại bỏ giá trị đó.
    accessory_terms = ["muc", "toner", "drum"]
    has_accessory_in_text = any(term in norm_text for term in accessory_terms)
    has_accessory_in_keyword = any(term in norm_keyword for term in accessory_terms)

    if has_accessory_in_text and not has_accessory_in_keyword:
        return None

    candidates = []
    for match in price_pattern.finditer(text):
        price_str = match.group(1)
        clean_price = price_str.replace(".", "").replace(",", "")
        try:
            val = int(clean_price)
            # Limit to strict price bounds: [100k, 200M] VND
            if 100000 <= val <= 200000000:
                # Phân tích ngữ cảnh (sliding window ±40 ký tự xung quanh giá trị khớp)
                start_idx = max(0, match.start() - 40)
                end_idx = min(len(text), match.end() + 40)
                window_text = text[start_idx:end_idx]
                norm_window_text = remove_accents(window_text).lower()

                # Loại bỏ các giá trị đi kèm từ khóa trả góp hoặc khuyến mãi/tiết kiệm
                exclude_terms = ["tra gop", "/thang", "tiet kiem", "giam ngay"]
                if any(term in norm_window_text for term in exclude_terms):
                    continue

                candidates.append((val, match.group(0)))
        except ValueError:
            continue

    if candidates:
        return str(candidates[0][0])

    return None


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
        if self._captcha_strikes >= MAX_CAPTCHA_STRIKES:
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
        if self._browser and self._search_count < MAX_SEARCHES_PER_BROWSER:
            return

        # Close old browser if exists
        await self._close_browser()

        from cloakbrowser import launch_async

        headless_env = os.getenv("PRICE_CRAWLER_HEADLESS", "true")
        headless = headless_env.lower() in ("true", "1", "yes")

        logger.info("Launching CloakBrowser (headless=%s)", headless)
        self._browser = await launch_async(
            headless=headless,
            locale=BROWSER.locale,
            timezone=BROWSER.timezone,
            humanize=True,
        )
        self._context = await self._browser.new_context(
            viewport={"width": BROWSER.viewport_width, "height": BROWSER.viewport_height},
            locale=BROWSER.locale,
            user_agent=BROWSER.user_agent,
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

        # Search in both Vietnamese and English for broader coverage
        query = f'{keyword} giá'
        if domain:
            query += f" site:{domain}"

        page = await self._context.new_page()
        try:
            urls: list[str] = []
            page_size = _GOOGLE_SERP_PAGE_SIZE
            max_serp_pages = _google_serp_page_count()
            max_google_urls = min(limit, page_size * max_serp_pages)

            for offset in range(0, max_google_urls, page_size):
                google_url = (
                    f"https://www.google.com/search?q={_url_encode(query)}"
                    f"&hl=vi&gl=vn&num={page_size}"
                )
                if offset > 0:
                    google_url += f"&start={offset}"

                logger.info("CloakGoogle: searching '%s' (offset=%d)", keyword, offset)

                await page.goto(
                    google_url,
                    wait_until="domcontentloaded",
                    timeout=TIMEOUTS.navigation_ms,
                )

                # Wait a moment for any JS to settle
                await page.wait_for_timeout(TIMEOUTS.js_settle_ms)

                # Check for CAPTCHA / consent page
                content = await page.content()
                lower = content[:3000].lower()
                if "unusual traffic" in lower or "captcha" in lower:
                    self._captcha_strikes += 1
                    cooldown = CAPTCHA_COOLDOWN_S * self._captcha_strikes
                    self._cooldown_until = time.monotonic() + cooldown
                    logger.warning(
                        "CloakGoogle: CAPTCHA detected (strike %d/%d), "
                        "cooldown %.0fs, recycling browser",
                        self._captcha_strikes,
                        MAX_CAPTCHA_STRIKES,
                        cooldown,
                    )
                    # Recycle browser to get fresh fingerprint
                    await self._close_browser()
                    return urls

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
                new_urls = await self._parse_serp(keyword, page, max_google_urls - len(urls))
                urls.extend(new_urls)

                if not new_urls or len(urls) >= max_google_urls:
                    break

                # Short delay between pagination requests
                if offset + page_size < max_google_urls:
                    await asyncio.sleep(random.uniform(1.5, 3.0))

            # Dedup urls while preserving order
            unique_urls = []
            seen = set()
            for u in urls:
                if u not in seen:
                    unique_urls.append(u)
                    seen.add(u)
            urls = unique_urls

            self._search_count += 1
            logger.info(
                "CloakGoogle: %d URLs for '%s' (search #%d)",
                len(urls),
                keyword,
                self._search_count,
            )

            # Human-like randomized delay between searches
            delay = random.uniform(MIN_SEARCH_DELAY_S, MAX_SEARCH_DELAY_S)
            await asyncio.sleep(delay)
            return urls[:max_google_urls]

        except Exception:
            logger.exception("CloakGoogle: search failed for '%s'", keyword)
            return []
        finally:
            try:
                await page.close()
            except Exception:
                pass

    async def _parse_serp(self, keyword: str, page, limit: int) -> list[str]:
        """Parse Google SERP to extract organic result URLs and extract prices if present."""
        urls: list[str] = []
        seen_base: set[str] = set()  # dedup by scheme+host+path

        def _add_url(url: str | None) -> bool:
            """Add URL if unique. Returns True if added."""
            if not url or not _is_product_url(url):
                return False
            # Dedup by base (ignore query differences)
            base = urlparse(url)._replace(query="", fragment="")
            base_key = urlunparse(base)
            if base_key in seen_base:
                return False
            seen_base.add(base_key)
            urls.append(url)
            return True

        # Method 1: Title links — the main heading <a> in each result
        #   Google wraps the title in <h3> inside <a data-ved>
        title_links = page.locator("#search a[data-ved]:has(h3), #rso a[data-ved]:has(h3)")
        count = await title_links.count()
        for i in range(count):
            if len(urls) >= limit:
                break
            try:
                link_el = title_links.nth(i)
                href = await link_el.get_attribute("href")
                url = _extract_real_url(href)
                if not url:
                    continue

                # Try to locate the enclosing parent result block
                # Usually div.tF2Cxc or div.g or div.MjjYud
                xpath_sel = (
                    "./ancestor::div["
                    "contains(@class, 'tF2Cxc') or "
                    "contains(@class, 'g') or "
                    "contains(@class, 'MjjYud')"
                    "][1]"
                )
                parent_block = link_el.locator(f"xpath={xpath_sel}")

                price = None
                if await parent_block.count() > 0:
                    inner_html = await parent_block.inner_html()
                    price = _extract_price_from_snippet(keyword, inner_html)

                added = _add_url(url)
                if added and price:
                    SerpPriceRegistry.set(keyword, url, price, f"Google SERP: {price} ₫")
                    logger.info(
                        "CloakGoogle: extracted price %s from title block for %s",
                        price,
                        url,
                    )
            except Exception:
                continue

        # Method 2: Broader — first <a> inside each div.g
        if len(urls) < limit:
            result_divs = page.locator("div.g")
            div_count = await result_divs.count()
            for i in range(div_count):
                if len(urls) >= limit:
                    break
                try:
                    div_el = result_divs.nth(i)
                    link = div_el.locator("a[href]").first
                    if await link.count():
                        href = await link.get_attribute("href")
                        url = _extract_real_url(href)
                        if not url:
                            continue

                        inner_html = await div_el.inner_html()
                        price = _extract_price_from_snippet(keyword, inner_html)

                        added = _add_url(url)
                        if added and price:
                            SerpPriceRegistry.set(
                                keyword,
                                url,
                                price,
                                f"Google SERP (div.g): {price} ₫",
                            )
                            logger.info(
                                "CloakGoogle: extracted price %s from div.g for %s",
                                price,
                                url,
                            )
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

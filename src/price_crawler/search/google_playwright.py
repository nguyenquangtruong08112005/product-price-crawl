from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx

from price_crawler.core.constants import GOOGLE_BLOCKED_PATTERNS, TIMEOUTS
from price_crawler.core.input_parser import normalize_domain

logger = logging.getLogger(__name__)

GOOGLE_HOSTS = {
    "google.com",
    "www.google.com",
    "google.com.vn",
    "www.google.com.vn",
    "accounts.google.com",
    "support.google.com",
    "maps.google.com",
    "webcache.googleusercontent.com",
}

# Re-export for backward compatibility.
BLOCKED_PATTERNS = GOOGLE_BLOCKED_PATTERNS


@dataclass(slots=True)
class SearchClient:
    api_key: str | None = None
    cse_cx: str | None = None

    @property
    def has_api(self) -> bool:
        return bool(self.api_key and self.cse_cx)

    async def search_api(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        if not self.has_api:
            raise RuntimeError("Google Custom Search API key/CX is not configured")

        query = build_query(keyword, domain)
        logger.info("Google API query=%s limit=%s", query, limit)
        params = {
            "key": self.api_key,
            "cx": self.cse_cx,
            "q": query,
            "num": min(limit, 10),
            "hl": "vi",
            "gl": "vn",
        }

        async with httpx.AsyncClient(timeout=TIMEOUTS.http_client_s) as client:
            response = await client.get("https://www.googleapis.com/customsearch/v1", params=params)
            response.raise_for_status()
            data = response.json()

        urls = parse_google_api_items(data, domain=domain, limit=limit)
        logger.info("Google API returned %s urls for query=%s", len(urls), query)
        return urls

    async def search_playwright(
        self,
        page,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        query = build_query(keyword, domain)
        search_url = f"https://www.google.com/search?q={quote_plus(query)}&num=10&hl=vi&gl=vn"
        logger.info("Playwright Google query=%s url=%s", query, search_url)
        await page.goto(search_url, wait_until="domcontentloaded", timeout=TIMEOUTS.navigation_ms)

        html = await page.content()
        if is_blocked_search_page(html):
            logger.warning("Google search page is blocked. query=%s", query)
            raise RuntimeError("Google CAPTCHA / unusual traffic")

        anchors = await page.locator("a").evaluate_all(
            """
            els => els.map(a => ({
                href: a.getAttribute('href') || '',
                text: a.innerText || '',
                aria: a.getAttribute('aria-label') || ''
            }))
            """
        )

        urls: list[str] = []
        seen: set[str] = set()
        normalized_domain = normalize_domain(domain) if domain else None

        for anchor in anchors:
            lower_text = f"{anchor.get('text', '')} {anchor.get('aria', '')}".lower()
            if any(token in lower_text for token in ("sponsored", "được tài trợ", "quảng cáo")):
                continue

            href = normalize_google_href(anchor.get("href", ""))
            if not href or href in seen:
                continue
            if normalized_domain and not url_matches_domain(href, normalized_domain):
                continue

            seen.add(href)
            urls.append(href)
            if len(urls) >= limit:
                break

        logger.info("Playwright Google returned %s urls for query=%s", len(urls), query)
        return urls


def build_query(keyword: str, domain: str | None = None) -> str:
    keyword = keyword.strip()
    if not domain:
        return f'{keyword}'
    return f'{keyword} site:{normalize_domain(domain)}'


def extract_price_from_cse_item(item: dict) -> str | None:
    """Extract price from Google CSE API item pagemap or snippet."""
    pagemap = item.get("pagemap", {})
    
    # 1. Check offer
    for offer in pagemap.get("offer", []):
        price = offer.get("price")
        if price:
            clean = re.sub(r"[^\d]", "", str(price))
            try:
                val = int(clean)
                if 10000 <= val <= 250000000:
                    return str(val)
            except ValueError:
                pass
                
    # 2. Check product
    for product in pagemap.get("product", []):
        price = product.get("price")
        if price:
            clean = re.sub(r"[^\d]", "", str(price))
            try:
                val = int(clean)
                if 10000 <= val <= 250000000:
                    return str(val)
            except ValueError:
                pass

    # 3. Check metatags
    for meta in pagemap.get("metatags", []):
        for k, v in meta.items():
            if k in ("og:price:amount", "product:price:amount", "price"):
                clean = re.sub(r"[^\d]", "", str(v))
                try:
                    val = int(clean)
                    if 10000 <= val <= 250000000:
                        return str(val)
                except ValueError:
                    pass

    # 4. Check snippet text
    snippet = item.get("snippet", "")
    if snippet:
        try:
            from price_crawler.search.cloak_google import _extract_price_from_snippet
            return _extract_price_from_snippet(snippet)
        except Exception:
            pass

    return None


def parse_google_api_items(data: dict, *, domain: str | None = None, limit: int = 5) -> list[str]:
    normalized_domain = normalize_domain(domain) if domain else None
    urls: list[str] = []
    seen: set[str] = set()

    for item in data.get("items", []):
        link = item.get("link")
        if not isinstance(link, str):
            continue
        if not link.startswith(("http://", "https://")):
            continue
        if normalized_domain and not url_matches_domain(link, normalized_domain):
            continue
        if link in seen:
            continue
            
        # Try to extract price from CSE item
        try:
            price = extract_price_from_cse_item(item)
            if price:
                from price_crawler.search.base import SerpPriceRegistry
                SerpPriceRegistry.set(link, price, f"Google CSE: {price} ₫")
                logger.info("GoogleCSE: extracted price %s from item for %s", price, link)
        except Exception:
            logger.debug("Failed to extract price from CSE item", exc_info=True)

        seen.add(link)
        urls.append(link)
        if len(urls) >= limit:
            break

    return urls


def normalize_google_href(href: str) -> str | None:
    if not href:
        return None

    if href.startswith("/url?"):
        parsed = urlparse("https://www.google.com" + href)
        target = parse_qs(parsed.query).get("q", [None])[0]
        href = unquote(target) if target else ""

    if not href.startswith(("http://", "https://")):
        return None

    host = urlparse(href).netloc.lower()
    if any(host == google_host or host.endswith("." + google_host) for google_host in GOOGLE_HOSTS):
        return None

    return href


def url_matches_domain(url: str, domain: str) -> bool:
    host = urlparse(url).netloc.lower().split("@")[-1].split(":")[0]
    domain = normalize_domain(domain)
    return host == domain or host.endswith("." + domain)


def is_blocked_search_page(html: str) -> bool:
    compact = re.sub(r"\s+", " ", html.lower())
    return any(pattern in compact for pattern in BLOCKED_PATTERNS)

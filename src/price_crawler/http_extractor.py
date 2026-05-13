"""HTTP-based price extraction — no browser, much harder to block.

Uses httpx to fetch raw HTML and BeautifulSoup to parse structured
price data (JSON-LD, microdata/meta tags, text fallback).
This is tried *before* the browser-based extractor because plain HTTP
requests are far less likely to trigger anti-bot systems.
"""

from __future__ import annotations

import logging

import httpx
from bs4 import BeautifulSoup

from price_crawler.debug_dump import dump_html
from price_crawler.price_extractor import (
    clean_price_value,
    extract_price_from_json_ld,
)
from price_crawler.smart_scanner import smart_scan_price

logger = logging.getLogger(__name__)

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;"
        "q=0.9,image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip, deflate, br",
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Cache-Control": "max-age=0",
}

# Patterns that indicate the response is a bot-challenge page,
# NOT the real product page.
_CHALLENGE_PATTERNS = (
    "just a moment",               # Cloudflare interstitial title
    "cf-browser-verification",
    "cf_chl_opt",
    "challenges.cloudflare.com",
    "managed challenge",
    "ray id",                       # Cloudflare error pages
    "please verify you are a human",
    "captcha",
    "unusual traffic",
    "our systems have detected unusual traffic",
    "access denied",
    "please wait while we verify",
)


def _is_challenge_page(html: str) -> bool:
    """Return True only for actual bot-challenge pages (not CDN mentions)."""
    lower = html[:5000].lower()  # Only check the head of the page
    # Cloudflare challenge pages have a very specific <title>
    if "<title>just a moment" in lower:
        return True
    if "cf_chl_opt" in lower or "cf-browser-verification" in lower:
        return True
    # Generic checks
    hits = sum(1 for p in _CHALLENGE_PATTERNS if p in lower)
    return hits >= 2  # Need at least 2 matches to be confident




async def extract_price_http(url: str) -> str | None:
    """Try to extract a price using plain HTTP + BeautifulSoup.

    Returns the price string on success, or ``None`` if extraction
    failed (caller should try the browser fallback).
    """
    try:
        async with httpx.AsyncClient(
            timeout=20,
            follow_redirects=True,
            headers=_BROWSER_HEADERS,
        ) as client:
            resp = await client.get(url)

        if resp.status_code >= 400:
            logger.info("HTTP %d for %s", resp.status_code, url)
            return None

        html = resp.text
        if _is_challenge_page(html):
            logger.info("HTTP challenge page detected for %s", url)
            dump_html(url, html, reason="blocked")
            return None

        soup = BeautifulSoup(html, "lxml")

        # ① JSON-LD
        ld_scripts = [tag.string for tag in soup.select('script[type="application/ld+json"]')
                      if tag.string]
        price = extract_price_from_json_ld(ld_scripts)
        if price:
            logger.info("HTTP JSON-LD price=%s url=%s", price, url)
            return price

        # ② Microdata / meta tags
        for selector, attr in [
            ('[itemprop="price"]', "content"),
            ('[property="product:price:amount"]', "content"),
            ('meta[itemprop="price"]', "content"),
            ('meta[property="product:price:amount"]', "content"),
        ]:
            tag = soup.select_one(selector)
            if tag:
                raw = tag.get(attr) or tag.get_text(strip=True)
                price = clean_price_value(raw)
                if price:
                    logger.info("HTTP microdata price=%s url=%s", price, url)
                    return price

        # ③ Smart scan — find prices by text pattern, not CSS class
        #    This replaces hardcoded CSS selectors and works on ANY site.
        price = smart_scan_price(soup)
        if price:
            logger.info("HTTP smart-scan price=%s url=%s", price, url)
            return price

        logger.info("HTTP extraction found no price for %s", url)
        dump_html(url, html, reason="no_price")
        return None

    except Exception:
        logger.exception("HTTP extraction failed for %s", url)
        return None

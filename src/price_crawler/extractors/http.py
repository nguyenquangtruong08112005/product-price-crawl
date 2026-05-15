"""HTTP-based price extraction — no browser, much harder to block.

Uses httpx to fetch raw HTML, then passes it through the unified
extraction pipeline (extruct → trafilatura → smart scan).
This is tried *before* the browser-based extractor because plain HTTP
requests are far less likely to trigger anti-bot systems.
"""

from __future__ import annotations

import logging

import httpx

from price_crawler.extractors.debug_dump import dump_html
from price_crawler.extractors.pipeline import extract_price_from_html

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

# Patterns that indicate the response is a bot-challenge page.
_CHALLENGE_PATTERNS = (
    "just a moment",
    "cf-browser-verification",
    "cf_chl_opt",
    "challenges.cloudflare.com",
    "managed challenge",
    "ray id",
    "please verify you are a human",
    "captcha",
    "unusual traffic",
    "our systems have detected unusual traffic",
    "access denied",
    "please wait while we verify",
)


def _is_challenge_page(html: str) -> bool:
    """Return True only for actual bot-challenge pages."""
    lower = html[:5000].lower()
    if "<title>just a moment" in lower:
        return True
    if "cf_chl_opt" in lower or "cf-browser-verification" in lower:
        return True
    hits = sum(1 for p in _CHALLENGE_PATTERNS if p in lower)
    return hits >= 2


async def extract_price_http(url: str) -> str | None:
    """Try to extract a price using plain HTTP + extraction pipeline.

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

        # Unified extraction pipeline: extruct → trafilatura → smart scan
        price = extract_price_from_html(html, url=url)
        if price:
            logger.info("HTTP price=%s url=%s", price, url)
            return price

        logger.info("HTTP extraction found no price for %s", url)
        dump_html(url, html, reason="no_price")
        return None

    except Exception:
        logger.exception("HTTP extraction failed for %s", url)
        return None

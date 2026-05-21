"""HTTP-based price extraction — no browser, much harder to block.

Uses httpx to fetch raw HTML, then passes it through the unified
extraction pipeline (extruct → trafilatura → smart scan).
This is tried *before* the browser-based extractor because plain HTTP
requests are far less likely to trigger anti-bot systems.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from price_crawler.core.constants import (
    CHALLENGE_SIGNATURES,
    HTTP_HEADERS,
    TIMEOUTS,
)
from price_crawler.extractors.debug_dump import dump_html
from price_crawler.extractors.pipeline import extract_price_from_html

logger = logging.getLogger(__name__)


def _is_challenge_page(html: str) -> bool:
    """Return True only for actual bot-challenge pages."""
    lower = html[:5000].lower()
    if "<title>just a moment" in lower:
        return True
    if "cf_chl_opt" in lower or "cf-browser-verification" in lower:
        return True
    hits = sum(1 for p in CHALLENGE_SIGNATURES if p in lower)
    return hits >= 2


async def extract_price_http(
    url: str,
    *,
    timeout_s: float | None = None,
    keyword: str = "",
    metadata: dict[str, Any] | None = None,
) -> str | None:
    """Try to extract a price using plain HTTP + extraction pipeline.

    Returns the price string on success, or ``None`` if extraction
    failed (caller should try the browser fallback).
    """
    try:
        logger.info(
            "HTTP_FETCH_START url=%s timeout_s=%s",
            url,
            timeout_s or TIMEOUTS.http_client_s,
        )
        async with httpx.AsyncClient(
            timeout=timeout_s or TIMEOUTS.http_client_s,
            follow_redirects=True,
            headers=HTTP_HEADERS,
        ) as client:
            resp = await client.get(url)

        html = resp.text
        logger.info(
            "HTTP_FETCH_DONE url=%s final_url=%s status=%s bytes=%d content_type=%s title=%s",
            url,
            resp.url,
            resp.status_code,
            len(resp.content),
            resp.headers.get("content-type", ""),
            _html_title(html),
        )

        if resp.status_code >= 400:
            logger.info("HTTP_STATUS_REJECT url=%s status=%s", url, resp.status_code)
            return None

        if _is_challenge_page(html):
            dump_path = dump_html(url, html, reason="blocked")
            logger.info(
                "HTTP_BLOCKED url=%s dump=%s snippet=%s",
                url,
                dump_path,
                _html_text_snippet(html),
            )
            return None

        # Unified extraction pipeline: extruct → trafilatura → smart scan
        price = extract_price_from_html(html, url=url, keyword=keyword, metadata=metadata)
        if price:
            logger.info("HTTP price=%s url=%s", price, url)
            return price

        dump_path = dump_html(url, html, reason="no_price")
        logger.info(
            "HTTP_NO_PRICE url=%s dump=%s snippet=%s",
            url,
            dump_path,
            _html_text_snippet(html),
        )
        return None

    except Exception:
        logger.exception("HTTP extraction failed for %s", url)
        return None


def _html_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html[:50_000], re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return re.sub(r"\s+", " ", match.group(1)).strip()[:180]


def _html_text_snippet(html: str) -> str:
    text = re.sub(r"<script\b.*?</script>", " ", html[:80_000], flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<style\b.*?</style>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:500]

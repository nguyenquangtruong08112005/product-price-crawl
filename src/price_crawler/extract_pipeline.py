"""Unified price extraction pipeline — deterministic, no LLM.

Extraction waterfall:
  ① extruct: JSON-LD / Microdata / OpenGraph (structured data)
  ② Smart scanner on cleaned content (trafilatura → regex)
  ③ Smart scanner on full HTML (fallback)

This module handles ONLY extraction from HTML.  Fetching is done
by the callers (http_extractor, cloak_extractor, browser extractor).
"""

from __future__ import annotations

import logging
from typing import Any

from bs4 import BeautifulSoup

from price_crawler.price_extractor import clean_price_value, walk_json_ld
from price_crawler.smart_scanner import smart_scan_price

logger = logging.getLogger(__name__)


def extract_price_from_html(html: str, *, url: str = "") -> str | None:
    """Extract a price from raw HTML using all deterministic methods.

    Returns a digit string (e.g. "2750000"), "Ngừng KD", or None.
    """
    # ⓪ Check if product is discontinued / out of stock
    if _is_discontinued(html):
        logger.info("extract_pipeline: discontinued product → url=%s", url)
        return "Ngừng KD"

    # ① extruct — structured data (JSON-LD, Microdata, OpenGraph)
    price = _try_extruct(html, url=url)
    if price:
        return price

    # ② trafilatura clean text → smart scan
    price = _try_trafilatura_scan(html)
    if price:
        return price

    # ③ Full HTML smart scan (original fallback)
    soup = BeautifulSoup(html, "lxml")
    price = smart_scan_price(soup)
    if price:
        logger.info("extract_pipeline: smart-scan (full) → %s", price)
        return price

    return None


# ------------------------------------------------------------------
# ⓪ Discontinued / out-of-stock detection
# ------------------------------------------------------------------

# Phrases that indicate the product is no longer sold.
_DISCONTINUED_PHRASES = (
    "ngừng kinh doanh",
    "ngung kinh doanh",
    "sản phẩm đã ngừng",
    "san pham da ngung",
    "đã ngừng bán",
    "hết hàng",
    "het hang",
    "tạm hết hàng",
    "out of stock",
    "discontinued",
    "no longer available",
)


def _is_discontinued(html: str) -> bool:
    """Check if the page indicates the product is discontinued."""
    import re

    # Check Schema.org availability in raw HTML (fast regex, no full parse)
    # schema.org/Discontinued or schema.org/OutOfStock
    if re.search(r"schema\.org/(Discontinued|OutOfStock)", html, re.IGNORECASE):
        return True

    # Check visible text in the main content area (first 50KB)
    lower = html[:50_000].lower()

    # These phrases must appear in a prominent context, not in unrelated text.
    # Check for exact phrase matches in tag text content.
    for phrase in _DISCONTINUED_PHRASES:
        if phrase in lower:
            # Extra check: make sure it's not in a review/comment
            # Find the phrase position and check surrounding context
            idx = lower.index(phrase)
            context = lower[max(0, idx - 200):idx + 200]
            # If the phrase is near product-related context, it's real
            if any(w in context for w in (
                "sản phẩm", "product", "trạng thái", "tình trạng",
                "status", "thông báo", "notice", "alert",
                "class=\"", "class='",  # in a styled element
            )):
                return True

    return False


# ------------------------------------------------------------------
# ① extruct — structured data
# ------------------------------------------------------------------

def _try_extruct(html: str, *, url: str = "") -> str | None:
    """Extract price from JSON-LD, Microdata, or OpenGraph via extruct."""
    try:
        import extruct
    except ImportError:
        logger.debug("extruct not installed, skipping")
        return None

    try:
        data = extruct.extract(
            html,
            base_url=url,
            syntaxes=["json-ld", "microdata", "opengraph"],
            uniform=True,
        )
    except Exception:
        logger.debug("extruct failed to parse HTML", exc_info=True)
        return None

    # JSON-LD — most reliable
    for item in data.get("json-ld", []):
        price = _extract_from_schema_item(item)
        if price:
            logger.info("extract_pipeline: extruct/json-ld → %s", price)
            return price

    # Microdata
    for item in data.get("microdata", []):
        price = _extract_from_schema_item(item)
        if price:
            logger.info("extract_pipeline: extruct/microdata → %s", price)
            return price

    # OpenGraph — product:price:amount
    for og in data.get("opengraph", []):
        for key in ("product:price:amount", "og:price:amount"):
            raw = og.get("properties", {}).get(key) or og.get(key)
            if raw:
                price = clean_price_value(raw)
                if price:
                    logger.info(
                        "extract_pipeline: extruct/opengraph → %s",
                        price,
                    )
                    return price

    return None


def _extract_from_schema_item(item: Any) -> str | None:
    """Recursively extract price from a Schema.org item dict."""
    if not isinstance(item, dict):
        return None

    # Use existing walk_json_ld which handles Product/Offer/AggregateOffer
    price = walk_json_ld(item)
    if price:
        return price

    # Also check flat microdata properties
    props = item.get("properties", {})
    if isinstance(props, dict):
        for key in ("price", "lowPrice", "highPrice"):
            raw = props.get(key)
            if isinstance(raw, list):
                raw = raw[0] if raw else None
            price = clean_price_value(raw)
            if price:
                return price

        # Check nested offers
        offers = props.get("offers", [])
        if isinstance(offers, list):
            for offer in offers:
                price = _extract_from_schema_item(offer)
                if price:
                    return price

    return None


# ------------------------------------------------------------------
# ② trafilatura cleaned text → smart scan
# ------------------------------------------------------------------

def _try_trafilatura_scan(html: str) -> str | None:
    """Clean HTML with trafilatura, then smart-scan the result."""
    try:
        import trafilatura
    except ImportError:
        logger.debug("trafilatura not installed, skipping")
        return None

    try:
        clean = trafilatura.extract(
            html,
            include_tables=True,
            include_links=False,
            include_images=False,
            include_formatting=False,
            no_fallback=True,
        )
    except Exception:
        logger.debug("trafilatura extraction failed", exc_info=True)
        return None

    if not clean or len(clean) < 20:
        return None

    # Wrap cleaned text in minimal HTML for BeautifulSoup
    wrapped = f"<div>{clean}</div>"
    soup = BeautifulSoup(wrapped, "lxml")
    price = smart_scan_price(soup)
    if price:
        logger.info("extract_pipeline: trafilatura+scan → %s", price)
        return price

    return None

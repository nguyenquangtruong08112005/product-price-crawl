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

    Returns a digit string (e.g. "2750000"), "Liên hệ", "Ngừng KD", or None.

    Waterfall (price-first, contact-last):
      ① extruct: JSON-LD / Microdata / OpenGraph
      ①b DOM itemprop="price" fallback
      ①c data-product-tracking-info (Odoo)
      ② trafilatura → smart scan
      ③ Full HTML smart scan
      ④ Contact-price detection ("Liên hệ") — only if no price found
    """
    # ⓪ Check if product is discontinued (strongest signal)
    if _is_discontinued(html):
        logger.info("extract_pipeline: discontinued product → url=%s", url)
        return "Ngừng KD"

    # Try each extraction method.  If a method finds a price candidate,
    # validate it; only return if validation passes.  When validation
    # rejects (returns None), fall through to the next method.

    # ① extruct — structured data (JSON-LD, Microdata, OpenGraph)
    price = _try_extruct(html, url=url)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ①b DOM itemprop="price" fallback
    price = _try_dom_itemprop(html, url=url)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ①c data-product-tracking-info (Odoo e-commerce)
    price = _try_tracking_data(html, url=url)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ② trafilatura clean text → smart scan
    price = _try_trafilatura_scan(html)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ③ Full HTML smart scan (original fallback)
    soup = BeautifulSoup(html, "lxml")
    price = smart_scan_price(soup)
    if price:
        logger.info("extract_pipeline: smart-scan (full) → %s", price)
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ④ No numeric price found — check if page says "Liên hệ"
    if _is_contact_price(html):
        logger.info("extract_pipeline: contact-price (fallback) → url=%s", url)
        return "Liên hệ"

    return None


# ------------------------------------------------------------------
# ⓪b Contact-price detection ("Liên hệ")
# ------------------------------------------------------------------

# Phrases indicating the price requires contacting the seller.
_CONTACT_PHRASES = (
    "liên hệ",
    "lien he",
    "liên hệ để có giá",
    "gọi để biết giá",
    "goi de biet gia",
    "vui lòng liên hệ",
    "call for price",
    "contact for price",
    "giá: liên hệ",
    "giá liên hệ",
)

# CSS classes / ids / itemprop that typically wrap the price on product pages.
_PRICE_ZONE_PATTERNS = (
    "price",
    "product-price",
    "special-price",
    "box-price",
    "gia",
    'itemprop="price"',
    'itemprop="offers"',
)


def _is_contact_price(html: str) -> bool:
    """Check if the page displays 'Liên hệ' instead of a numeric price.

    Only returns True when the contact phrase appears INSIDE or NEAR
    price-related HTML elements — not just anywhere on the page (like
    a footer "contact us" link).
    """
    import re

    # Use a large window — some sites have huge headers/CSS before
    # the actual product content (e.g. maytinhcdc.vn has JSON-LD at 114K)
    scan_limit = min(len(html), 300_000)
    lower = html[:scan_limit].lower()

    # Quick exit: no contact phrase at all
    if not any(phrase in lower for phrase in _CONTACT_PHRASES):
        return False

    # Strategy 1: DOM-based — parse HTML and check price-class elements
    # for contact text.  This is the most reliable approach.
    try:
        soup = BeautifulSoup(html[:scan_limit], "lxml")
        _price_class_re = re.compile(
            r"price|gia|giá|group-price|main-price|pro-price|box-price",
            re.IGNORECASE,
        )
        for tag in soup.find_all(
            attrs={"class": _price_class_re},
        ):
            tag_text = tag.get_text(separator=" ", strip=True).lower()
            # Short text in a price element containing contact phrase
            if len(tag_text) < 200:
                for phrase in _CONTACT_PHRASES:
                    if phrase in tag_text:
                        # Make sure there's no actual numeric price in this element
                        has_numeric = re.search(
                            r"\d{1,3}(?:[.,]\d{3}){1,4}", tag_text,
                        )
                        if not has_numeric:
                            return True
    except Exception:
        pass  # fallback to text-based below

    # Strategy 2: Text-based — check if contact phrase appears near
    # price-zone HTML markers in raw HTML.
    for pattern in _PRICE_ZONE_PATTERNS:
        for m in re.finditer(re.escape(pattern), lower):
            start = max(0, m.start() - 200)
            end = min(len(lower), m.end() + 500)
            window = lower[start:end]
            for phrase in _CONTACT_PHRASES:
                if phrase in window:
                    has_price = re.search(
                        r"\d{1,3}(?:[.,]\d{3}){1,4}", window
                    )
                    if not has_price:
                        return True

    # Strategy 3: Structured data price of 0 or missing = contact
    # Some sites set price=0 or price="0" meaning "Liên hệ"
    _zero_patterns = (
        '"price":0', '"price": 0',
        '"price":"0"', '"price": "0"',
        "'price':0", "'price': 0",
    )
    for phrase in _zero_patterns:
        if phrase in lower:
            return True

    return False


# ------------------------------------------------------------------
# Price validation
# ------------------------------------------------------------------

# Minimum credible product price in VND.  Below this, the extracted
# number is very likely a page artefact (page count, spec number, etc.)
_MIN_CREDIBLE_PRICE = 50_000  # 50k VND


def _validate_price(price: str, html: str, *, url: str = "") -> str | None:
    """Validate an extracted price value.

    Returns the price if valid, "Liên hệ" if the page is actually
    contact-priced, or None if the price is suspicious garbage.
    """
    # Non-numeric statuses pass through
    if not price or not price.isdigit():
        return price

    value = int(price)

    # Suspiciously low → likely a spec number, not a real price
    if value < _MIN_CREDIBLE_PRICE:
        logger.warning(
            "extract_pipeline: suspicious low price %s (< %d) → discarded, url=%s",
            price, _MIN_CREDIBLE_PRICE, url,
        )
        return None

    return price


# ------------------------------------------------------------------
# ⓪a Discontinued product detection
# ------------------------------------------------------------------

# Phrases that indicate the product is PERMANENTLY discontinued.
# "Hết hàng" / "out of stock" are NOT here — those products may
# still show a price and we should extract it.
_DISCONTINUED_PHRASES = (
    "ngừng kinh doanh",
    "ngung kinh doanh",
    "sản phẩm đã ngừng",
    "san pham da ngung",
    "đã ngừng bán",
    "ngừng sản xuất",
    "ngung san xuat",
    "discontinued",
    "no longer available",
    "không còn kinh doanh",
)


def _is_discontinued(html: str) -> bool:
    """Check if the page indicates the product is permanently discontinued.

    Note: "hết hàng" (out of stock) is NOT treated as discontinued.
    Those pages may still display a price and we want to extract it.
    """
    import re

    # Only schema.org/Discontinued — NOT OutOfStock
    if re.search(r"schema\.org/Discontinued", html, re.IGNORECASE):
        return True

    # Check visible text in the main content area (first 50KB)
    lower = html[:50_000].lower()

    for phrase in _DISCONTINUED_PHRASES:
        if phrase in lower:
            idx = lower.index(phrase)
            context = lower[max(0, idx - 200):idx + 200]
            # Must be near product-related context, not in a review/comment
            if any(w in context for w in (
                "sản phẩm", "product", "trạng thái", "tình trạng",
                "status", "thông báo", "notice", "alert",
                "class=\"", "class='",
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
# ①b DOM itemprop="price" fallback
# ------------------------------------------------------------------

def _try_dom_itemprop(html: str, *, url: str = "") -> str | None:
    """Directly find itemprop='price' elements in the DOM.

    extruct sometimes fails to parse microdata when the parent element
    has itemscope but no itemtype (common in Odoo / custom themes).
    This fallback uses BeautifulSoup to grab the price directly.
    """
    try:
        soup = BeautifulSoup(html[:300_000], "lxml")
        for tag in soup.find_all(attrs={"itemprop": "price"}):
            raw = tag.get("content") or tag.get_text(strip=True)
            if raw:
                price = clean_price_value(raw)
                if price and price != "Liên hệ":
                    logger.info(
                        "extract_pipeline: dom-itemprop → %s, url=%s",
                        price, url,
                    )
                    return price
    except Exception:
        logger.debug("DOM itemprop scan failed", exc_info=True)

    return None


# ------------------------------------------------------------------
# ①c data-product-tracking-info (Odoo e-commerce)
# ------------------------------------------------------------------

def _try_tracking_data(html: str, *, url: str = "") -> str | None:
    """Extract price from data-product-tracking-info attributes.

    Odoo e-commerce stores embed product info including price as JSON
    in data attributes like:
      data-product-tracking-info='{"price": 8950000.0, ...}'
    """
    import json as _json

    try:
        soup = BeautifulSoup(html[:300_000], "lxml")
        for tag in soup.find_all(
            attrs={"data-product-tracking-info": True},
        ):
            raw = tag["data-product-tracking-info"]
            try:
                data = _json.loads(raw)
            except (ValueError, _json.JSONDecodeError):
                continue
            raw_price = data.get("price")
            if raw_price is not None:
                price = clean_price_value(raw_price)
                if price and price != "Liên hệ":
                    logger.info(
                        "extract_pipeline: tracking-data → %s, url=%s",
                        price, url,
                    )
                    return price
    except Exception:
        logger.debug("tracking-data scan failed", exc_info=True)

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

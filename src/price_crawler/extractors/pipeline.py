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
import re
import unicodedata
from typing import Any

from bs4 import BeautifulSoup

from price_crawler.core.constants import PRICE_CONTACT, PRICE_DISCONTINUED
from price_crawler.extractors.dom_price import (
    _has_primary_numeric_price,
    _is_contact_price,
    _is_discontinued,
    _try_explicit_price_dom,
    _try_primary_product_dom,
    _validate_price,
)
from price_crawler.extractors.dom_utils import (
    _html_title,
    _remove_non_primary_sections,
)
from price_crawler.extractors.smart_scanner import smart_scan_price
from price_crawler.extractors.structured_data import (
    _try_dom_itemprop,
    _try_extruct,
    _try_manual_json_ld,
    _try_tracking_data,
)

logger = logging.getLogger(__name__)


def _normalize_text(text: str) -> str:
    try:
        text = text.encode("latin1").decode("utf-8")
    except UnicodeError:
        pass
    decomposed = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("\u0111", "d").replace("\u0110", "D")
    return re.sub(r"\s+", " ", ascii_text).casefold()


def check_category_mismatch(title: str, h1: str, keyword: str) -> str:
    if not keyword:
        return ""

    title_norm = _normalize_text(title)
    h1_norm = _normalize_text(h1)
    kw_norm = _normalize_text(keyword)

    # 1. Check if H1 or Title contains enough keyword tokens.
    # What are keyword tokens? Skip generic words.
    skip_tokens = {
        "may",
        "in",
        "gia",
        "ban",
        "online",
        "chinh",
        "hang",
        "tot",
        "re",
        "nhat",
        "kho",
        "nhap",
        "khau",
        "phun",
        "laser",
        "co",
        "the",
        "sai",
        "san",
        "pham",
    }
    kw_tokens = [t for t in re.findall(r"\b\w+\b", kw_norm) if len(t) >= 2 and t not in skip_tokens]

    # Check model number/codes in keyword (e.g. g2020, lbp2900, m211d)
    model_tokens = [t for t in kw_tokens if any(c.isdigit() for c in t)]

    if model_tokens:
        found_model = any(m in title_norm or m in h1_norm for m in model_tokens)
        if not found_model:
            return "⚠ Có thể sai sản phẩm"

    if kw_tokens:
        token_match_count = sum(1 for t in kw_tokens if t in title_norm or t in h1_norm)
        if token_match_count == 0:
            return "⚠ Có thể sai sản phẩm"

    # 2. Check for category crossover (e.g., CPU/chip/RAM vs Máy in/mực in)
    printers = {
        "may in",
        "printer",
        "laserjet",
        "laser",
        "in phun",
        "copy",
        "copier",
        "scan",
        "scanner",
        "hop muc",
        "toner",
        "drum",
        "cartridge",
    }
    pc_parts = {
        "cpu",
        "chip",
        "intel",
        "amd",
        "ryzen",
        "core i",
        "pentium",
        "celeron",
        "xeon",
        "mainboard",
        "motherboard",
        "bo mach chu",
        "ram",
        "vga",
        "card man hinh",
        "gpu",
        "ssd",
        "hdd",
        "o cung",
    }

    kw_has_printer = any(p in kw_norm for p in printers)
    kw_has_parts = any(p in kw_norm for p in pc_parts)

    title_h1 = title_norm + " " + h1_norm
    title_has_printer = any(p in title_h1 for p in printers)
    title_has_parts = any(p in title_h1 for p in pc_parts)

    if kw_has_printer and title_has_parts and not title_has_printer:
        return "⚠ Có thể sai sản phẩm"

    if kw_has_parts and title_has_printer and not title_has_parts:
        return "⚠ Có thể sai sản phẩm"

    # G2020 special case: "g2020" CPU vs Printer
    if "g2020" in kw_norm:
        if kw_has_printer or "canon" in kw_norm:
            if any(
                p in title_h1 for p in {"cpu", "intel", "pentium", "socket", "tray", "mainboard"}
            ):
                return "⚠ Có thể sai sản phẩm"
        elif "cpu" in kw_norm or "intel" in kw_norm or "pentium" in kw_norm:
            if any(
                p in title_h1
                for p in {"may in", "printer", "canon", "pixma", "in phun", "copy", "scan"}
            ):
                return "⚠ Có thể sai sản phẩm"

    return ""


def extract_price_from_html(
    html: str,
    *,
    url: str = "",
    keyword: str = "",
    metadata: dict[str, Any] | None = None,
) -> str | None:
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
    title_val = _html_title(html)
    logger.info(
        "PIPELINE_START url=%s html_len=%d title=%s",
        url,
        len(html),
        title_val,
    )

    if metadata is not None:
        title_match = re.search(
            r"<title[^>]*>(.*?)</title>", html[:100_000], re.IGNORECASE | re.DOTALL
        )
        title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else ""
        title = re.sub(r"<[^>]+>", "", title)

        h1_match = re.search(r"<h1[^>]*>(.*?)</h1>", html[:150_000], re.IGNORECASE | re.DOTALL)
        h1_text = ""
        if h1_match:
            h1_text = re.sub(r"<[^>]+>", "", h1_match.group(1))
            h1_text = re.sub(r"\s+", " ", h1_text).strip()

        warning = check_category_mismatch(title, h1_text, keyword)
        metadata["warning"] = warning
        metadata["title"] = title
        metadata["h1"] = h1_text
    if _is_discontinued(html):
        logger.info("extract_pipeline: discontinued product → url=%s", url)
        return PRICE_DISCONTINUED

    # Try each extraction method.  If a method finds a price candidate,
    # validate it; only return if validation passes.  When validation
    # rejects (returns None), fall through to the next method.

    # ① extruct — structured data (JSON-LD, Microdata, OpenGraph)
    price = _try_explicit_price_dom(html, url=url)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # Early contact-price gate — when a DOM price element explicitly
    # says "Liên hệ" and no explicit data-price attr was found, AND no
    # primary price zone has a visible numeric price, the page is
    # definitively contact-priced.  Return early to avoid picking up
    # related/reference prices from _try_primary_product_dom.
    if _is_contact_price(html) and not _has_primary_numeric_price(html):
        logger.info("extract_pipeline: early-contact-gate → url=%s", url)
        return PRICE_CONTACT

    price = _try_primary_product_dom(html, url=url, keyword=keyword)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    price = _try_extruct(html, url=url, keyword=keyword)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    price = _try_manual_json_ld(html, keyword=keyword)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ①b DOM itemprop="price" fallback
    price = _try_dom_itemprop(html, url=url, keyword=keyword)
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
    price = _try_trafilatura_scan(html, keyword=keyword)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ③ Full HTML smart scan (original fallback)
    soup = BeautifulSoup(html, "lxml")
    _remove_non_primary_sections(soup)
    price = smart_scan_price(soup, keyword=keyword)
    if price:
        logger.info("extract_pipeline: smart-scan (full) → %s", price)
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ④ No numeric price found — check if page says "Liên hệ"
    if _is_contact_price(html):
        logger.info("extract_pipeline: contact-price (fallback) → url=%s", url)
        return PRICE_CONTACT

    logger.info("PIPELINE_NO_PRICE url=%s html_len=%d title=%s", url, len(html), _html_title(html))
    return None


# ------------------------------------------------------------------


def _try_trafilatura_scan(html: str, *, keyword: str = "") -> str | None:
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
    price = smart_scan_price(soup, keyword=keyword)
    if price:
        logger.info("extract_pipeline: trafilatura+scan → %s", price)
        return price

    return None

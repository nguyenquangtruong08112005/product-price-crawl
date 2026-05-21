from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Any

from price_crawler.core.constants import (
    CONTACT_KEYWORDS,
    GOOGLE_BLOCKED_PATTERNS,
    PRICE_BLOCKED,
    PRICE_CONTACT,
    PRICE_ERROR,
    PRICE_NOT_FOUND,
    PRICE_RANGE_MAX,
    PRICE_RANGE_MIN,
    TIMEOUTS,
)
from price_crawler.extractors.debug_dump import dump_html

logger = logging.getLogger(__name__)


PRICE_RE = re.compile(
    r"""
    (?:
        (?:giá\s*ưu\s*đãi|giá\s*khuyến\s*mãi|giá|price|sale|khuyến\s*mãi|ưu\s*đãi|₫|đ|vnd|vnđ)\s*[:\-]?\s*
    )?
    (
        \d{1,3}(?:[.,]\d{3}){1,2}
        |
        \d+(?:[.,]\d+)?\s*(?:triệu|tr|million)
    )
    \s*(?:₫|đ|vnd|vnđ)?
    """,
    re.IGNORECASE | re.VERBOSE,
)

_TEXT_PHONE_CONTEXT_RE = re.compile(
    r"hotline|tong\s*dai|lien\s*he|tu\s*van|dien\s*thoai|phone|tel|call"
    r"|goi\s*mua|nhan\s*phim|showroom|ho\s*tro|fax"
    r"|(?:\b(?:1800|1900)[.\s-]?\d{3,})",
    re.IGNORECASE,
)

_TEXT_DISCOUNT_CONTEXT_RE = re.compile(
    r"\b(giam|voucher|coupon|qua\s*tang|tang\s*ngay|hoan\s*tien|qr|mua\s*kem"
    r"|phan\s*mem|may\s*huy|bo\s*luu\s*dien|ups|uu\s*dai(?!\s*:?\s*\d))\b",
    re.IGNORECASE,
)

_TEXT_PRICE_LABEL_RE = re.compile(
    r"\bgia\s*(ban|khuyen|khuyen\s*mai|online|sale|tot|dac\s*biet|uu\s*dai)?\b"
    r"|\b(?:khuyen\s*mai|uu\s*dai)(?=\s*:?\s*\d)"
    r"|price|sale\s*price",
    re.IGNORECASE,
)

_FORMATTED_PRICE_TOKEN_RE = re.compile(r"\d{1,3}(?:[.,]\d{3}){1,2}")


def _is_bot_challenge(html: str) -> bool:
    """Return True only for real bot-challenge pages, not CDN mentions."""
    head = html[:5000].lower()
    if "<title>just a moment" in head:
        return True
    if "cf_chl_opt" in head or "cf-browser-verification" in head:
        return True
    # Require 2+ signals to avoid false positives (a product page can
    # mention "captcha" or "unusual traffic" in unrelated context)
    compact = re.sub(r"\s+", " ", head)
    block_hits = sum(1 for p in GOOGLE_BLOCKED_PATTERNS if p in compact)
    return block_hits >= 2


def clean_price_value(value: Any) -> str | None:
    if value is None:
        return None

    # Handle numeric types directly (JSON-LD often returns float like 2990000.0)
    if isinstance(value, (int, float)):
        int_val = int(value)
        if PRICE_RANGE_MIN <= int_val <= PRICE_RANGE_MAX:
            return str(int_val)
        return None

    text = str(value).strip()
    if not text:
        return None

    lower = text.casefold()
    for keyword in CONTACT_KEYWORDS:
        if keyword in lower:
            return PRICE_CONTACT if "liên hệ" in keyword or "lien he" in keyword else text

    # Handle price ranges like "2,990,000 - 3,500,000" → take the first price
    range_match = re.search(
        r"(\d{1,3}(?:[.,]\d{3}){1,2})\s*[-–~]\s*\d{1,3}(?:[.,]\d{3}){1,2}",
        text,
    )
    if range_match:
        digits = re.sub(r"[^\d]", "", range_match.group(1))
        if digits and len(digits) >= 4:
            return digits

    million_match = re.search(r"(\d+(?:[.,]\d+)?)\s*(triệu|tr|million)", text, re.IGNORECASE)
    if million_match:
        number = float(million_match.group(1).replace(",", "."))
        return str(int(number * 1_000_000))

    for match in _FORMATTED_PRICE_TOKEN_RE.finditer(text):
        digits = re.sub(r"[^\d]", "", match.group(0))
        if not digits:
            continue
        value = int(digits)
        if PRICE_RANGE_MIN <= value <= PRICE_RANGE_MAX:
            return str(value)

    # If text looks like a float string (e.g. "2990000.0"), parse as float first
    try:
        float_val = float(text.replace(",", ""))
        if float_val == int(float_val) and PRICE_RANGE_MIN <= float_val <= PRICE_RANGE_MAX:
            return str(int(float_val))
    except (ValueError, OverflowError):
        pass

    normalized_plain = re.sub(r"(?:vnd|vnÄ‘|â‚«|Ä‘|\s)", "", text, flags=re.IGNORECASE)
    if re.search(r"[^\d.,]", normalized_plain):
        return None

    digits = re.sub(r"[^\d]", "", normalized_plain)
    if digits and len(digits) >= 4:
        # Filter out phone numbers (10-11 digits starting with 0)
        if len(digits) in (10, 11) and digits.startswith("0"):
            return None
        value = int(digits)
        if PRICE_RANGE_MIN <= value <= PRICE_RANGE_MAX:
            return digits

    return None


def _normalize_text(text: str) -> str:
    try:
        text = text.encode("latin1").decode("utf-8")
    except UnicodeError:
        pass
    decomposed = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("\u0111", "d").replace("\u0110", "D")
    return re.sub(r"\s+", " ", ascii_text).casefold()


def _is_name_matching_keyword(name: str, keyword: str) -> bool:
    if not keyword or not name:
        return True

    # Normalize name and keyword
    name_norm = _normalize_text(name)
    keyword_norm = _normalize_text(keyword)

    # 1. Accessory check:
    # Common Vietnamese and English accessory / consumable / component keywords
    accessory_words = {
        "muc",
        "toner",
        "cartridge",
        "drum",
        "trong",
        "say",
        "fuser",
        "ru lo",
        "rulo",
        "bao lua",
        "baolua",
        "qua lo",
        "qualo",
        "khay",
        "tray",
        "cap",
        "cable",
        "day",
        "nguon",
        "power",
        "main",
        "card",
        "board",
        "chip",
        "hop muc",
        "hopmuc",
        "linh kien",
        "linhkien",
        "phu kien",
        "phukien",
        "vat tu",
        "vattu",
        "hop",
    }

    # If the user keyword does not mention any accessory word,
    # but the scraped product name does, then it's a mismatched accessory!
    has_accessory_in_keyword = any(w in keyword_norm for w in accessory_words)
    has_accessory_in_name = any(w in name_norm for w in accessory_words)

    if has_accessory_in_name and not has_accessory_in_keyword:
        name_words = set(re.findall(r"\b\w+\b", name_norm))
        if any(aw in name_words for aw in accessory_words):
            logger.debug(
                "_is_name_matching_keyword: rejecting name '%s' as accessory for keyword '%s'",
                name,
                keyword,
            )
            return False

    # 2. Model number check:
    # Extract model-like tokens (alphanumeric with digits) from keyword
    # e.g., "m404dn", "lbp2900", "t800w"
    model_tokens = re.findall(r"\b[a-z]*\d+[a-z]*\b", keyword_norm)
    if not model_tokens:
        # Fallback: check if any significant word from keyword is in name
        skip_words = {"may", "in", "gia", "hp", "canon", "brother", "epson"}
        keyword_words = [w for w in re.findall(r"\b\w{3,}\b", keyword_norm) if w not in skip_words]
        if not keyword_words:
            return True
        return any(w in name_norm for w in keyword_words)

    # If there are model tokens in keyword, at least one MUST be in the name
    name_words_full = set(re.findall(r"\b\w+\b", name_norm))
    return any(m in name_words_full or m in name_norm for m in model_tokens)


def walk_json_ld(obj: Any, keyword: str = "") -> str | None:
    if isinstance(obj, list):
        for item in obj:
            found = walk_json_ld(item, keyword=keyword)
            if found:
                return found
        return None

    if not isinstance(obj, dict):
        return None

    node_type = obj.get("@type") or obj.get("type")
    if isinstance(node_type, list):
        types = {str(item).casefold() for item in node_type}
    else:
        types = {str(node_type).casefold()}

    if types.intersection(
        {
            "product",
            "offer",
            "aggregateoffer",
            "http://schema.org/product",
            "http://schema.org/offer",
            "http://schema.org/aggregateoffer",
        }
    ):
        # Skip if name does not match keyword
        name = obj.get("name")
        if not name:
            props = obj.get("properties", {})
            if isinstance(props, dict):
                name = props.get("name")
        if isinstance(name, list):
            name = name[0] if name else None

        if name and keyword and not _is_name_matching_keyword(str(name), keyword):
            logger.debug(
                "walk_json_ld: skipping product with non-matching name=%s for keyword=%s",
                name,
                keyword,
            )
            return None

        # Skip non-VND currencies (USD, EUR, etc.)
        currency = str(obj.get("priceCurrency", "")).upper()
        if currency and currency not in ("VND", ""):
            logger.debug(
                "walk_json_ld: skipping non-VND currency=%s",
                currency,
            )
            return None

        for key in ("lowPrice", "price", "highPrice"):
            price = clean_price_value(obj.get(key))
            if price:
                return price

        offer_price = walk_json_ld(obj.get("offers"), keyword=keyword)
        if offer_price:
            return offer_price

    graph_price = walk_json_ld(obj.get("@graph"), keyword=keyword)
    if graph_price:
        return graph_price

    for value in obj.values():
        found = walk_json_ld(value, keyword=keyword)
        if found:
            return found

    return None


def extract_price_from_json_ld(script_texts: list[str], keyword: str = "") -> str | None:
    for script in script_texts:
        text = script.strip()
        if not text:
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        price = walk_json_ld(data, keyword=keyword)
        if price:
            return price
    return None


def extract_price_from_text(text: str) -> str:
    lower = text.casefold()
    for keyword in CONTACT_KEYWORDS:
        if keyword in lower:
            return PRICE_CONTACT if "liên hệ" in keyword or "lien he" in keyword else keyword

    candidates: list[int] = []
    for match in PRICE_RE.finditer(text):
        if _is_noise_text_price(text, match):
            continue
        parsed = clean_price_value(match.group(1))
        if not parsed or not parsed.isdigit():
            continue
        value = int(parsed)
        if PRICE_RANGE_MIN <= value <= PRICE_RANGE_MAX:
            candidates.append(value)

    if not candidates:
        return PRICE_NOT_FOUND

    return str(min(candidates))


def _is_noise_text_price(text: str, match: re.Match[str]) -> bool:
    raw = match.group(1)
    raw_digits = re.sub(r"[^\d]", "", raw)
    start = max(0, match.start() - 100)
    end = min(len(text), match.end() + 100)
    context = _normalize_context(text[start:end])

    if _TEXT_PHONE_CONTEXT_RE.search(context):
        if not _TEXT_PRICE_LABEL_RE.search(context):
            return True
        if raw_digits and len(raw_digits) <= 8:
            return True

    if _TEXT_DISCOUNT_CONTEXT_RE.search(context) and not _TEXT_PRICE_LABEL_RE.search(context):
        return True

    return False


def _normalize_context(text: str) -> str:
    try:
        text = text.encode("latin1").decode("utf-8")
    except UnicodeError:
        pass
    decomposed = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("\u0111", "d").replace("\u0110", "D")
    return re.sub(r"\s+", " ", ascii_text).casefold()


async def extract_price(
    page,
    url: str,
    timeout_s: float | None = None,
    keyword: str = "",
    metadata: dict[str, Any] | None = None,
) -> str:
    nav_timeout = int(timeout_s * 1000) if timeout_s else TIMEOUTS.navigation_ms
    try:
        logger.info("Navigating product page. url=%s", url)
        response = await page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=nav_timeout,
        )

        # Check HTTP status — abort on 4xx/5xx error pages
        if response and response.status >= 400:
            logger.info(
                "Playwright: HTTP %d for %s — skipping",
                response.status,
                url,
            )
            return PRICE_NOT_FOUND

        await page.wait_for_timeout(TIMEOUTS.post_nav_wait_ms)

        html = await page.content()
        if _is_bot_challenge(html):
            dump_html(url, html, reason="blocked")
            return PRICE_BLOCKED

        # Check for soft-404 (server returns 200 but page shows error)
        from price_crawler.extractors.cloak import _is_error_page

        if _is_error_page(html):
            logger.info("Playwright: soft-404 at %s", url)
            return PRICE_NOT_FOUND

        # Use unified extraction pipeline on rendered HTML
        from price_crawler.extractors.pipeline import extract_price_from_html

        price = extract_price_from_html(html, url=url, keyword=keyword, metadata=metadata)
        if price:
            logger.info("Price found via pipeline. url=%s price=%s", url, price)
            return price

        # Last resort: text fallback on body text
        body_text = await page.locator("body").inner_text(timeout=TIMEOUTS.body_text_ms)
        price = extract_price_from_text(body_text)
        if price in (PRICE_NOT_FOUND, PRICE_CONTACT):
            dump_html(url, html, reason="no_price")
        logger.info("Price found via text fallback. url=%s price=%s", url, price)
        return price
    except Exception:
        return PRICE_ERROR


def format_vnd(value: str) -> str:
    if value.isdigit():
        return f"{int(value):,}".replace(",", ".")
    return value

from __future__ import annotations

import json
import logging
import re
from typing import Any

from price_crawler.debug_dump import dump_html
from price_crawler.google_search import BLOCKED_PATTERNS
from price_crawler.smart_scanner import smart_scan_price

logger = logging.getLogger(__name__)

CONTACT_KEYWORDS = (
    "liên hệ",
    "lien he",
    "call",
    "gọi ngay",
    "gọi để biết giá",
    "hết hàng",
    "tạm hết hàng",
    "tam het hang",
    "ngừng kinh doanh",
)

PRICE_RE = re.compile(
    r"""
    (?:
        (?:giá|price|sale|khuyến\s*mãi|₫|đ|vnd|vnđ)\s*[:\-]?\s*
    )?
    (
        \d{1,3}(?:[.,]\d{3}){1,4}
        |
        \d+(?:[.,]\d+)?\s*(?:triệu|tr|million)
    )
    \s*(?:₫|đ|vnd|vnđ)?
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Patterns that ONLY appear on actual bot-challenge/interstitial pages.
_CHALLENGE_SIGNATURES = (
    "<title>just a moment",
    "cf_chl_opt",
    "cf-browser-verification",
    "challenges.cloudflare.com",
    "please verify you are a human",
    "access denied",
)


def _is_bot_challenge(html: str) -> bool:
    """Return True only for real bot-challenge pages, not CDN mentions."""
    head = html[:5000].lower()
    if "<title>just a moment" in head:
        return True
    if "cf_chl_opt" in head or "cf-browser-verification" in head:
        return True
    # Also check the old search-block patterns
    compact = re.sub(r"\s+", " ", head)
    block_hits = sum(1 for p in BLOCKED_PATTERNS if p in compact)
    return block_hits >= 1


def clean_price_value(value: Any) -> str | None:
    if value is None:
        return None

    text = str(value).strip()
    if not text:
        return None

    lower = text.casefold()
    for keyword in CONTACT_KEYWORDS:
        if keyword in lower:
            return "Liên hệ" if "liên hệ" in keyword or "lien he" in keyword else text

    # Handle price ranges like "2,990,000 - 3,500,000" → take the first price
    range_match = re.search(
        r"(\d{1,3}(?:[.,]\d{3}){1,4})\s*[-–~]\s*\d{1,3}(?:[.,]\d{3}){1,4}",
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

    digits = re.sub(r"[^\d]", "", text)
    if digits and len(digits) >= 4:
        # Filter out phone numbers (10-11 digits starting with 0)
        if len(digits) in (10, 11) and digits.startswith("0"):
            return None
        return digits

    return None


def walk_json_ld(obj: Any) -> str | None:
    if isinstance(obj, list):
        for item in obj:
            found = walk_json_ld(item)
            if found:
                return found
        return None

    if not isinstance(obj, dict):
        return None

    node_type = obj.get("@type")
    if isinstance(node_type, list):
        types = {str(item).casefold() for item in node_type}
    else:
        types = {str(node_type).casefold()}

    if types.intersection({"product", "offer", "aggregateoffer"}):
        for key in ("price", "lowPrice", "highPrice"):
            price = clean_price_value(obj.get(key))
            if price:
                return price

        offer_price = walk_json_ld(obj.get("offers"))
        if offer_price:
            return offer_price

    graph_price = walk_json_ld(obj.get("@graph"))
    if graph_price:
        return graph_price

    for value in obj.values():
        found = walk_json_ld(value)
        if found:
            return found

    return None


def extract_price_from_json_ld(script_texts: list[str]) -> str | None:
    for script in script_texts:
        text = script.strip()
        if not text:
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        price = walk_json_ld(data)
        if price:
            return price
    return None


def extract_price_from_text(text: str) -> str:
    lower = text.casefold()
    for keyword in CONTACT_KEYWORDS:
        if keyword in lower:
            return "Liên hệ" if "liên hệ" in keyword or "lien he" in keyword else keyword

    candidates: list[int] = []
    for match in PRICE_RE.finditer(text):
        parsed = clean_price_value(match.group(1))
        if not parsed or not parsed.isdigit():
            continue
        value = int(parsed)
        if 1_000 <= value <= 500_000_000:
            candidates.append(value)

    if not candidates:
        return "N/A"

    return str(min(candidates))


async def extract_price(page, url: str) -> str:
    try:
        logger.info("Navigating product page. url=%s", url)
        await page.goto(url, wait_until="domcontentloaded", timeout=35_000)
        await page.wait_for_timeout(800)

        html = await page.content()
        if _is_bot_challenge(html):
            dump_html(url, html, reason="blocked")
            return "Bị chặn"

        script_texts = await page.locator('script[type="application/ld+json"]').all_text_contents()
        price = extract_price_from_json_ld(script_texts)
        if price:
            logger.info("Price found via JSON-LD. url=%s price=%s", url, price)
            return price

        # ② Microdata meta tags (quick check)
        for selector in (
            '[itemprop="price"]',
            '[property="product:price:amount"]',
            'meta[itemprop="price"]',
            'meta[property="product:price:amount"]',
        ):
            locator = page.locator(selector).first
            if await locator.count():
                content = await locator.get_attribute("content")
                text = content or await locator.inner_text(timeout=5_000)
                price = clean_price_value(text)
                if price:
                    logger.info("Price found via microdata. url=%s price=%s", url, price)
                    return price

        # ③ Smart scan — parse rendered HTML for price text patterns
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "lxml")
        price = smart_scan_price(soup)
        if price:
            logger.info("Price found via smart-scan. url=%s price=%s", url, price)
            return price

        # ④ Last resort text fallback
        body_text = await page.locator("body").inner_text(timeout=10_000)
        price = extract_price_from_text(body_text)
        if price in ("N/A", "Liên hệ"):
            dump_html(url, html, reason="no_price")
        logger.info("Price found via text fallback. url=%s price=%s", url, price)
        return price
    except Exception:
        return "Lỗi"


def format_vnd(value: str) -> str:
    if value.isdigit():
        return f"{int(value):,}".replace(",", ".")
    return value

from __future__ import annotations

import re

from price_crawler.core.constants import (
    MIN_CREDIBLE_PRICE,
    PRICE_BLOCKED,
    PRICE_CONTACT,
    PRICE_DISCONTINUED,
    PRICE_ERROR,
    PRICE_NOT_FOUND,
)
from price_crawler.core.models import STATUS_BLOCKED, STATUS_ERROR, CrawlResult
from price_crawler.core.price_quality import parse_price_value

RESULT_FILTER_TOP_PAGES = "top_pages"
RESULT_FILTER_PRICED_ONLY = "priced_only"

_STATUS_ONLY_TOKENS = (
    "call",
    "contact",
    "liên hệ",
    "lien he",
    "ngừng kinh doanh",
    "ngung kinh doanh",
    "ngừng kd",
    "ngung kd",
    "discontinued",
)


def is_status_only_price(price: str | None) -> bool:
    if not price:
        return False
    if price in (PRICE_CONTACT, PRICE_DISCONTINUED):
        return True
    price_text = str(price).strip().lower()
    return any(token in price_text for token in _STATUS_ONLY_TOKENS)


def is_displayable_result(
    result: CrawlResult,
    *,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
) -> bool:
    """Return True when a result is useful enough to show in UI/output."""
    if result.status in (STATUS_BLOCKED, STATUS_ERROR):
        return False
    if not result.price:
        return False
    if result.price in (PRICE_NOT_FOUND, PRICE_BLOCKED, PRICE_ERROR):
        return False

    if is_status_only_price(result.price):
        return result_filter_mode != RESULT_FILTER_PRICED_ONLY
    price_text = str(result.price).strip().lower()
    try:
        return parse_price_value(result.price) is not None
    except (ValueError, TypeError):
        digits = re.sub(r"\D", "", price_text)
        return bool(digits) and int(digits) >= MIN_CREDIBLE_PRICE


def has_numeric_price(result: CrawlResult) -> bool:
    """Return True if the result has a valid numeric price."""
    if result.status in (STATUS_BLOCKED, STATUS_ERROR):
        return False
    if not result.price:
        return False
    if result.price in (
        PRICE_NOT_FOUND,
        PRICE_BLOCKED,
        PRICE_ERROR,
        PRICE_CONTACT,
        PRICE_DISCONTINUED,
    ):
        return False
    if is_status_only_price(result.price):
        return False
    price_text = str(result.price).strip().lower()
    try:
        return parse_price_value(result.price) is not None
    except (ValueError, TypeError):
        digits = re.sub(r"\D", "", price_text)
        return bool(digits) and int(digits) >= MIN_CREDIBLE_PRICE


def rejection_reason(result: CrawlResult) -> str:
    """Human-readable reason why a CrawlResult was rejected."""
    if result.status == STATUS_BLOCKED:
        return "blocked"
    if result.status == STATUS_ERROR:
        return f"error: {result.error or 'unknown'}"
    if result.price in (PRICE_NOT_FOUND, PRICE_BLOCKED, PRICE_ERROR):
        return f"bad_price: {result.price}"
    if result.price == PRICE_CONTACT:
        return "contact_only"
    if result.price == PRICE_DISCONTINUED:
        return "discontinued"
    if is_status_only_price(result.price):
        return "status_only"
    try:
        if int(result.price) < MIN_CREDIBLE_PRICE:
            return f"below_threshold: {result.price}"
    except (ValueError, TypeError):
        pass
    return "unknown"


def as_visible_failure(result: CrawlResult) -> CrawlResult:
    """Keep a relevant URL visible when price extraction failed."""
    if result.status == STATUS_BLOCKED:
        price = PRICE_BLOCKED
    elif result.status == STATUS_ERROR:
        price = PRICE_ERROR
    elif result.price in (PRICE_CONTACT, PRICE_DISCONTINUED):
        price = result.price
    else:
        price = PRICE_NOT_FOUND
    return CrawlResult(
        url=result.url,
        price=price,
        status=result.status,
        error=result.error,
        evidence=result.evidence,
        confidence=0.0,
        warning=result.warning,
    )

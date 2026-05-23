from __future__ import annotations

import logging
import re
from statistics import median

from price_crawler.core.constants import (
    MIN_CREDIBLE_PRICE,
    PRICE_BLOCKED,
    PRICE_CONTACT,
    PRICE_DISCONTINUED,
    PRICE_ERROR,
    PRICE_NOT_FOUND,
)
from price_crawler.core.models import STATUS_OK, CrawlResult

logger = logging.getLogger(__name__)

OUTLIER_LOW_RATIO = 0.55
OUTLIER_HIGH_RATIO = 1.75


def parse_price_value(price: str | int | None) -> int | None:
    """Convert a displayed price into an integer VND value."""
    if price is None:
        return None
    if isinstance(price, int):
        return price if price >= MIN_CREDIBLE_PRICE else None

    text = str(price).strip()
    if not text or text in {
        PRICE_NOT_FOUND,
        PRICE_BLOCKED,
        PRICE_ERROR,
        PRICE_CONTACT,
        PRICE_DISCONTINUED,
    }:
        return None
    if any(token in text.lower() for token in ("call", "contact", "liên hệ", "lien he")):
        return None

    digits = re.sub(r"\D", "", text)
    if not digits:
        return None
    value = int(digits)
    if value < MIN_CREDIBLE_PRICE:
        return None
    return value


def set_price_evidence(
    result: CrawlResult,
    *,
    evidence: str,
    confidence: float,
) -> CrawlResult:
    result.evidence = evidence
    result.confidence = max(0.0, min(1.0, confidence))
    return result


def annotate_price_outliers(
    keyword: str,
    results: list[CrawlResult],
    *,
    outlier_low_ratio: float = OUTLIER_LOW_RATIO,
    outlier_high_ratio: float = OUTLIER_HIGH_RATIO,
) -> list[CrawlResult]:
    """Flag prices that are far away from the keyword's peer-price median.

    This does not delete results. The crawler cannot know absolute truth from
    one web page, so suspicious prices are kept visible with a review warning.
    """
    priced: list[tuple[CrawlResult, int]] = []
    for result in results:
        if result.status != STATUS_OK:
            continue
        value = parse_price_value(result.price)
        if value is not None:
            priced.append((result, value))

    if len(priced) < 3:
        return results

    peer_median = int(median(value for _, value in priced))
    if peer_median <= 0:
        return results

    low_cutoff = int(peer_median * outlier_low_ratio)
    high_cutoff = int(peer_median * outlier_high_ratio)

    for result, value in priced:
        if value < low_cutoff:
            _append_warning(result, f"outlier_low: median={peer_median}")
            result.confidence = min(result.confidence or 0.0, 0.45)
            logger.info(
                "PRICE_OUTLIER keyword=%s direction=low price=%s median=%s url=%s",
                keyword,
                value,
                peer_median,
                result.url,
            )
        elif value > high_cutoff:
            _append_warning(result, f"outlier_high: median={peer_median}")
            result.confidence = min(result.confidence or 0.0, 0.45)
            logger.info(
                "PRICE_OUTLIER keyword=%s direction=high price=%s median=%s url=%s",
                keyword,
                value,
                peer_median,
                result.url,
            )
    return results


def _append_warning(result: CrawlResult, warning: str) -> None:
    if not result.warning:
        result.warning = warning
        return
    if warning not in result.warning:
        result.warning = f"{result.warning}; {warning}"

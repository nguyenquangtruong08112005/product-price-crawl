from __future__ import annotations

import logging
from statistics import median

from price_crawler.core.models import STATUS_OK, CrawlResult
from price_crawler.core.price_quality import parse_price_value

logger = logging.getLogger(__name__)


def detect_outlier_results(
    results: list[CrawlResult],
    *,
    outlier_low_ratio: float = 0.55,
    outlier_high_ratio: float = 1.75,
) -> list[CrawlResult]:
    """Return results whose price deviates significantly from the peer median."""
    priced: list[tuple[CrawlResult, int]] = []
    for result in results:
        if result.status != STATUS_OK:
            continue
        value = parse_price_value(result.price)
        if value is not None:
            priced.append((result, value))

    if len(priced) < 3:
        return []

    peer_median = int(median(value for _, value in priced))
    if peer_median <= 0:
        return []

    low_cutoff = int(peer_median * outlier_low_ratio)
    high_cutoff = int(peer_median * outlier_high_ratio)

    outliers: list[CrawlResult] = []
    for result, value in priced:
        if value < low_cutoff or value > high_cutoff:
            outliers.append(result)
            logger.info(
                "OUTLIER_DETECTED price=%s median=%s url=%s",
                value,
                peer_median,
                result.url,
            )
    return outliers

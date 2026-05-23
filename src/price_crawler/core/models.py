from __future__ import annotations

from dataclasses import dataclass, field

from price_crawler.core.constants import PRICE_NOT_FOUND

STATUS_OK = "ok"
STATUS_NOT_FOUND = "not_found"
STATUS_BLOCKED = "blocked"
STATUS_ERROR = "error"


@dataclass(slots=True)
class CrawlResult:
    url: str = ""
    price: str = PRICE_NOT_FOUND
    status: str = STATUS_NOT_FOUND
    error: str | None = None
    evidence: str = ""
    confidence: float = 0.0
    warning: str = ""
    source: str = "live"
    verified: bool = False
    extracted_at: str = ""
    verified_at: str | None = None
    serp_price: int | None = None
    product_page_price: int | None = None
    price_delta_percent: float | None = None



@dataclass(slots=True)
class KeywordResult:
    keyword: str
    results: list[CrawlResult] = field(default_factory=list)
    elapsed_seconds: float | None = None
    completed_at: str | None = None

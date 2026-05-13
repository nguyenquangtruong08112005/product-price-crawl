from __future__ import annotations

from dataclasses import dataclass, field

STATUS_OK = "ok"
STATUS_NOT_FOUND = "not_found"
STATUS_BLOCKED = "blocked"
STATUS_ERROR = "error"


@dataclass(slots=True)
class CrawlResult:
    url: str = "N/A"
    price: str = "N/A"
    status: str = STATUS_NOT_FOUND
    error: str | None = None


@dataclass(slots=True)
class KeywordResult:
    keyword: str
    results: list[CrawlResult] = field(default_factory=list)

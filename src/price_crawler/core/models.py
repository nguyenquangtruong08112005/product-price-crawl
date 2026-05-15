from __future__ import annotations

from dataclasses import dataclass, field

STATUS_OK = "ok"
STATUS_NOT_FOUND = "not_found"
STATUS_BLOCKED = "blocked"
STATUS_ERROR = "error"


@dataclass(slots=True)
class CrawlResult:
    url: str = ""
    price: str = "Không có sản phẩm"
    status: str = STATUS_NOT_FOUND
    error: str | None = None


@dataclass(slots=True)
class KeywordResult:
    keyword: str
    results: list[CrawlResult] = field(default_factory=list)

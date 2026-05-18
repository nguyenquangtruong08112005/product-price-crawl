from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

from price_crawler.core.constants import PRICE_NOT_FOUND
from price_crawler.core.models import STATUS_OK, CrawlResult, KeywordResult
from price_crawler.core.price_quality import parse_price_value


@dataclass(frozen=True, slots=True)
class DomainSummary:
    domain: str
    primary: CrawlResult | None
    results: tuple[CrawlResult, ...]

    @property
    def extra_count(self) -> int:
        return max(0, len(self.results) - 1)


def result_domain(result: CrawlResult) -> str:
    """Infer the owning domain for a crawl result."""
    url = (result.url or "").strip()
    if not url:
        return "unknown"
    marker = "Không tìm thấy trên "
    if url.lower().startswith(marker.lower()):
        return url[len(marker) :].strip().lower().removeprefix("www.")

    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    return host.removeprefix("www.")


def summarize_keyword_result(
    result: KeywordResult,
    *,
    domains: list[str] | None = None,
    max_domains: int = 5,
) -> list[DomainSummary]:
    grouped: dict[str, list[CrawlResult]] = {}
    order: list[str] = []

    for item in result.results:
        domain = result_domain(item)
        if not domain:
            continue
        if domain not in grouped:
            grouped[domain] = []
            order.append(domain)
        grouped[domain].append(item)

    if domains:
        display_domains = [domain.lower().removeprefix("www.") for domain in domains]
    else:
        display_domains = order[:max_domains]

    summaries: list[DomainSummary] = []
    for domain in display_domains[:max_domains]:
        items = tuple(grouped.get(domain, []))
        summaries.append(
            DomainSummary(
                domain=domain,
                primary=_pick_primary(items),
                results=items,
            )
        )
    return summaries


def infer_result_domains(
    results: list[KeywordResult],
    *,
    max_domains: int = 5,
) -> list[str]:
    domains: list[str] = []
    seen: set[str] = set()
    for result in results:
        for item in result.results:
            domain = result_domain(item)
            if not domain or domain in seen:
                continue
            seen.add(domain)
            domains.append(domain)
            if len(domains) >= max_domains:
                return domains
    return domains


def _pick_primary(results: tuple[CrawlResult, ...]) -> CrawlResult | None:
    if not results:
        return None
    return max(
        enumerate(results),
        key=lambda item: (*_primary_score(item[1]), -item[0]),
    )[1]


def _primary_score(result: CrawlResult) -> tuple[int, float]:
    numeric = parse_price_value(result.price)
    has_price = numeric is not None
    is_ok = result.status == STATUS_OK
    warning_penalty = -1 if result.warning else 0
    not_found_penalty = -1 if result.price == PRICE_NOT_FOUND else 0
    return (
        1 if is_ok and has_price else 0,
        result.confidence + warning_penalty + not_found_penalty,
    )

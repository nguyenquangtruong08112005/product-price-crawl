from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from price_crawler.core.constants import MAX_EXCEL_RESULTS
from price_crawler.core.models import CrawlResult, KeywordResult
from price_crawler.core.result_grouping import (
    DomainSummary,
    summarize_keyword_result,
)
from price_crawler.extractors.price import format_vnd

# Dynamic headers — base columns + up to MAX_EXCEL_RESULTS web columns

BASE_HEADERS = ["STT", "Keyword", "Thời gian"]


def _build_headers(count: int) -> list[str]:
    """Build header row for *count* web result columns."""
    headers = list(BASE_HEADERS)
    for i in range(1, count + 1):
        headers.extend([f"Web {i}", f"Giá Web {i}"])
    return headers


def _build_summary_headers(domains: list[str]) -> list[str]:
    headers = list(BASE_HEADERS)
    for idx, domain in enumerate(domains, start=1):
        label = domain or f"Domain {idx}"
        headers.extend([label, f"Giá {label}"])
    return headers


class ExcelWriter:
    def __init__(
        self,
        path: str | Path,
        *,
        max_results_per_keyword: int = MAX_EXCEL_RESULTS,
        summary_domains: list[str] | None = None,
        license_notice: str = "",
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_results_per_keyword = max(1, max_results_per_keyword)
        self.summary_domains = [
            domain.lower().removeprefix("www.") for domain in (summary_domains or []) if domain
        ][: self.max_results_per_keyword]
        self.license_notice = license_notice.strip()
        self._max_cols = 0  # tracks widest row seen so far
        self._init_workbook()

    @property
    def _initial_cols(self) -> int:
        return min(5, self.max_results_per_keyword)

    def _limit_results(self, results: list[CrawlResult]) -> list[CrawlResult]:
        return results[: self.max_results_per_keyword]

    def _init_workbook(self) -> None:
        wb = Workbook()
        ws = wb.active
        ws.title = "Summary"
        details = wb.create_sheet("Details")
        details.append(_build_details_headers())
        _write_license_notice(wb, self.license_notice)

        initial_domains = self.summary_domains or [
            f"Domain {i}" for i in range(1, self._initial_cols + 1)
        ]
        ws.append(_build_summary_headers(initial_domains))
        _resize_columns(ws, len(initial_domains))
        _resize_details_columns(details)
        self._max_cols = len(initial_domains)
        wb.save(self.path)

    def append_keyword_result(self, index: int, result: KeywordResult) -> None:
        wb = load_workbook(self.path)
        ws = wb["Summary"]
        details = wb["Details"] if "Details" in wb.sheetnames else wb.create_sheet("Details")
        if details.max_row == 1 and details["A1"].value is None:
            details.append(_build_details_headers())
        _write_license_notice(wb, self.license_notice)

        domains = self.summary_domains or None
        summaries = summarize_keyword_result(
            result,
            domains=domains,
            max_domains=self.max_results_per_keyword,
        )
        self._ensure_summary_headers(ws, summaries)
        ws.append(_summary_row(index, result, summaries))
        _append_details_rows(details, index, result)

        _resize_columns(ws, self._max_cols)
        _resize_details_columns(details)
        wb.save(self.path)

    def write_all(
        self,
        keywords: list[str],
        results_matrix: dict[str, list[CrawlResult]],
    ) -> None:
        """Rebuild the entire workbook from a keyword → results dict.

        Used by domain-first batch mode: after each domain finishes,
        the full sheet is rewritten with all accumulated results so far.
        This ensures partial results survive crashes.
        """
        # Determine widest row
        max_cols = max(
            (len(self._limit_results(r)) for r in results_matrix.values() if r),
            default=self._initial_cols,
        )
        max_cols = max(max_cols, self._initial_cols)
        self._max_cols = max_cols

        wb = Workbook()
        ws = wb.active
        ws.title = "Summary"
        details = wb.create_sheet("Details")
        details.append(_build_details_headers())
        _write_license_notice(wb, self.license_notice)

        if self.summary_domains:
            summary_domains = self.summary_domains
        else:
            summary_domains = [f"Domain {i}" for i in range(1, max_cols + 1)]
        ws.append(_build_summary_headers(summary_domains))
        self._max_cols = len(summary_domains)

        for idx, kw in enumerate(keywords, start=1):
            result = KeywordResult(keyword=kw, results=results_matrix.get(kw, []))
            summaries = summarize_keyword_result(
                result,
                domains=self.summary_domains or None,
                max_domains=self.max_results_per_keyword,
            )
            ws.append(_summary_row(idx, result, summaries))
            _append_details_rows(details, idx, result)

        _resize_columns(ws, self._max_cols)
        _resize_details_columns(details)
        wb.save(self.path)

    def _ensure_summary_headers(
        self,
        ws: Worksheet,
        summaries: list[DomainSummary],
    ) -> None:
        if self.summary_domains:
            return
        if len(summaries) <= self._max_cols:
            return
        self._max_cols = len(summaries)
        headers = _build_summary_headers([summary.domain for summary in summaries])
        for col_idx, header in enumerate(headers, start=1):
            ws.cell(row=1, column=col_idx, value=header)


def _resize_columns(ws: Worksheet, n_results: int) -> None:
    max_col = 3 + n_results * 2
    _autosize_columns(
        ws,
        min_widths={1: 8, 2: 16, 3: 14},
        max_widths={2: 42, 3: 22, **{4 + i * 2: 72 for i in range(n_results)}},
        max_col=max_col,
    )


def _summary_row(
    index: int,
    result: KeywordResult,
    summaries: list[DomainSummary],
) -> list[str | int]:
    row: list[str | int] = [index, result.keyword, result.completed_at or ""]
    for summary in summaries:
        primary = summary.primary
        if primary is None:
            row.extend(["", ""])
            continue
        price = format_vnd(primary.price)
        if summary.extra_count:
            price = f"{price} (+{summary.extra_count})"
        row.extend([primary.url, price])
    return row


def _build_details_headers() -> list[str]:
    return [
        "STT",
        "Keyword",
        "Domain",
        "Rank",
        "URL",
        "Giá",
        "Evidence",
        "Confidence",
        "Warning",
        "Nguồn",
        "Xác minh",
        "Thời gian bóc tách",
        "Thời gian xác minh",
        "Giá SERP",
        "Giá Live",
        "Chênh lệch (%)",
    ]


def _append_details_rows(ws: Worksheet, index: int, result: KeywordResult) -> None:
    from price_crawler.core.result_grouping import result_domain

    per_domain_rank: dict[str, int] = {}
    for item in result.results:
        domain = result_domain(item)
        if not domain:
            domain = "unknown"
        rank = per_domain_rank.get(domain, 0) + 1
        per_domain_rank[domain] = rank

        xac_minh = "Đã xác minh" if item.verified else "Chưa xác minh"
        serp_price_formatted = (
            format_vnd(str(item.serp_price)) if item.serp_price is not None else ""
        )
        live_price_formatted = (
            format_vnd(str(item.product_page_price))
            if item.product_page_price is not None
            else ""
        )
        delta_formatted = (
            f"{item.price_delta_percent:.1f}%"
            if item.price_delta_percent is not None
            else ""
        )

        ws.append(
            [
                index,
                result.keyword,
                domain,
                rank,
                item.url,
                format_vnd(item.price),
                item.evidence,
                item.confidence,
                item.warning,
                item.source,
                xac_minh,
                item.extracted_at,
                item.verified_at or "",
                serp_price_formatted,
                live_price_formatted,
                delta_formatted,
            ]
        )


def _resize_details_columns(ws: Worksheet) -> None:
    widths = {
        1: 8,
        2: 16,
        3: 18,
        4: 8,
        5: 32,
        6: 14,
        7: 24,
        8: 12,
        9: 16,
        10: 12,
        11: 12,
        12: 20,
        13: 20,
        14: 14,
        15: 14,
        16: 16,
    }
    _autosize_columns(
        ws,
        min_widths=widths,
        max_widths={5: 84, 7: 64, 9: 48},
        max_col=16,
    )


def _write_license_notice(wb: Workbook, notice: str) -> None:
    if not notice:
        return
    sheet_name = "Ban quyen"
    ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.create_sheet(sheet_name)
    ws["A1"] = "Thong tin ban quyen"
    ws["A2"] = notice
    ws["A3"] = "File nay duoc tao tu Product Price Crawler."
    ws.column_dimensions["A"].width = 96



def _autosize_columns(
    ws: Worksheet,
    *,
    min_widths: dict[int, int],
    max_widths: dict[int, int],
    max_col: int,
) -> None:
    for col_idx in range(1, max_col + 1):
        max_len = 0
        for row in ws.iter_rows(
            min_col=col_idx,
            max_col=col_idx,
            values_only=True,
        ):
            value = row[0]
            if value is None:
                continue
            max_len = max(max_len, len(str(value)))
        width = max(min_widths.get(col_idx, 12), min(max_len + 2, max_widths.get(col_idx, 36)))
        _set_col_width(ws, col_idx, width)


def _set_col_width(ws: Worksheet, col_idx: int, width: int) -> None:
    """Set column width by 1-based index (handles AA, AB, etc.)."""
    from openpyxl.utils import get_column_letter

    letter = get_column_letter(col_idx)
    ws.column_dimensions[letter].width = width


def _format_elapsed(seconds: float | None) -> str:
    if seconds is None:
        return ""
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes = int(seconds // 60)
    remainder = seconds - minutes * 60
    return f"{minutes}m {remainder:.0f}s"

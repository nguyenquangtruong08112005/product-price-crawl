from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from price_crawler.models import KeywordResult
from price_crawler.price_extractor import format_vnd

HEADERS = [
    "STT",
    "Keyword",
    "Web 1",
    "Giá Web 1",
    "Web 2",
    "Giá Web 2",
    "Web 3",
    "Giá Web 3",
    "Web 4",
    "Giá Web 4",
    "Web 5",
    "Giá Web 5",
]


class ExcelWriter:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_workbook()

    def _init_workbook(self) -> None:
        wb = Workbook()
        ws = wb.active
        ws.title = "Prices"
        ws.append(HEADERS)
        _resize_columns(ws)
        wb.save(self.path)

    def append_keyword_result(self, index: int, result: KeywordResult) -> None:
        wb = load_workbook(self.path)
        ws = wb.active
        row: list[str | int] = [index, result.keyword]

        normalized_results = result.results[:5]
        for item in normalized_results:
            row.extend([item.url, format_vnd(item.price)])

        for _ in range(5 - len(normalized_results)):
            row.extend(["N/A", "N/A"])

        ws.append(row)
        _resize_columns(ws)
        wb.save(self.path)


def _resize_columns(ws: Worksheet) -> None:
    widths = {
        "A": 8,
        "B": 34,
        "C": 52,
        "D": 16,
        "E": 52,
        "F": 16,
        "G": 52,
        "H": 16,
        "I": 52,
        "J": 16,
        "K": 52,
        "L": 16,
    }
    for column, width in widths.items():
        ws.column_dimensions[column].width = width

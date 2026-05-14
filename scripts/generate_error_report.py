from __future__ import annotations

import argparse
import csv
import html
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from openpyxl import load_workbook

DEFAULT_INPUT = Path("output") / "prices.xlsx"
DEFAULT_REPORT_DIR = Path("reports") / "error-summary"
ERROR_STATUSES = {"N/A", "Lỗi", "Bị chặn", "Ngừng KD", "Liên hệ"}
MOJIBAKE_ERROR_STATUSES = {
    "Lá»—i": "Lỗi",
    "Bá»‹ cháº·n": "Bị chặn",
    "Ngá»«ng KD": "Ngừng KD",
    "LiÃªn há»‡": "Liên hệ",
}


@dataclass(slots=True)
class ErrorRecord:
    row_number: int
    keyword: str
    web_slot: str
    url: str
    domain: str
    status: str


def normalize_status(value: object) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        return "N/A"
    return MOJIBAKE_ERROR_STATUSES.get(text, text)


def is_error_status(status: str) -> bool:
    if status in ERROR_STATUSES:
        return True
    return not _looks_like_price(status)


def _looks_like_price(value: str) -> bool:
    digits = "".join(ch for ch in value if ch.isdigit())
    return len(digits) >= 4


def extract_domain(url: str) -> str:
    if not url or url.upper() == "N/A":
        return "N/A"
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    return host[4:] if host.startswith("www.") else host or "N/A"


def load_error_records(
    path: Path,
    *,
    sheet: str | None = None,
) -> tuple[int, int, list[ErrorRecord]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    worksheet = workbook[sheet] if sheet else workbook.active
    rows = worksheet.iter_rows(values_only=True)
    headers = next(rows, None)
    if not headers:
        return 0, 0, []

    header_map = {
        str(header).strip(): index
        for index, header in enumerate(headers)
        if isinstance(header, str) and header.strip()
    }
    keyword_index = header_map.get("Keyword")

    records: list[ErrorRecord] = []
    total_slots = 0
    total_keywords = 0
    for row_number, row in enumerate(rows, start=2):
        keyword = _safe_cell(row, keyword_index)
        if not keyword:
            continue
        total_keywords += 1

        for slot in range(1, 6):
            url = _safe_cell(row, header_map.get(f"Web {slot}"))
            status = _slot_status(row, header_map, slot)

            total_slots += 1
            if not is_error_status(status):
                continue

            records.append(
                ErrorRecord(
                    row_number=row_number,
                    keyword=keyword,
                    web_slot=f"Web {slot}",
                    url=url or "N/A",
                    domain=extract_domain(url),
                    status=status or "N/A",
                )
            )

    return total_keywords, total_slots, records


def write_csv(path: Path, records: list[ErrorRecord]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["row_number", "keyword", "web_slot", "domain", "status", "url"])
        for record in records:
            writer.writerow(
                [
                    record.row_number,
                    record.keyword,
                    record.web_slot,
                    record.domain,
                    record.status,
                    record.url,
                ]
            )


def write_html(
    path: Path,
    *,
    source_file: Path,
    total_keywords: int,
    total_slots: int,
    records: list[ErrorRecord],
) -> None:
    by_status = Counter(record.status for record in records)
    by_domain = Counter(record.domain for record in records)
    success_slots = total_slots - len(records)

    content = f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <title>Price Crawl Error Summary</title>
  <style>
    body {{ font-family: Arial, sans-serif; margin: 24px; color: #17202a; }}
    h1, h2 {{ margin-bottom: 8px; }}
    .meta {{ color: #5d6d7e; margin-bottom: 20px; }}
    .cards {{ display: grid; grid-template-columns: repeat(4, minmax(140px, 1fr)); gap: 12px; }}
    .card {{ border: 1px solid #d6dbdf; border-radius: 8px; padding: 12px; }}
    .card .num {{ font-size: 28px; font-weight: 700; }}
    .bar-row {{
      display: grid;
      grid-template-columns: 220px 1fr 60px;
      gap: 10px;
      align-items: center;
      margin: 8px 0;
    }}
    .bar-bg {{ background: #edf2f7; border-radius: 999px; overflow: hidden; height: 18px; }}
    .bar {{ background: #c0392b; height: 18px; }}
    table {{ border-collapse: collapse; width: 100%; margin-top: 12px; font-size: 13px; }}
    th, td {{ border: 1px solid #d6dbdf; padding: 8px; text-align: left; vertical-align: top; }}
    th {{ background: #f4f6f7; }}
    a {{ color: #1f618d; }}
    .status {{ font-weight: 700; }}
  </style>
</head>
<body>
  <h1>Price Crawl Error Summary</h1>
  <div class="meta">Source: {html.escape(str(source_file))}</div>
  <div class="cards">
    <div class="card"><div>Total keywords</div><div class="num">{total_keywords}</div></div>
    <div class="card"><div>Total web slots</div><div class="num">{total_slots}</div></div>
    <div class="card"><div>Error slots</div><div class="num">{len(records)}</div></div>
    <div class="card"><div>Success slots</div><div class="num">{success_slots}</div></div>
  </div>

  <h2>Errors By Status</h2>
  {_render_bars(by_status)}

  <h2>Errors By Domain</h2>
  {_render_bars(by_domain, limit=20)}

  <h2>Error Details</h2>
  <table>
    <thead>
      <tr>
        <th>Excel row</th>
        <th>Keyword</th>
        <th>Slot</th>
        <th>Domain</th>
        <th>Status</th>
        <th>URL</th>
      </tr>
    </thead>
    <tbody>
      {_render_rows(records)}
    </tbody>
  </table>
</body>
</html>
"""
    path.write_text(content, encoding="utf-8")


def _render_bars(counter: Counter[str], *, limit: int | None = None) -> str:
    if not counter:
        return "<p>No errors.</p>"
    items = counter.most_common(limit)
    max_count = max(counter.values()) or 1
    rows = []
    for label, count in items:
        width = int(count / max_count * 100)
        rows.append(
            '<div class="bar-row">'
            f"<div>{html.escape(label)}</div>"
            f'<div class="bar-bg"><div class="bar" style="width:{width}%"></div></div>'
            f"<div>{count}</div>"
            "</div>"
        )
    return "\n".join(rows)


def _render_rows(records: list[ErrorRecord]) -> str:
    rows = []
    for record in records:
        url = html.escape(record.url)
        if record.url.startswith(("http://", "https://")):
            link = f'<a href="{url}">{url}</a>'
        else:
            link = url
        rows.append(
            "<tr>"
            f"<td>{record.row_number}</td>"
            f"<td>{html.escape(record.keyword)}</td>"
            f"<td>{html.escape(record.web_slot)}</td>"
            f"<td>{html.escape(record.domain)}</td>"
            f'<td class="status">{html.escape(record.status)}</td>'
            f"<td>{link}</td>"
            "</tr>"
        )
    return "\n".join(rows)


def _safe_cell(row: tuple[object, ...], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    value = row[index]
    return "" if value is None else str(value).strip()


def _slot_status(row: tuple[object, ...], header_map: dict[str, int], slot: int) -> str:
    for header in (f"Giá Web {slot}", f"GiÃ¡ Web {slot}"):
        index = header_map.get(header)
        if index is not None:
            return normalize_status(row[index])
    return ""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate an HTML/CSV error report from crawl results.",
    )
    parser.add_argument("--file", type=Path, default=DEFAULT_INPUT, help="Input Excel file.")
    parser.add_argument("--sheet", default=None, help="Sheet name. Default: active sheet.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_REPORT_DIR,
        help="Output directory.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not args.file.exists():
        raise FileNotFoundError(f"Input Excel file not found: {args.file}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    total_keywords, total_slots, records = load_error_records(args.file, sheet=args.sheet)

    csv_path = args.out_dir / "error_details.csv"
    html_path = args.out_dir / "error_summary.html"
    write_csv(csv_path, records)
    write_html(
        html_path,
        source_file=args.file,
        total_keywords=total_keywords,
        total_slots=total_slots,
        records=records,
    )

    print(f"Generated: {html_path}")
    print(f"Generated: {csv_path}")
    print(f"Total keywords: {total_keywords}")
    print(f"Total web slots: {total_slots}")
    print(f"Error slots: {len(records)}")


if __name__ == "__main__":
    main()

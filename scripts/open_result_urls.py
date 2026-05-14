from __future__ import annotations

import argparse
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

from openpyxl import load_workbook

DEFAULT_RESULT_FILE = Path("output") / "prices.xlsx"
WEB_HEADERS = {"Web 1", "Web 2", "Web 3", "Web 4", "Web 5"}
SKIP_VALUES = {"", "N/A", "NA", "NONE", "NULL", "Lỗi", "Bị chặn", "Liên hệ"}


def is_http_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if text.upper() in SKIP_VALUES:
        return False
    parsed = urlparse(text)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def read_result_urls(path: Path, *, sheet: str | None = None) -> list[tuple[int, str, str]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    worksheet = workbook[sheet] if sheet else workbook.active

    rows = worksheet.iter_rows(values_only=True)
    headers = next(rows, None)
    if not headers:
        return []

    keyword_index = _find_header_index(headers, "Keyword")
    web_indexes = [
        index
        for index, header in enumerate(headers)
        if isinstance(header, str) and header.strip() in WEB_HEADERS
    ]
    if not web_indexes:
        raise ValueError("Could not find Web 1..Web 5 columns in the Excel file.")

    urls: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    for row_number, row in enumerate(rows, start=2):
        keyword = _safe_cell(row, keyword_index)
        for index in web_indexes:
            url = _safe_cell(row, index).strip()
            if not is_http_url(url) or url in seen:
                continue
            seen.add(url)
            urls.append((row_number, keyword, url))

    return urls


def open_urls(
    urls: list[tuple[int, str, str]],
    *,
    start: int,
    limit: int | None,
    batch_size: int,
    delay: float,
    dry_run: bool,
    no_pause: bool,
) -> None:
    selected = urls[start - 1 :]
    if limit is not None:
        selected = selected[:limit]

    if not selected:
        print("No valid URL found.")
        return

    print(f"Found {len(urls)} valid URLs. Processing {len(selected)} URLs.")

    for offset in range(0, len(selected), batch_size):
        batch = selected[offset : offset + batch_size]
        print(f"\nBatch {offset // batch_size + 1}: {len(batch)} URL")

        for row_number, keyword, url in batch:
            print(f"- Row {row_number} | {keyword} | {url}")
            if not dry_run:
                webbrowser.open_new_tab(url)
                if delay > 0:
                    time.sleep(delay)

        has_next_batch = offset + batch_size < len(selected)
        if has_next_batch and not no_pause:
            input("\nPress Enter to open the next batch, or Ctrl+C to stop...")


def _find_header_index(headers: tuple[object, ...], expected: str) -> int | None:
    for index, header in enumerate(headers):
        if isinstance(header, str) and header.strip() == expected:
            return index
    return None


def _safe_cell(row: tuple[object, ...], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    value = row[index]
    return "" if value is None else str(value)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Open URLs from Web 1..Web 5 columns in the result Excel file.",
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=DEFAULT_RESULT_FILE,
        help=f"Excel file path. Default: {DEFAULT_RESULT_FILE}",
    )
    parser.add_argument("--sheet", default=None, help="Sheet name. Default: active sheet.")
    parser.add_argument("--start", type=int, default=1, help="Start from URL number N. Default: 1.")
    parser.add_argument("--limit", type=int, default=None, help="Open at most N URLs.")
    parser.add_argument("--batch-size", type=int, default=10, help="Tabs to open per batch.")
    parser.add_argument("--delay", type=float, default=0.5, help="Delay between tabs in seconds.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print URLs without opening browser.",
    )
    parser.add_argument("--no-pause", action="store_true", help="Do not pause between batches.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.start < 1:
        raise ValueError("--start must be >= 1")
    if args.batch_size < 1:
        raise ValueError("--batch-size must be >= 1")
    if not args.file.exists():
        raise FileNotFoundError(f"Excel file not found: {args.file}")

    urls = read_result_urls(args.file, sheet=args.sheet)
    open_urls(
        urls,
        start=args.start,
        limit=args.limit,
        batch_size=args.batch_size,
        delay=args.delay,
        dry_run=args.dry_run,
        no_pause=args.no_pause,
    )


if __name__ == "__main__":
    main()

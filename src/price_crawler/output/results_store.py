from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from price_crawler.core.models import CrawlResult, KeywordResult
from price_crawler.core.price_quality import parse_price_value
from price_crawler.core.result_grouping import result_domain, summarize_keyword_result

_DEFAULT_DB_DIR = Path("data")
_DEFAULT_DB_NAME = "crawl_results.sqlite3"
_SCHEMA_VERSION = "2"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS crawl_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at      TEXT NOT NULL,
    completed_at    TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'running',
    total_keywords  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS keyword_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          INTEGER NOT NULL,
    row_index       INTEGER NOT NULL,
    keyword         TEXT NOT NULL,
    completed_at    TEXT NOT NULL DEFAULT '',
    elapsed_seconds REAL,
    results_json    TEXT NOT NULL DEFAULT '[]',
    updated_at      TEXT NOT NULL,
    UNIQUE(run_id, row_index),
    FOREIGN KEY(run_id) REFERENCES crawl_runs(id)
);

CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass(frozen=True, slots=True)
class RunSummary:
    id: int
    name: str
    started_at: str
    completed_at: str
    status: str
    total_keywords: int
    completed_keywords: int
    mode: str
    domain_count: int
    note: str
    export_path: str


@dataclass(frozen=True, slots=True)
class ResultQuery:
    search: str = ""
    status: str = "all"
    domain: str = ""
    warning_only: bool = False
    manual_only: bool = False
    sort_key: str = "row_index"
    sort_desc: bool = False
    limit: int = 200
    offset: int = 0


@dataclass(frozen=True, slots=True)
class ResultPage:
    rows: list[tuple[int, KeywordResult]]
    total: int


@dataclass(frozen=True, slots=True)
class RunEvent:
    id: int
    run_id: int
    created_at: str
    event_type: str
    message: str
    level: str


class CrawlResultStore:
    """SQLite repository for crawl results shown by the desktop UI."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            path = _DEFAULT_DB_DIR / _DEFAULT_DB_NAME
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA_SQL)
        self._migrate()
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # ── Settings persistence ─────────────────────────────────────
    def save_setting(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO app_settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self._conn.commit()

    def load_setting(self, key: str, default: str | None = None) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM app_settings WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default

    def load_all_settings(self) -> dict[str, str]:
        rows = self._conn.execute("SELECT key, value FROM app_settings").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def create_run(
        self,
        *,
        total_keywords: int,
        name: str = "",
        mode: str = "",
        domain_count: int = 0,
        config_json: str = "{}",
        input_hash: str = "",
        app_version: str = "",
    ) -> int:
        now = _now()
        cursor = self._conn.execute(
            """
            INSERT INTO crawl_runs(
                started_at, status, total_keywords, name, mode, domain_count,
                config_json, input_hash, app_version
            )
            VALUES (?, 'running', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                total_keywords,
                name.strip(),
                mode.strip(),
                max(0, domain_count),
                config_json or "{}",
                input_hash.strip(),
                app_version.strip(),
            ),
        )
        self._conn.commit()
        return int(cursor.lastrowid)

    def finish_run(self, run_id: int, *, status: str = "completed") -> None:
        self._conn.execute(
            """
            UPDATE crawl_runs
            SET completed_at = ?, status = ?,
                completed_keywords = (
                    SELECT COUNT(*) FROM keyword_results WHERE run_id = ?
                )
            WHERE id = ?
            """,
            (_now(), status, run_id, run_id),
        )
        self._conn.commit()

    def save_keyword_result(
        self,
        *,
        run_id: int,
        row_index: int,
        result: KeywordResult,
    ) -> None:
        payload = json.dumps(
            [asdict(item) for item in result.results],
            ensure_ascii=False,
        )
        self._conn.execute(
            """
            INSERT INTO keyword_results(
                run_id, row_index, keyword, completed_at, elapsed_seconds,
                results_json, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id, row_index) DO UPDATE SET
                keyword = excluded.keyword,
                completed_at = excluded.completed_at,
                elapsed_seconds = excluded.elapsed_seconds,
                results_json = excluded.results_json,
                updated_at = excluded.updated_at
            """,
            (
                run_id,
                row_index,
                result.keyword,
                result.completed_at or "",
                result.elapsed_seconds,
                payload,
                _now(),
            ),
        )
        self._conn.execute(
            """
            UPDATE crawl_runs
            SET completed_keywords = (
                SELECT COUNT(*) FROM keyword_results WHERE run_id = ?
            )
            WHERE id = ?
            """,
            (run_id, run_id),
        )
        self._conn.commit()

    def list_runs(self, *, limit: int = 50, include_deleted: bool = False) -> list[RunSummary]:
        where = "" if include_deleted else "WHERE deleted_at = ''"
        rows = self._conn.execute(
            f"""
            SELECT id, name, started_at, completed_at, status, total_keywords,
                   completed_keywords, mode, domain_count, note, export_path
            FROM crawl_runs
            {where}
            ORDER BY id DESC
            LIMIT ?
            """,
            (max(1, limit),),
        ).fetchall()
        return [self._row_to_run_summary(row) for row in rows]

    def get_run_summary(self, run_id: int) -> RunSummary | None:
        row = self._conn.execute(
            """
            SELECT id, name, started_at, completed_at, status, total_keywords,
                   completed_keywords, mode, domain_count, note, export_path
            FROM crawl_runs
            WHERE id = ? AND deleted_at = ''
            """,
            (run_id,),
        ).fetchone()
        return self._row_to_run_summary(row) if row else None

    def load_run(self, run_id: int) -> list[tuple[int, KeywordResult]]:
        rows = self._conn.execute(
            """
            SELECT row_index, keyword, completed_at, elapsed_seconds, results_json
            FROM keyword_results
            WHERE run_id = ?
            ORDER BY row_index ASC
            """,
            (run_id,),
        ).fetchall()
        loaded = [self._row_to_keyword_result(row) for row in rows]
        return [self._apply_manual_state(run_id, row_index, result) for row_index, result in loaded]

    def query_run_results(self, run_id: int, query: ResultQuery | None = None) -> ResultPage:
        query = query or ResultQuery()
        rows = self.load_run(run_id)
        filtered = [row for row in rows if _matches_query(row, query)]
        filtered.sort(key=lambda row: _sort_value(row, query.sort_key), reverse=query.sort_desc)
        total = len(filtered)
        limit = max(1, query.limit)
        offset = max(0, query.offset)
        return ResultPage(rows=filtered[offset : offset + limit], total=total)

    def list_domains_for_run(self, run_id: int) -> list[str]:
        domains: set[str] = set()
        for _index, result in self.load_run(run_id):
            for item in result.results:
                domain = result_domain(item)
                if domain:
                    domains.add(domain)
        return sorted(domains)

    def update_keyword_result(self, run_id: int, row_index: int, result: KeywordResult) -> None:
        self.save_keyword_result(run_id=run_id, row_index=row_index, result=result)

    def add_manual_result(
        self,
        *,
        run_id: int,
        row_index: int,
        result: CrawlResult,
    ) -> None:
        row = self._load_keyword_row(run_id, row_index)
        if row is None:
            return
        _index, keyword_result = self._row_to_keyword_result(row)
        keyword_result.results.append(result)
        self.save_keyword_result(run_id=run_id, row_index=row_index, result=keyword_result)

    def soft_delete_result(self, *, run_id: int, row_index: int, url: str) -> None:
        row = self._load_keyword_row(run_id, row_index)
        if row is None or not url:
            return
        _index, result = self._row_to_keyword_result(row)
        item = next((candidate for candidate in result.results if candidate.url == url), None)
        domain = result_domain(item) if item is not None else ""
        self._conn.execute(
            """
            INSERT INTO deleted_results(run_id, row_index, domain, url, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(run_id, row_index, domain, url) DO UPDATE SET
                updated_at = excluded.updated_at
            """,
            (run_id, row_index, domain, url, _now()),
        )
        self._conn.commit()

    def set_primary_result(self, *, run_id: int, row_index: int, url: str) -> None:
        row = self._load_keyword_row(run_id, row_index)
        if row is None or not url:
            return
        _index, result = self._row_to_keyword_result(row)
        selected = next((candidate for candidate in result.results if candidate.url == url), None)
        if selected is None:
            return
        domain = result_domain(selected)
        selected.confidence = max(selected.confidence, 1.0)
        selected.warning = selected.warning or "manual_selected"
        result.results = _promote_primary(result.results, selected)
        self.save_keyword_result(run_id=run_id, row_index=row_index, result=result)
        self._conn.execute(
            """
            INSERT INTO selected_results(run_id, row_index, domain, url, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(run_id, row_index, domain) DO UPDATE SET
                url = excluded.url,
                updated_at = excluded.updated_at
            """,
            (run_id, row_index, domain, url, _now()),
        )
        self._conn.commit()

    def _load_keyword_row(self, run_id: int, row_index: int) -> sqlite3.Row | None:
        return self._conn.execute(
            """
            SELECT row_index, keyword, completed_at, elapsed_seconds, results_json
            FROM keyword_results
            WHERE run_id = ? AND row_index = ?
            """,
            (run_id, row_index),
        ).fetchone()

    def _apply_manual_state(
        self,
        run_id: int,
        row_index: int,
        result: KeywordResult,
    ) -> tuple[int, KeywordResult]:
        deleted_urls = {
            str(row["url"])
            for row in self._conn.execute(
                """
                SELECT url FROM deleted_results
                WHERE run_id = ? AND row_index = ?
                """,
                (run_id, row_index),
            ).fetchall()
        }
        if deleted_urls:
            result.results = [item for item in result.results if item.url not in deleted_urls]

        selected_rows = self._conn.execute(
            """
            SELECT domain, url FROM selected_results
            WHERE run_id = ? AND row_index = ?
            """,
            (run_id, row_index),
        ).fetchall()
        for selected_row in selected_rows:
            selected_domain = str(selected_row["domain"])
            selected_url = str(selected_row["url"])
            selected = next(
                (
                    item
                    for item in result.results
                    if item.url == selected_url and result_domain(item) == selected_domain
                ),
                None,
            )
            if selected is not None:
                result.results = _promote_primary(result.results, selected)
        return row_index, result

    def load_latest_run(self) -> list[tuple[int, KeywordResult]]:
        run = self._conn.execute(
            """
            SELECT id FROM crawl_runs
            WHERE deleted_at = ''
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        if run is None:
            return []
        return self.load_run(int(run["id"]))

    def rename_run(self, run_id: int, name: str) -> None:
        self._conn.execute(
            """
            UPDATE crawl_runs
            SET name = ?
            WHERE id = ?
            """,
            (name.strip(), run_id),
        )
        self._conn.commit()

    def update_run_note(self, run_id: int, note: str) -> None:
        self._conn.execute(
            """
            UPDATE crawl_runs
            SET note = ?
            WHERE id = ?
            """,
            (note.strip(), run_id),
        )
        self._conn.commit()

    def set_run_export_path(self, run_id: int, export_path: str) -> None:
        self._conn.execute(
            """
            UPDATE crawl_runs
            SET export_path = ?
            WHERE id = ?
            """,
            (export_path.strip(), run_id),
        )
        self._conn.commit()

    def soft_delete_run(self, run_id: int) -> None:
        self._conn.execute(
            """
            UPDATE crawl_runs
            SET deleted_at = ?
            WHERE id = ?
            """,
            (_now(), run_id),
        )
        self._conn.commit()

    def clear_all_runs(self) -> None:
        self._conn.execute("UPDATE crawl_runs SET deleted_at = ? WHERE deleted_at = ''", (_now(),))
        self._conn.commit()

    def add_run_event(
        self,
        run_id: int,
        event_type: str,
        message: str,
        *,
        level: str = "info",
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO run_events(run_id, created_at, event_type, message, level)
            VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, _now(), event_type, message, level),
        )
        self._conn.commit()

    def list_run_events(self, run_id: int, *, limit: int = 50) -> list[RunEvent]:
        rows = self._conn.execute(
            """
            SELECT id, run_id, created_at, event_type, message, level
            FROM run_events
            WHERE run_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (run_id, max(1, limit)),
        ).fetchall()
        return list(
            reversed(
                [
                    RunEvent(
                        id=int(row["id"]),
                        run_id=int(row["run_id"]),
                        created_at=str(row["created_at"]),
                        event_type=str(row["event_type"]),
                        message=str(row["message"]),
                        level=str(row["level"]),
                    )
                    for row in rows
                ]
            )
        )

    def _migrate(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS selected_results (
                run_id INTEGER NOT NULL,
                row_index INTEGER NOT NULL,
                domain TEXT NOT NULL,
                url TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(run_id, row_index, domain)
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS deleted_results (
                run_id INTEGER NOT NULL,
                row_index INTEGER NOT NULL,
                domain TEXT NOT NULL,
                url TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(run_id, row_index, domain, url)
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS run_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                level TEXT NOT NULL DEFAULT 'info',
                FOREIGN KEY(run_id) REFERENCES crawl_runs(id)
            )
            """
        )
        self._ensure_columns(
            "crawl_runs",
            {
                "name": "TEXT NOT NULL DEFAULT ''",
                "mode": "TEXT NOT NULL DEFAULT ''",
                "domain_count": "INTEGER NOT NULL DEFAULT 0",
                "completed_keywords": "INTEGER NOT NULL DEFAULT 0",
                "config_json": "TEXT NOT NULL DEFAULT '{}'",
                "input_hash": "TEXT NOT NULL DEFAULT ''",
                "note": "TEXT NOT NULL DEFAULT ''",
                "app_version": "TEXT NOT NULL DEFAULT ''",
                "export_path": "TEXT NOT NULL DEFAULT ''",
                "deleted_at": "TEXT NOT NULL DEFAULT ''",
            },
        )
        self._conn.execute(
            """
            UPDATE crawl_runs
            SET completed_keywords = (
                SELECT COUNT(*) FROM keyword_results
                WHERE keyword_results.run_id = crawl_runs.id
            )
            WHERE completed_keywords = 0
            """
        )
        self._conn.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', ?)",
            (_SCHEMA_VERSION,),
        )

    def _ensure_columns(self, table: str, columns: dict[str, str]) -> None:
        existing = {
            str(row["name"])
            for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for name, ddl in columns.items():
            if name not in existing:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")

    @staticmethod
    def _row_to_run_summary(row: sqlite3.Row) -> RunSummary:
        return RunSummary(
            id=int(row["id"]),
            name=str(row["name"] or ""),
            started_at=str(row["started_at"] or ""),
            completed_at=str(row["completed_at"] or ""),
            status=str(row["status"] or ""),
            total_keywords=int(row["total_keywords"] or 0),
            completed_keywords=int(row["completed_keywords"] or 0),
            mode=str(row["mode"] or ""),
            domain_count=int(row["domain_count"] or 0),
            note=str(row["note"] or ""),
            export_path=str(row["export_path"] or ""),
        )

    @staticmethod
    def _row_to_keyword_result(row: sqlite3.Row) -> tuple[int, KeywordResult]:
        try:
            raw_results = json.loads(row["results_json"] or "[]")
        except json.JSONDecodeError:
            raw_results = []
        results = [
            CrawlResult(
                url=str(item.get("url", "")),
                price=str(item.get("price", "")),
                status=str(item.get("status", "")),
                error=item.get("error"),
                evidence=str(item.get("evidence", "")),
                confidence=float(item.get("confidence", 0.0) or 0.0),
                warning=str(item.get("warning", "")),
            )
            for item in raw_results
            if isinstance(item, dict)
        ]
        return int(row["row_index"]), KeywordResult(
            keyword=str(row["keyword"]),
            results=results,
            elapsed_seconds=row["elapsed_seconds"],
            completed_at=str(row["completed_at"] or ""),
        )


def _matches_query(row: tuple[int, KeywordResult], query: ResultQuery) -> bool:
    _index, result = row
    items = result.results
    if query.domain:
        domain = query.domain.lower().removeprefix("www.")
        items = [
            item
            for item in items
            if result_domain(item).lower().removeprefix("www.") == domain
        ]
        if not items:
            return False

    if query.status != "all" and not _matches_status(result, items, query.status):
        return False

    if query.warning_only and not any(item.warning for item in items):
        return False

    if query.manual_only and not any(_is_manual_item(item) for item in items):
        return False

    needle = query.search.strip().lower()
    if needle and needle not in _search_blob(result, items):
        return False

    return True


def _matches_status(result: KeywordResult, items: list[CrawlResult], status: str) -> bool:
    if status == "has_price":
        return any(parse_price_value(item.price) is not None for item in items)
    if status == "not_found":
        return any("not_found" in item.status or "không" in item.price.lower() for item in items)
    if status == "blocked":
        return any("blocked" in item.status for item in items)
    if status == "error":
        return any("error" in item.status or item.error for item in items)
    if status == "contact":
        return any("contact" in item.status or "liên hệ" in item.price.lower() for item in items)
    if status == "warning":
        return any(item.warning for item in items)
    return status in _search_blob(result, items)


def _search_blob(result: KeywordResult, items: list[CrawlResult]) -> str:
    parts = [result.keyword, result.completed_at or ""]
    for item in items:
        parts.extend(
            [
                item.url,
                result_domain(item),
                item.price,
                item.status,
                item.error or "",
                item.evidence,
                item.warning,
            ]
        )
    return " ".join(parts).lower()


def _sort_value(row: tuple[int, KeywordResult], sort_key: str) -> tuple[int, object]:
    index, result = row
    if sort_key == "row_index":
        return (0, index)
    if sort_key == "keyword":
        return (0, result.keyword.lower())
    if sort_key == "time":
        return (0, result.completed_at or "")
    if sort_key.startswith("price"):
        item = _summary_item_for_sort(result, sort_key)
        price = parse_price_value(item.price) if item is not None else None
        return (1, 0) if price is None else (0, price)
    if sort_key.startswith("domain"):
        item = _summary_item_for_sort(result, sort_key)
        return (0, (item.url if item is not None else "").lower())
    return (0, index)


def _summary_item_for_sort(result: KeywordResult, sort_key: str) -> CrawlResult | None:
    try:
        slot = int(sort_key.removeprefix("price").removeprefix("domain")) - 1
    except ValueError:
        slot = 0
    summaries = summarize_keyword_result(result, max_domains=max(slot + 1, 1))
    if slot < 0 or slot >= len(summaries):
        return None
    return summaries[slot].primary


def _is_manual_item(item: CrawlResult) -> bool:
    text = f"{item.evidence} {item.warning}".lower()
    return "manual" in text


def _promote_primary(items: list[CrawlResult], selected: CrawlResult) -> list[CrawlResult]:
    selected_domain = result_domain(selected)
    promoted: list[CrawlResult] = []
    inserted = False
    for item in items:
        if result_domain(item) == selected_domain:
            if not inserted:
                promoted.append(selected)
                inserted = True
            if item is not selected:
                promoted.append(item)
        else:
            promoted.append(item)
    return promoted


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

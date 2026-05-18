# UI/UX And SQLite Versioning Refactor Plan

This document is a detailed implementation handoff for refactoring the desktop
crawler UI, result persistence, run versioning, filtering, sorting, export flow,
logs, resources, and keyword concurrency settings.

It is intentionally written as an execution plan for another agent. Follow the
phases in order. Do not implement all phases in one patch unless explicitly
requested.

## Context

The app is a Windows-first Python desktop product price crawler. It uses
CustomTkinter, Tk `ttk.Treeview`, Playwright/Cloak/HTTP extraction, SQLite for
runtime results, and Excel export through `openpyxl`.

Current key files:

- `src/price_crawler/output/results_store.py`
- `src/price_crawler/services/crawl.py`
- `src/price_crawler/ui/app.py`
- `src/price_crawler/output/excel.py`
- `src/price_crawler/core/result_grouping.py`
- `src/price_crawler/core/models.py`

Current tests to extend first:

- `tests/test_results_store.py`
- `tests/test_domain_crawl_flow.py`
- `tests/test_ui_app.py`
- `tests/test_excel_writer.py`

## Current State Summary

### SQLite

`CrawlResultStore` currently creates three tables:

```text
crawl_runs(
    id,
    started_at,
    completed_at,
    status,
    total_keywords
)

keyword_results(
    id,
    run_id,
    row_index,
    keyword,
    completed_at,
    elapsed_seconds,
    results_json,
    updated_at,
    UNIQUE(run_id, row_index)
)

app_settings(
    key,
    value
)
```

Important current behavior:

- `run_crawl_job()` creates a run at the start of every crawl.
- Each completed keyword is saved incrementally.
- UI reloads only the newest run with `load_latest_run()`.
- Each keyword row stores all products in `results_json`.
- User UI edits currently mutate in-memory `KeywordResult` objects only; they
  are not saved back to the database as durable edits.
- There is no schema version table or migration system.
- There is no run history UI.
- There is no normalized product result table, so filtering/sorting by domain,
  price, status, warning, confidence, or manual edit requires JSON parsing.

### UI

Current UI behavior:

- Main window has keyword/domain text inputs, run/stop/export/copy buttons,
  output path entry, results table, status/resource text, and log textbox.
- Results table shows a summary: one stable domain/result slot per column pair.
- Detail popup shows all products for one keyword/domain.
- Table cells can be edited; detail rows can be edited/selected.
- `Ctrl+click` opens URL.
- Export asks for a path each time and then asks whether to open the file.
- Logs are raw technical progress messages shown in a bottom textbox.
- Resource monitor is always visible even though it is an advanced diagnostic.

### Crawl Scheduling

Current open-search behavior:

- Candidate/page concurrency is controlled by crawl speed settings.
- Open-search keyword concurrency defaults to adaptive `auto`:
  - `<=20` keyword: up to 3 keywords concurrently.
  - `21-30` keyword: up to 4 keywords concurrently.
  - `>30` keyword: 1 keyword at a time.
- Users can override open-search keyword concurrency with manual values `1` to
  `4` from the settings popup; domain mode and persistent profile mode force it
  back to `1`.
- Domain mode stays sequential to preserve one domain session/search UI state.

Current limitation:

- There is no full input-size preflight summary yet.

## Product Goals

The refactor should make the app feel like a practical desktop tool for users
who run many crawl batches and need to inspect, compare, correct, export, and
reload results.

Primary goals:

1. Preserve every crawl as a versioned run.
2. Load previous crawl versions from the UI.
3. Support search/filter/sort over large result sets.
4. Keep manual edits durable.
5. Make export flow simple and predictable.
6. Hide technical logs and resource diagnostics from the default user workflow.
7. Add user control for keyword concurrency with safe defaults.
8. Keep large input runs stable, especially 2,000+ keyword batches.

Non-goals for this refactor:

- Do not redesign extraction logic.
- Do not add new scraping providers.
- Do not move domain knowledge tables into this results DB plan unless needed
  for references.
- Do not introduce a web server or Electron.
- Do not require internet or paid services for normal UI features.

## Important UX Principles

- Vietnamese UI text with proper accents.
- Default view should be business/user oriented, not developer oriented.
- Technical diagnostics must remain accessible, but behind an Advanced/Logs
  view.
- Avoid modal spam. Prefer inline status/toasts.
- For large datasets, avoid loading or redrawing all detail rows after every
  small interaction.
- Destructive actions require confirmation.
- Export should not force a file dialog every time.

## Target Architecture

Separate these responsibilities:

```text
output/results_store.py
  SQLite schema, migration, run/result CRUD, query APIs.

services/crawl.py
  Crawl orchestration and incremental persistence.

ui/state.py (new, optional)
  UI-level state: active run id, filters, sort, pagination, selected rows.

ui/app.py
  View/controller only. Avoid SQL logic directly in widgets.

ui/table_model.py (new, optional)
  Converts store query rows into table values and summary/detail view models.

output/excel.py
  Export current filtered/all run data to xlsx.
```

If keeping file count low for the first phase, implement the store changes in
`results_store.py` and add small helper methods in `app.py`. Split UI model files
only when the code starts becoming hard to reason about.

## Phase 1: SQLite Schema Versioning And Migration

### Goal

Add a schema version mechanism and migrate existing data safely without losing
older runs stored as JSON blobs.

### New Tables

Add a schema metadata table:

```sql
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
```

Use:

```text
schema_meta.key = 'schema_version'
schema_meta.value = '2'
```

Add richer run metadata:

```sql
ALTER TABLE crawl_runs ADD COLUMN name TEXT NOT NULL DEFAULT '';
ALTER TABLE crawl_runs ADD COLUMN mode TEXT NOT NULL DEFAULT '';
ALTER TABLE crawl_runs ADD COLUMN domain_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE crawl_runs ADD COLUMN completed_keywords INTEGER NOT NULL DEFAULT 0;
ALTER TABLE crawl_runs ADD COLUMN config_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE crawl_runs ADD COLUMN input_hash TEXT NOT NULL DEFAULT '';
ALTER TABLE crawl_runs ADD COLUMN note TEXT NOT NULL DEFAULT '';
ALTER TABLE crawl_runs ADD COLUMN app_version TEXT NOT NULL DEFAULT '';
ALTER TABLE crawl_runs ADD COLUMN export_path TEXT NOT NULL DEFAULT '';
ALTER TABLE crawl_runs ADD COLUMN deleted_at TEXT NOT NULL DEFAULT '';
```

Create a normalized result table:

```sql
CREATE TABLE IF NOT EXISTS product_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    keyword_result_id INTEGER NOT NULL,
    row_index INTEGER NOT NULL,
    keyword TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT '',
    result_rank INTEGER NOT NULL DEFAULT 1,
    url TEXT NOT NULL DEFAULT '',
    price TEXT NOT NULL DEFAULT '',
    numeric_price INTEGER,
    status TEXT NOT NULL DEFAULT '',
    error TEXT,
    evidence TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0,
    warning TEXT NOT NULL DEFAULT '',
    is_primary INTEGER NOT NULL DEFAULT 0,
    is_manual INTEGER NOT NULL DEFAULT 0,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES crawl_runs(id),
    FOREIGN KEY(keyword_result_id) REFERENCES keyword_results(id)
);
```

Indexes:

```sql
CREATE INDEX IF NOT EXISTS idx_product_results_run_keyword
    ON product_results(run_id, keyword);

CREATE INDEX IF NOT EXISTS idx_product_results_run_domain
    ON product_results(run_id, domain);

CREATE INDEX IF NOT EXISTS idx_product_results_run_status
    ON product_results(run_id, status);

CREATE INDEX IF NOT EXISTS idx_product_results_run_price
    ON product_results(run_id, numeric_price);

CREATE INDEX IF NOT EXISTS idx_product_results_run_primary
    ON product_results(run_id, is_primary);
```

Add optional event/activity table:

```sql
CREATE TABLE IF NOT EXISTS run_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    level TEXT NOT NULL DEFAULT 'info',
    event_type TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL,
    context_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES crawl_runs(id)
);
```

This table is for user-facing activity, not raw debug logs.

### Migration Requirements

Implement `CrawlResultStore._migrate()`:

1. Create `schema_meta` if missing.
2. Detect current schema version.
3. Apply migrations in sequence.
4. Use idempotent checks before `ALTER TABLE` because SQLite cannot add an
   already-existing column.
5. Commit after successful migration.

Helper:

```python
def _table_columns(conn, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
```

Avoid unsafe f-string table names except for internal hardcoded names.

### Backfill Existing JSON Results

Existing `keyword_results.results_json` should remain for compatibility, but
the migration should populate `product_results` for existing rows if empty.

Algorithm:

1. Select all `keyword_results`.
2. For each row, parse `results_json`.
3. Compute `domain` using `core.result_grouping.result_domain()`.
4. Compute `numeric_price` using `core.price_quality.parse_price_value()`.
5. Insert one `product_results` row per product candidate.
6. Derive `result_rank` per keyword/domain.
7. Set `is_primary=1` for whichever product would currently be selected by
   `summarize_keyword_result`.

Be conservative. If JSON parse fails, skip and leave old JSON untouched.

### Store API Changes

Add dataclasses or typed dicts:

```python
@dataclass(frozen=True, slots=True)
class RunSummary:
    id: int
    name: str
    started_at: str
    completed_at: str
    status: str
    mode: str
    total_keywords: int
    completed_keywords: int
    domain_count: int
    note: str

@dataclass(frozen=True, slots=True)
class ResultQuery:
    run_id: int
    search: str = ""
    status: str = ""
    domain: str = ""
    warning_only: bool = False
    manual_only: bool = False
    sort_by: str = "row_index"
    sort_dir: str = "asc"
    limit: int = 200
    offset: int = 0
```

Add methods:

```python
list_runs(limit=50, include_deleted=False) -> list[RunSummary]
load_run(run_id: int) -> list[tuple[int, KeywordResult]]
load_latest_run() -> list[tuple[int, KeywordResult]]  # keep compatibility
get_run_summary(run_id: int) -> RunSummary | None
rename_run(run_id: int, name: str) -> None
update_run_note(run_id: int, note: str) -> None
soft_delete_run(run_id: int) -> None
clear_all_runs() -> None  # confirm in UI only
query_keyword_rows(query: ResultQuery) -> tuple[int, list[tuple[int, KeywordResult]]]
save_keyword_result(...) -> None  # now writes both keyword_results and product_results
save_manual_result_edit(product_result_id, fields...) -> None
set_primary_result(product_result_id) -> None
```

Keep `results_json` updated for backward compatibility during Phase 1. Do not
remove it yet.

### Phase 1 Tests

Add/extend `tests/test_results_store.py`:

- New DB initializes at schema version 2.
- Old DB with only current tables migrates safely.
- Existing `results_json` rows backfill into `product_results`.
- `save_keyword_result` writes both JSON and normalized rows.
- `list_runs` returns latest first and excludes soft-deleted runs.
- `load_run(run_id)` loads a specific older run.
- `query_keyword_rows` supports search/filter/sort/limit/offset.
- `set_primary_result` persists selected result.
- Manual edits survive close/reopen.

## Phase 2: Run History And Version Loading UI

### Goal

Let users load previous crawl versions and manage run history.

### UI Layout

Recommended main layout:

```text
Top toolbar
  [Run] [Stop] [Export Excel] [Open Excel] [Settings] [Advanced]

Input panel
  Keywords textbox | Domains textbox

Run/history strip or sidebar
  Current run summary
  Previous runs dropdown/list

Filters row
  Search input | Status filter | Domain filter | Warning toggle | Manual toggle

Results table

Bottom status/activity
```

For minimal disruption, use a left side panel for run history:

```text
┌───────────────┬──────────────────────────────┐
│ Runs          │ Inputs / Toolbar             │
│ 12:35 5/5 ok  │ Filter row                   │
│ 11:10 stopped │ Table                        │
└───────────────┴──────────────────────────────┘
```

If implementing a side panel is too broad, start with a `CTkOptionMenu` named
`Phiên crawl` plus buttons:

- `Tải phiên`
- `Đổi tên`
- `Xóa phiên`
- `Ghi chú`

### Required Behaviors

- On app start, load latest non-deleted run as today.
- User can select an older run and click `Tải phiên`.
- Loading a run should:
  - Clear current table.
  - Populate `self.results`.
  - Configure table domains inferred from loaded data.
  - Set `self.active_run_id`.
  - Update status summary.
- Starting a new job should create a new run as it does today.
- Deleting a run should soft-delete it and remove it from the run list.
- `Clear bảng` should only clear current UI view by default, not delete DB.
- Add separate destructive command `Xóa dữ liệu phiên này` with confirmation.

### UI Text

Use Vietnamese:

- `Phiên crawl`
- `Tải phiên`
- `Đổi tên`
- `Xóa phiên`
- `Ghi chú`
- `Clear bảng`
- `Xóa dữ liệu phiên này`
- `Đang xem phiên: ...`

### Phase 2 Tests

`tests/test_ui_app.py` should cover pure helpers only where possible:

- Loading run calls store `load_run(run_id)`.
- Deleting run calls `soft_delete_run`.
- Clear table does not delete DB.
- Selected run id is preserved.

Avoid full Tk integration if tests become flaky. Extract helper functions for
sorting/filtering labels and run summaries.

## Phase 3: Search, Filter, Sort, Pagination

### Goal

Make large result sets usable. This is required before claiming 2,000 keyword
input is comfortable.

### Filtering

Add a filter row above the table:

```text
Tìm kiếm: [____________]
Trạng thái: [Tất cả v]
Domain: [Tất cả v]
[ ] Chỉ outlier/cảnh báo
[ ] Chỉ đã sửa tay
[Xóa lọc]
```

Search should match:

- keyword
- domain
- url
- displayed price
- status
- warning

Status filter values:

- `Tất cả`
- `Có giá`
- `Không tìm thấy`
- `Bị chặn`
- `Lỗi`
- `Liên hệ`
- `Outlier/cảnh báo`

### Sorting

Add click-to-sort table headers:

- `STT`
- `Từ khóa`
- `Thời gian`
- each domain column
- each price column

For summary table sorting, keep it simple:

- `STT`: numeric row index.
- `Từ khóa`: text.
- `Thời gian`: timestamp.
- `Giá ...`: numeric price of visible primary result.
- `Domain ...`: domain/url text.

Implementation options:

1. Small/medium run: sort in memory from `self.results`.
2. Large run: query sorted pages from SQLite.

Recommended: implement a store query API now, even if UI initially loads 200
rows per page. It avoids rewriting when 2,000 keywords become common.

### Pagination

Add footer controls:

```text
[<] Trang 1 / 10 [>]  Hiển thị [200 v] dòng/trang
```

Default page size: 200.

For 2,000 keywords, this creates 10 pages. That is acceptable for Tk Treeview.

### Data Model

Keep `self.results` as the current page or current filtered view, not
necessarily the full DB. Add:

```python
self.active_run_id: int | None
self.current_filter: ResultQuery
self.total_filtered_rows: int
self.page_size: int
self.page_index: int
```

### Phase 3 Tests

Store-level tests are most important:

- Search by keyword/domain/url.
- Filter warning only.
- Filter manual only.
- Sort by keyword asc/desc.
- Sort by numeric price asc/desc.
- Limit/offset returns stable pages.

UI helper tests:

- Header click toggles sort direction.
- Page next/previous clamps bounds.

## Phase 4: Durable Manual Edits And Primary Selection

### Goal

When users edit a cell or choose a detail-row price, the change should survive
restart and reload from run history.

### Required Behaviors

Main table edit:

- Editing keyword updates `keyword_results.keyword` and related
  `product_results.keyword`.
- Editing URL/price should update the selected primary `product_results` row.
- If no product row exists for that slot, create a manual `product_results` row
  with:
  - `is_manual=1`
  - `evidence='manual_ui_edit'`
  - `confidence=1.0`
  - `warning='manual_edit'`

Detail popup:

- Add row creates normalized row immediately.
- Delete row should soft-delete (`is_deleted=1`), not physically delete.
- Edit row saves immediately.
- `Chọn giá này` calls `set_primary_result(product_result_id)`.

Primary selection:

- Only one primary per run + row_index + domain should be active.
- If user chooses a primary row manually, store it and do not let automatic
  `_pick_primary()` override it when loading that run.

### Suggested Schema Additions

If `product_results.is_primary` is not enough, add:

```sql
CREATE TABLE IF NOT EXISTS selected_results (
    run_id INTEGER NOT NULL,
    row_index INTEGER NOT NULL,
    domain TEXT NOT NULL,
    product_result_id INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(run_id, row_index, domain)
);
```

Either approach is acceptable. `selected_results` is cleaner if multiple product
rows can shift ranks over time.

### Phase 4 Tests

- Main-table price edit persists after reopening store.
- Detail-row edit persists after reopening store.
- Manual row appears in `load_run`.
- Deleted row does not appear by default.
- Selected primary row stays primary after reload.

## Phase 5: Export UX Refactor

### Current Problems

- User is asked for a path every time.
- Export then asks whether to open the file.
- `Mở Excel` depends on whatever path is in the output path entry.
- The output path entry consumes toolbar space and is not a natural user flow.

### Target UX

Toolbar buttons:

```text
[Xuất Excel] [Mở file] [Mở thư mục] [Tùy chọn xuất]
```

Settings:

- `Thư mục xuất mặc định`
- `Tự mở Excel sau khi xuất` checkbox
- `Tên file mặc định` pattern:
  - `prices_{run_id}_{yyyyMMdd_HHmm}.xlsx`

Export behavior:

- `Xuất Excel` writes to the default folder with an auto-generated name.
- `Xuất với tên khác...` opens `asksaveasfilename`.
- `Mở file` opens the last exported file for the active run.
- `Mở thư mục` opens the export folder.
- After export, show a small status message:
  - `Đã xuất: output/prices_12_20260518_1240.xlsx`
- Do not show a modal unless export fails.

Store:

- Save last export path to `crawl_runs.export_path`.
- Save global export folder setting in `app_settings`.

Excel source:

- Export active run from DB, not just in-memory table, unless user chooses
  `Chỉ xuất kết quả đang lọc`.

Export options:

- `Xuất toàn bộ phiên`
- `Chỉ xuất kết quả đang lọc`
- `Bao gồm Details`
- `Bao gồm dòng đã xóa thủ công` default false

### Phase 5 Tests

- Default export path generation is deterministic.
- Run export path is saved.
- Export all vs filtered uses correct row count.
- Opening file/folder helper handles missing path gracefully.

## Phase 6: Logs And Activity Feed

### Current Problems

- Raw logs are too technical for end users.
- User-visible log box is noisy.
- Important status gets buried.
- Advanced diagnostics and user progress are mixed.

### Target UX

Replace bottom raw log textbox with:

1. Main status bar:
   - `Đang xử lý 12/2000 keyword`
   - `Tìm được 4/5 giá cho 7810dw`
   - `Đã dừng sau keyword hiện tại`

2. Compact activity feed:
   - latest 50 user-friendly events.

3. Advanced logs panel:
   - hidden by default.
   - button: `Mở log kỹ thuật`.
   - button: `Mở thư mục logs`.

### Event Types

Define user-facing events in `services/crawl.py` or a new `core/events.py`:

```python
RUN_STARTED
RUN_COMPLETED
RUN_STOPPED
KEYWORD_STARTED
KEYWORD_COMPLETED
PRICE_FOUND
OUTLIER_DROPPED
SITE_BLOCKED
EXPORT_COMPLETED
EXPORT_FAILED
```

Do not send every provider URL to the user-facing feed. Keep that in file logs.

Worker queue currently sends `WORKER_EVENT_LOG`. Add:

```python
WORKER_EVENT_ACTIVITY = "activity"
WORKER_EVENT_PROGRESS = "progress"
```

Keep compatibility with old log messages during transition.

### Store

Persist activity events in `run_events` so when a run is reloaded the user can
see what happened.

### Phase 6 Tests

- Activity event formatter returns Vietnamese user-facing text.
- Technical log messages do not flood activity feed.
- `run_events` persists and loads by run id.

## Phase 7: Resource Monitor UX

### Current Problems

- CPU/RAM line is always visible, but most users do not know what action to take.
- It looks like debug instrumentation.

### Target UX

Move resources into an `Hiệu năng` panel or Advanced section.

Default status should show actionable messages:

- `Tốc độ ổn định`
- `Máy đang tải cao, nên giảm tốc độ cào`
- `Trình duyệt dùng nhiều RAM, cân nhắc dừng và chạy batch nhỏ hơn`

Keep raw numbers in details:

```text
App CPU: 12%
App RAM: 320 MB
Browser CPU: 40%
Browser RAM: 1.2 GB
```

Add thresholds:

- Browser RAM > 2 GB: warning.
- CPU sustained > 85%: warning.
- No `psutil`: hide resource panel or show only in Advanced.

### Phase 7 Tests

Pure helper tests:

- Resource snapshot -> user-facing status.
- Missing psutil -> no scary warning.

## Phase 8: Keyword Concurrency Settings

Status: implemented in commit for Phase 8. The app now stores
`open_search_keyword_concurrency`, exposes it in the settings popup, resolves it
through crawl config, warns before large manual open-search batches, and keeps
domain/persistent-profile guardrails at concurrency `1`.

### Current Behavior

Open-search keyword concurrency defaults to automatic:

- `<=20`: max 3 keywords at once.
- `21-30`: max 4 keywords at once.
- `>30`: 1 keyword at once.

Candidate/page concurrency is controlled by crawl speed preset.

### Target UX

In settings, add:

```text
Số keyword chạy song song:
  [Tự động v]
  [1]
  [2]
  [3]
  [4]
```

Show explanation:

```text
Tự động: batch nhỏ chạy nhanh hơn, batch lớn tự giảm để tránh bị chặn.
Nếu chọn 3-4 với nhiều keyword, khả năng captcha/chặn sẽ tăng.
```

Validation:

- Domain mode always forces keyword concurrency to 1.
- Open-search can use manual setting.
- For `>30` keyword and manual concurrency > 1, show confirmation:
  - `Batch lớn có thể bị xem là bot. Bạn vẫn muốn chạy N keyword cùng lúc?`
- Hard cap keyword concurrency at 4.
- For persistent profile mode, force keyword concurrency to 1.

Config:

Add to `AppConfig`:

```python
open_search_keyword_concurrency: str | int = "auto"
```

Env/settings:

```text
PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY=auto
```

Store setting key:

```text
open_search_keyword_concurrency
```

Implementation:

```python
def resolve_open_search_keyword_concurrency(
    keyword_count: int,
    setting: str | int,
    *,
    has_domains: bool,
    persistent_profile: bool,
) -> int:
    if has_domains or persistent_profile:
        return 1
    if setting == "auto":
        return _open_search_keyword_concurrency(keyword_count)
    return max(1, min(4, int(setting)))
```

Tests:

- Auto thresholds.
- Manual override.
- Domain mode returns 1.
- Persistent profile returns 1.
- Large input manual value clamps to 4 and requires UI confirmation.

## Phase 9: Large Input Handling

Status: preflight implemented. Large runs now show a user-facing confirmation
before worker startup, including keyword/domain counts, target websites,
candidate cap, effective keyword concurrency, and estimated crawl/search volume.
Resume support remains a later optional enhancement.

### 2,000 Keyword Reality Check

The app can technically handle 2,000 keyword inputs if:

- results are saved incrementally,
- UI uses pagination,
- logs are not pushed raw into Tk,
- run can be resumed or inspected after stop/error,
- search providers/sites do not block the traffic.

But scraping 2,000 keywords through public search providers is operationally
risky. It can take hours and trigger captcha/rate limits.

### Preflight Summary

Before starting a large run, show:

```text
Bạn sắp chạy:
- 2,000 keyword
- Open search
- Mục tiêu 5 website/keyword
- Tối đa 15 candidate/provider
- Keyword song song: 1

Ước tính tối đa: 10,000+ trang sản phẩm/listing.
Khuyến nghị: chạy batch 100-300 keyword/lần nếu dùng search public.
```

For domain mode:

```text
2,000 keyword x 5 domain = 10,000 lượt tìm trên website.
```

### Batch/Resume

Add later if needed:

- Run can be stopped and resumed from incomplete keywords.
- `keyword_results` should support status `pending/running/completed/error`.
- On resume, skip completed rows unless user chooses rerun all.

Suggested schema additions:

```sql
ALTER TABLE keyword_results ADD COLUMN status TEXT NOT NULL DEFAULT 'completed';
ALTER TABLE keyword_results ADD COLUMN started_at TEXT NOT NULL DEFAULT '';
ALTER TABLE keyword_results ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0;
```

Resume algorithm:

1. Load run.
2. Find rows missing or not completed.
3. Requeue only those rows.
4. Save updated rows into same run or create a child run.

Recommendation: create a child run by default to avoid mixing old and new
network conditions.

## Phase 10: Visualization

Status: revised for non-technical users. The run history sidebar now exposes a
`Biểu đồ giá` popup with a simple selected-keyword price chart and price table
using existing SQLite result data and Tk widgets. Technical run metrics are not
shown in the user-facing popup.

### Goal

Provide useful visual summaries without turning the app into analytics bloat.

Recommended first visualizations:

1. Run overview cards:
   - Total keywords.
   - Completed keywords.
   - Found price count.
   - Not found count.
   - Blocked/error count.
   - Outlier count.

2. Domain coverage chart:
   - domain -> number of prices found.
   - domain -> average confidence.
   - domain -> blocked/error count.

3. Price spread for selected keyword:
   - min/median/max.
   - each domain price as a small horizontal bar/table.
   - outliers highlighted.

4. Trend across runs:
   - same keyword/domain price over time.
   - only if normalized `product_results` exists.

Implementation options:

- First pass: use `ttk.Treeview`/labels only, no chart library.
- Later: embed Matplotlib if acceptable.

Avoid adding heavy web UI dependencies.

### Store Query Examples

Run overview:

```sql
SELECT
    COUNT(DISTINCT row_index) AS keywords,
    COUNT(*) AS product_rows,
    SUM(CASE WHEN numeric_price IS NOT NULL THEN 1 ELSE 0 END) AS priced,
    SUM(CASE WHEN warning <> '' THEN 1 ELSE 0 END) AS warnings,
    SUM(CASE WHEN status IN ('blocked', 'error') THEN 1 ELSE 0 END) AS failures
FROM product_results
WHERE run_id = ? AND is_deleted = 0;
```

Domain coverage:

```sql
SELECT domain, COUNT(*) AS count, AVG(confidence) AS avg_confidence
FROM product_results
WHERE run_id = ? AND is_deleted = 0 AND numeric_price IS NOT NULL
GROUP BY domain
ORDER BY count DESC;
```

Keyword price spread:

```sql
SELECT domain, url, price, numeric_price, warning, confidence
FROM product_results
WHERE run_id = ? AND row_index = ? AND is_deleted = 0
ORDER BY numeric_price ASC;
```

## Suggested Implementation Order

### Milestone 1: Safe DB Foundation

Files:

- `results_store.py`
- `tests/test_results_store.py`

Deliverables:

- schema migration,
- normalized `product_results`,
- run list/load APIs,
- backfill from JSON,
- tests.

Do not change the UI heavily in this milestone.

### Milestone 2: Run History UI

Files:

- `ui/app.py`
- maybe `ui/table_model.py`
- `tests/test_ui_app.py`

Deliverables:

- active run id,
- run selector/list,
- load older run,
- soft delete run,
- clear table without DB delete.

### Milestone 3: Filter/Sort/Pagination

Files:

- `results_store.py`
- `ui/app.py`
- maybe `ui/table_model.py`
- tests.

Deliverables:

- search/filter row,
- header sort,
- page size and page navigation,
- query-backed table loading.

### Milestone 4: Durable Edits

Files:

- `results_store.py`
- `ui/app.py`
- tests.

Deliverables:

- main cell edits persist,
- detail popup edits persist,
- selected primary persists,
- manual rows persist.

### Milestone 5: Export UX

Files:

- `ui/app.py`
- `output/excel.py`
- `results_store.py`
- tests.

Deliverables:

- default export folder,
- auto filename,
- open file/folder buttons,
- export current filtered/all run,
- run export path persisted.

### Milestone 6: Activity Feed, Advanced Logs, Resources

Files:

- `services/crawl.py`
- `ui/app.py`
- `results_store.py`
- maybe `core/events.py`
- tests.

Deliverables:

- user-friendly activity events,
- technical logs hidden behind Advanced,
- resources moved to Advanced/Performance,
- actionable performance warnings.

### Milestone 7: Keyword Concurrency Setting And Large Input Preflight

Files:

- `core/config.py`
- `services/crawl.py`
- `ui/app.py`
- tests.

Deliverables:

- auto/manual keyword concurrency setting,
- large input preflight confirmation,
- domain/profile guardrails,
- clear explanation in settings.

### Milestone 8: Visualization

Files:

- `results_store.py`
- `ui/app.py`
- maybe `ui/analytics.py`
- tests for query helpers.

Deliverables:

- run overview cards,
- domain coverage,
- selected keyword price spread,
- optional trend across runs.

## Risks And Mitigations

### Risk: Breaking existing DB files

Mitigation:

- Migrate idempotently.
- Keep `results_json` during transition.
- Add tests that create an old schema DB and open it with new store.
- Consider making a `.bak` copy before first migration if the DB exists.

### Risk: UI becomes too slow with 2,000 keywords

Mitigation:

- Page results.
- Query from SQLite instead of rebuilding full table each event.
- Limit activity feed rows.
- Avoid raw log flood in Tk.

### Risk: Manual edits conflict with future crawl result updates

Mitigation:

- Manual edits set `is_manual=1`.
- If a crawl re-saves the same keyword row, preserve manual rows unless user
  chooses rerun/overwrite.
- Keep automatic and manual rows distinguishable.

### Risk: User misunderstands clear/delete

Mitigation:

- `Clear bảng` only clears view.
- `Xóa phiên` soft-deletes selected run with confirmation.
- `Xóa toàn bộ dữ liệu` requires a stronger confirmation phrase.

### Risk: Too much concurrency triggers captcha

Mitigation:

- Keep auto defaults conservative.
- Manual keyword concurrency max 4.
- Force 1 in domain mode and persistent profile mode.
- Preflight warning for large inputs.

## Acceptance Criteria

The refactor is complete when:

- Users can see a list of previous crawl runs.
- Users can load any previous run.
- Users can filter/search/sort current run results.
- Users can page through large result sets.
- Manual edits and selected primary prices survive app restart.
- Excel export no longer asks for a path every time.
- Last exported file and folder can be opened directly.
- Technical logs are hidden from default UI.
- Resource metrics are in Advanced/Performance with actionable text.
- Keyword concurrency can be configured safely.
- 2,000 keyword input does not freeze the UI while loading/viewing results.
- Full test suite passes.

## Commands For Verification

Use the repo-local environment:

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check .
```

If security/dependency changes are made:

```powershell
.\.venv\Scripts\python.exe -m bandit -r src
.\.venv\Scripts\python.exe -m pip_audit
```

## Notes For The Implementing Agent

- Do not paste API keys into chat or source files.
- Do not require MCP Stitch for this refactor. The plan is implementable with
  the local repo and SQLite.
- Keep behavior backward-compatible during migration.
- Prefer small tested PRs/patches by milestone.
- Avoid rewriting `app.py` all at once unless there is a clear split into
  helper modules first.
- Keep UI text Vietnamese.
- Preserve explicit Excel export only; do not write Excel during crawling.

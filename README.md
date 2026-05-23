# Product Price Crawler

Desktop app for collecting product prices from pasted product keywords.

The app is built with Python, CustomTkinter, Playwright, HTTP extraction, and
Excel output. It supports two practical crawl modes:

- Domain mode: paste keywords plus optional domains. For each keyword/domain,
  the app uses learned site-search behavior or the site's own search UI, parses
  listing prices first, opens detail pages only when needed, and writes validated
  prices as `Web X` / `Gia Web X`.
- Open search mode: paste keywords only. For each keyword, the app uses the
  configured search provider chain lazily, validates candidate product prices,
  and continues to fallback providers when earlier candidates are weak. Candidate
  product pages are extracted with limited concurrency so top-5 batches do not
  wait for every URL strictly one-by-one.

## Customer-Safe Search

The customer build is zero-config. Customers do not need API keys, Tavily,
Google CSE, or any other paid/search-account setup.

Default search providers:

1. CloakBrowser Google provider, if `cloakbrowser` is installed.
2. DuckDuckGo fallback.

Google Custom Search and Tavily are internal developer-only providers. They are
disabled by default even if keys exist in `.env`; enable them only for internal
testing with explicit flags.

For domain mode, the app first tries cached learned search behavior, then the
target site's visible search UI. `SiteSearchProvider` remains only as a legacy
compatibility fallback before external provider candidates.

When external search returns a category/listing URL instead of a direct product
URL, domain mode now tries to parse that listing page as a fallback. This keeps
short model codes such as `7640dw` from being missed just because the category
URL itself does not contain the model code.

## Price Extraction

Each product URL is extracted through a fallback chain:

1. Direct HTTP fetch with browser-like headers.
2. CloakBrowser rendered HTML extraction, if installed.
3. Playwright page extraction fallback.

The shared HTML extraction pipeline is deterministic:

1. Detect discontinued/contact states where possible.
2. Extract structured data with JSON-LD, Microdata, and OpenGraph.
3. Read DOM/meta price fields.
4. Scan product tracking data and cleaned visible text.
5. Run Vietnamese price regex/smart scanning.
6. Return `N/A`, `Lien he`, `Bi chan`, `Ngung KD`, or `Loi` when a real price is
   not available.

The crawler does not treat any single scraped number as absolute truth. Each
accepted result can carry internal evidence metadata: extraction source,
confidence score, and a warning when the price is an outlier compared with
other prices for the same keyword. Outlier prices remain visible for review
instead of being silently removed.

## Quick Start

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe app.py
```

Copy `.env.example` to `.env` only when you need custom runtime settings.
Do not ship personal API keys in customer builds.

## License And Trial Builds

This public repository uses a proprietary "all rights reserved" license. The
source is visible for review/demo purposes, but commercial use, resale, and
redistribution require written permission from the owner.

The app includes a lightweight trial/license layer:

- Without a valid `license.json`, the app runs as a limited trial build.
- The default trial limit is 10 keywords per run. Override only for internal
  testing with `PRICE_CRAWLER_TRIAL_MAX_KEYWORDS`.
- A paid build can validate a signed `license.json` with
  `PRICE_CRAWLER_LICENSE_SECRET`.
- The license secret and license issuer tooling must stay outside this public
  repository.
- Excel exports include a visible copyright/license notice sheet.

This layer is a delivery-control and deterrence mechanism, not absolute desktop
DRM. For commercial handoff, combine it with a private build, obfuscation or
compilation, signed license files, and a controlled release process.

See:

- `LICENSE`
- `docs/release-checklist.md`
- `docs/demo-flow.md`
- `docs/plan/packaging-ownership-trial-plan.md`

## Configuration

```env
PRICE_CRAWLER_HEADLESS=true
PRICE_CRAWLER_CONCURRENCY=3
PRICE_CRAWLER_PLAYWRIGHT_DEBUG=true
PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD=50
PRICE_CRAWLER_OPEN_SEARCH_TARGET_RESULTS=5
PRICE_CRAWLER_OPEN_SEARCH_CANDIDATE_LIMIT=15
PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY=auto
PRICE_CRAWLER_CANDIDATE_EXTRACTION_TIMEOUT_S=120
PRICE_CRAWLER_OPEN_SEARCH_HTTP_TIMEOUT_S=8
PRICE_CRAWLER_MAX_PRODUCTS_PER_DOMAIN_KEYWORD=50
PRICE_CRAWLER_USER_DATA_DIR=
PRICE_CRAWLER_BROWSER_CHANNEL=
PRICE_CRAWLER_ENABLE_GOOGLE_CSE=false
GOOGLE_API_KEY=
GOOGLE_CSE_CX=
PRICE_CRAWLER_ENABLE_TAVILY=false
TAVILY_API_KEYS=
PRICE_CRAWLER_LICENSE_FILE=
PRICE_CRAWLER_LICENSE_SECRET=
PRICE_CRAWLER_TRIAL_MAX_KEYWORDS=10
```

Notes:

- Keep `PRICE_CRAWLER_ENABLE_GOOGLE_CSE=false` and
  `PRICE_CRAWLER_ENABLE_TAVILY=false` for customer handoff.
- `GOOGLE_API_KEY`, `GOOGLE_CSE_CX`, and `TAVILY_API_KEYS` are for internal
  testing only.
- `PRICE_CRAWLER_USER_DATA_DIR` enables a persistent Playwright profile and
  forces Playwright concurrency to `1`.
- `PRICE_CRAWLER_PLAYWRIGHT_DEBUG=true` writes trace/screenshot/HTML artifacts
  for failed Playwright tasks.
- For large batches, run headless and keep Playwright debug off unless you are
  actively investigating a failure. Persistent profile mode is useful for manual
  login/debugging, but it serializes browser work and is slower.
- `PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD` caps Excel output columns per keyword.
  The crawl can process more domains than the cap, but only the first validated
  results up to this number are exported.
- Runtime tuning lives in `.env` and is loaded centrally by
  `src/price_crawler/core/config.py`. Start with these knobs before changing
  source code:
  `PRICE_CRAWLER_OPEN_SEARCH_TARGET_RESULTS`,
  `PRICE_CRAWLER_OPEN_SEARCH_CANDIDATE_LIMIT`,
  `PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY`,
  `PRICE_CRAWLER_CANDIDATE_EXTRACTION_TIMEOUT_S`,
  `PRICE_CRAWLER_OPEN_SEARCH_HTTP_TIMEOUT_S`, and
  `PRICE_CRAWLER_MAX_PRODUCTS_PER_DOMAIN_KEYWORD`.
- The desktop `Cài đặt` popup can override the open-search target count,
  candidate cap, crawl speed preset, keyword concurrency, and outlier thresholds
  for the next run.
  Speed presets map to browser task concurrency and timeouts: `Ổn định` is for
  weak machines or fragile sites, `Cân bằng` is the default, and `Nhanh` needs
  stronger CPU/RAM and a stable network.
- Open-search keyword concurrency defaults to `auto`. For small batches the
  scheduler overlaps keyword work (`<=20` keywords: up to 3 at once, `21-30`: up
  to 4). Larger batches run one keyword at a time to reduce bot-like traffic and
  keep memory predictable. Manual values `1` to `4` are allowed for open-search
  mode, but domain mode and persistent profile mode force keyword concurrency to
  `1`; large manual batches show a confirmation before starting.
- Large inputs show a preflight summary before the crawl starts. It estimates
  keyword/domain volume, target websites, candidate cap, and effective keyword
  concurrency so users can split risky public-search batches before spending
  hours on a run.

## Output And Reports

The app stores crawl results in a local SQLite database during the run:

```text
data/crawl_results.sqlite3
```

The desktop UI reloads the latest stored run when opened. Excel is only written
when the user clicks `Xuất ra Excel`.

Default Excel export path:

```text
output/prices.xlsx
```

The run history sidebar includes a `Biểu đồ giá` view for the selected run. It
shows a simple price chart and price table for the selected keyword row, without
technical crawl metrics.

Excel export now contains two sheets.

`Summary` keeps one column pair per domain so multiple products from the same
site do not push later domains out of the table:

```text
STT | Keyword | Thời gian | hacom.vn | Giá hacom.vn | phongvu.vn | Giá phongvu.vn | ...
```

If a domain has more than one matching product, the summary price shows `(+N)`
and the full list is available in `Details`.

`Details` stores every product candidate:

```text
STT | Keyword | Domain | Rank | URL | Giá | Evidence | Confidence | Warning
```

The desktop table mirrors the `Summary` sheet for the configured number of
domain/result slots per keyword, stores the completion timestamp in `Thời gian`,
and shows live app/browser CPU and RAM usage when `psutil` is installed.
Double-click any domain URL or price cell in the table to open the in-app detail
popup for that keyword/domain. The popup shows all products under that domain
and can copy the detail rows to the clipboard. Press `F2`/`Enter` to edit the
selected cell, `Delete` to clear it, and `Ctrl+click` a URL/price cell to open
the source link in the browser. In the detail popup, select a product row and
click `Chọn giá này` to promote that row as the displayed summary price.
After export, the UI can open the generated Excel file directly.

The desktop UI starts crawl work in a separate worker process and receives
progress/results through a queue. This keeps the Tk event loop responsive while
Playwright, HTML parsing, and price validation are running.

Generate an error summary from the Excel result:

```powershell
.\.venv\Scripts\python.exe scripts\generate_error_report.py --file output\prices.xlsx
```

Generated report files:

```text
reports/error-summary/error_summary.html
reports/error-summary/error_details.csv
```

App logs are written to:

```text
logs/app.log
```

Inspect or reset learned domain search behavior:

```powershell
.\.venv\Scripts\python.exe tools\inspect_domain_knowledge.py
.\.venv\Scripts\python.exe tools\inspect_domain_knowledge.py --domain phongvu.vn
.\.venv\Scripts\python.exe tools\inspect_domain_knowledge.py --reset-domain phongvu.vn --yes
```

Playwright debug artifacts are written to:

```text
reports/playwright/<timestamp>-<task>/
```

## Checks

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m bandit -r src
.\.venv\Scripts\python.exe -m pip_audit
```

## Build

Windows v1 uses PyInstaller `onedir`:

```powershell
$Env:PLAYWRIGHT_BROWSERS_PATH="ms-playwright"
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\pyinstaller.exe build\app.spec --clean
```

The expected executable is:

```text
dist/ProductPriceCrawler/ProductPriceCrawler.exe
```

See:

- `docs/technical-spec.md`
- `docs/source-map.md`
- `docs/build-windows.md`
- `docs/customer-handoff.md`
- `docs/domain-search-redesign.md`
- `docs/playwright-debug.md`

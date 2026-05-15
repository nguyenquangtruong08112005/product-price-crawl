# Product Price Crawler

Desktop app for collecting product prices from pasted product keywords.

The app is built with Python, CustomTkinter, Playwright, HTTP extraction, and
Excel output. It supports two practical crawl modes:

- Domain mode: paste keywords plus optional domains. For each keyword/domain,
  the app searches inside that website, picks the best product URL, extracts one
  price, and writes it as `Web X` / `Gia Web X`.
- Open search mode: paste keywords only. For each keyword, the app uses the
  configured search provider chain to find up to 5 product URLs, extracts prices,
  and writes the same 5 web/price pairs.

## Customer-Safe Search

The customer build is zero-config. Customers do not need API keys, Tavily,
Google CSE, or any other paid/search-account setup.

Default search providers:

1. CloakBrowser Google provider, if `cloakbrowser` is installed.
2. DuckDuckGo fallback.

Google Custom Search and Tavily are internal developer-only providers. They are
disabled by default even if keys exist in `.env`; enable them only for internal
testing with explicit flags.

For domain mode, the app first tries the target site's own search page through
`SiteSearchProvider`. If that does not produce a product URL, it falls back to
the provider chain with domain filtering.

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

## Quick Start

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe app.py
```

Copy `.env.example` to `.env` only when you need custom runtime settings.
Do not ship personal API keys in customer builds.

## Configuration

```env
PRICE_CRAWLER_HEADLESS=true
PRICE_CRAWLER_CONCURRENCY=3
PRICE_CRAWLER_PLAYWRIGHT_DEBUG=true
PRICE_CRAWLER_USER_DATA_DIR=
PRICE_CRAWLER_BROWSER_CHANNEL=
PRICE_CRAWLER_ENABLE_GOOGLE_CSE=false
GOOGLE_API_KEY=
GOOGLE_CSE_CX=
PRICE_CRAWLER_ENABLE_TAVILY=false
TAVILY_API_KEYS=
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

## Output And Reports

Default Excel output:

```text
output/prices.xlsx
```

Output schema:

```text
STT | Keyword | Web 1 | Gia Web 1 | ... | Web 5 | Gia Web 5
```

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

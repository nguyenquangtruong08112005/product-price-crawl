# Source Map

This document maps the current project structure and the main source flows.

## Root Layout

```text
app.py                  Desktop app entrypoint.
AGENTS.md               Project rules for agent/dev work.
README.md               Setup, run, and verification commands.
pyproject.toml          Python package metadata and test/lint config.
requirements.txt        Flat dependency list.
build/                  PyInstaller packaging config.
docs/                   Technical notes and build/debug docs.
fixtures/               Saved sample inputs, HTML pages, and test fixtures.
scripts/                Repeatable utility scripts.
src/                    Application package source.
tests/                  Automated pytest suite.
tools/                  Ad hoc development/debug/live-check helpers.
```

Runtime/generated folders are intentionally git-ignored:

```text
.venv/
dist/
output/
logs/
reports/
profiles/
ms-playwright/
.pytest_cache/
.ruff_cache/
debug/
```

## Package Layout

```text
src/price_crawler/
  core/          Shared config, models, input parsing, paths, logging.
  ui/            CustomTkinter desktop UI.
  services/      Crawl orchestration and job workflow.
  browser/       Playwright browser/context management.
  search/        Search providers and URL filtering.
  extractors/    Price extraction and listing parsing.
  output/        Excel output writer.
```

## Main Flow

```text
app.py
  -> price_crawler.ui.app.main()
  -> price_crawler.services.crawl.run_crawl_job()
  -> parse keywords/domains and load config
  -> domain mode or open search mode finds product URLs
  -> HTTP/CloakBrowser/Playwright extractors get one price per URL
  -> output.excel writes rows incrementally
```

## Crawl Modes

```text
Domain mode:
  keyword + domain
    -> SiteSearchProvider builds target-site search URL
    -> CloakExtractor fetches rendered listing HTML when available
    -> listing.extract_product_links finds product URLs
    -> best matching product URL is extracted
    -> provider-chain fallback with domain filter if direct site search fails

Open search mode:
  keyword only
    -> provider chain returns up to 5 URLs
    -> each URL is extracted independently
    -> missing slots become N/A
```

## Important Modules

### `core/`

- `config.py`: loads `.env` into `AppConfig`; API search providers are
  developer-only and disabled unless explicit enable flags are set.
- `input_parser.py`: parses pasted keywords and optional domains.
- `models.py`: shared result dataclasses and status constants.
- `logging_config.py`: app log file setup.
- `paths.py`: runtime/resource path helpers for source and PyInstaller builds.

### `ui/`

- `app.py`: CustomTkinter UI, run/stop buttons, output path, logs panel.

### `services/`

- `crawl.py`: top-level crawl job flow.
  - Parses input.
  - Builds search provider chain.
  - Runs domain mode or open search mode.
  - Calls extractors in fallback order: HTTP, CloakBrowser, Playwright.
  - Writes Excel after each keyword.

### `search/`

- `base.py`: provider interface, provider chain, quota errors.
- `__init__.py`: builds the configured search provider chain.
- `google_cse.py`: Google Custom Search API provider.
- `tavily_provider.py`: Tavily search provider and credit helper.
- `duckduckgo.py`: DuckDuckGo provider.
- `cloak_google.py`: CloakBrowser-backed Google search provider.
- `site_search.py`: internal website search URL builder.
- `domain_filter.py`: product URL filtering helpers.
- `google_playwright.py`: legacy Playwright Google parsing helpers.

Provider registration order is defined in `search/__init__.py`. Customer builds
normally expose only CloakGoogle and DuckDuckGo because API-backed providers are
disabled by config:

```text
CloakGoogleProvider -> DuckDuckGoProvider
```

Internal developer mode can enable Google CSE and Tavily:

```text
CloakGoogleProvider -> GoogleCSEProvider -> TavilyProvider -> DuckDuckGoProvider
```

### `extractors/`

- `http.py`: direct HTTP fetch + HTML price extraction.
- `cloak.py`: CloakBrowser-backed page fetch/price extraction.
- `price.py`: Playwright page-level extraction fallback and legacy helpers.
- `pipeline.py`: unified deterministic HTML extraction waterfall.
- `smart_scanner.py`: site-agnostic visible text price scanner.
- `listing.py`: parses product links from rendered/search listing HTML.
- `debug_dump.py`: saves debug HTML snapshots.

### `browser/`

- `manager.py`: Playwright browser lifecycle, persistent profile support, trace/debug artifacts.

### `output/`

- `excel.py`: Excel schema and incremental row writer.

## Runtime Configuration

Loaded by `src/price_crawler/core/config.py`:

```text
PRICE_CRAWLER_HEADLESS         true/false browser mode.
PRICE_CRAWLER_CONCURRENCY      Crawl/browser concurrency limit.
PRICE_CRAWLER_USER_DATA_DIR    Optional persistent Playwright profile folder.
PRICE_CRAWLER_BROWSER_CHANNEL  Optional Playwright channel, for example chrome.
PRICE_CRAWLER_ENABLE_GOOGLE_CSE Internal flag; false for customer handoff.
GOOGLE_API_KEY                 Internal Google Custom Search API key.
GOOGLE_CSE_CX                  Internal Google Custom Search engine id.
PRICE_CRAWLER_ENABLE_TAVILY    Internal flag; false for customer handoff.
TAVILY_API_KEYS                Internal comma/newline-separated Tavily keys.
```

Read directly by `src/price_crawler/browser/manager.py`:

```text
PRICE_CRAWLER_PLAYWRIGHT_DEBUG true/false debug artifact toggle.
```

## Utility Scripts

```text
scripts/generate_error_report.py
```

Generates HTML/CSV summaries from `output/prices.xlsx`, focused on error statuses by domain and status.

```text
tools/check_credits.py
tools/debug/*
tools/live/*
```

Development-only helpers. They are not part of the app runtime.

## Where To Change Common Things

- Add a new search provider: `src/price_crawler/search/`, then register it in `search/__init__.py`.
- Improve price extraction: `src/price_crawler/extractors/pipeline.py` and `smart_scanner.py`.
- Change browser/profile behavior: `src/price_crawler/browser/manager.py`.
- Change Excel columns: `src/price_crawler/output/excel.py`.
- Change UI fields/buttons: `src/price_crawler/ui/app.py`.
- Change crawl order/fallback strategy: `src/price_crawler/services/crawl.py`.
- Change error report output: `scripts/generate_error_report.py`.

# Source Map

This document maps the current project structure and the main source flows.

## Root Layout

```text
app.py                  Desktop app entrypoint.
AGENTS.md               Project rules for agent/dev work.
LICENSE                 Proprietary all-rights-reserved license.
RELEASE.md              Current release notes.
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
  domain/        SQLite-backed learned domain/search knowledge.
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
  -> starts a separate crawler worker process for long-running crawl work
  -> price_crawler.services.crawl.run_crawl_job()
  -> parse keywords/domains and load config
  -> domain mode or open search mode finds product URLs
  -> HTTP/CloakBrowser/Playwright extractors get one price per URL
  -> price_quality annotates evidence, confidence, and outlier warnings
  -> result_grouping groups many products under each domain for display/export
  -> output.results_store persists rows incrementally
  -> output.excel writes only when the user clicks export
```

## Crawl Modes

```text
Domain mode:
  keyword + domain
    -> cached SQLite search pattern is tried first when trusted
    -> homepage search UI discovery runs when cache is missing/stale
    -> legacy SiteSearchProvider direct URL is used only as compatibility fallback
    -> CloakExtractor fetches rendered listing HTML when available
    -> listing.extract_product_links finds product URLs
    -> product prices are extracted up to the safe per-domain limit
    -> provider-chain fallback with domain filter if internal search fails
    -> provider category/listing URLs are parsed when direct product URLs are missing

Open search mode:
  keyword only
    -> provider chain yields candidates one provider at a time
    -> candidate URLs are ranked and extracted
    -> fallback continues until enough validated prices are found
```

## Important Modules

### `core/`

- `config.py`: loads `.env` into `AppConfig`; API search providers are
  developer-only and disabled unless explicit enable flags are set.
- `app_identity.py`: app name, version, owner, copyright, and build channel.
- `constants.py`: stable app constants such as browser defaults, timeouts,
  status strings, price thresholds, detection phrases, and HTTP headers.
- `input_parser.py`: parses pasted keywords and optional domains.
- `license.py`: public-safe trial/license helpers. It verifies signed
  `license.json` files when a private secret is supplied outside the repo, and
  otherwise keeps the app in limited trial mode.
- `models.py`: shared result dataclasses and status constants.
- `price_quality.py`: converts display prices to numeric VND, assigns evidence
  metadata, and flags cross-site outliers without deleting them.
- `result_grouping.py`: groups flat crawl results by domain, selects one
  primary result per domain, and preserves secondary results for details.
- `logging_config.py`: app log file setup.
- `paths.py`: runtime/resource path helpers for source and PyInstaller builds.

### `ui/`

- `app.py`: CustomTkinter UI with a flat top toolbar, keyword/website inputs,
  live result table, copy/export/open-Excel buttons, run history, filtering by
  search text and website, and user-triggered technical log/performance popups.
  The crawl job runs in a separate `multiprocessing.Process`; Tk only
  drains log/result events from a queue so heavy parsing/browser work does not
  freeze the UI event loop. The main result grid is a domain summary: one domain
  owns one URL/price column pair, with `(+N)` showing extra products on that
  domain. Double-clicking a domain URL/price cell opens the detail popup for all
  products found under that keyword/domain. `F2`/`Enter` edits cells, `Delete`
  clears the active cell, `Ctrl+click` opens a source URL, and the detail popup
  can promote a selected product row as the summary price. Open-search runs show
  generic `Website 1..N` columns, while domain runs use the entered website names
  as column titles. Large inputs show a preflight confirmation before the worker
  process starts.
- `helpers.py`: UI constants and pure helper functions for table column mapping,
  settings parsing, export path defaults, large-batch warnings, file opening,
  and activity-message normalization.
- `settings_dialog.py`: settings popup for open-search target count, candidate
  limit, crawl speed, crawl price mode, result filtering (`top_pages` keeps the
  current top-result behavior; `priced_only` excludes `Liên hệ` / `Ngừng KD`
  from the main 5 slots), keyword concurrency, outlier thresholds, and Excel
  export defaults.
- `worker.py`: multiprocessing crawl worker entrypoint and safe queue event
  publishing. The UI imports this callable so the heavy crawl process stays out
  of Tk's event loop. It also checks the trial keyword cap before starting the
  crawl job.
- `resources.py`: optional `psutil`-backed app/browser CPU and RAM monitor.

### `services/`

- `crawl.py`: top-level crawl job flow.
  - Parses input.
  - Builds search provider chain.
  - Runs domain mode or open search mode.
  - Calls extractors in fallback order: HTTP, CloakBrowser, Playwright.
  - In domain mode, tries cached site-search knowledge, homepage discovery,
    legacy direct URL fallback, then provider candidates with quality gates.
  - If provider search only returns a category/listing URL, attempts listing-card
    extraction before declaring the domain/keyword missing.
  - Annotates keyword results with price evidence, confidence, and outlier
    warnings before saving.
  - In open-search mode, extracts candidates in batches sized to the number of
    still-missing valid prices. Once the target count is reached and outlier
    replacement does not need more results, later candidates are not started.
  - Open-search price mode controls how Google SERP price hints are used:
    `accuracy` always verifies on product pages, `balanced` verifies product
    pages first and only falls back to SERP price when the page fails, and
    `fast` can accept SERP price directly while sampling a configurable ratio
    for product-page verification.
  - CloakGoogle search is page-1-first by default. Even when the candidate cap
    is higher than 10, it will use the first Google result page only unless the
    advanced env `PRICE_CRAWLER_GOOGLE_SERP_PAGES` is explicitly raised.
  - Open-search keyword scheduling defaults to adaptive `auto`: `<=20` keywords
    can run up to 3 keywords concurrently, `21-30` can run up to 4, and larger
    batches stay at 1 keyword at a time. The settings UI/env can override this
    with manual values `1` to `4` for open-search mode; domain mode and
    persistent profile mode force it to 1.
  - Saves keyword results incrementally to the SQLite results store; Excel is
    explicit user-triggered export only.
- `quality.py`: shared result quality gate helpers: displayable-result checks,
  numeric-price checks, status-only (`Liên hệ` / `Ngừng KD`) filtering,
  rejection reasons, and visible failure rows.
- `url_filter.py`: open-search URL identity, tracking-query de-duplication,
  junk/accessory URL filtering, and candidate/listing URL ranking.
- `outliers.py`: open-search peer-median outlier detection used before
  replacement searches.

### `search/`

- `base.py`: provider interface, provider chain, quota errors. `search()` keeps
  the legacy first-provider behavior; `iter_search()` lets crawl validate one
  provider's candidates before deciding whether to call the next provider.
- `__init__.py`: builds the configured search provider chain.
- `google_cse.py`: Google Custom Search API provider.
- `tavily_provider.py`: Tavily search provider and credit helper.
- `duckduckgo.py`: DuckDuckGo provider.
- `cloak_google.py`: CloakBrowser-backed Google search provider.
- `site_search.py`: internal website search URL builder.
- `domain_filter.py`: product URL filtering helpers.
- `google_playwright.py`: legacy Playwright Google parsing helpers.

### `domain/`

- `knowledge.py`: SQLite repository for learned domain profiles, search
  patterns, crawl observations, and product URL hints.
- `discovery.py`: homepage search UI discovery and URL-pattern inference.
- `modal.py`: safe modal/overlay dismissal before search discovery.
- `executor.py`: cached search-pattern executor with confidence updates.
- `__init__.py`: public exports for domain knowledge value objects and
  repository.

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
- `dom_price.py`: primary product DOM price extraction, explicit `data-price`
  extraction, contact/discontinued detection, and final price validation.
- `dom_utils.py`: shared product-detail DOM helpers, non-primary section
  pruning, primary scope scoring, title/text normalization helpers.
- `structured_data.py`: JSON-LD, microdata/OpenGraph, DOM `itemprop="price"`,
  and Odoo tracking-data extraction strategies used by the pipeline.
- `smart_scanner.py`: site-agnostic visible text price scanner.
- `listing.py`: parses product cards, URLs, and visible listing prices from
  rendered/search listing HTML before detail pages are opened.
- `debug_dump.py`: saves debug HTML snapshots.

### `browser/`

- `manager.py`: Playwright browser lifecycle, persistent profile support, trace/debug artifacts.

### `output/`

- `excel.py`: explicit export writer with `Summary` and `Details` sheets. The
  summary groups by domain; details keep every product candidate with evidence,
  confidence, and warning metadata. Column widths are auto-sized to current
  sheet content within bounded maximums. Trial/full exports can include a
  visible `Ban quyen` notice sheet.
- `results_store.py`: SQLite persistence for crawl runs and keyword results so
  the UI can reload the latest batch without writing Excel during crawl. It also
  stores desktop settings such as open-search target count, candidate cap, crawl
  speed preset, crawl price mode, keyword concurrency, and outlier thresholds.
  It exposes run overview, domain coverage, and keyword price-spread queries for
  the UI visualization popup.

## Runtime Configuration

Loaded by `src/price_crawler/core/config.py`:

```text
PRICE_CRAWLER_HEADLESS         true/false browser mode.
PRICE_CRAWLER_CONCURRENCY      Crawl/browser concurrency limit.
PRICE_CRAWLER_USER_DATA_DIR    Optional persistent Playwright profile folder.
PRICE_CRAWLER_BROWSER_CHANNEL  Optional Playwright channel, for example chrome.
PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD Excel export cap per keyword.
PRICE_CRAWLER_OPEN_SEARCH_TARGET_RESULTS Required valid results in open-search mode.
PRICE_CRAWLER_OPEN_SEARCH_CANDIDATE_LIMIT Candidate URLs inspected per provider.
PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY auto or manual 1-4 keyword workers.
PRICE_CRAWLER_CRAWL_MODE     accuracy, balanced, or fast SERP price policy.
PRICE_CRAWLER_VERIFY_RATIO   Fast-mode SERP price sample verification ratio.
PRICE_CRAWLER_GOOGLE_SERP_PAGES Advanced CloakGoogle page cap, default 1.
PRICE_CRAWLER_CANDIDATE_EXTRACTION_TIMEOUT_S Per-candidate extraction timeout.
PRICE_CRAWLER_OPEN_SEARCH_HTTP_TIMEOUT_S Direct HTTP extraction timeout in open search.
PRICE_CRAWLER_MAX_PRODUCTS_PER_DOMAIN_KEYWORD Listing product cap per domain/keyword.
PRICE_CRAWLER_ENABLE_GOOGLE_CSE Internal flag; false for customer handoff.
GOOGLE_API_KEY                 Internal Google Custom Search API key.
GOOGLE_CSE_CX                  Internal Google Custom Search engine id.
PRICE_CRAWLER_ENABLE_TAVILY    Internal flag; false for customer handoff.
TAVILY_API_KEYS                Internal comma/newline-separated Tavily keys.
PRICE_CRAWLER_LICENSE_FILE     Optional path to signed license.json.
PRICE_CRAWLER_LICENSE_SECRET   Private license verification secret for paid builds.
PRICE_CRAWLER_TRIAL_MAX_KEYWORDS Trial keyword cap per run, default 10.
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
tools/inspect_domain_knowledge.py
tools/debug/*
tools/live/*
```

Development-only helpers. They are not part of the app runtime.

`tools/inspect_domain_knowledge.py --reset-domain <domain> --yes` deletes
learned data for one domain so the next crawl can relearn changed search
behavior.

## Where To Change Common Things

- Add a new search provider: `src/price_crawler/search/`, then register it in `search/__init__.py`.
- Improve price extraction: `src/price_crawler/extractors/pipeline.py` and `smart_scanner.py`.
- Change browser/profile behavior: `src/price_crawler/browser/manager.py`.
- Change Excel columns: `src/price_crawler/output/excel.py`.
- Change UI fields/buttons: `src/price_crawler/ui/app.py`.
- Change crawl order/fallback strategy: `src/price_crawler/services/crawl.py`.
- Change error report output: `scripts/generate_error_report.py`.

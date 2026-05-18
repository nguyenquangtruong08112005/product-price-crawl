# Technical Spec

This document describes the current source behavior of the desktop product price
crawler.

## Input

- Keywords: one product keyword per line. Empty lines are ignored.
- Domains: optional, one domain per line. Domain mode can process more than 5
  domains; Excel columns expand as results are accumulated.
- Search credentials: internal developer-only values from `.env`.

Supported `.env` keys:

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
```

Customer handoff builds keep both API-provider flags set to `false`. This keeps
the app zero-config for non-technical users and prevents personal API keys from
being consumed accidentally.

## Modes

### Mode A: Domain Mode

Used when the user provides one or more domains.

For each keyword/domain pair:

1. Normalize and validate the domain.
2. Try a cached SQLite search pattern when it has enough confidence.
3. If needed, open the homepage, dismiss safe modals, find the site's search UI,
   submit the keyword, and learn the resulting search URL pattern.
4. Fall back to the legacy direct URL builder only as a compatibility path.
5. Fetch/render listing HTML and parse product cards, URLs, and visible listing
   prices.
6. Use listing prices first; open product detail pages only when listing prices
   are missing or suspicious.
7. If internal search fails to produce a validated price, fall back to provider
   candidates with domain filtering.

This mode avoids general Google search when a site's own search page is enough.

### Mode B: Open Search Mode

Used when the user only provides keywords.

For each keyword:

1. Search through the configured provider chain lazily.
2. Rank product-like URL candidates.
3. Extract and validate prices with limited candidate concurrency. Candidate
   batches are sized to the number of still-missing valid prices, so when the
   first batch satisfies the configured target, later candidates are not
   started.
4. Resolve keyword concurrency. `auto` uses up to 3 keyword workers for `<=20`
   keywords, up to 4 for `21-30`, and 1 worker for larger batches. Manual values
   `1` to `4` are allowed for open-search mode; domain mode and persistent
   profile mode force this back to 1.
5. Run outlier detection; if prices are consistent, finish the keyword.
6. Continue to the next provider when earlier candidates are blocked,
   contact-only, not found, or below threshold.

Open-search mode records the completion timestamp per keyword, persists each
keyword result to SQLite, and emits a row callback after each keyword so the
desktop UI can update the table while a long batch is still running.

Before worker startup, large inputs show a preflight summary. The UI currently
uses this for 100+ keyword batches or 500+ keyword/domain search operations. The
summary shows crawl mode, target website count, candidate cap, effective keyword
concurrency, and a rough upper-bound volume estimate.

Loaded runs can be visualized from the run history sidebar. The user-facing
visualization uses existing Tk widgets and SQLite result data: a simple price
bar chart plus a price table for the selected keyword row. Technical run metrics
are intentionally not shown in this popup.

## Search Provider Chain

Provider registration lives in `src/price_crawler/search/__init__.py`.

Customer-default order:

1. `CloakGoogleProvider`: optional CloakBrowser-backed Google provider.
2. `DuckDuckGoProvider`: free fallback.

Internal developer-only providers:

- `GoogleCSEProvider`: enabled only when `PRICE_CRAWLER_ENABLE_GOOGLE_CSE=true`
  and `GOOGLE_API_KEY` + `GOOGLE_CSE_CX` are configured.
- `TavilyProvider`: enabled only when `PRICE_CRAWLER_ENABLE_TAVILY=true` and
  `TAVILY_API_KEYS` is configured; supports multi-key rotation.

`google_playwright.py` remains as a legacy Playwright Google parser/debug helper,
but the main provider chain no longer depends on it as the preferred path.

`ProviderChain.search()` remains for compatibility. Crawl paths that need quality
gating use `ProviderChain.iter_search()` so a provider returning URLs does not
stop the fallback chain until a candidate produces a validated product price.

## Price Extraction Strategy

Product-page extraction is coordinated by `src/price_crawler/services/crawl.py`.

For each URL, the fallback order is:

1. `extract_price_http(url)`: direct HTTP fetch with browser-like headers.
2. `CloakExtractor.extract_price(url)`: optional rendered HTML extraction.
3. `extract_price(page, url)`: Playwright fallback.

The shared HTML pipeline lives in `src/price_crawler/extractors/pipeline.py`.
It tries:

1. Product availability/status detection, including discontinued states.
2. Primary product DOM extraction before structured data, so visible sale/current
   prices can beat stale JSON-LD and related-product sections.
3. Structured data: JSON-LD, Microdata, and OpenGraph through `extruct` when
   installed.
4. DOM/meta price fields such as `itemprop="price"`.
5. Product tracking data attributes.
6. Cleaned text extraction through `trafilatura` when installed.
7. Full HTML smart price scanning for Vietnamese price formats.
8. Contact-price fallback.

Suspicious low values below the configured threshold are discarded so accessory
prices such as toner, service fees, or old-price fragments are less likely to be
returned as the product price.

The smart scanner scores nearby labels as well as CSS hints. Current/sale labels
such as `Gia ban`, `Gia khuyen mai`, and `Gia uu dai` are preferred over old or
listed prices; crossed-out prices, voucher/discount amounts, hotline numbers,
and related-product sections are penalized. If a contact-only block exists, it
can override stale structured data only when no primary numeric price zone is
present on the page.
For compact rendered price clusters that show an old price, discount percent,
and a lower current price, the lower current price is preferred even when CSS
class names are generated hashes. Sections titled like related products or same
price-segment products are removed before primary product extraction.

The extractor treats price candidates as scoped evidence, not just numbers:

- Product list, carousel, related/similar product, combo, accessory, variant,
  popup, support, showroom, hotline, coupon, and gift sections are removed
  before generic fallback scanning.
- Explicit price attributes such as `data-price`, `content`, and hidden price
  inputs are trusted only when they are in a high-confidence product price
  context. Generic combo/accessory `data-price` fields are not enough.
- Product collection blocks with multiple product links and prices are not
  treated as a product-detail price source. Listing pages are handled by the
  listing parser instead.
- If no high-confidence main product price remains, the pipeline should return
  no numeric price rather than guessing from page chrome or related products.

## Browser Management

`BrowserManager` opens one Playwright browser for the crawl job.

- Normal mode creates and closes browser contexts per task.
- Persistent profile mode uses `PRICE_CRAWLER_USER_DATA_DIR`.
- Persistent profile mode forces Playwright concurrency to `1`.
- Images, media, and fonts are blocked to reduce RAM/CPU usage.
- Failed Playwright tasks can write trace, screenshot, HTML, and error files.

Debug artifacts:

```text
reports/playwright/<timestamp>-<task>/
```

## Output Schema

The crawler no longer writes Excel during the crawl. Runtime results are saved
incrementally to `data/crawl_results.sqlite3`, and the desktop UI reloads the
latest run from that database. Excel is generated only when the user explicitly
clicks export/save.

```text
STT | Keyword | Thời gian | Web 1 | Giá Web 1 | ... | Web N | Giá Web N
```

`N` expands dynamically up to the configured desktop target/result count for
interactive export, while environment caps still bound automated handoff
workbooks.

Status/value meanings:

- `N/A`: no URL, no price found, or slot is empty.
- `Lien he`: page indicates contact/call for price.
- `Bi chan`: page/search result is blocked or requires verification.
- `Ngung KD`: product is discontinued or no longer sold.
- `Loi`: timeout, navigation failure, or unexpected extraction error.

## Error Visualization

After a crawl, generate an HTML/CSV report:

```powershell
.\.venv\Scripts\python.exe scripts\generate_error_report.py --file output\prices.xlsx
```

Outputs:

```text
reports/error-summary/error_summary.html
reports/error-summary/error_details.csv
```

The report groups failures by status and domain, then lists the exact keyword,
slot, URL, and Excel row for manual checking.

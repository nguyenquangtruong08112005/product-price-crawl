# Technical Spec

This document describes the current source behavior of the desktop product price
crawler.

## Input

- Keywords: one product keyword per line. Empty lines are ignored.
- Domains: optional, one domain per line. The intended UI workflow is up to 5
  domains because the Excel output has 5 web/price slots.
- Search credentials: internal developer-only values from `.env`.

Supported `.env` keys:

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

Customer handoff builds keep both API-provider flags set to `false`. This keeps
the app zero-config for non-technical users and prevents personal API keys from
being consumed accidentally.

## Modes

### Mode A: Domain Mode

Used when the user provides one or more domains.

For each keyword/domain pair:

1. Normalize and validate the domain.
2. Build a direct site-search URL through `SiteSearchProvider`.
3. Fetch/render the listing page and parse product links.
4. Choose the best product URL for the keyword/domain.
5. Extract one price from that product URL.
6. If direct site search fails, fall back to the configured search provider chain
   with domain filtering.

This mode avoids general Google search when a site's own search page is enough.

### Mode B: Open Search Mode

Used when the user only provides keywords.

For each keyword:

1. Search through the configured provider chain.
2. Keep up to 5 organic/product-like URLs.
3. Extract one price from each URL.
4. Fill missing slots with `N/A`.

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

The Excel writer saves incrementally after each keyword row.

```text
STT | Keyword | Web 1 | Gia Web 1 | Web 2 | Gia Web 2 | Web 3 | Gia Web 3 | Web 4 | Gia Web 4 | Web 5 | Gia Web 5
```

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

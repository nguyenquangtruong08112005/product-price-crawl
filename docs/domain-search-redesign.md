# Domain Search Redesign

This document defines the next architecture for domain mode. The goal is to make
the crawler work on arbitrary customer-supplied websites without hardcoded
domain search URLs.

## Goals

- Do not hardcode domain-specific search URL templates as the primary strategy.
- Support any number of user-supplied domains.
- Learn each site's internal search behavior from the live website.
- Reuse learned patterns, but never trust cached patterns forever.
- Extract prices from listing pages first; open product-detail pages only when
  listing prices are missing or suspicious.
- Keep the batch resilient: blocked pages, modals, timeouts, and UI changes must
  return clear statuses and continue the rest of the job.
- Keep the implementation OOP/SOLID with clean module boundaries.

## Target Flow

```text
User domains + keywords
  -> normalize domains
  -> for each domain
       -> load domain knowledge from SQLite
       -> open homepage
       -> dismiss modal/cookie overlays when possible
       -> discover search bar or search button
       -> submit keyword through the site's own search UI
       -> observe and classify the resulting listing URL
       -> persist trusted search/listing pattern
       -> parse listing products
       -> extract product URL and listing price
       -> open product detail only when listing price is missing
       -> continue pagination/load-more within configured limits
       -> write Excel incrementally
       -> fallback to provider chain if internal site search fails
```

## Search Discovery

The crawler should prefer real UI discovery over guessed URLs:

1. Open `https://domain`.
2. Dismiss obvious overlays.
3. Find visible search input candidates.
4. If no input is visible, click likely search buttons/icons and retry.
5. Type the keyword and submit with Enter or form submit.
6. Record the final URL after navigation.
7. Validate whether the resulting page looks like a product listing.

Search input candidate signals:

- `input[type=search]`
- placeholders containing `search`, `tim`, `tìm`, `keyword`, `san pham`, `sản phẩm`
- labels or nearby text indicating search
- visible header search forms
- search icon buttons that reveal an input

Avoid treating newsletter, login, order tracking, and support forms as product
search.

## URL Trust Model

Cached URLs are hints, not permanent rules.

For every successful search, persist a normalized pattern:

```text
example: https://phongvu.vn/search?router=productListing&query=abc
path: /search
query_param: query
static_params: router=productListing
confidence: increases after successful listing extraction
```

A future listing URL is more trusted when it matches:

- same domain
- same path
- same query parameter carrying the keyword
- similar static params
- product-listing DOM signals
- several product cards or product links

A URL is less trusted when it looks like:

- blog/news/review/support/about/contact/category-only page
- no product cards
- no product URLs
- no price fields and no product-detail links
- path changed repeatedly after cached pattern reuse

If a cached pattern fails several times, reduce confidence and rediscover search
from the homepage.

## Listing Extraction

After search returns a product list:

1. Parse product cards.
2. Extract product URL.
3. Extract listing price if visible.
4. Validate price with the shared price pipeline rules.
5. If price is missing, contact-only, blocked, or suspicious, open the detail URL.
6. Continue through pagination or load-more until limits are reached.

The crawler must not stop at 2 products/domain. It should continue within safe
limits.

Recommended configurable defaults:

```text
PRICE_CRAWLER_MAX_PRODUCTS_PER_DOMAIN_KEYWORD=50
PRICE_CRAWLER_MAX_LISTING_PAGES_PER_KEYWORD=5
PRICE_CRAWLER_DOMAIN_TIMEOUT_SECONDS=180
PRICE_CRAWLER_PAGE_TIMEOUT_SECONDS=30
```

These limits keep broad searches from running forever.

## Modal Handling

Modals can block typing, clicking, or reading the product list. Add a dedicated
modal-dismissal service before search and after navigation.

Dismissal strategies:

- press `Escape`
- click visible close buttons
- click buttons with text like `Đóng`, `Bỏ qua`, `Để sau`, `Không`, `No thanks`
- accept/dismiss cookie banners
- avoid destructive buttons such as login, checkout, purchase, or subscribe

If a modal cannot be closed, record a clear status and fallback instead of
crashing the batch.

## UI Or URL Changes

When a site changes URL structure or UI:

- Try cached pattern first only if confidence is good.
- Validate the result with listing-page signals.
- If validation fails, rediscover search from homepage.
- Reduce confidence for the stale pattern.
- Store the newly observed pattern if it succeeds.

The tool should never assume an old URL pattern is correct only because it was
previously saved.

## Local Persistence

Use SQLite. It is lightweight, local, inspectable, and easy to ship with a
desktop app.

Recommended path:

```text
data/domain_knowledge.sqlite3
```

Suggested tables:

```text
domain_profiles
  id
  domain
  last_seen_at
  confidence
  notes

search_patterns
  id
  domain
  method
  path
  query_param
  static_params_json
  form_selector
  input_selector
  submit_selector
  confidence
  success_count
  fail_count
  last_success_at
  last_failure_at

trusted_listing_urls
  id
  domain
  sample_url
  path
  query_param
  product_count
  confidence
  observed_at

crawl_observations
  id
  domain
  keyword
  listing_url
  product_count
  extracted_count
  status
  observed_at

product_url_patterns
  id
  domain
  positive_path_hint
  negative_path_hint
  confidence
```

## Proposed Classes

```text
DomainCrawlOrchestrator
  Coordinates domain-mode workflow, limits, progress, fallback.

DomainKnowledgeRepository
  Reads/writes SQLite domain profiles, search patterns, observations.

SearchPatternDiscoverer
  Opens homepage, dismisses modals, finds search UI, submits keyword.

SiteSearchExecutor
  Executes cached or newly discovered search patterns.

ListingUrlClassifier
  Scores whether a result URL is a trusted product-listing page.

ListingProductExtractor
  Extracts product cards, product URLs, listing prices, pagination/load-more.

ProductDetailExtractor
  Opens product-detail pages only when listing price is missing or invalid.

ModalDismissalService
  Safely handles popups/cookie banners/search-blocking overlays.
```

Design patterns:

- Strategy: different search execution methods, modal handlers, pagination
  handlers, and price extraction methods.
- Repository: SQLite persistence for domain knowledge.
- Chain of Responsibility: extraction waterfall and fallback search flow.
- Value Objects: normalized domain, trusted listing URL, search pattern.

## Fallback Behavior

If internal site search fails:

```text
Direct UI site search
  -> cached pattern retry if available
  -> rediscover from homepage
  -> provider chain with domain filter
  -> not_found/blocked/error status
```

Every failure path must log the exact reason and continue the batch.

## Run The Tool

From Windows `cmd.exe`:

```cmd
cd /d D:\02_projects\freelance\product-price-crawl
scripts\run_app.bat
```

Manual source run:

```cmd
cd /d D:\02_projects\freelance\product-price-crawl
.\.venv\Scripts\python.exe app.py
```

Install/update dependencies:

```cmd
cd /d D:\02_projects\freelance\product-price-crawl
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium
```

Run checks:

```cmd
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m bandit -r src
```

Check Tavily credits for internal diagnostics only:

```cmd
.\.venv\Scripts\python.exe tools\check_credits.py
```

Customer builds should keep Tavily and Google CSE disabled.

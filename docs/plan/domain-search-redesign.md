# Domain Search Redesign Plan

This plan supersedes the older `docs/domain-search-redesign.md` draft and
incorporates useful findings from `docs/plan/hardcode_audit.md`.

## Why This Exists

Blind/open search is now usable enough. The next risky area is domain mode:
the current implementation still depends on hardcoded site-search URL templates
and fixed output assumptions that do not fit customer-supplied arbitrary
domains.

The goal is not to add more domain templates. The goal is to make the crawler
discover, validate, reuse, and retire site-search behavior safely.

## Confirmed Current Problems

- `SiteSearchProvider` still contains hardcoded domain search URL patterns.
- Unknown domains fall back to `https://{domain}/search?q={keyword}`, which is
  only a guess.
- Domain mode previously sliced `domains[:5]`; this is now removed in
  orchestration.
- Domain mode previously extracted at most 2 products per domain/keyword; the
  current safe limit is centralized as `MAX_PRODUCTS_PER_DOMAIN_KEYWORD`.
- The provider chain may stop too early after it receives URLs, before product
  and price quality are validated.
- Listing extraction and product-detail extraction are mixed inside
  `services/crawl.py`, making the flow harder to evolve.
- Hardcoded operational values are scattered: browser locale/timezone/viewport,
  user-agent strings, timeouts, status strings, Vietnamese detection phrases,
  price regexes, and domain knowledge.

## Useful Findings From Hardcode Audit

The audit is useful, but it mixes two kinds of hardcode that should not be
solved the same way.

### Runtime Domain Knowledge

These values should move out of code and into local persisted knowledge because
they vary by website and can change without a new app release:

- site search patterns
- trusted listing URL patterns
- product URL positive/negative hints
- excluded or low-value domains
- crawl observations and domain reliability scores

Use SQLite for these.

### Stable Application Constants

These values should be centralized in code first, not placed in SQLite:

- browser locale, timezone, viewport, user-agent
- timeout defaults
- concurrency defaults
- status strings
- common regexes
- contact/discontinued/blocked/soft-404 phrases
- price validation thresholds

Use `core/constants.py` or typed config objects for these.

This separation matters. If we put everything into SQLite immediately, the
implementation becomes too broad and brittle. If we keep domain knowledge in
constants, the app remains tied to known sites.

## Non-Negotiable Requirements

- Do not hardcode domain-specific search URLs as the primary search method.
- Support arbitrary customer-supplied domains.
- Support more than 5 domains in crawl logic.
- Prefer each website's own search UI when available.
- Persist learned search behavior locally with confidence scores.
- Cached knowledge is a hint, not a permanent source of truth.
- Extract listing prices first; open detail pages only when needed.
- Parse all relevant product cards within configured safe limits, not a fixed
  maximum of 2 products.
- If pages block, timeout, show modals, or change UI, record a clear status and
  continue the batch.
- Keep external API providers opt-in only.

## Target Domain Flow

```text
keywords + domains
  -> normalize domains
  -> for each domain
       -> open or reuse one domain session
       -> load domain profile and search patterns from SQLite
       -> try cached pattern if confidence is good
       -> if cached pattern fails, discover search from homepage UI
       -> dismiss modal/cookie/search overlays when safe
       -> submit keyword through site search UI
       -> observe final URL and form/query behavior
       -> classify listing page quality
       -> persist or update search pattern confidence
       -> extract product cards and listing prices
       -> open product detail only when listing price is missing/suspicious
       -> continue pagination/load-more within safe limits
       -> if internal search fails, fallback to provider chain with domain filter
       -> rank validated product results
       -> write Excel incrementally
```

## Search Discovery

Discovery should behave like a user:

1. Open `https://domain`.
2. Dismiss obvious overlays.
3. Find visible search input candidates.
4. If no input is visible, click likely search buttons/icons and retry.
5. Type keyword and submit with Enter or form submit.
6. Record the resulting URL and DOM signals.
7. Validate that the result is a product listing before trusting it.

Search input signals:

- `input[type=search]`
- `role=search`
- form action near a search input
- placeholder/aria-label/name/id containing search intent:
  `search`, `tim`, `tim kiem`, `tìm`, `tìm kiếm`, `keyword`, `san pham`,
  `sản phẩm`
- header search forms
- search icon button that reveals an input

Avoid false search forms:

- newsletter signup
- login/register
- order tracking
- warranty lookup
- support/contact form

## Modal Handling

Add a dedicated `ModalDismissalService`.

Safe actions:

- press `Escape`
- click visible close buttons
- click `Đóng`, `Bỏ qua`, `Để sau`, `Không`, `No thanks`, `Accept`
- dismiss cookie banners

Unsafe actions to avoid:

- login
- checkout
- purchase
- subscribe with email/phone
- submit forms that are not search

If a modal cannot be closed:

- record `modal_blocked` or equivalent status
- log screenshot/HTML when debug is enabled
- fallback to cached pattern or provider chain
- continue the batch

## URL Trust Model

Every discovered search should create or update a search-pattern record:

```text
domain: phongvu.vn
method: ui_form_submit
path: /search
query_param: query
static_params: {"router": "productListing"}
sample_url: https://phongvu.vn/search?router=productListing&query=abc
confidence: 0.70
```

A listing URL is more trusted when it has:

- same normalized domain
- same path as prior successful searches
- same query parameter carrying the keyword
- stable static params
- product-listing DOM signals
- multiple product cards
- product URLs matching the keyword/model
- visible price fields or product-detail links

A URL is less trusted when it is:

- blog/news/review/support/about/contact
- category-only with no keyword evidence
- empty listing
- page with no product cards
- page with only accessory/non-product links
- a stale cached pattern that fails repeatedly

Do not reject a new URL just because it differs from an old URL. Judge it by
listing evidence. If it succeeds, store it as the new observed pattern and lower
the old pattern confidence.

## Listing Extraction

After search returns a listing page:

1. Parse product cards.
2. Extract product URL.
3. Extract visible listing price if present.
4. Validate the price with the shared price pipeline.
5. If listing price is missing, contact-only, blocked, suspicious, or clearly a
   discount/voucher/hotline number, open the detail URL.
6. Rank candidates by keyword/model match, product evidence, price validity, and
   domain trust.
7. Continue pagination/load-more within configured limits.

Do not stop at 2 products/domain. Use safe limits:

```text
PRICE_CRAWLER_MAX_PRODUCTS_PER_DOMAIN_KEYWORD=50
PRICE_CRAWLER_MAX_LISTING_PAGES_PER_KEYWORD=5
PRICE_CRAWLER_DOMAIN_TIMEOUT_SECONDS=180
PRICE_CRAWLER_PAGE_TIMEOUT_SECONDS=30
```

## Provider Fallback

Fallback should not stop just because a provider returns a URL. It should stop
when enough validated product-price results exist.

Preferred chain:

```text
cached internal search pattern
  -> live UI search discovery
  -> provider chain with domain filter
  -> not_found / blocked / timeout / manual_check status
```

Provider results should be treated as candidates:

- filter junk URLs
- rank product URL likelihood
- open or fetch the candidate
- validate product identity and price
- continue to next provider/candidate if the result is weak

## SQLite Persistence

Use SQLite because it is local, inspectable, and easy to ship with a desktop app.

Recommended path:

```text
data/domain_knowledge.sqlite3
```

Suggested schema:

```text
domain_profiles
  id
  domain
  last_seen_at
  confidence
  total_success_count
  total_fail_count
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
  source
  observed_at
```

## Constants Cleanup

Before or alongside domain-mode work, add a central constants/config layer for
stable values found by the hardcode audit.

Recommended module:

```text
src/price_crawler/core/constants.py
```

Initial groups:

- `BrowserDefaults`: locale, timezone, viewport, user-agent
- `Timeouts`: navigation, HTTP, render waits, scroll waits
- `PriceValidation`: min credible price, valid price range
- `ConcurrencyDefaults`: default/max concurrency
- `CrawlerStatus`: `Không có sản phẩm`, `Liên hệ`, `Bị chặn`, `Ngừng KD`, `Lỗi`
- `DetectionPhrases`: contact, discontinued, soft-404, blocked/challenge

This is separate from SQLite. Constants are stable app behavior; SQLite is
runtime-learned website knowledge.

## Proposed Modules And Classes

```text
price_crawler/domain/
  orchestrator.py
    DomainCrawlOrchestrator

  knowledge.py
    DomainKnowledgeRepository
    SearchPattern
    DomainProfile
    CrawlObservation

  discovery.py
    SearchPatternDiscoverer
    SearchInputCandidate

  executor.py
    CachedSearchPatternExecutor
    UiSearchExecutor
    ProviderFallbackExecutor

  modal.py
    ModalDismissalService

  listing.py
    ListingProductExtractor
    ProductCard
    PaginationStrategy

  scoring.py
    ListingUrlClassifier
    SearchResultRanker
    ProductCandidateScorer
```

Design patterns:

- Strategy: cached pattern, live UI discovery, provider fallback, modal handling,
  pagination.
- Chain of Responsibility: search attempt order and extraction waterfall.
- Repository: SQLite domain knowledge persistence.
- Value Object: domain, search pattern, product candidate, price candidate.

## Output Model

The crawl engine should support any number of domains.

Excel output has two acceptable paths:

1. Dynamic columns: create `Web 1/Gia Web 1` through however many results are
   produced or configured.
2. Fixed export limit: crawl all domains but export only the top N validated
   results per keyword.

Recommended: dynamic columns with a configurable cap:

```text
PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD=50
```

This avoids silently discarding results when customers provide more than five
domains.

## Implementation Phases

### Phase 1: Stabilize Constants And Remove Static Domain URL Dependency

- Create `core/constants.py`.
- Centralize browser defaults and user-agent.
- Centralize timeouts and status strings.
- Replace direct imports/usages in browser, HTTP, Cloak, and extraction modules.
- Keep behavior unchanged.
- Add tests for status constants and config parsing where useful.

### Phase 2: SQLite Domain Knowledge Foundation

- Add repository and migrations.
- Create schema for domain profiles, search patterns, listing observations.
- Add a small CLI or debug helper to inspect stored knowledge.
- Keep existing `SiteSearchProvider` behavior available behind a legacy adapter
  only for migration/testing, not as the primary strategy.

Current implementation status:

- `src/price_crawler/domain/knowledge.py` provides the SQLite repository and
  value objects for domain profiles, search patterns, crawl observations, and
  product URL hints.
- Learned search patterns can now be inserted or refreshed without creating
  duplicate rows for the same domain/template.
- `tools/inspect_domain_knowledge.py` can inspect stats, profiles, patterns, and
  observations from the local DB.
- Repository tests cover schema creation, profile confidence updates,
  search-pattern persistence, idempotent seeding, observations, and product URL
  hints.

### Phase 3: Search UI Discovery

- Implement `SearchPatternDiscoverer`.
- Implement `ModalDismissalService`.
- Discover search form/input from homepage.
- Submit keyword and observe final URL.
- Persist successful pattern with confidence.
- Add Playwright tests using local synthetic HTML pages.

Current implementation status:

- `src/price_crawler/domain/modal.py` adds safe best-effort modal dismissal.
- `src/price_crawler/domain/discovery.py` can open a homepage, find a likely
  search input, submit a keyword, observe the final listing URL, and infer a
  reusable URL template from query parameters.
- `src/price_crawler/domain/executor.py` builds URLs from cached patterns and
  updates pattern/domain confidence on success or failure.
- Domain mode now tries cached pattern -> UI discovery -> legacy direct URL ->
  provider chain, so hardcoded site-search URLs are no longer the first path.
- Domain orchestration no longer slices `domains[:5]`.
- Product extraction now uses `MAX_PRODUCTS_PER_DOMAIN_KEYWORD = 50` instead of
  the old fixed `max_per_domain = 2` in the new cached/discovery path. The
  legacy fallback inherits the same safe limit.
- Unit tests cover URL-pattern inference, fake homepage search discovery,
  cached executor behavior, and repository upsert behavior.

### Phase 4: Listing Extraction First

- Implement `ListingProductExtractor` for product cards, URLs, prices,
  pagination/load-more hints.
- Extract listing prices before opening product detail.
- Open detail pages only for missing/suspicious prices.
- Remove fixed `max_per_domain = 2`.
- Add tests for product cards, related products, old/current price pairs,
  hotline/voucher avoidance.

Current implementation status:

- `src/price_crawler/extractors/listing.py` now returns `ProductCard` objects
  with product URL, name, listing price, score, and `needs_detail`.
- `services/crawl.py` now uses listing prices first and opens product detail
  only for cards with missing or suspicious listing prices.
- Internal listing search returns success only when at least one price passes
  the shared quality gate.
- Tests cover listing prices, missing prices, itemprop prices, old/current
  price pairs, phone/hotline avoidance, accessory filtering, and the legacy
  `extract_product_links()` wrapper.

### Phase 5: Provider Fallback Quality Gate

- Change fallback from "first URL wins" to candidate ranking and validation.
- Continue provider/candidate attempts until enough validated product-price
  results exist or safe limits are hit.
- Log exact provider/candidate failure reasons.

Current implementation status:

- `ProviderChain.search()` is kept for backward compatibility.
- `ProviderChain.iter_search()` yields provider results lazily so crawl can
  validate one provider's candidates before deciding whether to call the next
  provider.
- Domain and open-search fallback now use `_search_with_quality_gate()`.
- Provider fallback continues to the next provider when earlier candidates are
  blocked, contact-only, not found, below threshold, or otherwise invalid.
- Tests cover candidate ranking, rejection reasons, invalid listing results,
  lazy provider iteration, and continuing after an invalid provider.

### Phase 6: Dynamic Domain And Excel Output

- Remove `domains[:5]` from crawl orchestration.
- Add dynamic result column support or configurable export cap.
- Write incrementally after each keyword row or domain batch, preserving partial
  results.

Current implementation status:

- Domain orchestration processes all parsed domains instead of slicing to five.
- `ExcelWriter` expands `Web N` / `Gia Web N` columns dynamically.
- `PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD` caps exported results per keyword.
- Open search writes incrementally after each keyword row; domain mode rewrites
  accumulated results after each completed domain and at final completion.
- Tests cover dynamic output, export capping, domain batch writes, and passing
  the configured cap into the writer.

### Phase 7: Docs, Handoff, And Debuggability

- Update `README.md`, `docs/technical-spec.md`, `docs/source-map.md`, and
  customer handoff docs.
- Document how to inspect SQLite knowledge.
- Document reset/relearn behavior for stale domains.
- Add handoff reminder: external APIs stay disabled unless explicitly configured.

Current implementation status:

- `README.md`, `docs/technical-spec.md`, `docs/source-map.md`,
  `docs/strategy_analysis.md`, and `docs/customer-handoff.md` describe the live
  domain flow, provider quality gate, dynamic Excel cap, and customer-safe API
  defaults.
- `.env.example` includes customer-safe defaults and the Excel export cap.
- `tools/inspect_domain_knowledge.py` can inspect the SQLite DB and reset one
  domain with `--reset-domain <domain> --yes`.

## Acceptance Criteria

- A new unknown domain can be searched through its own homepage search UI without
  editing code.
- A known domain with a changed search URL can relearn a new pattern after the
  old pattern fails validation.
- Cached patterns are used only when confidence is high and listing validation
  passes.
- Product listing prices are extracted before detail pages are opened.
- Detail pages are opened only when listing price is missing or suspicious.
- More than five domains can be processed by the crawl engine.
- Provider fallback does not stop at the first URL unless that URL produces a
  validated product-price result.
- Modals/timeouts/blocked pages return clear statuses and do not crash the job.
- SQLite data can be inspected locally.
- Tests cover discovery, cached pattern fallback, stale pattern invalidation,
  listing parsing, provider fallback ranking, and dynamic output.

## Run Commands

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

Internal Tavily credit check only:

```cmd
.\.venv\Scripts\python.exe tools\check_credits.py
```

Customer builds should keep Tavily and Google CSE disabled unless the customer
explicitly configures their own keys.

# Strategy Analysis

This file is a current implementation snapshot, not a future TODO list.

## Problem That Drove The Current Design

The first version relied too heavily on browser-driven Google search. In real
runs, Google Search could stop the batch before any product page was opened.
The current code therefore separates two jobs:

1. Discover likely product URLs.
2. Extract one price from each product URL.

Both jobs now have multiple fallbacks.

## Current Search Strategy

### Domain Mode

When the user provides domains, the app avoids general Google search first.

```text
keyword + domain
  -> SiteSearchProvider builds the site's internal search URL
  -> rendered listing HTML is fetched when CloakBrowser is available
  -> product links are parsed from the listing page
  -> best product URL is selected
  -> price extraction runs
  -> provider-chain search with domain filter is used only as fallback
```

This path is the most practical option for customer-provided domains because it
does not spend Google Custom Search quota and does not depend on scraping Google
for every keyword/domain pair.

### Open Search Mode

When the user only provides keywords, the app needs an external discovery source.

```text
keyword only
  -> CloakGoogle if cloakbrowser is installed and not cooling down
  -> Google Custom Search API if configured
  -> Tavily if API keys are configured
  -> DuckDuckGo as free fallback
  -> up to 5 product URLs
  -> price extraction runs for each URL
```

Result quality depends on the active provider. API-backed search is usually more
stable than scraping a public search result page.

## Current Extraction Strategy

For every selected product URL:

```text
Direct HTTP
  -> CloakBrowser rendered HTML, if installed
  -> Playwright fallback
```

The HTML extraction pipeline is shared across HTTP and browser paths:

```text
status/contact detection
  -> JSON-LD / Microdata / OpenGraph
  -> DOM/meta price fields
  -> product tracking data
  -> cleaned text scan
  -> full HTML smart scan
```

This keeps the extractor deterministic and makes it easier to unit test using
HTML fixtures.

## Known Tradeoffs

- Domain mode depends on the known site-search URL patterns in
  `src/price_crawler/search/site_search.py`. Unknown domains fall back to
  `https://{domain}/search?q={keyword}`, which may not work for every site.
- CloakBrowser is optional. If it is not installed, Cloak-backed search and
  rendered HTML extraction are skipped.
- Google Custom Search and Tavily can improve stability but require keys.
- DuckDuckGo is free, but result quality and rate limiting can vary.
- Playwright remains useful for product-page fallback and debug artifacts, but it
  is not the preferred Google search path.

## Where To Improve Next

1. Add more domain search patterns for the customer's common vendors.
2. Add focused parsers for high-volume domains where the general extractor is
   repeatedly wrong.
3. Add integration fixtures from failed real pages and lock the expected result
   with tests.
4. Improve product URL ranking so variants like `M404Dn`, `M404Dw`, and
   `4003Dn` are separated more reliably.
5. Decide whether optional dependencies such as `extruct`, `trafilatura`, and
   `cloakbrowser` should be formal runtime dependencies or documented as
   enhanced-mode installs.

## Operational Recommendation

For the customer's current workflow:

- If they have target websites, use domain mode first.
- For keyword-only batches, configure at least one API-backed search provider if
  quality matters.
- Keep `PRICE_CRAWLER_PLAYWRIGHT_DEBUG=true` while debugging failures, then turn
  it off for large production batches to reduce report size.

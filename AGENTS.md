# Project Rules

This project is a desktop product price crawler for user-supplied product keywords.

## Working process

For non-trivial changes, follow this sequence:

1. Brainstorm and clarify the problem.
2. Identify the real failure point, requirement, or product constraint.
3. Research or inspect the codebase for possible solutions.
4. Discuss the options with the user and agree on the best solution.
5. Implement the agreed solution.
6. Update or add tests that cover the change.
7. Update docs so they match the implemented behavior.

If the request is small, obvious, or explicitly asks for a direct edit, keep the
process lightweight but still preserve the same intent: understand first, change
second, verify, then document when behavior changes.

## Non-negotiable behavior

- If a page blocks, times out, or requires manual verification, return a clear status and continue
  the batch instead of crashing.
- Do not hardcode API keys. Use `.env`, environment variables, or UI fields.
- Do not hardcode domain-specific search URLs as the primary product-search
  strategy. The crawler must work for arbitrary customer-supplied domains, not
  only a fixed list of Vietnamese e-commerce sites or one product category.
- Validate and normalize domains and URLs before using them in browser automation.
- Keep price extraction as a waterfall: JSON-LD, microdata/meta, then text/regex fallback.
- Every crawl path must have timeout handling and must not crash the whole job.
- Keep concurrency limited. Default to 3 parallel browser tasks or less.
- Do not write Excel during crawling. Store crawl results incrementally in the
  local SQLite results database so the UI can reload previous results and
  partial results survive crashes. Export Excel only when the user explicitly
  clicks the export/save button.
- Keep the desktop UI text in Vietnamese with proper accents unless a technical
  label must stay in English.
- Keep long-running crawl work out of the Tk UI process. The desktop UI should
  receive progress/results through queues so browser automation and parsing do
  not make the window Not Responding.
- Open-search mode must try hard to return 5 relevant product websites per
  keyword, but it must not fill missing slots with unrelated domains. Search
  result URLs must be relevance-filtered so broad unrelated pages such as
  horoscope, education, news, dictionary, or generic content pages are rejected.
- Prefer OOP, SOLID boundaries, and clean architecture for crawler behavior:
  keep discovery, search-form interaction, URL trust/scoring, listing parsing,
  price extraction, persistence, and Excel output in separate modules/classes.
  Apply design patterns when they reduce real complexity, especially Strategy
  for search/discovery methods and Repository for local persisted knowledge.
- Thiết kế và triển khai mã nguồn theo hướng mô-đun hóa (modularity). Không để god class hoặc một tệp tin chứa quá nhiều dòng code.
- Treat scraped prices as evidence-backed observations, not absolute truth.
  Prefer source evidence, confidence scoring, and cross-result outlier warnings
  over site-specific hardcoded price corrections.
- In domain summary outputs, one domain must occupy one stable column/slot.
  Multiple products from the same domain belong in detail data, not in adjacent
  summary columns that displace later domains.

## Development commands

- Install dependencies: `py -m pip install -e ".[dev]"`
- Install Chromium: `py -m playwright install chromium`
- Run tests: `py -m pytest`
- Lint: `py -m ruff check .`
- Security scan: `py -m bandit -r src`
- Dependency audit: `py -m pip_audit`

## Packaging

- Windows is the v1 target.
- macOS is supported later by building on macOS with the same codebase.
- Bundle Playwright Chromium through `PLAYWRIGHT_BROWSERS_PATH=ms-playwright`.
- Prefer PyInstaller `onedir` for stability before attempting `onefile`.

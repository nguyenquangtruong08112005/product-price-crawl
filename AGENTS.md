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
- Output Excel incrementally after each keyword row so partial results survive crashes.
- Prefer OOP, SOLID boundaries, and clean architecture for crawler behavior:
  keep discovery, search-form interaction, URL trust/scoring, listing parsing,
  price extraction, persistence, and Excel output in separate modules/classes.
  Apply design patterns when they reduce real complexity, especially Strategy
  for search/discovery methods and Repository for local persisted knowledge.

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

# Project Rules

This project is a desktop product price crawler for user-supplied product keywords.

## Non-negotiable behavior

- If a page blocks, times out, or requires manual verification, return a clear status and continue
  the batch instead of crashing.
- Do not hardcode API keys. Use `.env`, environment variables, or UI fields.
- Validate and normalize domains and URLs before using them in browser automation.
- Keep price extraction as a waterfall: JSON-LD, microdata/meta, then text/regex fallback.
- Every crawl path must have timeout handling and must not crash the whole job.
- Keep concurrency limited. Default to 3 parallel browser tasks or less.
- Output Excel incrementally after each keyword row so partial results survive crashes.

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

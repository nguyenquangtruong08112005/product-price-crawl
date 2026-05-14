# Product Price Crawler

Desktop app for crawling product prices from Google search results.

## Modes

- Domain mode: paste keywords and up to 5 domains. The app searches `"keyword" site:domain`, opens the first organic result, and extracts the price.
- Open search mode: paste keywords only. The app searches each keyword and extracts prices from the first 5 organic results.

## Quick start

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe app.py
```

Copy `.env.example` to `.env` and fill `GOOGLE_API_KEY` and `GOOGLE_CSE_CX` for the stable Google Custom Search path. Without those values, the app falls back to Playwright-based Google search.

## Checks

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m bandit -r src
.\.venv\Scripts\python.exe -m pip_audit
```

## Open Result URLs For Manual Check

Open URLs from `output/prices.xlsx` in browser tabs:

```powershell
.\.venv\Scripts\python.exe scripts\open_result_urls.py --batch-size 10
```

Preview URLs without opening browser:

```powershell
.\.venv\Scripts\python.exe scripts\open_result_urls.py --dry-run
```

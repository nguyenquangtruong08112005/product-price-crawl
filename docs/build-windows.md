# Build Windows

## Setup

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
$Env:PLAYWRIGHT_BROWSERS_PATH="ms-playwright"
.\.venv\Scripts\python.exe -m playwright install chromium
```

## Build

```powershell
.\.venv\Scripts\pyinstaller.exe build\app.spec --clean
```

The recommended v1 output is `dist\ProductPriceCrawler\ProductPriceCrawler.exe`.

The app entrypoint remains the root `app.py`, which delegates to
`price_crawler.ui.app.main()`.

## Notes

- `onedir` is preferred for v1 because bundled Chromium is large.
- Keep `.env` outside the executable folder unless the customer needs preconfigured API credentials.
- If switching to `onefile`, first verify startup time and browser extraction on a clean Windows machine.
- Runtime folders such as `logs`, `output`, `reports`, `profiles`, and browser
  cache folders are generated outside source control.

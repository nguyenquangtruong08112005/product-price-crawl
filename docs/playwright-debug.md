# Playwright Debug Reports

Failed Playwright tasks write debug artifacts when this env value is enabled:

```env
PRICE_CRAWLER_PLAYWRIGHT_DEBUG=true
```

It is enabled by default in `.env.example`. Set it to `false` when you do not
need traces because trace files can grow quickly during large crawl batches.

The app saves reports under:

```text
reports/playwright/<timestamp>-<task>/
```

Each failed task can include:

- `trace.zip`: Playwright trace file.
- `screenshot.png`: final browser screenshot.
- `page.html`: final page HTML.
- `error.txt`: Python exception summary.

Open a trace with:

```powershell
.\.venv\Scripts\python.exe -m playwright show-trace reports\playwright\<folder>\trace.zip
```

If the app was run from the packaged `.exe`, use:

```powershell
cd D:\02_projects\freelance\product-price-crawl
.\.venv\Scripts\python.exe -m playwright show-trace dist\ProductPriceCrawler\reports\playwright\<folder>\trace.zip
```

If the report is not under `dist\ProductPriceCrawler`, check the current working
directory used to launch the app. `BrowserManager` writes reports relative to
`Path.cwd()`.

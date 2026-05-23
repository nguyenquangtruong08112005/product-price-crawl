# Release Checklist

## Versioning

1. Update `pyproject.toml`.
2. Update `src/price_crawler/__init__.py`.
3. Update release notes in `RELEASE.md`.
4. Commit with a clear release message.
5. Tag the commit, for example `v0.1.0`.

## Verification

Run from the project root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m bandit -r src
```

For a Windows package:

```powershell
$Env:PLAYWRIGHT_BROWSERS_PATH="ms-playwright"
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\pyinstaller.exe build\app.spec --clean
```

Smoke test:

1. Run `dist\ProductPriceCrawler\ProductPriceCrawler.exe`.
2. Crawl 3 open-search keywords.
3. Crawl 2 keywords against 3 explicit websites.
4. Export Excel.
5. Reopen the app and reload the previous run.

## Public GitHub Repository

Recommended repository name:

```text
product-price-crawl
```

GitHub CLI flow:

```powershell
gh repo create product-price-crawl --public --source=. --remote=origin --push
git tag v0.1.0
git push origin v0.1.0
gh release create v0.1.0 --title "Product Price Crawler v0.1.0" --notes-file RELEASE.md
```

Do not push:

- `.env`
- real API keys
- private license secret
- private license issuer script
- customer data
- production crawl result databases
- paid customer binaries

## Commercial Delivery

For paid customers, prefer a private build:

1. Generate or receive the customer license.
2. Build with a private `PRICE_CRAWLER_LICENSE_SECRET`.
3. Obfuscate or compile the build with the selected commercial packaging layer.
4. Ship the app folder plus `license.json`.
5. Keep the private license secret and issuer tooling outside this public repo.


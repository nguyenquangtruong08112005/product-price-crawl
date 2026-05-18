# Customer Handoff Checklist

Use this checklist before building or sending the app to a non-technical
customer.

## API Keys

- Do not ship `.env` with personal API keys.
- Keep `PRICE_CRAWLER_ENABLE_TAVILY=false`.
- Keep `PRICE_CRAWLER_ENABLE_GOOGLE_CSE=false`.
- Leave `TAVILY_API_KEYS`, `GOOGLE_API_KEY`, and `GOOGLE_CSE_CX` empty in any
  customer-facing config.
- Run `tools/check_credits.py` only for internal diagnostics, not as part of the
  customer workflow.

## Customer Runtime

The customer-facing app should require only:

1. Product keywords.
2. Optional target domains.
3. Output Excel path.
4. Run/Stop buttons.

The customer should not see or configure Tavily, Google API keys, CSE ids, API
quota, or provider settings.

## Expected Search Behavior

Default customer provider order:

```text
CloakGoogle -> DuckDuckGo
```

Domain mode uses the site's own behavior before external search:

```text
Cached learned site search -> homepage search box discovery -> legacy direct URL -> CloakGoogle -> DuckDuckGo
```

External providers are only fallback candidates. The app should validate product
URLs and prices before stopping at a provider result.

Google CSE and Tavily are internal-only fallback providers. Enable them only when
you are testing or operating the tool yourself and are willing to pay/monitor the
usage.

## Learned Domain Data

The app stores learned search behavior in:

```text
data/domain_knowledge.sqlite3
```

If a website changes its search URL or UI and results become stale, reset only
that domain so the app can relearn it on the next run:

```cmd
.\.venv\Scripts\python.exe tools\inspect_domain_knowledge.py --reset-domain example.com --yes
```

Inspect learned data:

```cmd
.\.venv\Scripts\python.exe tools\inspect_domain_knowledge.py --domain example.com
```

Do not ask the customer to edit this file manually.

## Build Reminder

Before packaging:

1. Check `.env` and remove personal keys.
2. Confirm `.env.example` keeps both API-provider flags disabled.
3. Confirm `PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD` is reasonable for the handoff
   workflow.
4. Run the test suite.
5. Build with PyInstaller `onedir`.
6. Launch the built app once and confirm the UI has no API-key fields.

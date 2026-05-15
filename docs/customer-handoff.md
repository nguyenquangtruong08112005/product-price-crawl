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

Domain mode still starts with direct site search before provider fallback:

```text
Direct Site Search -> CloakGoogle -> DuckDuckGo
```

Google CSE and Tavily are internal-only fallback providers. Enable them only when
you are testing or operating the tool yourself and are willing to pay/monitor the
usage.

## Build Reminder

Before packaging:

1. Check `.env` and remove personal keys.
2. Confirm `.env.example` keeps both API-provider flags disabled.
3. Run the test suite.
4. Build with PyInstaller `onedir`.
5. Launch the built app once and confirm the UI has no API-key fields.

# Browser Profile Mode

Playwright normally creates clean browser contexts, similar to incognito profiles. This is good for repeatability, but it does not keep cookies or local storage.

To use a persistent browser profile for the Playwright fallback search path, configure:

```env
PRICE_CRAWLER_HEADLESS=false
PRICE_CRAWLER_USER_DATA_DIR=D:\02_projects\freelance\product-price-crawl\profiles\google-search
PRICE_CRAWLER_BROWSER_CHANNEL=chrome
```

Notes:

- Use a dedicated automation profile folder.
- Do not point this at your daily Chrome profile.
- Chrome/Chromium does not allow multiple running browser instances using the same profile.
- When profile mode is enabled, the app forces browser concurrency to `1` because all pages share one persistent context.
- This keeps normal session data such as cookies and local storage. It does not bypass CAPTCHA, Cloudflare, or access controls.

Official Playwright API: `browser_type.launch_persistent_context(user_data_dir, **kwargs)`.

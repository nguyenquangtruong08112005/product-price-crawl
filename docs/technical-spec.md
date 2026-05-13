# Technical Spec

## Input

- Keywords: one product keyword per line.
- Domains: optional, one domain per line, up to 5 domains.
- Google API Key and CSE CX: optional UI fields or `.env` values.

## Modes

### Mode A: Domain mode

If domains are provided, the app runs one Google query per keyword/domain pair:

```text
"keyword" site:domain.com
```

It takes the first organic URL that belongs to that domain, opens the page, extracts one price, and writes it as one `Web X` / `Giá Web X` pair.

### Mode B: Open search mode

If no domains are provided, the app searches:

```text
"keyword"
```

It takes the first 5 organic URLs, opens each page, extracts prices, and writes the same 5 `Web` / `Giá Web` pairs.

## Price extraction waterfall

1. JSON-LD: `Product`, `Offer`, `AggregateOffer`, including nested `offers`.
2. Microdata/meta: `itemprop="price"` and `property="product:price:amount"`.
3. Text fallback: regex for Vietnamese price formats and contact keywords.

## Error values

- `N/A`: no result URL or no price found.
- `Liên hệ`: page indicates contact/call for price.
- `Bị chặn`: Google/page blocking or bot protection detected.
- `Lỗi`: timeout, navigation failure, or unexpected page error.

## Output schema

```text
STT | Keyword | Web 1 | Giá Web 1 | ... | Web 5 | Giá Web 5
```

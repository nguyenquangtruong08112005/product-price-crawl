# 🔍 Audit Hardcoded Values — Product Price Crawler

## Tổng quan

Sau khi quét toàn bộ `src/price_crawler/`, tôi phân loại các giá trị hardcode thành **7 nhóm** theo mức độ nghiêm trọng và tần suất lặp lại.

---

## 1. 🔴 Browser Config — Lặp lại 3+ lần

Cùng một bộ giá trị browser config nhưng hardcode tại **3 file khác nhau**:

| Giá trị | File | Dòng |
|---------|------|------|
| `locale="vi-VN"` | [manager.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/browser/manager.py#L74) | 74, 118 |
| | [cloak.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/extractors/cloak.py#L292) | 292, 298 |
| | [cloak_google.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/search/cloak_google.py#L166) | 166, 172 |
| `timezone="Asia/Ho_Chi_Minh"` | manager.py | 75 |
| | cloak.py | 293 |
| | cloak_google.py | 167 |
| `viewport={"width": 1366, "height": 768}` | manager.py | 76, 120 |
| | cloak.py | 297 |
| | cloak_google.py | 171 |
| User-Agent string (Chrome 124/125/145) | manager.py | 78-81, 122-125 |
| | [http.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/extractors/http.py#L21) | 21-25 |
| | cloak_google.py | 173-177 |

> [!WARNING]
> User-Agent string còn **không nhất quán**: Chrome/124 (manager.py), Chrome/125 (http.py), Chrome/145 (cloak_google.py)

---

## 2. 🔴 Vietnamese Text / Phrases — Rải rác 4+ file

Các cụm từ tiếng Việt dùng cho detection logic, bị duplicate mạnh:

| Nhóm phrase | Files chứa |
|-------------|-----------|
| Contact phrases (`"liên hệ"`, `"lien he"`, `"gọi để biết giá"`...) | [pipeline.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/extractors/pipeline.py#L230) L230-243, [price.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/extractors/price.py#L13) L13-23 |
| Discontinued phrases (`"ngừng kinh doanh"`, `"discontinued"`...) | [pipeline.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/extractors/pipeline.py#L363) L363-374 |
| Soft-404 phrases (`"page not found"`, `"không tìm thấy trang"`...) | [cloak.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/extractors/cloak.py#L30) L30-43 |
| Challenge/blocked patterns | [price.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/extractors/price.py#L41) L41-48, [http.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/extractors/http.py#L43) L43-56, cloak.py L115, L160, L362, L423 |
| Status text (`"Không có sản phẩm"`, `"Bị chặn"`, `"Lỗi"`, `"Liên hệ"`, `"Ngừng KD"`) | [models.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/core/models.py#L14) L14, price.py L196/211/218/241, pipeline.py L42/94, crawl.py L280-281/332/341/348 |

> [!IMPORTANT]
> `"just a moment"` và `"cf_chl_opt"` check xuất hiện **4 lần** tại price.py, http.py, cloak.py (2 chỗ).

---

## 3. 🟠 Timeouts & Numeric Thresholds — Không nhất quán

| Constant | Giá trị | Files |
|----------|---------|-------|
| Navigation timeout | `35_000` ms | price.py L204 |
| | `25_000` ms | cloak.py L91/142/343/402 |
| | `30_000` ms | google_playwright.py L83, cloak_google.py L227 |
| HTTP client timeout | `20` s | http.py L78, google_cse.py L48, google_playwright.py L63, tavily_provider.py L103 |
| | `15` s | tavily_provider.py L153 |
| SPA render wait | `2000` ms | cloak.py L103, L413 |
| Post-nav wait | `800` ms | price.py L213, cloak.py L153, L355 |
| Scroll wait | `1500` ms | cloak.py L108, L416 |
| `_MIN_CREDIBLE_PRICE` | `50_000` | pipeline.py L326 |
| Price valid range | `1_000 – 500_000_000` | price.py L72, L103, L192; smart_scanner.py L375 |
| Max concurrency | `3` (default), cap `5` | config.py L17/99, manager.py L37/44 |
| `_MAX_PAGES_PER_BROWSER` | `50` | cloak.py L24 |
| `_MAX_SEARCHES_PER_BROWSER` | `15` | cloak_google.py L39 |
| `_CAPTCHA_COOLDOWN` | `90.0` s | cloak_google.py L42 |
| `_MAX_CAPTCHA_STRIKES` | `3` | cloak_google.py L45 |
| Log file `maxBytes` | `2_000_000` | logging_config.py L39 |
| Log `backupCount` | `5` | logging_config.py L40 |
| `max_domains` | `5` | input_parser.py L48 |
| `MAX_RESULTS` (Excel) | `10` | excel.py L12 |

---

## 4. 🟠 Domain Knowledge — Hardcoded Lists

| Data | File | Dòng |
|------|------|------|
| Site search URL patterns (12 domains) | [site_search.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/search/site_search.py#L15) | L15-28 |
| Excluded domains (30+ domains) | [domain_filter.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/search/domain_filter.py#L11) | L11-62 |
| Google hosts | [google_playwright.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/search/google_playwright.py#L14) | L14-23 |
| Tracking params to strip | [cloak_google.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/search/cloak_google.py#L68) | L68-72 |
| Accessory path patterns | [listing.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/extractors/listing.py#L34) | L34-40 |
| Non-product path patterns | listing.py L24-29 |
| Junk URL patterns | [crawl.py](file:///d:/02_projects/freelance/product-price-crawl/src/price_crawler/services/crawl.py#L422) | L422-430 |

---

## 5. 🟡 Regex Patterns — Duplicate & Scattered

| Pattern | Mục đích | Files |
|---------|----------|-------|
| VND price regex `\d{1,3}(?:[.,]\d{3}){1,4}` | Price matching | price.py L25-38, smart_scanner.py L26-32, pipeline.py L117 |
| Price CSS class regex `price\|gia\|giá\|...` | DOM scanning | pipeline.py L285-288, smart_scanner.py L35-39 |
| Old price hints | Discount detection | smart_scanner.py L43-47 |

---

## 6. 🟡 UI Strings & Defaults

| Giá trị | File | Dòng |
|---------|------|------|
| Window title `"Product Price Crawler"` | app.py L24 |
| Window geometry `"1120x760"` | app.py L25 |
| Default keywords text | app.py L47 |
| Default output path `"output/prices.xlsx"` | app.py L63 |
| All Vietnamese UI labels | app.py (throughout) |

---

## 7. 🟢 Env Var Names — Đã centralize nhưng lặp

| Env var | Dùng tại |
|---------|----------|
| `PRICE_CRAWLER_HEADLESS` | config.py L96, cloak.py L287, cloak_google.py L160 |
| `PRICE_CRAWLER_PLAYWRIGHT_DEBUG` | manager.py L19 |
| `PRICE_CRAWLER_CONCURRENCY` | config.py L60 |

> [!NOTE]
> `PRICE_CRAWLER_HEADLESS` được đọc **3 lần** với logic parse riêng mỗi nơi thay vì reuse từ `AppConfig`.

---

## 📊 Đề xuất giải pháp

### Option A: Constants Module + Dataclass Config ⭐ **Recommended**

Tạo 1 module `src/price_crawler/core/constants.py` gom tất cả:

```python
# core/constants.py
from __future__ import annotations
from dataclasses import dataclass

# ── Browser defaults ──
@dataclass(frozen=True)
class BrowserDefaults:
    locale: str = "vi-VN"
    timezone: str = "Asia/Ho_Chi_Minh"
    viewport_width: int = 1366
    viewport_height: int = 768
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/136.0.0.0 Safari/537.36"
    )

BROWSER = BrowserDefaults()

# ── Timeouts (ms) ──
@dataclass(frozen=True)
class Timeouts:
    navigation: int = 25_000
    search_page: int = 30_000
    http_client: int = 20
    spa_render_wait: int = 2000
    post_nav_wait: int = 800
    scroll_wait: int = 1500

TIMEOUTS = Timeouts()

# ── Price validation ──
MIN_CREDIBLE_PRICE = 50_000
PRICE_RANGE = (1_000, 500_000_000)

# ── Concurrency ──
DEFAULT_CONCURRENCY = 3
MAX_CONCURRENCY = 5
MAX_PAGES_PER_BROWSER = 50
MAX_SEARCHES_PER_BROWSER = 15

# ── Anti-bot ──
CAPTCHA_COOLDOWN_SEC = 90.0
MAX_CAPTCHA_STRIKES = 3

# ── Status strings (single source of truth) ──
PRICE_NOT_FOUND = "Không có sản phẩm"
PRICE_CONTACT = "Liên hệ"
PRICE_DISCONTINUED = "Ngừng KD"
PRICE_BLOCKED = "Bị chặn"
PRICE_ERROR = "Lỗi"

# ── Detection phrases ──
CONTACT_PHRASES: tuple[str, ...] = (...)
DISCONTINUED_PHRASES: tuple[str, ...] = (...)
SOFT_404_PHRASES: tuple[str, ...] = (...)
CHALLENGE_SIGNATURES: tuple[str, ...] = (...)
```

**Pros:** Đơn giản, zero dependency, IDE autocomplete, easy to test.
**Cons:** Thay đổi cần redeploy.

### Option B: SQLite In-App Database

```
data/
  knowledge.db
    ├── site_search_patterns   (domain → URL template)
    ├── excluded_domains       (domain list)
    ├── detection_phrases      (type, phrase, language)
    └── config_overrides       (key, value, updated_at)
```

**Pros:** Runtime editable, user có thể thêm domain mới qua UI, persist learning.
**Cons:** Phức tạp hơn, cần migration, overkill cho constants thuần túy.

### Option C: Hybrid ⭐⭐ **Best for this project**

| Loại data | Lưu ở đâu | Lý do |
|-----------|-----------|-------|
| Browser defaults, timeouts, regex | `constants.py` | Ít thay đổi, cần type safety |
| Site search patterns, excluded domains, accessory patterns | **SQLite** `knowledge.db` | User/operator có thể thêm domain mới mà không cần sửa code |
| Detection phrases (contact, discontinued, soft-404) | `constants.py` | Rarely changes, tightly coupled to logic |
| Crawl history, domain scores | **SQLite** | Supports future "learning" features |

---

## 🎯 Ưu tiên hành động

| # | Action | Impact | Effort |
|---|--------|--------|--------|
| 1 | Tạo `constants.py` gom browser config + timeouts + status strings | 🔴 High — fix 3-way duplication | 🟢 Low |
| 2 | Unify User-Agent (hiện 3 versions khác nhau!) | 🔴 High — inconsistency bug | 🟢 Low |
| 3 | Centralize challenge/blocked detection (1 function, 1 tuple) | 🟠 Medium — 4x duplicate | 🟢 Low |
| 4 | Pass `AppConfig` to cloak.py & cloak_google.py thay vì re-read env | 🟠 Medium | 🟡 Medium |
| 5 | SQLite for site_search patterns + excluded domains | 🟡 Nice-to-have | 🔴 High |
| 6 | Move Vietnamese status strings to constants | 🟡 Medium | 🟢 Low |

Bạn muốn đi theo hướng nào? Tôi recommend bắt đầu với **Action 1-4** (constants.py + fix duplication) trước, rồi xem xét SQLite cho domain knowledge sau.

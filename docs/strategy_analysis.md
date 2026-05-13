# 🔍 Phân Tích & Đề Xuất Hướng Đi — Product Price Crawler

## 1. Chẩn đoán vấn đề hiện tại

### Kiến trúc hiện tại
```mermaid
flowchart LR
    A[Keywords Input] --> B{Google Custom Search API}
    B -->|quota hết / tốn tiền| C[Playwright scrape Google]
    C -->|bị chặn CAPTCHA| D["❌ Không lấy được URL"]
    B --> E[Product URLs]
    E --> F[Playwright mở từng trang]
    F --> G[JSON-LD → Microdata → Text Regex]
    G --> H[Excel Output]
```

### 2 điểm nghẽn chính

| Vấn đề | Chi tiết |
|---------|----------|
| **Google Custom Search API** | Chỉ 100 query/ngày miễn phí. 1000 keyword × 5 domain = **5000 query** → tốn ~$50/ngày. Không phù hợp tool cho end-user |
| **Playwright scrape Google** | Google phát hiện bot ngay lập tức → CAPTCHA → "Unusual traffic". Stealth plugin cơ bản **không đủ** với Google năm 2025-2026 |

### Những thứ đang hoạt động tốt ✅
- **Price extractor** (`price_extractor.py`): Waterfall JSON-LD → microdata → text/regex — logic rất tốt, giữ nguyên
- **Excel writer**: Ghi incremental — đúng yêu cầu, giữ nguyên
- **Browser manager**: Concurrency, tracing, debug artifacts — infrastructure tốt
- **UI (CustomTkinter)**: Hoàn chỉnh, giữ nguyên

---

## 2. Ba phương án thay thế

### Phương Án A: Multi-Engine Search API ⭐ **KHUYẾN NGHỊ**

Thay Google Custom Search bằng **multi-provider SERP API**, ưu tiên dịch vụ rẻ/miễn phí:

```mermaid
flowchart LR
    A[Keywords] --> B{Search Provider Chain}
    B -->|1️⃣ Ưu tiên| C["Serper.dev (2500 free)"]
    B -->|2️⃣ Fallback| D["DuckDuckGo (miễn phí, ko API key)"]
    B -->|3️⃣ Fallback| E["SerpAPI / ScrapingDog"]
    C --> F[Product URLs]
    D --> F
    E --> F
    F --> G["Camoufox / Playwright (extract price)"]
    G --> H[Excel]
```

**Bảng so sánh chi phí search:**

| Provider | Free Tier | Cost sau free | Chất lượng VN | API Key? |
|----------|-----------|---------------|---------------|----------|
| **Serper.dev** | 2,500 searches | $50/50K credits | ⭐⭐⭐⭐⭐ (Google data) | Cần |
| **DuckDuckGo** (`duckduckgo_search` lib) | ∞ (nhưng rate-limit) | Miễn phí | ⭐⭐⭐ (kém hơn Google cho VN) | Không |
| **Google CSE** (hiện tại) | 100/ngày | $5/1000 query | ⭐⭐⭐⭐⭐ | Cần |
| **SerpAPI** | 100/tháng | ~$50/5000 | ⭐⭐⭐⭐⭐ | Cần |
| **Brave Search** | Có free tier | Usage-based | ⭐⭐⭐ (index riêng) | Cần |

**Ưu điểm:**
- Serper.dev: 2500 search free, $1/1000 query — rẻ nhất cho Google data
- DuckDuckGo: Hoàn toàn miễn phí, không cần API key, dùng thư viện `duckduckgo_search`
- Đa provider → không phụ thuộc 1 nguồn
- Giữ được toàn bộ kiến trúc hiện tại, chỉ thay module `google_search.py`

**Nhược điểm:**
- DuckDuckGo: Kết quả cho thị trường VN kém hơn Google
- Serper: Vẫn cần trả tiền nếu > 2500 queries

---

### Phương Án B: Camoufox thay Playwright cho anti-detection

Giữ nguyên flow nhưng thay browser engine cho phần **extract price**:

```python
# Thay vì Playwright Chromium
from camoufox.async_api import AsyncCamoufox

async with AsyncCamoufox(headless=True) as browser:
    page = await browser.new_page()
    await page.goto(url)
    # ... extract_price logic giữ nguyên
```

**Camoufox** là build Firefox tùy chỉnh, chống fingerprint ở **cấp C++/engine**, không chỉ patch JS. Hiệu quả cao hơn nhiều so với `playwright-stealth`.

**Ưu điểm:**
- Tỷ lệ bị chặn giảm đáng kể khi truy cập trang sản phẩm
- API tương thích Playwright → refactor ít
- Miễn phí, open-source

**Nhược điểm:**
- Vẫn KHÔNG giải quyết được vấn đề search Google (Google quá khó bypass)
- Phải tải thêm browser riêng (~300MB)
- Cần test kỹ với từng site VN

---

### Phương Án C: Direct Site Crawl (bỏ Google search hoàn toàn)

Nếu người dùng **đã biết muốn tìm trên trang nào** (Option 2 trong yêu cầu):

```mermaid
flowchart LR
    A["Keywords + Domains"] --> B["Build search URL trực tiếp"]
    B --> C["phongvu.vn/search?q=Canon+G3020"]
    B --> D["cellphones.com.vn/search?q=Canon+G3020"]
    B --> E["tiki.vn/search?q=Canon+G3020"]
    C --> F["Camoufox extract price"]
    D --> F
    E --> F
    F --> G[Excel]
```

Mỗi site e-commerce đều có URL search pattern:
- `phongvu.vn/tim-kiem?q={keyword}`
- `cellphones.com.vn/catalogsearch/result/?q={keyword}`
- `tiki.vn/search?q={keyword}`
- `nguyenkim.com/tim-kiem?key={keyword}`

**Ưu điểm:**
- Không cần Google/search API → **hoàn toàn miễn phí**
- Tốc độ nhanh hơn (bỏ bước search trung gian)
- Không bị Google chặn

**Nhược điểm:**
- Cần maintain danh sách search URL patterns cho từng site
- Phụ thuộc vào từng trang không đổi URL pattern
- Không tự động tìm "5 trang bán hàng đầu tiên" (Option 1)

---

## 3. Đề xuất: Kết hợp A + B + C

```mermaid
flowchart TD
    Start[User Input] --> Check{Có domains?}
    
    Check -->|Có domains| DirectCrawl["🅲 Direct Site Search<br/>phongvu.vn/search?q=..."]
    Check -->|Không domains| SearchChain["🅰 Multi-Engine Search"]
    
    SearchChain --> S1["1. Serper.dev (nếu có key)"]
    S1 -->|Fail/hết quota| S2["2. DuckDuckGo (miễn phí)"]
    S2 -->|Fail| S3["3. Google CSE (fallback)"]
    
    S1 --> URLs[Product URLs]
    S2 --> URLs
    S3 --> URLs
    DirectCrawl --> URLs
    
    URLs --> Browser["🅱 Camoufox Browser"]
    Browser --> Extract["Price Extract<br/>JSON-LD → Microdata → Regex"]
    Extract --> Excel["📊 Excel Output"]
```

---

## 4. Lộ trình triển khai

### Phase 1: Search Provider Chain (2-3 ngày)
- [ ] Tạo `search_providers.py` với interface thống nhất
- [ ] Implement `SerperProvider` (Serper.dev API)
- [ ] Implement `DuckDuckGoProvider` (thư viện `duckduckgo_search`)
- [ ] Refactor `google_search.py` → `GoogleCSEProvider` (giữ làm fallback)
- [ ] Chain logic: Serper → DDG → Google CSE

### Phase 2: Anti-detection Browser (1-2 ngày)
- [ ] Thêm Camoufox làm browser engine thay thế
- [ ] Config trong UI cho phép chọn: Playwright Chromium / Camoufox
- [ ] Test với top 10 trang TMĐT VN

### Phase 3: Direct Site Search (1 ngày)
- [ ] Tạo `site_search_patterns.py` với URL templates cho các site VN phổ biến
- [ ] Khi user nhập domain → dùng direct search thay vì Google
- [ ] Fallback về Google search nếu domain không có trong danh sách pattern

### Phase 4: UI Updates (0.5 ngày)
- [ ] Thêm field cho Serper API key
- [ ] Dropdown chọn search provider
- [ ] Hiển thị quota còn lại

---

## 5. Kết luận

> [!IMPORTANT]
> **Nên dừng lại và đổi hướng.** Kiến trúc hiện tại có 2 bottleneck (Google search quota + Playwright bị chặn) mà không thể fix bằng cách "patch thêm".

**Khuyến nghị cụ thể:**
1. **Giữ nguyên** `price_extractor.py`, `excel_writer.py`, `models.py`, `input_parser.py`, UI — đây là phần tốt
2. **Thay thế** `google_search.py` bằng multi-provider search chain
3. **Nâng cấp** `browser_manager.py` để hỗ trợ Camoufox
4. **Thêm** direct site search cho Option 2

Tổng effort ước tính: **4-6 ngày** cho MVP hoạt động tốt.

---

**Bạn muốn tôi bắt đầu implement phương án nào trước? Hay cần thêm thông tin về phương án cụ thể nào?**

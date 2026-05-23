```md
Bạn hãy review và chỉnh sửa phần open search/ranking/SERP price của crawler theo yêu cầu dưới đây. Trước khi sửa, đọc code hiện tại và xác nhận đúng failure point. Không commit nếu chưa được yêu cầu.

## Bối Cảnh

Tool này crawl giá sản phẩm theo keyword, có thể chạy từ vài chục đến hàng nghìn keyword. Nếu mỗi keyword đều mở nhiều trang sản phẩm từ các website SEO tốt như Phúc Anh, An Phát, Phong Vũ, Hacom, Dinh Vang Computer, Trường Thịnh Phát..., tool sẽ dễ bị rate limit hoặc bị xem là bot.

Vì vậy, việc lấy giá từ Google SERP/rich result là một hướng hợp lý để giảm request trực tiếp vào server của các site đích. Tuy nhiên SERP price không được dùng mù quáng, vì có thể bị stale, lấy nhầm sản phẩm liên quan, giá trả góp, giá tiết kiệm, hoặc giá không còn khớp product page.

Mục tiêu không phải là cấm SERP price. Mục tiêu là biến SERP price thành một nguồn dữ liệu có mode, confidence, điều kiện accept, và cơ chế kiểm chứng mẫu.

## Mục Tiêu

Open search phải:

1. Ưu tiên kết quả Google theo thứ tự người dùng kỳ vọng.
2. Không đẩy site lạ ở trang 2-3 lên trước site nổi tiếng ở trang đầu chỉ vì slug URL ngắn hơn.
3. Cho phép dùng SERP price để tiết kiệm request khi chạy batch lớn hoặc khi người dùng chọn chế độ tốc độ cao.
4. Phân biệt rõ giá lấy từ product page và giá lấy từ SERP.
5. Có confidence score, source evidence, và trạng thái verified/unverified.
6. Có cơ chế verify mẫu theo domain để đo SERP price có đáng tin không.
7. Nếu product page bị block/timeout/rate limit, SERP price có thể dùng làm fallback nếu đạt điều kiện tin cậy.

## Vấn Đề Hiện Tại

1. SERP price bypass đang quá đơn giản

Code hiện tại parse giá từ Google SERP, lưu vào registry, rồi khi crawl URL thì dùng giá đó luôn nếu URL match. Cách này giúp nhanh và giảm request, nhưng thiếu điều kiện kiểm soát chất lượng.

Rủi ro:
- SERP price có thể là giá cũ.
- Giá trong snippet có thể thuộc sản phẩm liên quan.
- Có thể lấy nhầm giá trả góp, giá tiết kiệm, khuyến mãi, phụ kiện.
- Không biết giá đó đã được verify với product page chưa.
- Không biết domain đó có lịch sử SERP price chính xác hay không.

Yêu cầu: không bỏ SERP price, nhưng phải dùng theo policy rõ ràng.

2. Registry là global state, không đủ scope

Registry hiện lưu theo URL toàn cục và clear một lần đầu job. Khi chạy nhiều keyword song song, cùng URL hoặc URL gần giống nhau có thể bị dùng lại trong context keyword khác.

Yêu cầu:
- Nếu giữ registry/hint cache, key phải scoped theo keyword normalized + url_identity_key.
- Không cache theo URL thuần.
- Mỗi record nên có source, evidence, confidence, extracted_at.

3. Candidate ranking đang phá thứ tự Google

Ranking hiện sort lại candidate theo keyword trong path và slug ngắn. Không giữ Google original rank làm ưu tiên chính.

Hậu quả:
- Site nhỏ ở trang 2-3 có URL rất khớp keyword có thể bị thử trước site lớn ở trang đầu.
- Kết quả open search khác kỳ vọng người dùng khi tự search Google.

Yêu cầu:
- Google SERP order phải là trọng số chính.
- Product-likelihood chỉ dùng để lọc hoặc tie-break nhẹ.
- Không hardcode domain quen thuộc vào logic chính.
- Nếu muốn ưu tiên domain quen thuộc, phải đưa vào setting/domain trust, không gắn cứng trong code.

4. Runtime và test có nguy cơ lệch nhau

Nếu runtime dùng một bản ranking/filter trong crawl.py còn tests import từ module khác, test có thể pass nhưng code chạy thật vẫn sai.

Yêu cầu:
- Dọn duplicate logic.
- Runtime và tests phải dùng chung module URL filter/ranking.

## Thiết Kế Chế Độ Crawl

Cần có 3 chế độ hoặc policy tương đương:

### 1. Chế độ Chính xác

Dành cho batch nhỏ hoặc khi user cần dữ liệu chắc nhất.

Hành vi:
- Luôn mở product page nếu có thể.
- SERP chỉ dùng để tìm URL và làm hint.
- Giá cuối cùng ưu tiên product page.
- Nếu product page fail, có thể ghi SERP price nhưng phải đánh dấu `unverified`.

Tên UI gợi ý:
- `Ưu tiên chính xác`

### 2. Chế độ Cân bằng

Đây nên là default.

Hành vi:
- Thử product page cho top candidate quan trọng.
- Cho phép SERP price nếu:
  - product page bị block/timeout/no price,
  - domain có trust tốt,
  - SERP evidence đủ mạnh,
  - giá không bị outlier.
- Verify mẫu theo domain để cập nhật trust.

Tên UI gợi ý:
- `Cân bằng tốc độ và độ tin cậy`

### 3. Chế độ Tốc độ cao

Dành cho batch lớn, ví dụ hàng trăm hoặc hàng nghìn keyword.

Hành vi:
- Cho phép dùng SERP price làm kết quả chính nếu đạt điều kiện confidence.
- Giảm số request đến product page.
- Verify mẫu theo tỷ lệ nhỏ.
- Export/UI phải thể hiện rõ nguồn giá là Google SERP và có thể chưa xác minh.

Tên UI gợi ý:
- `Tốc độ cao, ít truy cập website`

## Định Nghĩa Giá Không Tốt

Không dùng khái niệm mơ hồ “SERP price không tốt”. Cần định nghĩa cụ thể các case reject hoặc warning.

Giá được coi là không tốt nếu:

1. Sai sản phẩm
   - Keyword/model không xuất hiện trong SERP title, URL, hoặc snippet.
   - Model token bị mismatch, ví dụ `m211d` bị match `m211dw`.

2. Sai loại giá
   - Có dấu hiệu giá trả góp: `/tháng`, `trả góp`, `installment`.
   - Có dấu hiệu giá tiết kiệm/giảm: `tiết kiệm`, `giảm ngay`, `save`.
   - Có dấu hiệu phụ kiện/mực/toner/drum nếu keyword là máy in.
   - Có dấu hiệu sản phẩm liên quan hoặc combo.

3. Giá stale hoặc lệch khi verify
   - Khi product page được kiểm chứng, SERP price lệch vượt ngưỡng.
   - Ngưỡng đề xuất:
     - lệch <= 3%: chấp nhận
     - 3%-7%: warning nhẹ
     - > 7%: mismatch, giảm trust domain
   - Có thể cấu hình ngưỡng trong settings.

4. Outlier so với mặt bằng
   - Giá thấp hơn/cao hơn nhiều so với các site khác trong cùng keyword.
   - Dùng outlier logic hiện có để cảnh báo hoặc loại.

5. Evidence yếu
   - Chỉ thấy số tiền nhưng không có currency.
   - Không có title/model gần đó.
   - Không có availability/rich result context.
   - Block SERP chứa nhiều giá khác nhau và không xác định được giá chính.

## Điều Kiện Accept SERP Price

SERP price chỉ được accept nếu đạt các điều kiện sau:

- URL pass product URL filter.
- Keyword/model pass relevance check.
- Giá có currency rõ ràng: `đ`, `₫`, `VND`, `VNĐ`.
- Không match các text loại trừ như:
  - `trả góp`
  - `/tháng`
  - `tiết kiệm`
  - `giảm ngay`
  - `coupon`
  - `mực`, `toner`, `drum` nếu keyword là máy in
- SERP result block có title hoặc URL chứa model.
- Giá nằm trong range hợp lý.
- Giá không bị outlier nặng so với peer prices.
- Mode hiện tại cho phép dùng SERP.
- Domain trust đủ cao, hoặc đang trong phase sampling.

## Data Model / Result Metadata

Mỗi `CrawlResult` nên có thêm hoặc tận dụng field hiện có để lưu:

- `source`: `product_page`, `google_serp`, `manual`, `listing`
- `verified`: true/false
- `confidence`: float
- `evidence`: text ngắn
- `warning`: text user-facing nếu cần
- `extracted_at`: timestamp
- `verified_at`: timestamp nếu đã verify
- `serp_price`: optional
- `product_page_price`: optional nếu có đối chiếu
- `price_delta_percent`: optional nếu có verify

Nếu chưa muốn migration lớn, có thể bắt đầu bằng:
- `evidence="google_serp"`
- `confidence=0.65-0.85`
- `warning="Giá từ Google, chưa xác minh trực tiếp"` hoặc tiếng Việt phù hợp UI.

## Domain Trust

Cần lưu thống kê theo domain để quyết định có tin SERP price không.

Gợi ý field trong SQLite/domain knowledge:

- `domain`
- `serp_seen_count`
- `serp_verified_count`
- `serp_match_count`
- `serp_mismatch_count`
- `avg_delta_percent`
- `last_verified_at`
- `trust_score`

Cách tính đơn giản:
- Domain mới: trust trung bình thấp, cần verify mẫu.
- Match nhiều lần: tăng trust.
- Mismatch vượt ngưỡng: giảm trust.
- Block/timeout thường xuyên: vẫn có thể dùng SERP, nhưng phải warning rõ.

## Sampling / Verification Policy

Vì batch có thể rất lớn, không verify 100%.

Gợi ý:
- Batch nhỏ dưới 30 keyword: verify nhiều hơn, ví dụ 30%-50%.
- Batch vừa 30-200 keyword: verify 10%-20%.
- Batch lớn trên 200 keyword: verify 3%-10%.
- Domain mới: verify ít nhất vài mẫu đầu.
- Domain có trust cao: verify ít hơn.
- Domain có mismatch gần đây: verify nhiều hơn hoặc không accept SERP.

Cần đảm bảo sampling không phá concurrency và không spam cùng một domain.

## Ranking Candidate URL

Sửa ranking theo nguyên tắc:

1. Provider trả URL theo Google SERP order.
2. Filter bỏ junk/blog/driver/accessory/unrelated.
3. Dedupe URL tracking query bằng `url_identity_key`.
4. Giữ thứ tự còn lại.
5. Chỉ dùng product-likelihood như tie-break nhẹ nếu cùng nhóm/rank, không được đảo sâu.

Pseudo-code:

```python
def rank_candidate_urls(keyword: str, urls: list[str]) -> list[str]:
    filtered = filter_search_urls(keyword, urls)
    seen = set()
    ranked = []

    for url in filtered:
        key = url_identity_key(url)
        if key in seen:
            continue
        seen.add(key)
        ranked.append(url)

    return ranked
```

Nếu cần score:
- `google_rank_score` phải chiếm trọng số chính.
- `product_url_score` chỉ cộng nhẹ.
- Không được để slug ngắn đẩy URL trang 2 lên trước URL trang 1.

## Open Search Flow Mong Muốn

Luồng đúng:

1. Search Google/Cloak provider.
2. Nhận raw URLs theo SERP order.
3. Parse SERP price hints nếu có.
4. Filter/dedupe URLs nhưng giữ order.
5. Với mỗi candidate:
   - Nếu mode chính xác: mở product page.
   - Nếu mode cân bằng: mở product page cho top candidate hoặc verify theo policy; SERP price được fallback nếu page fail và confidence đủ.
   - Nếu mode tốc độ cao: có thể accept SERP price nếu confidence đủ, đồng thời sampling verify một phần.
6. Dừng khi đủ target results.
7. Annotate outlier.
8. Save result vào SQLite.
9. UI/export hiển thị source/warning rõ ràng.

## UI / Settings Cần Có

Text phải dành cho non-tech user.

Gợi ý setting:

- `Kiểu dò giá`
  - `Ưu tiên chính xác`
  - `Cân bằng tốc độ và độ tin cậy`
  - `Tốc độ cao, ít truy cập website`

- `Số kết quả Google tối đa sẽ thử`
  - ví dụ 10, 15, 20

- `Tỷ lệ kiểm tra lại giá Google`
  - ví dụ 5%, 10%, 20%

- Tooltip/description:
  - `Tốc độ cao sẽ dùng giá Google khi đủ tin cậy để giảm truy cập vào website. Một số giá có thể được đánh dấu là chưa xác minh trực tiếp.`

## Những Điều Không Được Làm

- Không hardcode domain như `phucanh`, `anphatpc`, `phongvu`, `hacom` vào ranking chính.
- Không dùng SERP price vô điều kiện.
- Không để SERP price có cùng confidence/evidence như product page.
- Không để global registry dùng chung mọi keyword mà không scope.
- Không làm crawler crash nếu page timeout/block/no price.
- Không spam product page khi đang ở mode tốc độ cao.
- Không làm tests pass trên helper nhưng runtime vẫn dùng duplicate logic khác.

## Test Cần Thêm / Sửa

1. `test_serp_price_can_be_used_in_fast_mode_when_confident`

SERP result có keyword/model khớp, có currency, không có exclude terms. Mode tốc độ cao. Kết quả được accept với `source=google_serp`, `verified=false`, confidence phù hợp.

2. `test_serp_price_not_used_in_accuracy_mode_without_page_verification`

Mode chính xác. SERP có giá nhưng product page fail/no price. Không được tạo result OK như product page. Nếu có result thì phải warning rõ là chưa xác minh, tùy design.

3. `test_product_page_price_overrides_serp_price`

SERP hint 4.000.000, product page trả 4.500.000. Kết quả cuối phải là 4.500.000, source product page.

4. `test_serp_price_rejects_installment_or_saving_text`

SERP block có `1.631.500 VND / tháng` hoặc `Tiết kiệm 1.110.000 VND`. Không được accept làm giá chính.

5. `test_serp_price_requires_keyword_context`

SERP block có giá nhưng title/url/snippet không chứa model keyword. Không accept.

6. `test_serp_registry_scoped_by_keyword_and_url`

Cùng URL hoặc URL gần giống xuất hiện ở 2 keyword khác nhau. Không được dùng hint của keyword A cho keyword B.

7. `test_rank_candidate_urls_preserves_google_order`

Site lớn đứng trước, site nhỏ có slug đẹp hơn đứng sau. Output phải giữ site lớn trước.

8. `test_rank_candidate_urls_dedupes_tracking_query`

URL giống nhau khác `srsltid`, `utm_*`. Chỉ còn một candidate.

9. `test_open_search_does_not_promote_page_2_candidate_over_page_1`

Provider trả 15 URL. URL thứ 12 có slug đẹp hơn. Tool vẫn thử các URL đầu trước.

10. `test_runtime_uses_services_url_filter`

Đảm bảo runtime crawl dùng chung module `services.url_filter`, không còn duplicate ranking/filter trong `crawl.py`.

11. `test_domain_trust_updates_after_serp_verification_match`

Verify product page khớp SERP trong ngưỡng. Domain trust tăng.

12. `test_domain_trust_drops_after_serp_verification_mismatch`

Verify lệch vượt ngưỡng. Domain trust giảm hoặc warning tăng.

## Logging Cần Có

Log kỹ thuật nên có:

- Raw SERP URLs theo thứ tự.
- Filtered URLs sau lọc/dedupe.
- SERP price hint extracted.
- Lý do accept/reject SERP price.
- Mode crawl hiện tại.
- Khi dùng SERP price: source, confidence, verified=false.
- Khi verify: serp_price, page_price, delta_percent.
- Khi bỏ qua product page vì fast mode: ghi rõ.

Ví dụ log:

```text
SERP_HINT keyword=7640dw url=... price=5990000 confidence=0.78 reason=title_url_price_currency_match
SERP_HINT_REJECT keyword=7640dw url=... reason=installment_price
SERP_ACCEPT_FAST_MODE keyword=7640dw url=... price=5990000 verified=false
SERP_VERIFY_MATCH domain=phongvu.vn delta=1.2 trust=0.91
SERP_VERIFY_MISMATCH domain=example.vn delta=12.5 trust=0.42
```

## Tiêu Chí Nghiệm Thu

- `pytest -q` pass.
- `ruff check src tests` pass.
- `git diff --check` pass.
- Open search giữ thứ tự Google sau khi lọc/dedupe.
- Không còn chuyện URL trang 2-3 được đẩy lên trước chỉ vì slug ngắn.
- SERP price được dùng trong mode phù hợp, không dùng vô điều kiện.
- UI/export phân biệt được giá từ product page và giá từ Google SERP.
- Có warning rõ cho giá chưa xác minh trực tiếp.
- Có sampling verification theo domain.
- Có thống kê/trust domain hoặc ít nhất có nền tảng lưu lại match/mismatch để mở rộng.
- Với batch lớn, số request đến product page giảm rõ rệt ở mode tốc độ cao.
- Với batch nhỏ/chế độ chính xác, giá product page vẫn là nguồn ưu tiên.
```
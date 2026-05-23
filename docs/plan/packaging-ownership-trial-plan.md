# Kế hoạch đóng gói, đánh dấu chủ quyền và bản dùng thử

## Mục tiêu

Đóng gói công cụ thành bản Windows dễ bàn giao cho khách hàng không chuyên, có dấu nhận diện chủ quyền, có cơ chế dùng thử trước khi thanh toán, và có các lớp bảo vệ hợp lý để giảm rủi ro khách hàng lấy file `.exe` rồi chuyển ngược về source code.

Lưu ý thực tế: không có cách nào bảo vệ tuyệt đối một app desktop Python đã gửi cho khách hàng. PyInstaller chỉ đóng gói bytecode, không phải mã hóa thật sự. Hash chỉ giúp phát hiện file bị sửa, không ngăn decompile. Mục tiêu đúng là kết hợp nhiều lớp: license/trial, obfuscation, build bằng compiler, ký file, watermark, log bản quyền, và kiểm soát quy trình bàn giao.

## Thông tin chủ quyền cần xác nhận

Trước khi build bản giao khách, cần xác nhận chính xác:

- Tên người làm: `TODO_OWNER_NAME`
- Tên thương mại/tool: `Product Price Crawler` hoặc tên mới do chủ dự án chọn.
- Email hoặc số điện thoại hỗ trợ: `TODO_SUPPORT_CONTACT`
- Tên khách hàng/đơn vị nhận bản build: `TODO_CUSTOMER_NAME`
- Mã hợp đồng hoặc mã bàn giao: `TODO_DELIVERY_ID`

Các thông tin này nên xuất hiện ở:

- Màn hình chính hoặc hộp thoại `Giới thiệu`.
- Footer nhỏ trong popup `Hướng dẫn`.
- Metadata của file build nếu dùng PyInstaller/Nuitka.
- File license cục bộ đã ký.
- Log khởi động app.
- Tên file xuất Excel hoặc sheet metadata nếu cần truy vết.

## Phase 1 - Chuẩn hóa thông tin sản phẩm

Tạo module ví dụ `src/price_crawler/core/app_identity.py`:

- `APP_NAME`
- `APP_VERSION`
- `OWNER_NAME`
- `SUPPORT_CONTACT`
- `BUILD_CHANNEL`
- `CUSTOMER_NAME`
- `DELIVERY_ID`

Nguồn giá trị:

- Dev build: lấy từ `.env` hoặc giá trị mặc định nội bộ.
- Customer build: inject qua biến môi trường lúc build hoặc file build config không commit public.

Yêu cầu:

- Không hardcode API key.
- Không hardcode thông tin khách hàng vào source chung nếu build cho nhiều khách khác nhau.
- Mỗi bản build nên có `BUILD_ID` riêng để truy vết.

## Phase 2 - Đóng gói Windows

Khuyến nghị build theo thứ tự:

1. PyInstaller `onedir` cho bản kiểm thử nội bộ.
2. PyInstaller `onedir` có bundled Chromium.
3. Nuitka hoặc PyInstaller + PyArmor cho bản giao khách.
4. Ký file `.exe` nếu có chứng chỉ code signing.
5. Nén thành installer hoặc zip có cấu trúc rõ ràng.

Checklist build:

- Chạy full test: `py -m pytest`
- Lint: `py -m ruff check .`
- Security scan: `py -m bandit -r src`
- Dependency audit: `py -m pip_audit`
- Build app.
- Chạy app từ thư mục `dist`.
- Test crawl 3-5 keyword mẫu.
- Test xuất Excel.
- Test mở lại phiên crawl cũ từ SQLite.
- Test máy không có Python.
- Test đường dẫn có dấu tiếng Việt và khoảng trắng.

## Phase 3 - Bảo vệ source và thuật toán

Các lớp bảo vệ nên dùng:

### 1. Compile thay vì chỉ bundle

Ưu tiên Nuitka/Cython cho các module quan trọng:

- `extractors`
- `services/crawl.py`
- `services/quality.py`
- `search`
- `domain`

Lý do: chuyển một phần Python sang extension/native binary sẽ khó đọc ngược hơn bytecode trong PyInstaller.

### 2. Obfuscation

Có thể dùng PyArmor cho bản thương mại:

- Obfuscate package `price_crawler`.
- Bật ràng buộc theo máy hoặc theo license nếu phù hợp.
- Không obfuscate toàn bộ lúc dev vì khó debug.

### 3. Hash để chống sửa file

Hash không chống decompile, nhưng có ích để phát hiện app bị chỉnh sửa.

Thiết kế:

- Tạo manifest khi build: danh sách file quan trọng và SHA-256.
- Ký manifest bằng private key nội bộ.
- Runtime kiểm tra manifest ở startup.
- Nếu file bị sửa, hiển thị lỗi license/tính toàn vẹn và ghi log.

Không lưu private key trong app. App chỉ chứa public key để verify chữ ký.

### 4. Tách logic nhạy cảm nếu có server

Nếu cần bảo vệ mạnh hơn, chuyển các phần nhạy cảm sang server:

- Cấp license.
- Xác minh trial.
- Ghi nhận build/customer.
- Có thể cấp cấu hình động.

Không nên phụ thuộc server cho từng request crawl vì sẽ làm app chậm và tăng chi phí vận hành.

## Phase 4 - Free trial chống quịt tiền

Nên làm trial theo nhiều lớp, không chỉ check ngày local.

### Bản trial offline đơn giản

Phù hợp demo nhanh:

- Giới hạn số ngày: ví dụ 7 ngày.
- Giới hạn số keyword mỗi phiên: ví dụ 20 keyword.
- Giới hạn tổng số lần chạy: ví dụ 5 phiên crawl.
- Watermark trong Excel: `Bản dùng thử - chưa thanh toán`.
- Không cho export toàn bộ nếu vượt giới hạn.

Nhược điểm: khách có thể đổi máy, xóa database, chỉnh giờ hệ thống.

### Bản trial có license ký

Phù hợp bàn giao thật:

- Tạo file license `.lic` chứa:
  - customer name
  - machine fingerprint hash
  - expiry date
  - max keywords/run
  - max runs
  - feature flags
- License được ký bằng private key.
- App chỉ verify bằng public key.
- App không tự tạo license.

Ưu điểm: khó sửa ngày hết hạn hoặc giới hạn nếu không có private key.

### Bản trial có kiểm tra online

Phù hợp khi muốn kiểm soát thanh toán:

- Lần đầu mở app cần internet để active.
- App gửi license key + machine fingerprint.
- Server trả token đã ký.
- App cache token để dùng offline 3-7 ngày.
- Sau khi khách thanh toán, đổi license sang full.

Ưu điểm: giảm rủi ro khách nhận tool rồi không trả tiền.
Nhược điểm: cần server license nhỏ và quy trình hỗ trợ khách.

## Phase 5 - UX cho license/trial

Người dùng không chuyên cần thông báo rõ:

- Còn bao nhiêu ngày dùng thử.
- Còn bao nhiêu keyword/lượt chạy.
- Vì sao không chạy tiếp được.
- Nút nhập license.
- Thông tin liên hệ hỗ trợ.

Không dùng thông báo kỹ thuật như `license invalid signature`. Đổi thành:

- `Mã kích hoạt không hợp lệ. Vui lòng kiểm tra lại hoặc liên hệ hỗ trợ.`
- `Bản dùng thử đã hết hạn. Vui lòng nhập mã kích hoạt để tiếp tục.`
- `Bản dùng thử chỉ cho phép tối đa 20 từ khóa mỗi lần chạy.`

## Phase 6 - Quy trình bàn giao an toàn

Quy trình đề xuất:

1. Gửi bản trial có giới hạn keyword/export.
2. Khách test bằng dữ liệu thật.
3. Sau khi thanh toán, gửi license full hoặc build full riêng.
4. Lưu lại:
   - hash file build
   - customer name
   - delivery id
   - license id
   - ngày bàn giao
5. Không gửi source code nếu hợp đồng không yêu cầu.
6. Không gửi private key, script tạo license, hoặc file cấu hình build nội bộ.

## Phase 7 - Việc cần implement trong code

### App identity

- Thêm module `core/app_identity.py`.
- Hiển thị chủ quyền trong title/about/help.
- Ghi `app_version`, `build_id`, `owner_name` vào log startup.

### License model

- Thêm `core/license.py`.
- Thêm `LicenseInfo`, `LicenseStatus`.
- Verify chữ ký license bằng public key.
- Tính machine fingerprint hash, tránh lưu thông tin nhạy cảm thô.
- Lưu trạng thái trial trong SQLite.

### Trial enforcement

Chặn trước khi chạy crawl:

- Nếu hết hạn: không cho chạy.
- Nếu vượt keyword/run: yêu cầu giảm số keyword hoặc nhập license.
- Nếu export bị giới hạn: ghi watermark hoặc chặn export tùy chính sách.

### UI

- Thêm popup `Kích hoạt`.
- Thêm trạng thái `Bản dùng thử còn X ngày`.
- Thêm hướng dẫn nhập license.

### Tests

- License hợp lệ.
- License hết hạn.
- License sai chữ ký.
- Trial vượt số keyword.
- Trial hết lượt chạy.
- Export trial có watermark.

## Khuyến nghị thực tế

Nếu mục tiêu là tránh bị quịt tiền, thứ tự ưu tiên nên là:

1. Trial giới hạn keyword/export.
2. License ký bằng private key.
3. Build riêng theo khách hàng, có customer id.
4. Obfuscation/compile bằng Nuitka hoặc PyArmor.
5. Code signing và hash manifest.

Không nên chỉ dựa vào việc đổi `.py` thành `.exe`, vì bản PyInstaller vẫn có thể bị trích xuất ở mức bytecode.

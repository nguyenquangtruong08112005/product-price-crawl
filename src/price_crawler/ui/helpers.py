from __future__ import annotations

import os
import webbrowser
from datetime import datetime
from pathlib import Path

from price_crawler.core.config import (
    DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
    DEFAULT_OPEN_SEARCH_HTTP_TIMEOUT_S,
    DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
)

TABLE_RESULT_COUNT = 5
MAX_TABLE_RESULT_COUNT = 10
DEFAULT_CRAWL_SPEED = "Cân bằng"
LARGE_INPUT_KEYWORD_THRESHOLD = 100
LARGE_INPUT_DOMAIN_REQUEST_THRESHOLD = 500
KEYWORD_CONCURRENCY_AUTO_LABEL = "Tự động"
KEYWORD_CONCURRENCY_VALUES = [KEYWORD_CONCURRENCY_AUTO_LABEL, "1", "2", "3", "4"]
DEFAULT_CRAWL_MODE = "Cân bằng tốc độ và độ tin cậy"
CRAWL_MODE_VALUES = [
    "Ưu tiên chính xác",
    DEFAULT_CRAWL_MODE,
    "Tốc độ cao, ít truy cập website",
]
CRAWL_MODE_BY_LABEL = {
    "Ưu tiên chính xác": "accuracy",
    DEFAULT_CRAWL_MODE: "balanced",
    "Tốc độ cao, ít truy cập website": "fast",
}
CRAWL_MODE_LABEL_BY_VALUE = {
    value: label for label, value in CRAWL_MODE_BY_LABEL.items()
}
CRAWL_MODE_NOTES = {
    "Ưu tiên chính xác": (
        "Mở trang sản phẩm để kiểm tra, phù hợp khi cần chắc giá nhất."
    ),
    DEFAULT_CRAWL_MODE: (
        "Mặc định: kiểm tra trang sản phẩm, chỉ dùng giá Google khi trang đích khó truy cập."
    ),
    "Tốc độ cao, ít truy cập website": (
        "Nhanh hơn với batch lớn: có thể dùng giá Google, "
        "kết quả sẽ được đánh dấu là chưa xác minh trực tiếp."
    ),
}
DEFAULT_RESULT_FILTER_MODE = "Giữ top 5 trang đầu"
RESULT_FILTER_MODE_VALUES = [
    DEFAULT_RESULT_FILTER_MODE,
    "Chỉ lấy trang có giá",
]
RESULT_FILTER_MODE_BY_LABEL = {
    DEFAULT_RESULT_FILTER_MODE: "top_pages",
    "Chỉ lấy trang có giá": "priced_only",
}
RESULT_FILTER_MODE_LABEL_BY_VALUE = {
    value: label for label, value in RESULT_FILTER_MODE_BY_LABEL.items()
}
RESULT_FILTER_MODE_NOTES = {
    DEFAULT_RESULT_FILTER_MODE: (
        "Mặc định: ưu tiên 5 trang phù hợp theo thứ tự tìm kiếm; "
        "trang Liên hệ hoặc Ngừng kinh doanh vẫn có thể hiện nếu đó là kết quả liên quan."
    ),
    "Chỉ lấy trang có giá": (
        "Bỏ các trang Liên hệ hoặc Ngừng kinh doanh khỏi 5 kết quả chính "
        "và tiếp tục thử trang kế tiếp để tìm giá số."
    ),
}
CRAWL_SPEED_PRESETS = {
    "Ổn định": {
        "concurrency": 1,
        "candidate_extraction_timeout_s": 150.0,
        "open_search_http_timeout_s": 10.0,
        "note": "Máy yếu hoặc mạng/site dễ chặn; chạy chậm nhưng ít tải.",
    },
    "Cân bằng": {
        "concurrency": 3,
        "candidate_extraction_timeout_s": DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
        "open_search_http_timeout_s": DEFAULT_OPEN_SEARCH_HTTP_TIMEOUT_S,
        "note": "Mặc định; phù hợp đa số máy văn phòng.",
    },
    "Nhanh": {
        "concurrency": 5,
        "candidate_extraction_timeout_s": 90.0,
        "open_search_http_timeout_s": 6.0,
        "note": "Cần CPU/RAM tốt và mạng ổn định; dễ tăng tải cho trình duyệt.",
    },
}
WORKER_EVENT_LOG = "log"
WORKER_EVENT_ACTIVITY = "activity"
WORKER_EVENT_RESULT = "result"
WORKER_EVENT_DONE = "done"
WORKER_EVENT_ERROR = "error"
PAGE_SIZE_OPTIONS = ["50", "100", "200", "500"]
EXPORT_FOLDER_SETTING = "export_folder"
AUTO_OPEN_EXPORT_SETTING = "export_auto_open"
MAX_ACTIVITY_LINES = 50


def _domain_slot_index_from_column(
    column_id: str,
    result_count: int = TABLE_RESULT_COUNT,
) -> int | None:
    """Map a Treeview column id to the domain summary slot index."""
    if not column_id.startswith("#"):
        return None
    try:
        one_based = int(column_id[1:])
    except ValueError:
        return None
    if one_based < 4:
        return None
    slot = (one_based - 4) // 2
    if slot >= result_count:
        return None
    return slot


def _is_price_column(column_id: str) -> bool:
    if not column_id.startswith("#"):
        return False
    try:
        one_based = int(column_id[1:])
    except ValueError:
        return False
    return one_based >= 5 and (one_based - 5) % 2 == 0


def _settings_int(
    settings: dict[str, str],
    key: str,
    default: int,
    *,
    minimum: int = 1,
    maximum: int | None = None,
) -> int:
    try:
        value = int(settings.get(key, ""))
    except ValueError:
        value = default
    value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def _settings_float(
    settings: dict[str, str],
    key: str,
    default: float,
    *,
    minimum: float = 0.1,
) -> float:
    try:
        value = float(settings.get(key, ""))
    except ValueError:
        value = default
    return max(minimum, value)


def _speed_preset(settings: dict[str, str]) -> dict[str, object]:
    name = settings.get("crawl_speed", DEFAULT_CRAWL_SPEED)
    return CRAWL_SPEED_PRESETS.get(name, CRAWL_SPEED_PRESETS[DEFAULT_CRAWL_SPEED])


def _crawl_mode_label(setting: str | None) -> str:
    return CRAWL_MODE_LABEL_BY_VALUE.get(str(setting or "").strip(), DEFAULT_CRAWL_MODE)


def _crawl_mode_setting_from_label(label: str) -> str:
    value = str(label or "").strip()
    if value in CRAWL_MODE_LABEL_BY_VALUE:
        return value
    return CRAWL_MODE_BY_LABEL.get(value, "balanced")


def _result_filter_mode_label(setting: str | None) -> str:
    return RESULT_FILTER_MODE_LABEL_BY_VALUE.get(
        str(setting or "").strip(),
        DEFAULT_RESULT_FILTER_MODE,
    )


def _result_filter_mode_setting_from_label(label: str) -> str:
    value = str(label or "").strip()
    if value in RESULT_FILTER_MODE_LABEL_BY_VALUE:
        return value
    return RESULT_FILTER_MODE_BY_LABEL.get(value, "top_pages")


def _keyword_concurrency_label(setting: str | None) -> str:
    if str(setting or "").strip().lower() == DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY:
        return KEYWORD_CONCURRENCY_AUTO_LABEL
    value = str(setting or "").strip()
    return value if value in KEYWORD_CONCURRENCY_VALUES else KEYWORD_CONCURRENCY_AUTO_LABEL


def _keyword_concurrency_setting_from_label(label: str) -> str:
    if label == KEYWORD_CONCURRENCY_AUTO_LABEL:
        return DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY
    return label if label in {"1", "2", "3", "4"} else DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY


def _needs_large_batch_concurrency_confirmation(
    *,
    keyword_count: int,
    raw_domains: str,
    keyword_concurrency_setting: str | None,
) -> bool:
    if raw_domains.strip() or keyword_count <= 30:
        return False
    setting = str(keyword_concurrency_setting or "").strip().lower()
    if setting in {"", DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY}:
        return False
    try:
        return int(setting) > 1
    except ValueError:
        return False


def _needs_large_input_preflight(*, keyword_count: int, domain_count: int) -> bool:
    if keyword_count >= LARGE_INPUT_KEYWORD_THRESHOLD:
        return True
    return keyword_count * max(1, domain_count) >= LARGE_INPUT_DOMAIN_REQUEST_THRESHOLD


def _large_input_preflight_message(
    *,
    keyword_count: int,
    domain_count: int,
    target_results: int,
    candidate_limit: int,
    keyword_concurrency: int,
) -> str:
    lines = ["Bạn sắp chạy:", f"- {keyword_count:,} keyword".replace(",", ".")]
    if domain_count:
        total_requests = keyword_count * domain_count
        lines.extend(
            [
                f"- Dò trong {domain_count} website đã nhập",
                f"- Khoảng {total_requests:,} lượt tìm trên website".replace(",", "."),
                "",
                "Khuyến nghị: chia batch nhỏ nếu website dễ chặn hoặc cần kiểm tra thủ công.",
            ]
        )
    else:
        max_pages = keyword_count * max(target_results, candidate_limit)
        lines.extend(
            [
                "- Tự tìm website",
                f"- Mục tiêu {target_results} website/từ khóa",
                f"- Tối đa {candidate_limit} trang thử cho mỗi từ khóa",
                f"- Số từ khóa chạy cùng lúc: {keyword_concurrency}",
                "",
                f"Ước tính tối đa: {max_pages:,}+ trang sản phẩm/listing.".replace(",", "."),
                "Khuyến nghị: chạy 100-300 từ khóa/lần nếu dùng chế độ tự tìm website.",
            ]
        )
    lines.extend(["", "Bạn muốn bắt đầu batch này?"])
    return "\n".join(lines)


def _open_file(path: str) -> None:
    if os.name == "nt":
        os.startfile(path)  # type: ignore[attr-defined]
        return
    webbrowser.open(Path(path).resolve().as_uri())


def _default_export_folder(settings: dict[str, str] | None = None) -> Path:
    settings = settings or {}
    configured = settings.get(EXPORT_FOLDER_SETTING, "").strip()
    if configured:
        return Path(configured)
    return Path.cwd() / "output"


def _default_export_path(
    *,
    run_id: int | None,
    export_folder: str | Path | None = None,
    now: datetime | None = None,
) -> Path:
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M")
    run_part = str(run_id) if run_id is not None else "view"
    folder = Path(export_folder) if export_folder is not None else Path.cwd() / "output"
    return folder / f"prices_{run_part}_{stamp}.xlsx"


def _activity_from_worker_message(message: str) -> str | None:
    msg = message.strip()
    if not msg:
        return None
    lower = msg.lower()
    if lower.startswith("candidate ") or ("http" in lower and "đã xuất" not in lower):
        return None
    if lower.startswith("cấu hình:") or lower.startswith("search providers:"):
        return None
    if lower.startswith("processing "):
        return msg.replace("Processing", "Đang xử lý", 1)
    if lower.startswith("wrote excel row for:"):
        keyword = msg.split(":", 1)[1].split("(", 1)[0].strip()
        return f"Hoàn tất keyword: {keyword}"
    if "stopped by user request" in lower:
        return "Đã nhận yêu cầu dừng sau tác vụ hiện tại."
    if "hoàn tất" in lower:
        return msg
    if "phát hiện" in lower and "bất thường" in lower:
        return msg
    if "không tìm được giá thay thế" in lower:
        return msg
    if "site search thất bại" in lower:
        return "Site search chưa có kết quả, đang thử nguồn tìm kiếm dự phòng."
    if "lỗi" in lower or "blocked" in lower or "bị chặn" in lower:
        return msg
    return None

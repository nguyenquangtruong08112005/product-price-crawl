from __future__ import annotations

import asyncio
import logging
import multiprocessing as mp
import os
import queue
import tkinter.font as tkfont
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import customtkinter as ctk

from price_crawler.core.config import (
    DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
    DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
    DEFAULT_OPEN_SEARCH_HTTP_TIMEOUT_S,
    DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
    DEFAULT_OPEN_SEARCH_TARGET_RESULTS,
    DEFAULT_OUTLIER_HIGH_RATIO,
    DEFAULT_OUTLIER_LOW_RATIO,
    load_config,
)

# load_config imported above alongside DEFAULT_OUTLIER_* constants
from price_crawler.core.input_parser import parse_domains, parse_keywords
from price_crawler.core.logging_config import log_file_path, setup_logging
from price_crawler.core.models import STATUS_OK, CrawlResult, KeywordResult
from price_crawler.core.paths import configure_playwright_browser_path
from price_crawler.core.result_grouping import (
    result_domain,
    summarize_keyword_result,
)
from price_crawler.extractors.price import format_vnd
from price_crawler.output.excel import ExcelWriter
from price_crawler.output.results_store import CrawlResultStore, ResultQuery
from price_crawler.services.crawl import resolve_open_search_keyword_concurrency, run_crawl_job
from price_crawler.ui.resources import (
    ResourceMonitor,
    ResourceSnapshot,
    resource_detail_text,
    resource_user_status,
)

logger = logging.getLogger(__name__)

TABLE_RESULT_COUNT = 5
MAX_TABLE_RESULT_COUNT = 10
DEFAULT_CRAWL_SPEED = "Cân bằng"
LARGE_INPUT_KEYWORD_THRESHOLD = 100
LARGE_INPUT_DOMAIN_REQUEST_THRESHOLD = 500
KEYWORD_CONCURRENCY_AUTO_LABEL = "Tự động"
KEYWORD_CONCURRENCY_VALUES = [KEYWORD_CONCURRENCY_AUTO_LABEL, "1", "2", "3", "4"]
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
STATUS_FILTERS = {
    "Tất cả": "all",
    "Có giá": "has_price",
    "Không tìm thấy": "not_found",
    "Bị chặn": "blocked",
    "Lỗi": "error",
    "Liên hệ": "contact",
    "Outlier/cảnh báo": "warning",
}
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
                f"- Domain mode với {domain_count} website",
                f"- Khoảng {total_requests:,} lượt tìm trên website".replace(",", "."),
                "",
                "Khuyến nghị: chia batch nhỏ nếu website dễ chặn hoặc cần kiểm tra thủ công.",
            ]
        )
    else:
        max_pages = keyword_count * max(target_results, candidate_limit)
        lines.extend(
            [
                "- Open search",
                f"- Mục tiêu {target_results} website/keyword",
                f"- Tối đa {candidate_limit} candidate/provider",
                f"- Keyword song song: {keyword_concurrency}",
                "",
                f"Ước tính tối đa: {max_pages:,}+ trang sản phẩm/listing.".replace(",", "."),
                "Khuyến nghị: chạy batch 100-300 keyword/lần nếu dùng search public.",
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


def _safe_put_worker_event(
    event_queue: mp.Queue,
    event_type: str,
    payload: object,
    *,
    timeout: float = 0.1,
) -> None:
    try:
        event_queue.put((event_type, payload), timeout=timeout)
    except queue.Full:
        if event_type != WORKER_EVENT_LOG:
            event_queue.put((event_type, payload))


def _crawl_worker_process(
    keywords: str,
    domains: str,
    output_path: str,
    event_queue: mp.Queue,
    stop_event: mp.Event,
) -> None:
    """Run the crawler outside Tk's process so heavy work cannot freeze UI."""
    try:
        setup_logging()
        configure_playwright_browser_path()
        logger.info("Starting crawl worker process. output_path=%s", output_path)

        # Load user settings from DB before building config
        saved_settings: dict[str, str] = {}
        try:
            store_tmp = CrawlResultStore()
            saved_settings = store_tmp.load_all_settings()
            store_tmp.close()
        except Exception:
            logger.debug("Could not load saved settings from DB")

        speed = _speed_preset(saved_settings)
        config = load_config(
            concurrency=int(speed["concurrency"]),
            open_search_candidate_limit=_settings_int(
                saved_settings,
                "open_search_candidate_limit",
                DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
                minimum=1,
                maximum=50,
            ),
            open_search_target_results=_settings_int(
                saved_settings,
                "open_search_target_results",
                DEFAULT_OPEN_SEARCH_TARGET_RESULTS,
                minimum=1,
                maximum=MAX_TABLE_RESULT_COUNT,
            ),
            candidate_extraction_timeout_s=float(
                speed["candidate_extraction_timeout_s"]
            ),
            open_search_http_timeout_s=float(speed["open_search_http_timeout_s"]),
            outlier_low_ratio=_settings_float(
                saved_settings,
                "outlier_low_ratio",
                DEFAULT_OUTLIER_LOW_RATIO,
                minimum=0.1,
            ),
            outlier_high_ratio=_settings_float(
                saved_settings,
                "outlier_high_ratio",
                DEFAULT_OUTLIER_HIGH_RATIO,
                minimum=1.01,
            ),
            open_search_keyword_concurrency=saved_settings.get(
                "open_search_keyword_concurrency",
                DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
            ),
        )

        def progress(message: str) -> None:
            _safe_put_worker_event(event_queue, WORKER_EVENT_LOG, message)

        def on_keyword_result(index: int, result: KeywordResult) -> None:
            _safe_put_worker_event(
                event_queue,
                WORKER_EVENT_RESULT,
                (index, result),
                timeout=1.0,
            )

        progress(
            f"Cấu hình: concurrency={config.concurrency}, "
            f"speed={saved_settings.get('crawl_speed', DEFAULT_CRAWL_SPEED)}, "
            f"headless={config.headless}, "
            f"browser_channel={config.browser_channel or 'default'}, "
            f"target_results={config.open_search_target_results}, "
            f"candidate_limit={config.open_search_candidate_limit}, "
            f"candidate_timeout={config.candidate_extraction_timeout_s}s, "
            f"http_timeout={config.open_search_http_timeout_s}s, "
            f"outlier_low={config.outlier_low_ratio}, "
            f"outlier_high={config.outlier_high_ratio}, "
            f"keyword_concurrency={config.open_search_keyword_concurrency}"
        )
        asyncio.run(
            run_crawl_job(
                raw_keywords=keywords,
                raw_domains=domains,
                output_path=output_path,
                config=config,
                progress=progress,
                should_stop=stop_event.is_set,
                on_keyword_result=on_keyword_result,
            )
        )
        progress(
            "Hoàn tất. Kết quả đã lưu vào DB nội bộ; bấm Xuất ra Excel khi cần file."
        )
        _safe_put_worker_event(event_queue, WORKER_EVENT_DONE, None, timeout=1.0)
    except Exception as exc:
        logger.exception("Crawl worker process failed")
        _safe_put_worker_event(event_queue, WORKER_EVENT_ERROR, str(exc), timeout=1.0)
        _safe_put_worker_event(event_queue, WORKER_EVENT_DONE, None, timeout=1.0)


class PriceCrawlerApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Product Price Crawler")
        self.geometry("1500x860")
        self.minsize(1180, 720)

        self.stop_event: mp.Event | None = None
        self.worker: mp.Process | None = None
        self.results: dict[int, KeywordResult] = {}
        self.table_domains: list[str] = []
        self.active_run_id: int | None = None
        self.selected_run_id: int | None = None
        self.total_filtered_rows = 0
        self.page_size = 200
        self.page_index = 0
        self.sort_key = "row_index"
        self.sort_desc = False
        self._loading_from_store = False
        self._suppress_result_persist = False
        self.last_export_path = ""
        self.table_result_count = self._load_table_result_count_setting()
        self.resource_monitor = ResourceMonitor()
        self._last_resource_snapshot: ResourceSnapshot | None = None
        self.worker_event_queue: mp.Queue | None = None
        self._log_line_count = 0
        self._activity_line_count = 0
        self._technical_log_lines: list[str] = []
        self._job_finished_seen = False
        self._active_table_cell: tuple[str, str] | None = None

        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")

        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(3, weight=1)

        self._build_run_history_sidebar()
        self._build_header()
        self._build_input_area()
        self._build_filter_row()
        self._build_table()
        self._build_footer()

        self._load_latest_results()
        self.log(f"Log file: {log_file_path()}")
        self.log("Sẵn sàng. Nhập từ khóa, domain tùy chọn, rồi bấm Kiểm tra top 5.")
        self.after(1000, self._refresh_resources)
        self.after(200, self._drain_worker_events)

    def _load_table_result_count_setting(self) -> int:
        try:
            store = CrawlResultStore()
            saved = store.load_all_settings()
            store.close()
        except Exception:
            return TABLE_RESULT_COUNT
        return _settings_int(
            saved,
            "open_search_target_results",
            TABLE_RESULT_COUNT,
            minimum=1,
            maximum=MAX_TABLE_RESULT_COUNT,
        )

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=1, sticky="ew", padx=20, pady=(18, 8))
        header.grid_columnconfigure(0, weight=1)

        title = ctk.CTkLabel(
            header,
            text="Top 5 Giá Theo Từ Khóa",
            font=ctk.CTkFont(size=25, weight="bold"),
        )
        title.grid(row=0, column=0, sticky="w")

        settings_button = ctk.CTkButton(
            header,
            text="⚙ Cài đặt",
            width=110,
            fg_color="#444444",
            hover_color="#333333",
            command=self._show_settings,
        )
        settings_button.grid(row=0, column=1, sticky="e", padx=(12, 0))

        help_button = ctk.CTkButton(
            header,
            text="Hướng dẫn",
            fg_color="#c40000",
            hover_color="#a80000",
            command=self.show_help,
        )
        help_button.grid(row=0, column=2, sticky="e", padx=(8, 0))

    def _build_input_area(self) -> None:
        panel = ctk.CTkFrame(self)
        panel.grid(row=1, column=1, sticky="ew", padx=20, pady=(0, 10))
        panel.grid_columnconfigure(0, weight=3)
        panel.grid_columnconfigure(1, weight=2)

        ctk.CTkLabel(panel, text="Từ khóa (mỗi dòng 1 keyword)").grid(
            row=0, column=0, sticky="w", padx=14, pady=(12, 4)
        )
        ctk.CTkLabel(panel, text="Domain tùy chọn (mỗi dòng 1 domain)").grid(
            row=0, column=1, sticky="w", padx=14, pady=(12, 4)
        )

        self.keyword_box = ctk.CTkTextbox(panel, height=110, wrap="word")
        self.keyword_box.grid(row=1, column=0, sticky="ew", padx=(14, 7), pady=(0, 12))
        self.keyword_box.insert("1.0", "443dw\n445dw\n455dw")

        self.domain_box = ctk.CTkTextbox(panel, height=110, wrap="word")
        self.domain_box.grid(row=1, column=1, sticky="ew", padx=(7, 14), pady=(0, 12))

        actions = ctk.CTkFrame(panel, fg_color="transparent")
        actions.grid(row=2, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 12))
        actions.grid_columnconfigure(1, weight=1)

        self.run_button = ctk.CTkButton(
            actions,
            text="Kiểm tra top 5",
            width=160,
            command=self.start_job,
        )
        self.run_button.grid(row=0, column=0, padx=(0, 8))

        ctk.CTkButton(actions, text="Copy All", width=96, command=self.copy_all).grid(
            row=0, column=1, sticky="e", padx=(8, 0)
        )
        ctk.CTkButton(actions, text="Xuất Excel", width=104, command=self.export_excel).grid(
            row=0, column=2, padx=(8, 0)
        )
        ctk.CTkButton(actions, text="Xuất khác...", width=104, command=self.export_excel_as).grid(
            row=0, column=3, padx=(8, 0)
        )
        ctk.CTkButton(actions, text="Mở file", width=84, command=self.open_export_file).grid(
            row=0, column=4, padx=(8, 0)
        )
        ctk.CTkButton(actions, text="Mở thư mục", width=96, command=self.open_export_folder).grid(
            row=0, column=5, padx=(8, 0)
        )
        self.stop_button = ctk.CTkButton(
            actions,
            text="Dừng",
            width=82,
            fg_color="#666666",
            hover_color="#555555",
            command=self.request_stop,
            state="disabled",
        )
        self.stop_button.grid(row=0, column=6, padx=(8, 0))

    def _build_table(self) -> None:
        table_frame = ctk.CTkFrame(self)
        table_frame.grid(row=3, column=1, sticky="nsew", padx=20, pady=(0, 10))
        table_frame.grid_columnconfigure(0, weight=1)
        table_frame.grid_rowconfigure(0, weight=1)

        columns = ["stt", "keyword", "time"]
        for idx in range(1, self.table_result_count + 1):
            columns.extend([f"web{idx}", f"price{idx}"])

        style = ttk.Style(self)
        style.configure("Treeview", rowheight=42, font=("Segoe UI", 10))
        style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))

        self.table = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            selectmode="extended",
        )
        self.table.grid(row=0, column=0, sticky="nsew")

        self.table.heading("stt", text="STT", command=lambda: self.sort_by("row_index"))
        self.table.heading("keyword", text="Từ khóa", command=lambda: self.sort_by("keyword"))
        self.table.heading("time", text="Thời gian", command=lambda: self.sort_by("time"))
        self.table.column("stt", width=58, anchor="center", stretch=False)
        self.table.column("keyword", width=180, anchor="w", stretch=False)
        self.table.column("time", width=95, anchor="center", stretch=False)

        for idx in range(1, self.table_result_count + 1):
            self.table.heading(f"web{idx}", text=f"Web {idx}")
            self.table.heading(f"price{idx}", text=f"Giá {idx}")
            self.table.column(f"web{idx}", width=310, anchor="w", stretch=True)
            self.table.column(f"price{idx}", width=110, anchor="center", stretch=False)

        y_scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll = ttk.Scrollbar(table_frame, orient="horizontal", command=self.table.xview)
        x_scroll.grid(row=1, column=0, sticky="ew")
        self.table.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        self._configure_table_columns([])
        self.table.bind("<ButtonRelease-1>", self.remember_table_cell)
        self.table.bind("<Double-1>", self.show_domain_details)
        self.table.bind("<Control-Button-1>", self.open_link_from_table)
        self.table.bind("<F2>", self.edit_selected_table_cell)
        self.table.bind("<Return>", self.edit_selected_table_cell)
        self.table.bind("<Delete>", self.clear_selected_table_cell)

    def _build_footer(self) -> None:
        footer = ctk.CTkFrame(self)
        footer.grid(row=4, column=1, sticky="ew", padx=20, pady=(0, 20))
        footer.grid_columnconfigure(0, weight=1)

        page_bar = ctk.CTkFrame(footer, fg_color="transparent")
        page_bar.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 0))
        page_bar.grid_columnconfigure(3, weight=1)
        ctk.CTkButton(
            page_bar,
            text="<",
            width=34,
            fg_color="#666666",
            hover_color="#555555",
            command=self.previous_page,
        ).grid(row=0, column=0, padx=(0, 6))
        self.page_label = ctk.CTkLabel(page_bar, text="Trang 0 / 0")
        self.page_label.grid(row=0, column=1, padx=(0, 6))
        ctk.CTkButton(
            page_bar,
            text=">",
            width=34,
            fg_color="#666666",
            hover_color="#555555",
            command=self.next_page,
        ).grid(row=0, column=2, padx=(0, 12))
        ctk.CTkLabel(page_bar, text="Dòng/trang").grid(row=0, column=4, padx=(0, 6))
        self.page_size_var = ctk.StringVar(value=str(self.page_size))
        self.page_size_var.trace_add("write", lambda *_args: self._page_size_changed())
        ctk.CTkOptionMenu(
            page_bar,
            variable=self.page_size_var,
            values=PAGE_SIZE_OPTIONS,
            width=86,
        ).grid(row=0, column=5)

        self.status_label = ctk.CTkLabel(footer, text="Trạng thái: sẵn sàng", anchor="w")
        self.status_label.grid(row=1, column=0, sticky="ew", padx=12, pady=(4, 0))

        performance_row = ctk.CTkFrame(footer, fg_color="transparent")
        performance_row.grid(row=2, column=0, sticky="ew", padx=12, pady=(2, 0))
        performance_row.grid_columnconfigure(0, weight=1)
        self.resource_label = ctk.CTkLabel(
            performance_row,
            text="Hiệu năng: đang đo...",
            anchor="w",
        )
        self.resource_label.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(
            performance_row,
            text="Chi tiết hiệu năng",
            width=128,
            fg_color="#666666",
            hover_color="#555555",
            command=self.show_performance_details,
        ).grid(row=0, column=1, sticky="e")

        activity_header = ctk.CTkFrame(footer, fg_color="transparent")
        activity_header.grid(row=3, column=0, sticky="ew", padx=12, pady=(8, 0))
        activity_header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            activity_header,
            text="Hoạt động",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            activity_header,
            text="Mở log kỹ thuật",
            width=120,
            fg_color="#666666",
            hover_color="#555555",
            command=self.show_technical_log,
        ).grid(row=0, column=1, padx=(8, 0))
        ctk.CTkButton(
            activity_header,
            text="Mở thư mục logs",
            width=120,
            fg_color="#666666",
            hover_color="#555555",
            command=self.open_logs_folder,
        ).grid(row=0, column=2, padx=(8, 0))

        self.activity_box = ctk.CTkTextbox(footer, height=92, wrap="word")
        self.activity_box.grid(row=4, column=0, sticky="ew", padx=12, pady=(4, 12))

    def _build_run_history_sidebar(self) -> None:
        sidebar = ctk.CTkFrame(self, width=270)
        sidebar.grid(row=0, column=0, rowspan=5, sticky="nsw", padx=(16, 0), pady=18)
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(
            sidebar,
            text="Phiên crawl",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(12, 6))

        self.run_search_var = ctk.StringVar()
        self.run_search_var.trace_add("write", lambda *_args: self.refresh_run_history())
        ctk.CTkEntry(
            sidebar,
            textvariable=self.run_search_var,
            placeholder_text="Tìm phiên",
        ).grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))

        actions = ctk.CTkFrame(sidebar, fg_color="transparent")
        actions.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))
        actions.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(actions, text="Tải phiên", command=self.load_selected_run).grid(
            row=0, column=0, sticky="ew", padx=(0, 4)
        )
        ctk.CTkButton(
            actions,
            text="Đổi tên",
            fg_color="#666666",
            hover_color="#555555",
            command=self.rename_selected_run,
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))
        ctk.CTkButton(
            actions,
            text="Tổng quan",
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            command=self.show_run_overview,
        ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))

        list_frame = ctk.CTkFrame(sidebar)
        list_frame.grid(row=3, column=0, sticky="nsew", padx=12, pady=(0, 8))
        list_frame.grid_columnconfigure(0, weight=1)
        list_frame.grid_rowconfigure(0, weight=1)

        self.run_tree = ttk.Treeview(
            list_frame,
            columns=("time", "count", "status"),
            show="headings",
            selectmode="browse",
            height=14,
        )
        self.run_tree.grid(row=0, column=0, sticky="nsew")
        self.run_tree.heading("time", text="Thời gian")
        self.run_tree.heading("count", text="KW")
        self.run_tree.heading("status", text="Trạng thái")
        self.run_tree.column("time", width=118, anchor="w", stretch=True)
        self.run_tree.column("count", width=42, anchor="center", stretch=False)
        self.run_tree.column("status", width=78, anchor="center", stretch=False)
        self.run_tree.bind("<<TreeviewSelect>>", self._remember_selected_run)
        self.run_tree.bind("<Double-1>", lambda _event: self.load_selected_run())

        y_scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.run_tree.yview)
        y_scroll.grid(row=0, column=1, sticky="ns")
        self.run_tree.configure(yscrollcommand=y_scroll.set)

        bottom = ctk.CTkFrame(sidebar, fg_color="transparent")
        bottom.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 12))
        bottom.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(
            bottom,
            text="Làm mới",
            fg_color="#666666",
            hover_color="#555555",
            command=self.refresh_run_history,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ctk.CTkButton(
            bottom,
            text="Xóa",
            fg_color="#9A3412",
            hover_color="#7C2D12",
            command=self.delete_selected_run,
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))

    def _build_filter_row(self) -> None:
        panel = ctk.CTkFrame(self)
        panel.grid(row=2, column=1, sticky="ew", padx=20, pady=(0, 10))
        panel.grid_columnconfigure(1, weight=2)
        panel.grid_columnconfigure(5, weight=1)

        self.filter_search_var = ctk.StringVar()
        self.filter_status_var = ctk.StringVar(value="Tất cả")
        self.filter_domain_var = ctk.StringVar(value="Tất cả")
        self.filter_warning_var = ctk.BooleanVar(value=False)
        self.filter_manual_var = ctk.BooleanVar(value=False)

        for var in (
            self.filter_search_var,
            self.filter_status_var,
            self.filter_domain_var,
            self.filter_warning_var,
            self.filter_manual_var,
        ):
            var.trace_add("write", lambda *_args: self.apply_filters(reset_page=True))

        ctk.CTkLabel(panel, text="Tìm kiếm").grid(row=0, column=0, padx=(12, 6), pady=8)
        ctk.CTkEntry(
            panel,
            textvariable=self.filter_search_var,
            placeholder_text="keyword, domain, URL, giá, trạng thái...",
        ).grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=8)

        ctk.CTkLabel(panel, text="Trạng thái").grid(row=0, column=2, padx=(0, 6), pady=8)
        ctk.CTkOptionMenu(
            panel,
            variable=self.filter_status_var,
            values=list(STATUS_FILTERS),
            width=140,
        ).grid(row=0, column=3, padx=(0, 10), pady=8)

        ctk.CTkLabel(panel, text="Domain").grid(row=0, column=4, padx=(0, 6), pady=8)
        self.filter_domain_menu = ctk.CTkOptionMenu(
            panel,
            variable=self.filter_domain_var,
            values=["Tất cả"],
            width=160,
        )
        self.filter_domain_menu.grid(row=0, column=5, sticky="ew", padx=(0, 10), pady=8)

        ctk.CTkCheckBox(
            panel,
            text="Chỉ cảnh báo",
            variable=self.filter_warning_var,
            width=110,
        ).grid(row=0, column=6, padx=(0, 8), pady=8)
        ctk.CTkCheckBox(
            panel,
            text="Chỉ sửa tay",
            variable=self.filter_manual_var,
            width=100,
        ).grid(row=0, column=7, padx=(0, 8), pady=8)
        ctk.CTkButton(
            panel,
            text="Xóa lọc",
            width=82,
            fg_color="#666666",
            hover_color="#555555",
            command=self.clear_filters,
        ).grid(row=0, column=8, padx=(0, 12), pady=8)

    def start_job(self) -> None:
        if self.worker and self.worker.is_alive():
            return

        keywords = self.keyword_box.get("1.0", "end").strip()
        domains = self.domain_box.get("1.0", "end").strip()
        if not keywords:
            messagebox.showwarning("Thiếu keyword", "Vui lòng nhập ít nhất 1 keyword.")
            return
        parsed_keywords = parse_keywords(keywords)
        saved_settings: dict[str, str] = {}
        try:
            store = CrawlResultStore()
            saved_settings = store.load_all_settings()
            store.close()
        except Exception:
            saved_settings = {}
        keyword_concurrency_setting = saved_settings.get(
            "open_search_keyword_concurrency",
            DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
        )
        parsed_domains: list[str] = []
        if domains.strip():
            try:
                parsed_domains = parse_domains(domains, max_domains=MAX_TABLE_RESULT_COUNT)
            except ValueError:
                parsed_domains = []
        target_results = _settings_int(
            saved_settings,
            "open_search_target_results",
            DEFAULT_OPEN_SEARCH_TARGET_RESULTS,
            minimum=1,
            maximum=MAX_TABLE_RESULT_COUNT,
        )
        candidate_limit = _settings_int(
            saved_settings,
            "open_search_candidate_limit",
            DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
            minimum=1,
            maximum=50,
        )
        effective_keyword_concurrency = resolve_open_search_keyword_concurrency(
            len(parsed_keywords),
            keyword_concurrency_setting,
            has_domains=bool(parsed_domains),
            persistent_profile=bool(
                load_config(
                    open_search_keyword_concurrency=keyword_concurrency_setting
                ).user_data_dir
            ),
        )
        large_preflight_shown = False
        if _needs_large_input_preflight(
            keyword_count=len(parsed_keywords),
            domain_count=len(parsed_domains),
        ):
            large_preflight_shown = True
            if not messagebox.askyesno(
                "Xác nhận batch lớn",
                _large_input_preflight_message(
                    keyword_count=len(parsed_keywords),
                    domain_count=len(parsed_domains),
                    target_results=target_results,
                    candidate_limit=candidate_limit,
                    keyword_concurrency=effective_keyword_concurrency,
                ),
            ):
                return
        if not large_preflight_shown and _needs_large_batch_concurrency_confirmation(
            keyword_count=len(parsed_keywords),
            raw_domains=domains,
            keyword_concurrency_setting=keyword_concurrency_setting,
        ):
            if not messagebox.askyesno(
                "Batch lớn",
                "Batch lớn có thể bị xem là bot. "
                f"Bạn vẫn muốn chạy {keyword_concurrency_setting} keyword cùng lúc?",
            ):
                return

        self.stop_event = mp.Event()
        self.worker_event_queue = mp.Queue(maxsize=2000)
        self._job_finished_seen = False
        self.active_run_id = None
        self.selected_run_id = None
        self.results.clear()
        self.table.delete(*self.table.get_children())
        self._configure_table_columns(self._table_domains_from_input(domains))
        self.run_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.status_label.configure(text="Trạng thái: đang chạy")
        self.log("Bắt đầu xử lý.")

        self.worker = mp.Process(
            target=_crawl_worker_process,
            args=(
                keywords,
                domains,
                "",
                self.worker_event_queue,
                self.stop_event,
            ),
            daemon=True,
        )
        self.worker.start()

    def request_stop(self) -> None:
        if self.stop_event is not None:
            self.stop_event.set()
        self.log("Đang yêu cầu dừng sau keyword hiện tại.")
        self.status_label.configure(text="Trạng thái: đang dừng sau keyword hiện tại")

    def copy_all(self) -> None:
        columns = [self.table.heading(col)["text"] for col in self.table["columns"]]
        lines = ["\t".join(columns)]
        for row_id in self.table.get_children():
            values = [str(value) for value in self.table.item(row_id, "values")]
            lines.append("\t".join(values))
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        self.log("Đã copy toàn bộ bảng vào clipboard.")

    def export_excel(self) -> None:
        path = self._next_export_path()
        self._export_to_path(path, filtered_only=False)

    def export_excel_as(self) -> None:
        initial = self._next_export_path()
        selected = filedialog.asksaveasfilename(
            title="Xuất Excel với tên khác",
            defaultextension=".xlsx",
            initialdir=str(initial.parent),
            initialfile=initial.name,
            filetypes=[("Excel workbook", "*.xlsx")],
        )
        if not selected:
            return
        self._export_to_path(Path(selected), filtered_only=False)

    def _export_to_path(self, path: str | Path, *, filtered_only: bool = False) -> None:
        rows = self._rows_for_export(filtered_only=filtered_only)
        if not rows:
            messagebox.showinfo("Chưa có dữ liệu", "Chưa có kết quả để xuất Excel.")
            return
        path = Path(path)
        writer = ExcelWriter(
            path,
            max_results_per_keyword=self.table_result_count,
            summary_domains=self.table_domains,
        )
        for index, result in rows:
            writer.append_keyword_result(index, result)
        self.last_export_path = str(path)
        self._save_export_state(path)
        self.log(f"Đã xuất: {path}")
        self.status_label.configure(text=f"Trạng thái: đã xuất Excel {path.name}")
        if self._export_auto_open_enabled():
            self.open_export_file()

    def _rows_for_export(self, *, filtered_only: bool = False) -> list[tuple[int, KeywordResult]]:
        if self.active_run_id is None:
            return [(index, self.results[index]) for index in sorted(self.results)]
        store = CrawlResultStore()
        try:
            if filtered_only:
                query = self._current_result_query()
                query = ResultQuery(
                    search=query.search,
                    status=query.status,
                    domain=query.domain,
                    warning_only=query.warning_only,
                    manual_only=query.manual_only,
                    sort_key=query.sort_key,
                    sort_desc=query.sort_desc,
                    limit=max(self.total_filtered_rows, 1),
                    offset=0,
                )
                return store.query_run_results(self.active_run_id, query).rows
            return store.load_run(self.active_run_id)
        finally:
            store.close()

    def _next_export_path(self) -> Path:
        store = CrawlResultStore()
        try:
            settings = store.load_all_settings()
        finally:
            store.close()
        return _default_export_path(
            run_id=self.active_run_id,
            export_folder=_default_export_folder(settings),
        )

    def open_export_file(self) -> None:
        path = self._last_export_path()
        if not path:
            messagebox.showinfo("Chưa có file", "Chưa có file Excel đã xuất.")
            return
        if not Path(path).exists():
            messagebox.showwarning("Không thấy file", f"File chưa tồn tại:\n{path}")
            return
        try:
            _open_file(path)
            self.log(f"Đã mở file Excel: {path}")
        except Exception as exc:
            logger.exception("Could not open exported Excel file")
            messagebox.showerror("Không mở được file", str(exc))

    def open_export_folder(self) -> None:
        path = self._last_export_path()
        if path and Path(path).exists():
            folder = Path(path).parent
        else:
            store = CrawlResultStore()
            try:
                folder = _default_export_folder(store.load_all_settings())
            finally:
                store.close()
        if not folder.exists():
            messagebox.showwarning("Không thấy thư mục", f"Thư mục chưa tồn tại:\n{folder}")
            return
        try:
            _open_file(str(folder))
            self.log(f"Đã mở thư mục xuất: {folder}")
        except Exception as exc:
            logger.exception("Could not open export folder")
            messagebox.showerror("Không mở được thư mục", str(exc))

    def _save_export_state(self, path: Path) -> None:
        store = CrawlResultStore()
        try:
            store.save_setting(EXPORT_FOLDER_SETTING, str(path.parent))
            if self.active_run_id is not None:
                store.set_run_export_path(self.active_run_id, str(path))
        finally:
            store.close()

    def _last_export_path(self) -> str:
        if self.last_export_path:
            return self.last_export_path
        if self.active_run_id is None:
            return ""
        store = CrawlResultStore()
        try:
            summary = store.get_run_summary(self.active_run_id)
        finally:
            store.close()
        return summary.export_path if summary else ""

    def _export_auto_open_enabled(self) -> bool:
        store = CrawlResultStore()
        try:
            value = store.load_setting(AUTO_OPEN_EXPORT_SETTING, "false")
        finally:
            store.close()
        return str(value).lower() in {"1", "true", "yes", "on"}

    def _show_settings(self) -> None:
        popup = ctk.CTkToplevel(self)
        popup.title("Cài đặt")
        popup.geometry("680x640")
        popup.minsize(620, 560)
        popup.transient(self)
        popup.grab_set()
        popup.grid_columnconfigure(1, weight=1)

        store = CrawlResultStore()
        saved = store.load_all_settings()
        store.close()

        current_low = saved.get("outlier_low_ratio", str(DEFAULT_OUTLIER_LOW_RATIO))
        current_high = saved.get("outlier_high_ratio", str(DEFAULT_OUTLIER_HIGH_RATIO))
        current_target = saved.get(
            "open_search_target_results", str(DEFAULT_OPEN_SEARCH_TARGET_RESULTS)
        )
        current_limit = saved.get(
            "open_search_candidate_limit", str(DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT)
        )
        current_speed = saved.get("crawl_speed", DEFAULT_CRAWL_SPEED)
        if current_speed not in CRAWL_SPEED_PRESETS:
            current_speed = DEFAULT_CRAWL_SPEED
        current_keyword_concurrency = _keyword_concurrency_label(
            saved.get(
                "open_search_keyword_concurrency",
                DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
            )
        )
        current_export_folder = str(_default_export_folder(saved))
        current_auto_open = str(saved.get(AUTO_OPEN_EXPORT_SETTING, "false")).lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

        ctk.CTkLabel(
            popup,
            text="Cài đặt crawl và kiểm tra giá",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=20, pady=(18, 4))
        ctk.CTkLabel(
            popup,
            text="Các giá trị này áp dụng cho lần chạy mới.",
            text_color="gray60",
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 12))

        ctk.CTkLabel(popup, text="Số website cần lấy trong open search:").grid(
            row=2, column=0, sticky="w", padx=20, pady=6
        )
        target_var = ctk.StringVar(value=current_target)
        ctk.CTkEntry(popup, textvariable=target_var, width=120).grid(
            row=2, column=1, sticky="w", padx=20, pady=6
        )

        ctk.CTkLabel(popup, text="Số candidate tối đa mỗi provider:").grid(
            row=3, column=0, sticky="w", padx=20, pady=6
        )
        limit_var = ctk.StringVar(value=current_limit)
        ctk.CTkEntry(popup, textvariable=limit_var, width=120).grid(
            row=3, column=1, sticky="w", padx=20, pady=6
        )

        ctk.CTkLabel(popup, text="Tốc độ cào:").grid(
            row=4, column=0, sticky="w", padx=20, pady=6
        )
        speed_var = ctk.StringVar(value=current_speed)
        ctk.CTkOptionMenu(
            popup,
            variable=speed_var,
            values=list(CRAWL_SPEED_PRESETS),
            width=160,
        ).grid(row=4, column=1, sticky="w", padx=20, pady=6)

        speed_note = ctk.CTkLabel(
            popup,
            text=str(CRAWL_SPEED_PRESETS[current_speed]["note"]),
            text_color="gray60",
            justify="left",
        )
        speed_note.grid(row=5, column=0, columnspan=2, sticky="w", padx=20)

        def _refresh_speed_note(*_args: object) -> None:
            speed_note.configure(text=str(CRAWL_SPEED_PRESETS[speed_var.get()]["note"]))

        speed_var.trace_add("write", _refresh_speed_note)

        ctk.CTkLabel(popup, text="Số keyword chạy song song:").grid(
            row=6, column=0, sticky="w", padx=20, pady=6
        )
        keyword_concurrency_var = ctk.StringVar(value=current_keyword_concurrency)
        ctk.CTkOptionMenu(
            popup,
            variable=keyword_concurrency_var,
            values=KEYWORD_CONCURRENCY_VALUES,
            width=160,
        ).grid(row=6, column=1, sticky="w", padx=20, pady=6)
        ctk.CTkLabel(
            popup,
            text=(
                "Tự động: batch nhỏ chạy nhanh hơn, batch lớn tự giảm để tránh bị chặn.\n"
                "Chọn 3-4 với nhiều keyword sẽ tăng khả năng captcha/chặn."
            ),
            text_color="gray60",
            font=ctk.CTkFont(size=11),
            justify="left",
        ).grid(row=7, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 6))

        ctk.CTkLabel(popup, text="Ngưỡng dưới outlier:").grid(
            row=8, column=0, sticky="w", padx=20, pady=6
        )
        low_var = ctk.StringVar(value=current_low)
        ctk.CTkEntry(popup, textvariable=low_var, width=120).grid(
            row=8, column=1, sticky="w", padx=20, pady=6
        )
        ctk.CTkLabel(
            popup,
            text="Ví dụ: 0.55 = giá < 55% median thì đánh dấu bất thường",
            text_color="gray60",
            font=ctk.CTkFont(size=11),
        ).grid(row=9, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 4))

        ctk.CTkLabel(popup, text="Ngưỡng trên outlier:").grid(
            row=10, column=0, sticky="w", padx=20, pady=6
        )
        high_var = ctk.StringVar(value=current_high)
        ctk.CTkEntry(popup, textvariable=high_var, width=120).grid(
            row=10, column=1, sticky="w", padx=20, pady=6
        )
        ctk.CTkLabel(
            popup,
            text="Ví dụ: 1.75 = giá > 175% median thì đánh dấu bất thường",
            text_color="gray60",
            font=ctk.CTkFont(size=11),
        ).grid(row=11, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 12))

        ctk.CTkLabel(popup, text="Thư mục xuất mặc định:").grid(
            row=12, column=0, sticky="w", padx=20, pady=6
        )
        export_folder_var = ctk.StringVar(value=current_export_folder)
        export_row = ctk.CTkFrame(popup, fg_color="transparent")
        export_row.grid(row=12, column=1, sticky="ew", padx=20, pady=6)
        export_row.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(export_row, textvariable=export_folder_var).grid(
            row=0, column=0, sticky="ew"
        )

        def _choose_export_folder() -> None:
            selected = filedialog.askdirectory(
                title="Chọn thư mục xuất Excel",
                initialdir=export_folder_var.get() or str(Path.cwd()),
                parent=popup,
            )
            if selected:
                export_folder_var.set(selected)

        ctk.CTkButton(
            export_row,
            text="Chọn",
            width=68,
            fg_color="#666666",
            hover_color="#555555",
            command=_choose_export_folder,
        ).grid(row=0, column=1, padx=(8, 0))

        auto_open_var = ctk.BooleanVar(value=current_auto_open)
        ctk.CTkCheckBox(
            popup,
            text="Tự mở Excel sau khi xuất",
            variable=auto_open_var,
        ).grid(row=13, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 12))

        btn_frame = ctk.CTkFrame(popup, fg_color="transparent")
        btn_frame.grid(row=14, column=0, columnspan=2, sticky="ew", padx=20, pady=(8, 18))
        btn_frame.grid_columnconfigure(0, weight=1)

        def _save() -> None:
            try:
                target_val = int(target_var.get())
                limit_val = int(limit_var.get())
                low_val = float(low_var.get())
                high_val = float(high_var.get())
            except ValueError:
                messagebox.showerror("Lỗi", "Các giá trị số không hợp lệ.", parent=popup)
                return
            if not (1 <= target_val <= MAX_TABLE_RESULT_COUNT):
                messagebox.showerror(
                    "Lỗi",
                    f"Số website cần lấy phải từ 1 đến {MAX_TABLE_RESULT_COUNT}.",
                    parent=popup,
                )
                return
            if not (target_val <= limit_val <= 50):
                messagebox.showerror(
                    "Lỗi",
                    "Candidate tối đa phải >= số website cần lấy và <= 50.",
                    parent=popup,
                )
                return
            if not (0.1 <= low_val <= 0.99):
                messagebox.showerror(
                    "Lỗi", "Ngưỡng dưới phải từ 0.1 đến 0.99.", parent=popup
                )
                return
            if high_val < 1.01:
                messagebox.showerror("Lỗi", "Ngưỡng trên phải >= 1.01.", parent=popup)
                return

            s = CrawlResultStore()
            s.save_setting("open_search_target_results", str(target_val))
            s.save_setting("open_search_candidate_limit", str(limit_val))
            s.save_setting("crawl_speed", speed_var.get())
            keyword_concurrency_setting = _keyword_concurrency_setting_from_label(
                keyword_concurrency_var.get()
            )
            s.save_setting(
                "open_search_keyword_concurrency",
                keyword_concurrency_setting,
            )
            s.save_setting("outlier_low_ratio", str(low_val))
            s.save_setting("outlier_high_ratio", str(high_val))
            s.save_setting(EXPORT_FOLDER_SETTING, export_folder_var.get().strip())
            s.save_setting(AUTO_OPEN_EXPORT_SETTING, "true" if auto_open_var.get() else "false")
            s.close()
            self.table_result_count = target_val
            self._configure_table_columns(self.table_domains)
            for index in sorted(self.results):
                self.update_result_row(index, self.results[index])
            self.log(
                "Đã lưu cài đặt: "
                f"target_results={target_val}, candidate_limit={limit_val}, "
                f"speed={speed_var.get()}, "
                f"keyword_concurrency={keyword_concurrency_setting}, "
                f"outlier_low={low_val}, outlier_high={high_val}"
            )
            popup.destroy()

        def _reset() -> None:
            target_var.set(str(DEFAULT_OPEN_SEARCH_TARGET_RESULTS))
            limit_var.set(str(DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT))
            speed_var.set(DEFAULT_CRAWL_SPEED)
            keyword_concurrency_var.set(KEYWORD_CONCURRENCY_AUTO_LABEL)
            low_var.set(str(DEFAULT_OUTLIER_LOW_RATIO))
            high_var.set(str(DEFAULT_OUTLIER_HIGH_RATIO))
            export_folder_var.set(str(Path.cwd() / "output"))
            auto_open_var.set(False)

        ctk.CTkButton(
            btn_frame, text="Mặc định", width=100,
            fg_color="#666666", hover_color="#555555",
            command=_reset,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(btn_frame, text="Lưu", width=100, command=_save).grid(
            row=0, column=1, padx=(8, 0)
        )
        ctk.CTkButton(
            btn_frame, text="Hủy", width=80,
            fg_color="#666666", hover_color="#555555",
            command=popup.destroy,
        ).grid(row=0, column=2, padx=(8, 0))

    def show_help(self) -> None:
        messagebox.showinfo(
            "Hướng dẫn cài đặt và sử dụng",
            "1. Nhập mỗi keyword trên một dòng.\n"
            "2. Để trống Domain nếu muốn tìm top 5 web từ search provider.\n"
            "3. Nhập Domain nếu muốn crawl trong danh sách domain có sẵn.\n"
            "4. Bấm Kiểm tra top 5. Kết quả sẽ lưu vào DB nội bộ sau mỗi keyword.\n"
            "5. Chỉ khi bấm Xuất ra Excel thì app mới tạo file Excel.\n"
            "6. Copy All copy bảng hiện tại dạng TSV để dán vào spreadsheet.\n\n"
            "Với batch lớn, nên chạy headless và tắt debug Playwright.",
        )

    def _job_finished(self) -> None:
        if self._job_finished_seen:
            return
        self._job_finished_seen = True
        if self.worker is not None and self.worker.exitcode is None:
            self.worker.join(timeout=0.1)
        self.run_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        self.status_label.configure(text="Trạng thái: sẵn sàng")
        self._load_latest_results()
        self.refresh_run_history()

    def update_result_row(self, index: int, result: KeywordResult) -> None:
        self.results[index] = result
        if (
            self.active_run_id is not None
            and not self._loading_from_store
            and not self._suppress_result_persist
        ):
            self._save_active_result(index, result)
        values = [index, result.keyword, result.completed_at or ""]
        summaries = summarize_keyword_result(
            result,
            domains=self.table_domains or None,
            max_domains=self.table_result_count,
        )
        for summary in summaries:
            primary = summary.primary
            if primary is None:
                values.extend(["", ""])
                continue
            price = format_vnd(primary.price)
            if summary.extra_count:
                price = f"{price} (+{summary.extra_count})"
            values.extend([primary.url, price])
        while len(values) < 3 + self.table_result_count * 2:
            values.append("")

        row_id = str(index)
        if self.table.exists(row_id):
            self.table.item(row_id, values=values)
        else:
            self.table.insert("", "end", iid=row_id, values=values)
        self._autosize_table_columns()
        self.status_label.configure(text=f"Trạng thái: đã cập nhật {len(self.results)} keyword")

    def show_domain_details(self, event) -> None:
        row_id = self.table.identify_row(event.y)
        slot = _domain_slot_index_from_column(
            self.table.identify_column(event.x),
            self.table_result_count,
        )
        if not row_id or slot is None:
            return
        try:
            index = int(row_id)
        except ValueError:
            return

        result = self.results.get(index)
        if result is None:
            return

        summaries = summarize_keyword_result(
            result,
            domains=self.table_domains or None,
            max_domains=self.table_result_count,
        )
        if slot >= len(summaries):
            return
        summary = summaries[slot]
        if not summary.results:
            return

        self._open_domain_details_window(index, result.keyword, summary.domain, summary.results)

    def _open_domain_details_window(
        self,
        index: int,
        keyword: str,
        domain: str,
        results,
    ) -> None:
        result_items = list(results)
        popup = ctk.CTkToplevel(self)
        popup.title(f"Chi tiết {domain} - {keyword}")
        popup.geometry("980x430")
        popup.minsize(780, 320)
        popup.transient(self)
        popup.grab_set()
        popup.grid_columnconfigure(0, weight=1)
        popup.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(popup, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text=f"{keyword} | {domain} | {len(results)} sản phẩm",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).grid(row=0, column=0, sticky="w")

        detail_frame = ctk.CTkFrame(popup)
        detail_frame.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 10))
        detail_frame.grid_columnconfigure(0, weight=1)
        detail_frame.grid_rowconfigure(0, weight=1)

        columns = ("rank", "price", "url", "evidence", "confidence", "warning")
        tree = ttk.Treeview(detail_frame, columns=columns, show="headings", selectmode="browse")
        tree.grid(row=0, column=0, sticky="nsew")
        tree.heading("rank", text="#")
        tree.heading("price", text="Giá")
        tree.heading("url", text="URL")
        tree.heading("evidence", text="Evidence")
        tree.heading("confidence", text="Confidence")
        tree.heading("warning", text="Warning")
        tree.column("rank", width=48, anchor="center", stretch=False)
        tree.column("price", width=120, anchor="center", stretch=False)
        tree.column("url", width=420, anchor="w", stretch=True)
        tree.column("evidence", width=160, anchor="w", stretch=False)
        tree.column("confidence", width=90, anchor="center", stretch=False)
        tree.column("warning", width=180, anchor="w", stretch=False)

        y_scroll = ttk.Scrollbar(detail_frame, orient="vertical", command=tree.yview)
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll = ttk.Scrollbar(detail_frame, orient="horizontal", command=tree.xview)
        x_scroll.grid(row=1, column=0, sticky="ew")
        tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        def _reload_detail_rows() -> None:
            tree.delete(*tree.get_children())
            for rank, item in enumerate(result_items, start=1):
                tree.insert(
                    "",
                    "end",
                    iid=str(rank),
                    values=(
                        rank,
                        format_vnd(item.price),
                        item.url,
                        item.evidence,
                        f"{item.confidence:.2f}" if item.confidence else "",
                        item.warning,
                    ),
                )
            self._autosize_tree_columns(tree)

        def _selected_result() -> CrawlResult | None:
            selected = tree.selection()
            if not selected:
                return None
            try:
                row_index = int(selected[0]) - 1
            except ValueError:
                return None
            if row_index < 0 or row_index >= len(result_items):
                return None
            return result_items[row_index]

        def _choose_selected() -> None:
            item = _selected_result()
            if item is None:
                messagebox.showinfo("Chưa chọn dòng", "Chọn một dòng giá trước.", parent=popup)
                return
            self._promote_result(index, item)
            self.log(f"Đã chọn giá hiển thị cho {domain} / {keyword}: {format_vnd(item.price)}")
            popup.destroy()

        def _delete_selected() -> None:
            item = _selected_result()
            if item is None:
                return
            result = self.results.get(index)
            if result is None:
                return
            self._soft_delete_active_result(index, item)
            result.results = [existing for existing in result.results if existing is not item]
            result_items.remove(item)
            self._suppress_result_persist = True
            try:
                self.update_result_row(index, result)
            finally:
                self._suppress_result_persist = False
            _reload_detail_rows()

        def _add_manual_row() -> None:
            item = CrawlResult(
                url=f"https://{domain}",
                price="",
                status=STATUS_OK,
                evidence="manual_ui_edit",
                confidence=1.0,
                warning="manual_edit",
            )
            result = self.results.get(index)
            if result is None:
                return
            result.results.append(item)
            result_items.append(item)
            self.update_result_row(index, result)
            _reload_detail_rows()
            tree.selection_set(str(len(result_items)))

        def _apply_detail_edit(row_id: str, column_id: str, value: str) -> None:
            try:
                row_index = int(row_id) - 1
                col = int(column_id[1:])
            except ValueError:
                return
            if row_index < 0 or row_index >= len(result_items):
                return
            item = result_items[row_index]
            if col == 2:
                item.price = value
                item.status = STATUS_OK if value else item.status
            elif col == 3:
                item.url = value
            elif col == 4:
                item.evidence = value
            elif col == 5:
                try:
                    item.confidence = float(value) if value else 0.0
                except ValueError:
                    return
            elif col == 6:
                item.warning = value
            self.update_result_row(index, self.results[index])
            _reload_detail_rows()

        def _edit_detail_cell(event=None) -> str:
            row_id = tree.identify_row(event.y) if event is not None else (
                tree.selection()[0] if tree.selection() else ""
            )
            column_id = tree.identify_column(event.x) if event is not None else "#2"
            if not row_id or column_id == "#1":
                return "break"
            self._edit_treeview_cell(
                tree,
                row_id,
                column_id,
                on_save=lambda value: _apply_detail_edit(row_id, column_id, value),
            )
            return "break"

        tree.bind("<Double-1>", _edit_detail_cell)
        tree.bind("<F2>", _edit_detail_cell)
        tree.bind("<Return>", _edit_detail_cell)
        tree.bind("<Delete>", lambda _event: (_delete_selected(), "break"))
        tree.bind(
            "<Control-Button-1>",
            lambda event: (self._open_tree_row_url(tree, event), "break"),
        )
        _reload_detail_rows()

        actions = ctk.CTkFrame(popup, fg_color="transparent")
        actions.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))
        actions.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            actions,
            text="Thêm dòng",
            width=100,
            fg_color="#666666",
            hover_color="#555555",
            command=_add_manual_row,
        ).grid(row=0, column=1, padx=(8, 0))
        ctk.CTkButton(
            actions,
            text="Xóa dòng",
            width=90,
            fg_color="#666666",
            hover_color="#555555",
            command=_delete_selected,
        ).grid(row=0, column=2, padx=(8, 0))
        ctk.CTkButton(
            actions,
            text="Chọn giá này",
            width=120,
            command=_choose_selected,
        ).grid(row=0, column=3, padx=(8, 0))
        ctk.CTkButton(
            actions,
            text="Copy chi tiết",
            width=120,
            command=lambda: self._copy_domain_details(keyword, domain, result_items),
        ).grid(row=0, column=4, padx=(8, 0))
        ctk.CTkButton(
            actions,
            text="Đóng",
            width=90,
            command=popup.destroy,
        ).grid(row=0, column=5, padx=(8, 0))

    def _copy_domain_details(self, keyword: str, domain: str, results) -> None:
        lines = ["Keyword\tDomain\tRank\tURL\tGiá\tEvidence\tConfidence\tWarning"]
        for rank, item in enumerate(results, start=1):
            lines.append(
                "\t".join(
                    [
                        keyword,
                        domain,
                        str(rank),
                        item.url,
                        format_vnd(item.price),
                        item.evidence,
                        f"{item.confidence:.2f}" if item.confidence else "",
                        item.warning,
                    ]
                )
            )
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        self.log(f"Đã copy chi tiết {domain} / {keyword}.")

    def log(self, message: str) -> None:
        logger.info(message)
        timestamp = datetime.now().strftime("%H:%M:%S")
        self._remember_technical_log(f"[{timestamp}] {message}")
        activity = _activity_from_worker_message(message) or message
        self.add_activity(activity)

    def add_activity(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.activity_box.insert("end", f"[{timestamp}] {message}\n")
        self._activity_line_count += 1
        while self._activity_line_count > MAX_ACTIVITY_LINES:
            self.activity_box.delete("1.0", "2.0")
            self._activity_line_count -= 1
        self.activity_box.see("end")

    def _remember_technical_log(self, line: str) -> None:
        self._technical_log_lines.append(line)
        if len(self._technical_log_lines) > 500:
            del self._technical_log_lines[: len(self._technical_log_lines) - 500]

    def _drain_worker_events(self) -> None:
        messages: list[str] = []
        activities: list[str] = []
        event_queue = self.worker_event_queue
        if event_queue is not None:
            for _ in range(120):
                try:
                    event_type, payload = event_queue.get_nowait()
                except queue.Empty:
                    break
                if event_type == WORKER_EVENT_LOG:
                    messages.append(str(payload))
                    activity = _activity_from_worker_message(str(payload))
                    if activity:
                        activities.append(activity)
                elif event_type == WORKER_EVENT_ACTIVITY:
                    activities.append(str(payload))
                elif event_type == WORKER_EVENT_RESULT:
                    index, result = payload
                    self.update_result_row(index, result)
                elif event_type == WORKER_EVENT_ERROR:
                    self.log(f"Lỗi job: {payload}")
                elif event_type == WORKER_EVENT_DONE:
                    self._job_finished()
            if messages:
                self._append_log_lines(messages)
            for activity in activities:
                self.add_activity(activity)

        if (
            self.worker is not None
            and not self.worker.is_alive()
            and not self._job_finished_seen
        ):
            if self.worker.exitcode not in (0, None):
                self.log(f"Worker dừng bất thường với exit code {self.worker.exitcode}")
            self._job_finished()

        self.after(200, self._drain_worker_events)

    def _load_latest_results(self) -> None:
        store = CrawlResultStore()
        try:
            runs = store.list_runs(limit=1)
            if not runs:
                self.refresh_run_history()
                return
            self._load_run_from_store(store, runs[0].id)
            self.status_label.configure(
                text=f"Trạng thái: đã tải lại {len(self.results)} keyword từ DB"
            )
        finally:
            store.close()
        self.refresh_run_history()

    def _load_run_from_store(self, store: CrawlResultStore, run_id: int) -> None:
        self.active_run_id = run_id
        self.selected_run_id = run_id
        domains = store.list_domains_for_run(run_id)[: self.table_result_count]
        self._configure_table_columns(domains)
        self._refresh_domain_filter(domains)
        self._load_run_activity(store, run_id)
        self.page_index = 0
        self.reload_active_run_page(store=store)

    def _load_run_activity(self, store: CrawlResultStore, run_id: int) -> None:
        if not hasattr(self, "activity_box"):
            return
        self.activity_box.delete("1.0", "end")
        self._activity_line_count = 0
        for event in store.list_run_events(run_id, limit=MAX_ACTIVITY_LINES):
            self.activity_box.insert("end", f"[{event.created_at[-8:]}] {event.message}\n")
            self._activity_line_count += 1
        self.activity_box.see("end")

    def reload_active_run_page(self, *, store: CrawlResultStore | None = None) -> None:
        if self.active_run_id is None:
            self._update_page_label()
            return
        owns_store = store is None
        if store is None:
            store = CrawlResultStore()
        try:
            page = store.query_run_results(self.active_run_id, self._current_result_query())
        finally:
            if owns_store:
                store.close()
        self.total_filtered_rows = page.total
        self.results.clear()
        self.table.delete(*self.table.get_children())
        self._loading_from_store = True
        try:
            for index, result in page.rows:
                self.results[index] = result
                self.update_result_row(index, result)
        finally:
            self._loading_from_store = False
        self._update_page_label()
        self.status_label.configure(
            text=(
                f"Trạng thái: đang xem {len(self.results)}/{self.total_filtered_rows} "
                f"dòng đã lọc"
            )
        )

    def _current_result_query(self) -> ResultQuery:
        status_label = (
            self.filter_status_var.get()
            if hasattr(self, "filter_status_var")
            else "Tất cả"
        )
        domain_label = (
            self.filter_domain_var.get()
            if hasattr(self, "filter_domain_var")
            else "Tất cả"
        )
        domain = "" if domain_label == "Tất cả" else domain_label
        warning_only = (
            bool(self.filter_warning_var.get())
            if hasattr(self, "filter_warning_var")
            else False
        )
        manual_only = (
            bool(self.filter_manual_var.get())
            if hasattr(self, "filter_manual_var")
            else False
        )
        return ResultQuery(
            search=self.filter_search_var.get() if hasattr(self, "filter_search_var") else "",
            status=STATUS_FILTERS.get(status_label, "all"),
            domain=domain,
            warning_only=warning_only,
            manual_only=manual_only,
            sort_key=self.sort_key,
            sort_desc=self.sort_desc,
            limit=self.page_size,
            offset=self.page_index * self.page_size,
        )

    def _refresh_domain_filter(self, domains: list[str]) -> None:
        if not hasattr(self, "filter_domain_menu"):
            return
        values = ["Tất cả", *domains]
        current = self.filter_domain_var.get()
        self.filter_domain_menu.configure(values=values)
        if current not in values:
            self.filter_domain_var.set("Tất cả")

    def apply_filters(self, *, reset_page: bool = False) -> None:
        if reset_page:
            self.page_index = 0
        self.reload_active_run_page()

    def clear_filters(self) -> None:
        self.filter_search_var.set("")
        self.filter_status_var.set("Tất cả")
        self.filter_domain_var.set("Tất cả")
        self.filter_warning_var.set(False)
        self.filter_manual_var.set(False)
        self.page_index = 0
        self.reload_active_run_page()

    def sort_by(self, sort_key: str) -> None:
        if self.sort_key == sort_key:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_key = sort_key
            self.sort_desc = False
        self.page_index = 0
        self.reload_active_run_page()

    def next_page(self) -> None:
        max_page = self._max_page_index()
        if self.page_index < max_page:
            self.page_index += 1
            self.reload_active_run_page()

    def previous_page(self) -> None:
        if self.page_index > 0:
            self.page_index -= 1
            self.reload_active_run_page()

    def _page_size_changed(self) -> None:
        try:
            self.page_size = int(self.page_size_var.get())
        except (AttributeError, ValueError):
            self.page_size = 200
        self.page_index = 0
        self.reload_active_run_page()

    def _max_page_index(self) -> int:
        if self.total_filtered_rows <= 0:
            return 0
        return max(0, (self.total_filtered_rows - 1) // self.page_size)

    def _update_page_label(self) -> None:
        if not hasattr(self, "page_label"):
            return
        total_pages = self._max_page_index() + 1 if self.total_filtered_rows else 0
        current_page = self.page_index + 1 if self.total_filtered_rows else 0
        self.page_label.configure(
            text=f"Trang {current_page} / {total_pages} ({self.total_filtered_rows} dòng)"
        )

    def _render_current_results(self) -> None:
        self.table.delete(*self.table.get_children())
        for index in sorted(self.results):
            self.update_result_row(index, self.results[index])

    def refresh_run_history(self) -> None:
        if not hasattr(self, "run_tree"):
            return
        query = (
            self.run_search_var.get().strip().lower()
            if hasattr(self, "run_search_var")
            else ""
        )
        selected = self.selected_run_id or self.active_run_id
        store = CrawlResultStore()
        try:
            runs = store.list_runs(limit=100)
        finally:
            store.close()

        self.run_tree.delete(*self.run_tree.get_children())
        for run in runs:
            label = run.name or f"Phiên #{run.id}"
            haystack = f"{label} {run.started_at} {run.status} {run.note}".lower()
            if query and query not in haystack:
                continue
            values = (
                f"{label}\n{run.started_at}",
                f"{run.completed_keywords}/{run.total_keywords}",
                self._run_status_label(run.status),
            )
            iid = str(run.id)
            self.run_tree.insert("", "end", iid=iid, values=values)
            if selected == run.id:
                self.run_tree.selection_set(iid)
                self.run_tree.focus(iid)

    def _remember_selected_run(self, _event=None) -> None:
        selected = self.run_tree.selection()
        if not selected:
            return
        try:
            self.selected_run_id = int(selected[0])
        except ValueError:
            self.selected_run_id = None

    def _selected_table_row_index(self) -> int | None:
        if not hasattr(self, "table"):
            return None
        selected = self.table.selection()
        if not selected:
            return None
        try:
            return int(selected[0])
        except ValueError:
            return None

    def load_selected_run(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showinfo(
                "Đang crawl",
                "Vui lòng dừng hoặc chờ phiên hiện tại xong trước khi tải phiên cũ.",
            )
            return
        run_id = self.selected_run_id
        if run_id is None:
            messagebox.showinfo("Chưa chọn phiên", "Chọn một phiên crawl trước.")
            return
        store = CrawlResultStore()
        try:
            if store.get_run_summary(run_id) is None:
                messagebox.showwarning("Không thấy phiên", "Phiên này không còn trong DB.")
                self.refresh_run_history()
                return
            self._load_run_from_store(store, run_id)
        finally:
            store.close()
        self.refresh_run_history()
        self.log(f"Đã tải phiên crawl #{run_id}.")

    def show_run_overview(self) -> None:
        run_id = self.selected_run_id or self.active_run_id
        if run_id is None:
            messagebox.showinfo("Chưa chọn phiên", "Chọn một phiên crawl trước.")
            return
        selected_row_index = (
            self._selected_table_row_index() if run_id == self.active_run_id else None
        )
        store = CrawlResultStore()
        try:
            summary = store.get_run_summary(run_id)
            if summary is None:
                messagebox.showwarning("Không thấy phiên", "Phiên này không còn trong DB.")
                self.refresh_run_history()
                return
            overview = store.get_run_overview(run_id)
            coverage = store.list_domain_coverage(run_id, limit=20)
            price_spread = (
                store.list_keyword_price_spread(run_id, selected_row_index)
                if selected_row_index is not None
                else []
            )
        finally:
            store.close()

        popup = ctk.CTkToplevel(self)
        popup.title(f"Tổng quan phiên #{run_id}")
        popup.geometry("900x680")
        popup.minsize(760, 560)
        popup.transient(self)
        popup.grid_columnconfigure(0, weight=1)
        popup.grid_rowconfigure(2, weight=1)
        popup.grid_rowconfigure(4, weight=1)

        title = summary.name or f"Phiên #{run_id}"
        ctk.CTkLabel(
            popup,
            text=title,
            font=ctk.CTkFont(size=18, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=18, pady=(16, 6))

        metric_frame = ctk.CTkFrame(popup)
        metric_frame.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 12))
        for col in range(4):
            metric_frame.grid_columnconfigure(col, weight=1)
        metrics = [
            ("Keyword", f"{overview.completed_keywords}/{overview.total_keywords}"),
            ("Có giá", str(overview.priced_results)),
            ("Không thấy", str(overview.not_found_results)),
            ("Chặn/lỗi", str(overview.blocked_error_results)),
            ("Outlier", str(overview.outlier_results)),
            ("Domain", str(overview.domain_count)),
            ("Chế độ", summary.mode or "không rõ"),
            ("Trạng thái", summary.status),
        ]
        for idx, (label, value) in enumerate(metrics):
            card = ctk.CTkFrame(metric_frame)
            card.grid(row=idx // 4, column=idx % 4, sticky="ew", padx=6, pady=6)
            ctk.CTkLabel(card, text=label, text_color="gray60").grid(
                row=0, column=0, sticky="w", padx=10, pady=(8, 0)
            )
            ctk.CTkLabel(card, text=value, font=ctk.CTkFont(size=16, weight="bold")).grid(
                row=1, column=0, sticky="w", padx=10, pady=(0, 8)
            )

        ctk.CTkLabel(
            popup,
            text="Domain coverage",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).grid(row=2, column=0, sticky="nw", padx=18, pady=(0, 0))
        domain_frame = ctk.CTkFrame(popup)
        domain_frame.grid(row=2, column=0, sticky="nsew", padx=18, pady=(26, 12))
        domain_frame.grid_columnconfigure(0, weight=1)
        domain_frame.grid_rowconfigure(0, weight=1)
        domain_tree = ttk.Treeview(
            domain_frame,
            columns=("domain", "priced", "confidence", "blocked", "warning"),
            show="headings",
            height=7,
        )
        domain_tree.grid(row=0, column=0, sticky="nsew")
        for column, label, width in (
            ("domain", "Domain", 240),
            ("priced", "Có giá", 70),
            ("confidence", "Tin cậy TB", 90),
            ("blocked", "Chặn/lỗi", 70),
            ("warning", "Cảnh báo", 70),
        ):
            domain_tree.heading(column, text=label)
            domain_tree.column(column, width=width, anchor="center")
        for item in coverage:
            domain_tree.insert(
                "",
                "end",
                values=(
                    item.domain,
                    item.priced_count,
                    f"{item.avg_confidence:.2f}" if item.avg_confidence else "",
                    item.blocked_error_count,
                    item.warning_count,
                ),
            )
        domain_scroll = ttk.Scrollbar(domain_frame, orient="vertical", command=domain_tree.yview)
        domain_scroll.grid(row=0, column=1, sticky="ns")
        domain_tree.configure(yscrollcommand=domain_scroll.set)

        spread_title = (
            f"Price spread cho dòng {selected_row_index}"
            if selected_row_index is not None
            else "Price spread"
        )
        ctk.CTkLabel(
            popup,
            text=spread_title,
            font=ctk.CTkFont(size=14, weight="bold"),
        ).grid(row=3, column=0, sticky="w", padx=18, pady=(0, 4))
        spread_frame = ctk.CTkFrame(popup)
        spread_frame.grid(row=4, column=0, sticky="nsew", padx=18, pady=(0, 16))
        spread_frame.grid_columnconfigure(0, weight=1)
        spread_frame.grid_rowconfigure(0, weight=1)
        if not price_spread:
            ctk.CTkLabel(
                spread_frame,
                text="Chọn một dòng keyword trong bảng rồi mở Tổng quan để xem spread giá.",
                text_color="gray60",
            ).grid(row=0, column=0, sticky="w", padx=12, pady=12)
            return
        spread_tree = ttk.Treeview(
            spread_frame,
            columns=("domain", "price", "confidence", "warning", "url"),
            show="headings",
            height=7,
        )
        spread_tree.grid(row=0, column=0, sticky="nsew")
        for column, label, width in (
            ("domain", "Domain", 160),
            ("price", "Giá", 110),
            ("confidence", "Tin cậy", 70),
            ("warning", "Cảnh báo", 120),
            ("url", "URL", 360),
        ):
            spread_tree.heading(column, text=label)
            spread_tree.column(column, width=width, anchor="w")
        for item in price_spread:
            spread_tree.insert(
                "",
                "end",
                values=(
                    item.domain,
                    format_vnd(str(item.numeric_price))
                    if item.numeric_price is not None
                    else item.price,
                    f"{item.confidence:.2f}" if item.confidence else "",
                    item.warning,
                    item.url,
                ),
            )
        spread_scroll = ttk.Scrollbar(spread_frame, orient="vertical", command=spread_tree.yview)
        spread_scroll.grid(row=0, column=1, sticky="ns")
        spread_tree.configure(yscrollcommand=spread_scroll.set)

    def rename_selected_run(self) -> None:
        run_id = self.selected_run_id
        if run_id is None:
            messagebox.showinfo("Chưa chọn phiên", "Chọn một phiên crawl trước.")
            return
        name = simpledialog.askstring("Đổi tên phiên", "Tên mới:")
        if name is None:
            return
        store = CrawlResultStore()
        try:
            store.rename_run(run_id, name)
        finally:
            store.close()
        self.refresh_run_history()
        self.log(f"Đã đổi tên phiên #{run_id}.")

    def delete_selected_run(self) -> None:
        run_id = self.selected_run_id
        if run_id is None:
            messagebox.showinfo("Chưa chọn phiên", "Chọn một phiên crawl trước.")
            return
        if not messagebox.askyesno(
            "Xóa phiên crawl",
            f"Ẩn phiên #{run_id} khỏi danh sách? Dữ liệu sẽ được soft-delete trong DB.",
        ):
            return
        store = CrawlResultStore()
        try:
            store.soft_delete_run(run_id)
        finally:
            store.close()
        if self.active_run_id == run_id:
            self.active_run_id = None
            self.results.clear()
            self.table.delete(*self.table.get_children())
        self.selected_run_id = None
        self.refresh_run_history()
        self.log(f"Đã xóa phiên #{run_id} khỏi danh sách.")

    def _save_active_result(self, index: int, result: KeywordResult) -> None:
        if self.active_run_id is None:
            return
        store = CrawlResultStore()
        try:
            store.update_keyword_result(run_id=self.active_run_id, row_index=index, result=result)
        finally:
            store.close()

    def _soft_delete_active_result(self, index: int, result: CrawlResult) -> None:
        if self.active_run_id is None:
            return
        store = CrawlResultStore()
        try:
            store.soft_delete_result(
                run_id=self.active_run_id,
                row_index=index,
                url=result.url,
            )
        finally:
            store.close()

    def _set_active_primary_result(self, index: int, result: CrawlResult) -> None:
        if self.active_run_id is None:
            return
        store = CrawlResultStore()
        try:
            store.set_primary_result(
                run_id=self.active_run_id,
                row_index=index,
                url=result.url,
            )
        finally:
            store.close()

    @staticmethod
    def _run_status_label(status: str) -> str:
        labels = {
            "completed": "Hoàn tất",
            "running": "Đang chạy",
            "error": "Lỗi",
        }
        return labels.get(status, status or "")

    def _append_log_lines(self, messages: list[str]) -> None:
        now = datetime.now().strftime("%H:%M:%S")
        lines = []
        for message in messages:
            logger.info(message)
            lines.append(f"[{now}] {message}")
        self._technical_log_lines.extend(lines)
        if len(self._technical_log_lines) > 500:
            del self._technical_log_lines[: len(self._technical_log_lines) - 500]

    def show_technical_log(self) -> None:
        popup = ctk.CTkToplevel(self)
        popup.title("Log kỹ thuật")
        popup.geometry("900x520")
        popup.minsize(700, 360)
        popup.transient(self)
        popup.grid_columnconfigure(0, weight=1)
        popup.grid_rowconfigure(0, weight=1)
        box = ctk.CTkTextbox(popup, wrap="word")
        box.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        lines = list(self._technical_log_lines)
        if not lines:
            lines = [f"File log: {log_file_path()}"]
        box.insert("end", "\n".join(lines))
        box.see("end")

    def open_logs_folder(self) -> None:
        folder = log_file_path().parent
        try:
            _open_file(str(folder))
            self.add_activity(f"Đã mở thư mục logs: {folder}")
        except Exception as exc:
            logger.exception("Could not open logs folder")
            messagebox.showerror("Không mở được thư mục logs", str(exc))

    def _refresh_resources(self) -> None:
        snapshot = self.resource_monitor.sample()
        self._last_resource_snapshot = snapshot
        self.resource_label.configure(text=f"Hiệu năng: {resource_user_status(snapshot)}")
        self.after(1000, self._refresh_resources)

    def show_performance_details(self) -> None:
        popup = ctk.CTkToplevel(self)
        popup.title("Chi tiết hiệu năng")
        popup.geometry("460x260")
        popup.minsize(420, 220)
        popup.transient(self)
        popup.grid_columnconfigure(0, weight=1)
        popup.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            popup,
            text=resource_user_status(self._last_resource_snapshot),
            font=ctk.CTkFont(size=15, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(14, 6))
        box = ctk.CTkTextbox(popup, wrap="word")
        box.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 14))
        box.insert("end", resource_detail_text(self._last_resource_snapshot))

    def _table_domains_from_input(self, raw_domains: str) -> list[str]:
        if not raw_domains.strip():
            return []
        try:
            return parse_domains(raw_domains, max_domains=self.table_result_count)
        except ValueError:
            return []

    def _configure_table_columns(self, domains: list[str]) -> None:
        self.table_domains = domains[:self.table_result_count]
        labels = self.table_domains or [
            f"Domain {idx}" for idx in range(1, self.table_result_count + 1)
        ]
        columns = ["stt", "keyword", "time"]
        for idx in range(1, self.table_result_count + 1):
            columns.extend([f"web{idx}", f"price{idx}"])

        self.table.configure(columns=columns)
        self.table.heading("stt", text="STT")
        self.table.heading("keyword", text="Từ khóa")
        self.table.heading("time", text="Thời gian")
        self.table.column("stt", width=58, anchor="center", stretch=False)
        self.table.column("keyword", width=180, anchor="w", stretch=False)
        self.table.column("time", width=130, anchor="center", stretch=False)

        for idx in range(1, self.table_result_count + 1):
            label = labels[idx - 1] if idx <= len(labels) else f"Domain {idx}"
            self.table.heading(
                f"web{idx}",
                text=label,
                command=lambda i=idx: self.sort_by(f"domain{i}"),
            )
            self.table.heading(
                f"price{idx}",
                text=f"Giá {label}",
                command=lambda i=idx: self.sort_by(f"price{i}"),
            )
            self.table.column(f"web{idx}", width=300, anchor="w", stretch=True)
            self.table.column(f"price{idx}", width=130, anchor="center", stretch=False)
        self._autosize_table_columns()

    def remember_table_cell(self, event) -> None:
        row_id = self.table.identify_row(event.y)
        column_id = self.table.identify_column(event.x)
        if row_id and column_id:
            self._active_table_cell = (row_id, column_id)

    def open_link_from_table(self, event) -> str:
        row_id = self.table.identify_row(event.y)
        column_id = self.table.identify_column(event.x)
        url = self._url_for_table_cell(row_id, column_id)
        if url:
            webbrowser.open(url)
            self.log(f"Đã mở link: {url}")
        return "break"

    def edit_selected_table_cell(self, event=None) -> str:
        row_id = ""
        column_id = ""
        if event is not None and getattr(event, "x", None) is not None:
            row_id = self.table.identify_row(event.y)
            column_id = self.table.identify_column(event.x)
        if not row_id or not column_id:
            selected = self.table.selection()
            if selected:
                row_id = selected[0]
                column_id = self._active_table_cell[1] if self._active_table_cell else "#2"
        if not row_id or not column_id or column_id == "#1":
            return "break"
        self._edit_treeview_cell(
            self.table,
            row_id,
            column_id,
            on_save=lambda value: self._apply_table_cell_edit(row_id, column_id, value),
        )
        return "break"

    def clear_selected_table_cell(self, _event=None) -> str:
        if not self._active_table_cell:
            return "break"
        row_id, column_id = self._active_table_cell
        self._apply_table_cell_edit(row_id, column_id, "")
        return "break"

    def _url_for_table_cell(self, row_id: str, column_id: str) -> str:
        if not row_id:
            return ""
        try:
            index = int(row_id)
        except ValueError:
            return ""
        result = self.results.get(index)
        if result is None:
            return ""
        slot = _domain_slot_index_from_column(column_id, self.table_result_count)
        if slot is None:
            return ""
        summaries = summarize_keyword_result(
            result,
            domains=self.table_domains or None,
            max_domains=self.table_result_count,
        )
        if slot >= len(summaries) or summaries[slot].primary is None:
            return ""
        url = summaries[slot].primary.url
        if not url.startswith(("http://", "https://")):
            return ""
        return url

    def _apply_table_cell_edit(self, row_id: str, column_id: str, value: str) -> None:
        try:
            index = int(row_id)
            one_based = int(column_id[1:])
        except ValueError:
            return
        result = self.results.get(index)
        if result is None:
            return
        if one_based == 2:
            result.keyword = value
            self.update_result_row(index, result)
            return
        if one_based == 3:
            result.completed_at = value
            self.update_result_row(index, result)
            return
        slot = _domain_slot_index_from_column(column_id, self.table_result_count)
        if slot is None:
            return
        target = self._primary_or_manual_result(result, slot)
        if _is_price_column(column_id):
            target.price = value
            target.status = STATUS_OK if value else target.status
        else:
            target.url = value
        target.evidence = target.evidence or "manual_ui_edit"
        target.warning = target.warning or "manual_edit"
        target.confidence = max(target.confidence, 1.0)
        self.update_result_row(index, result)

    def _primary_or_manual_result(self, result: KeywordResult, slot: int) -> CrawlResult:
        summaries = summarize_keyword_result(
            result,
            domains=self.table_domains or None,
            max_domains=self.table_result_count,
        )
        if slot < len(summaries) and summaries[slot].primary is not None:
            return summaries[slot].primary
        if self.table_domains and slot < len(self.table_domains):
            url = f"https://{self.table_domains[slot]}"
        else:
            url = f"https://manual-{slot + 1}.local"
        manual = CrawlResult(
            url=url,
            price="",
            status=STATUS_OK,
            evidence="manual_ui_edit",
            confidence=1.0,
            warning="manual_edit",
        )
        result.results.append(manual)
        return manual

    def _promote_result(self, index: int, selected: CrawlResult) -> None:
        result = self.results.get(index)
        if result is None:
            return
        selected_domain = result_domain(selected)
        selected.confidence = max(selected.confidence, 1.0)
        selected.warning = selected.warning or "manual_selected"
        self._set_active_primary_result(index, selected)
        new_results: list[CrawlResult] = []
        inserted = False
        for item in result.results:
            if result_domain(item) == selected_domain:
                if not inserted:
                    new_results.append(selected)
                    inserted = True
                if item is not selected:
                    new_results.append(item)
            else:
                new_results.append(item)
        result.results = new_results
        self.update_result_row(index, result)

    def _edit_treeview_cell(
        self,
        tree: ttk.Treeview,
        row_id: str,
        column_id: str,
        *,
        on_save,
    ) -> None:
        bbox = tree.bbox(row_id, column_id)
        if not bbox:
            return
        x, y, width, height = bbox
        current = tree.set(row_id, column_id)
        editor = ttk.Entry(tree)
        editor.insert(0, current)
        editor.select_range(0, "end")
        editor.place(x=x, y=y, width=width, height=height)
        editor.focus_set()
        closed = False

        def _commit(_event=None) -> None:
            nonlocal closed
            if closed:
                return
            closed = True
            on_save(editor.get().strip())
            editor.destroy()

        def _cancel(_event=None) -> None:
            nonlocal closed
            if closed:
                return
            closed = True
            editor.destroy()

        editor.bind("<Return>", _commit)
        editor.bind("<Escape>", _cancel)
        editor.bind("<FocusOut>", _commit)

    def _open_tree_row_url(self, tree: ttk.Treeview, event) -> None:
        row_id = tree.identify_row(event.y)
        if not row_id:
            return
        values = list(tree.item(row_id, "values"))
        url = next(
            (
                str(value)
                for value in values
                if str(value).startswith(("http://", "https://"))
            ),
            "",
        )
        if url:
            webbrowser.open(url)
            self.log(f"Đã mở link: {url}")

    def _autosize_table_columns(self) -> None:
        self._autosize_tree_columns(self.table, max_width=520)

    def _autosize_tree_columns(self, tree: ttk.Treeview, *, max_width: int = 620) -> None:
        font = tkfont.nametofont("TkDefaultFont")
        for col in tree["columns"]:
            header = str(tree.heading(col)["text"])
            width = font.measure(header) + 28
            for row_id in tree.get_children():
                width = max(width, font.measure(str(tree.set(row_id, col))) + 28)
            tree.column(col, width=max(56, min(max_width, width)))

    @staticmethod
    def _format_elapsed(seconds: float | None) -> str:
        if seconds is None:
            return ""
        if seconds < 60:
            return f"{seconds:.1f}s"
        minutes = int(seconds // 60)
        remainder = seconds - minutes * 60
        return f"{minutes}m {remainder:.0f}s"


def main() -> None:
    mp.freeze_support()
    log_path = setup_logging()
    logger.info("Application starting. log_path=%s", log_path)
    configure_playwright_browser_path()
    try:
        app = PriceCrawlerApp()
        app.mainloop()
    except Exception:
        logger.exception("Unhandled application error")
        raise

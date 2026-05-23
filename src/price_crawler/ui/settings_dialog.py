from __future__ import annotations

from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from price_crawler.core.config import (
    DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
    DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
    DEFAULT_OPEN_SEARCH_TARGET_RESULTS,
    DEFAULT_OUTLIER_HIGH_RATIO,
    DEFAULT_OUTLIER_LOW_RATIO,
)
from price_crawler.output.results_store import CrawlResultStore
from price_crawler.ui.helpers import (
    AUTO_OPEN_EXPORT_SETTING,
    CRAWL_MODE_NOTES,
    CRAWL_MODE_VALUES,
    CRAWL_SPEED_PRESETS,
    DEFAULT_CRAWL_MODE,
    DEFAULT_CRAWL_SPEED,
    DEFAULT_RESULT_FILTER_MODE,
    EXPORT_FOLDER_SETTING,
    KEYWORD_CONCURRENCY_AUTO_LABEL,
    KEYWORD_CONCURRENCY_VALUES,
    MAX_TABLE_RESULT_COUNT,
    RESULT_FILTER_MODE_NOTES,
    RESULT_FILTER_MODE_VALUES,
    _crawl_mode_label,
    _crawl_mode_setting_from_label,
    _default_export_folder,
    _keyword_concurrency_label,
    _keyword_concurrency_setting_from_label,
    _result_filter_mode_label,
    _result_filter_mode_setting_from_label,
)


def show_settings_dialog(self) -> None:
    popup = ctk.CTkToplevel(self)
    popup.title("Cài đặt")
    popup.geometry("700x900")
    popup.minsize(640, 860)
    popup.transient(self)
    popup.grab_set()
    popup.grid_columnconfigure(1, weight=1)

    store = CrawlResultStore()
    saved = store.load_all_settings()
    store.close()

    from price_crawler.domain.knowledge import DomainKnowledgeRepository

    repo = DomainKnowledgeRepository()
    try:
        blocked_domains = repo.get_blocked_domains()
    except Exception:
        blocked_domains = []
    finally:
        repo.close()
    current_blocked = "\n".join(blocked_domains)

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
    current_crawl_mode = _crawl_mode_label(saved.get("crawl_mode", "balanced"))
    current_result_filter_mode = _result_filter_mode_label(
        saved.get("result_filter_mode", "top_pages")
    )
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
        text="Cài đặt dò giá",
        font=ctk.CTkFont(size=16, weight="bold"),
    ).grid(row=0, column=0, columnspan=2, sticky="w", padx=20, pady=(18, 4))
    ctk.CTkLabel(
        popup,
        text="Các mục này chỉ áp dụng cho lần chạy tiếp theo.",
        text_color="gray60",
        justify="left",
    ).grid(row=1, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 12))

    ctk.CTkLabel(popup, text="Số website muốn lấy cho mỗi từ khóa:").grid(
        row=2, column=0, sticky="w", padx=20, pady=6
    )
    target_var = ctk.StringVar(value=current_target)
    ctk.CTkEntry(popup, textvariable=target_var, width=120).grid(
        row=2, column=1, sticky="w", padx=20, pady=6
    )

    ctk.CTkLabel(popup, text="Số trang thử tối đa cho mỗi từ khóa:").grid(
        row=3, column=0, sticky="w", padx=20, pady=6
    )
    limit_var = ctk.StringVar(value=current_limit)
    ctk.CTkEntry(popup, textvariable=limit_var, width=120).grid(
        row=3, column=1, sticky="w", padx=20, pady=6
    )

    ctk.CTkLabel(popup, text="Tốc độ chạy:").grid(row=4, column=0, sticky="w", padx=20, pady=6)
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

    ctk.CTkLabel(popup, text="Kiểu dò giá:").grid(
        row=6, column=0, sticky="w", padx=20, pady=6
    )
    crawl_mode_var = ctk.StringVar(value=current_crawl_mode)
    ctk.CTkOptionMenu(
        popup,
        variable=crawl_mode_var,
        values=CRAWL_MODE_VALUES,
        width=260,
    ).grid(row=6, column=1, sticky="w", padx=20, pady=6)

    crawl_mode_note = ctk.CTkLabel(
        popup,
        text=CRAWL_MODE_NOTES[current_crawl_mode],
        text_color="gray60",
        font=ctk.CTkFont(size=11),
        justify="left",
        wraplength=560,
    )
    crawl_mode_note.grid(row=7, column=0, columnspan=2, sticky="w", padx=20)

    def _refresh_crawl_mode_note(*_args: object) -> None:
        crawl_mode_note.configure(text=CRAWL_MODE_NOTES[crawl_mode_var.get()])

    crawl_mode_var.trace_add("write", _refresh_crawl_mode_note)

    ctk.CTkLabel(popup, text="Cách chọn kết quả:").grid(
        row=8, column=0, sticky="w", padx=20, pady=6
    )
    result_filter_mode_var = ctk.StringVar(value=current_result_filter_mode)
    ctk.CTkOptionMenu(
        popup,
        variable=result_filter_mode_var,
        values=RESULT_FILTER_MODE_VALUES,
        width=260,
    ).grid(row=8, column=1, sticky="w", padx=20, pady=6)

    result_filter_mode_note = ctk.CTkLabel(
        popup,
        text=RESULT_FILTER_MODE_NOTES[current_result_filter_mode],
        text_color="gray60",
        font=ctk.CTkFont(size=11),
        justify="left",
        wraplength=560,
    )
    result_filter_mode_note.grid(row=9, column=0, columnspan=2, sticky="w", padx=20)

    def _refresh_result_filter_mode_note(*_args: object) -> None:
        result_filter_mode_note.configure(
            text=RESULT_FILTER_MODE_NOTES[result_filter_mode_var.get()]
        )

    result_filter_mode_var.trace_add("write", _refresh_result_filter_mode_note)

    ctk.CTkLabel(popup, text="Số từ khóa chạy cùng lúc:").grid(
        row=10, column=0, sticky="w", padx=20, pady=6
    )
    keyword_concurrency_var = ctk.StringVar(value=current_keyword_concurrency)
    ctk.CTkOptionMenu(
        popup,
        variable=keyword_concurrency_var,
        values=KEYWORD_CONCURRENCY_VALUES,
        width=160,
    ).grid(row=10, column=1, sticky="w", padx=20, pady=6)
    ctk.CTkLabel(
        popup,
        text=(
            "Tự động là lựa chọn khuyến nghị. Chỉ tăng số này khi máy khỏe và mạng ổn.\n"
            "Chạy quá nhiều từ khóa cùng lúc có thể khiến website yêu cầu xác minh."
        ),
        text_color="gray60",
        font=ctk.CTkFont(size=11),
        justify="left",
    ).grid(row=11, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 6))

    ctk.CTkLabel(popup, text="Bỏ giá quá thấp so với mặt bằng:").grid(
        row=12, column=0, sticky="w", padx=20, pady=6
    )
    low_var = ctk.StringVar(value=current_low)
    ctk.CTkEntry(popup, textvariable=low_var, width=120).grid(
        row=12, column=1, sticky="w", padx=20, pady=6
    )
    ctk.CTkLabel(
        popup,
        text="Ví dụ: 0.55 nghĩa là giá thấp hơn khoảng một nửa sẽ bị xem là bất thường.",
        text_color="gray60",
        font=ctk.CTkFont(size=11),
    ).grid(row=13, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 4))

    ctk.CTkLabel(popup, text="Bỏ giá quá cao so với mặt bằng:").grid(
        row=14, column=0, sticky="w", padx=20, pady=6
    )
    high_var = ctk.StringVar(value=current_high)
    ctk.CTkEntry(popup, textvariable=high_var, width=120).grid(
        row=14, column=1, sticky="w", padx=20, pady=6
    )
    ctk.CTkLabel(
        popup,
        text="Ví dụ: 1.75 nghĩa là giá cao hơn nhiều so với các website khác.",
        text_color="gray60",
        font=ctk.CTkFont(size=11),
    ).grid(row=15, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 12))

    ctk.CTkLabel(popup, text="Thư mục lưu file Excel:").grid(
        row=16, column=0, sticky="w", padx=20, pady=6
    )
    export_folder_var = ctk.StringVar(value=current_export_folder)
    export_row = ctk.CTkFrame(popup, fg_color="transparent")
    export_row.grid(row=16, column=1, sticky="ew", padx=20, pady=6)
    export_row.grid_columnconfigure(0, weight=1)
    ctk.CTkEntry(export_row, textvariable=export_folder_var).grid(row=0, column=0, sticky="ew")

    def _choose_export_folder() -> None:
        selected = filedialog.askdirectory(
            title="Chọn thư mục lưu Excel",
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
    ).grid(row=17, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 6))

    ctk.CTkLabel(
        popup,
        text="Danh sách chặn tên miền (mỗi dòng một tên miền):",
    ).grid(row=18, column=0, columnspan=2, sticky="w", padx=20, pady=(6, 2))

    blocked_textbox = ctk.CTkTextbox(popup, height=80)
    blocked_textbox.grid(row=19, column=0, columnspan=2, sticky="ew", padx=20, pady=(2, 12))
    blocked_textbox.insert("1.0", current_blocked)

    btn_frame = ctk.CTkFrame(popup, fg_color="transparent")
    btn_frame.grid(row=20, column=0, columnspan=2, sticky="ew", padx=20, pady=(8, 18))
    btn_frame.grid_columnconfigure(0, weight=1)

    def _save() -> None:
        try:
            target_val = int(target_var.get())
            limit_val = int(limit_var.get())
            low_val = float(low_var.get())
            high_val = float(high_var.get())
        except ValueError:
            messagebox.showerror("Lỗi", "Vui lòng nhập số hợp lệ.", parent=popup)
            return
        if not (1 <= target_val <= MAX_TABLE_RESULT_COUNT):
            messagebox.showerror(
                "Lỗi",
                f"Số website muốn lấy phải từ 1 đến {MAX_TABLE_RESULT_COUNT}.",
                parent=popup,
            )
            return
        if not (target_val <= limit_val <= 50):
            messagebox.showerror(
                "Lỗi",
                "Số trang thử phải lớn hơn hoặc bằng số website muốn lấy và không quá 50.",
                parent=popup,
            )
            return
        if not (0.1 <= low_val <= 0.99):
            messagebox.showerror("Lỗi", "Mốc giá thấp phải từ 0.1 đến 0.99.", parent=popup)
            return
        if high_val < 1.01:
            messagebox.showerror("Lỗi", "Mốc giá cao phải từ 1.01 trở lên.", parent=popup)
            return

        s = CrawlResultStore()
        s.save_setting("open_search_target_results", str(target_val))
        s.save_setting("open_search_candidate_limit", str(limit_val))
        s.save_setting("crawl_speed", speed_var.get())
        crawl_mode_setting = _crawl_mode_setting_from_label(crawl_mode_var.get())
        s.save_setting("crawl_mode", crawl_mode_setting)
        result_filter_mode_setting = _result_filter_mode_setting_from_label(
            result_filter_mode_var.get()
        )
        s.save_setting("result_filter_mode", result_filter_mode_setting)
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

        # Save blocked domains
        from price_crawler.core.input_parser import normalize_domain

        new_blocked_raw = blocked_textbox.get("1.0", "end-1c")
        new_blocked = []
        for line in new_blocked_raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                new_blocked.append(normalize_domain(line))
            except ValueError:
                # Fallback to generic cleaning
                cleaned = (
                    line.lower()
                    .removeprefix("http://")
                    .removeprefix("https://")
                    .removeprefix("www.")
                    .split("/")[0]
                    .split(":")[0]
                    .strip()
                )
                if cleaned:
                    new_blocked.append(cleaned)

        from price_crawler.domain.knowledge import DomainKnowledgeRepository

        repo = DomainKnowledgeRepository()
        try:
            conn = repo._get_conn()
            conn.execute("DELETE FROM blocked_domains")
            for d in new_blocked:
                repo.add_blocked_domain(d, "User blocked")
        except Exception:
            import logging

            logging.getLogger(__name__).exception("Failed to save blocked domains")
        finally:
            repo.close()

        self.open_search_result_count = target_val
        self._configure_table_columns(self.table_domains)
        for index in sorted(self.results):
            self.update_result_row(index, self.results[index])
        self.log(
            "Đã lưu cài đặt: "
            f"target_results={target_val}, candidate_limit={limit_val}, "
            f"speed={speed_var.get()}, "
            f"crawl_mode={crawl_mode_setting}, "
            f"result_filter_mode={result_filter_mode_setting}, "
            f"keyword_concurrency={keyword_concurrency_setting}, "
            f"outlier_low={low_val}, outlier_high={high_val}"
        )
        popup.destroy()

    def _reset() -> None:
        target_var.set(str(DEFAULT_OPEN_SEARCH_TARGET_RESULTS))
        limit_var.set(str(DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT))
        speed_var.set(DEFAULT_CRAWL_SPEED)
        crawl_mode_var.set(DEFAULT_CRAWL_MODE)
        result_filter_mode_var.set(DEFAULT_RESULT_FILTER_MODE)
        keyword_concurrency_var.set(KEYWORD_CONCURRENCY_AUTO_LABEL)
        low_var.set(str(DEFAULT_OUTLIER_LOW_RATIO))
        high_var.set(str(DEFAULT_OUTLIER_HIGH_RATIO))
        export_folder_var.set(str(Path.cwd() / "output"))
        auto_open_var.set(False)
        blocked_textbox.delete("1.0", "end")

    ctk.CTkButton(
        btn_frame,
        text="Mặc định",
        width=100,
        fg_color="#666666",
        hover_color="#555555",
        command=_reset,
    ).grid(row=0, column=0, sticky="w")
    ctk.CTkButton(btn_frame, text="Lưu", width=100, command=_save).grid(
        row=0, column=1, padx=(8, 0)
    )
    ctk.CTkButton(
        btn_frame,
        text="Hủy",
        width=80,
        fg_color="#666666",
        hover_color="#555555",
        command=popup.destroy,
    ).grid(row=0, column=2, padx=(8, 0))

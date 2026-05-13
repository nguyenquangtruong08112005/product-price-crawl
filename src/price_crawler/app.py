from __future__ import annotations

import asyncio
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from price_crawler.config import _parse_keys, load_config
from price_crawler.crawl_service import run_crawl_job
from price_crawler.logging_config import log_file_path, logs_dir, setup_logging
from price_crawler.paths import configure_playwright_browser_path

logger = logging.getLogger(__name__)


class PriceCrawlerApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Product Price Crawler")
        self.geometry("1120x760")
        self.minsize(980, 680)

        self.stop_requested = False
        self.worker: threading.Thread | None = None

        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")

        self.grid_columnconfigure(0, weight=2)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        title = ctk.CTkLabel(
            self,
            text="Tool Cào Giá Sản Phẩm",
            font=ctk.CTkFont(size=24, weight="bold"),
        )
        title.grid(row=0, column=0, columnspan=2, sticky="w", padx=20, pady=(18, 10))

        self.keyword_box = ctk.CTkTextbox(self, wrap="word")
        self.keyword_box.grid(row=1, column=0, sticky="nsew", padx=(20, 10), pady=10)
        self.keyword_box.insert("1.0", "Máy in Canon G3020\nMáy in HP M211D")

        # ── Right sidebar ──────────────────────────────────────────
        side = ctk.CTkFrame(self)
        side.grid(row=1, column=1, sticky="nsew", padx=(10, 20), pady=10)
        side.grid_columnconfigure(0, weight=1)

        row_idx = 0

        ctk.CTkLabel(side, text="Domain (optional, mỗi dòng 1)").grid(
            row=row_idx, column=0, sticky="w", padx=14, pady=(14, 6)
        )
        row_idx += 1
        self.domain_box = ctk.CTkTextbox(side, height=100, wrap="word")
        self.domain_box.grid(row=row_idx, column=0, sticky="ew", padx=14, pady=(0, 12))
        row_idx += 1

        # Google API Key
        ctk.CTkLabel(side, text="Google API Key").grid(
            row=row_idx, column=0, sticky="w", padx=14
        )
        row_idx += 1
        self.api_key_entry = ctk.CTkEntry(side, show="*")
        self.api_key_entry.grid(row=row_idx, column=0, sticky="ew", padx=14, pady=(4, 8))
        row_idx += 1

        # Google CSE CX
        ctk.CTkLabel(side, text="Google CSE CX").grid(
            row=row_idx, column=0, sticky="w", padx=14
        )
        row_idx += 1
        self.cx_entry = ctk.CTkEntry(side)
        self.cx_entry.grid(row=row_idx, column=0, sticky="ew", padx=14, pady=(4, 8))
        row_idx += 1

        # Tavily API Keys (multi-key)
        ctk.CTkLabel(side, text="Tavily API Keys (mỗi dòng 1 key)").grid(
            row=row_idx, column=0, sticky="w", padx=14
        )
        row_idx += 1
        self.tavily_box = ctk.CTkTextbox(side, height=80, wrap="word")
        self.tavily_box.grid(row=row_idx, column=0, sticky="ew", padx=14, pady=(4, 8))
        row_idx += 1

        # Output path
        self.output_path = ctk.StringVar(value=str(Path.cwd() / "output" / "prices.xlsx"))
        ctk.CTkLabel(side, text="File Excel output").grid(
            row=row_idx, column=0, sticky="w", padx=14
        )
        row_idx += 1
        output_row = ctk.CTkFrame(side, fg_color="transparent")
        output_row.grid(row=row_idx, column=0, sticky="ew", padx=14, pady=(4, 12))
        output_row.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(output_row, textvariable=self.output_path).grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(output_row, text="Chọn", width=72, command=self.choose_output).grid(
            row=0, column=1, padx=(8, 0)
        )
        row_idx += 1

        # Buttons
        self.run_button = ctk.CTkButton(side, text="Run", command=self.start_job)
        self.run_button.grid(row=row_idx, column=0, sticky="ew", padx=14, pady=(8, 8))
        row_idx += 1
        self.stop_button = ctk.CTkButton(
            side,
            text="Stop",
            command=self.request_stop,
            state="disabled",
        )
        self.stop_button.grid(row=row_idx, column=0, sticky="ew", padx=14, pady=(0, 8))
        row_idx += 1

        self.open_log_button = ctk.CTkButton(side, text="Open log folder", command=self.open_logs)
        self.open_log_button.grid(row=row_idx, column=0, sticky="ew", padx=14, pady=(0, 12))
        row_idx += 1

        # ── Log box ────────────────────────────────────────────────
        self.log_box = ctk.CTkTextbox(self, height=180, wrap="word")
        self.log_box.grid(row=2, column=0, columnspan=2, sticky="nsew", padx=20, pady=(0, 20))
        self.log(f"Log file: {log_file_path()}")
        self.log("Sẵn sàng. Nhập keyword, domain optional, rồi bấm Run.")

    def choose_output(self) -> None:
        selected = filedialog.asksaveasfilename(
            title="Chọn file Excel",
            defaultextension=".xlsx",
            filetypes=[("Excel workbook", "*.xlsx")],
        )
        if selected:
            self.output_path.set(selected)

    def start_job(self) -> None:
        if self.worker and self.worker.is_alive():
            return

        keywords = self.keyword_box.get("1.0", "end").strip()
        domains = self.domain_box.get("1.0", "end").strip()
        if not keywords:
            messagebox.showwarning("Thiếu keyword", "Vui lòng nhập ít nhất 1 keyword.")
            return

        self.stop_requested = False
        self.run_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.log("Bắt đầu xử lý.")

        self.worker = threading.Thread(
            target=self._run_async_job,
            args=(keywords, domains, self.output_path.get()),
            daemon=True,
        )
        self.worker.start()

    def request_stop(self) -> None:
        self.stop_requested = True
        self.log("Đang yêu cầu dừng sau keyword hiện tại.")

    def open_logs(self) -> None:
        path = logs_dir()
        path.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(path)  # type: ignore[attr-defined] # nosec B606
            else:
                messagebox.showinfo("Log folder", str(path))
        except Exception as exc:
            logger.exception("Failed to open logs folder")
            messagebox.showerror("Cannot open log folder", str(exc))

    def _run_async_job(self, keywords: str, domains: str, output_path: str) -> None:
        try:
            logger.info("Starting crawl job. output_path=%s", output_path)

            # Parse Tavily keys from the UI textbox
            tavily_raw = self.tavily_box.get("1.0", "end").strip()
            tavily_keys = _parse_keys(tavily_raw) if tavily_raw else []

            config = load_config(
                google_api_key=self.api_key_entry.get().strip() or None,
                google_cse_cx=self.cx_entry.get().strip() or None,
                tavily_api_keys=tavily_keys,
            )
            asyncio.run(
                run_crawl_job(
                    raw_keywords=keywords,
                    raw_domains=domains,
                    output_path=output_path,
                    config=config,
                    progress=self.threadsafe_log,
                    should_stop=lambda: self.stop_requested,
                )
            )
            self.threadsafe_log(f"Hoàn tất. File: {output_path}")
        except Exception as exc:
            self.threadsafe_log(f"Lỗi job: {exc}")
            logger.exception("Crawl job failed")
        finally:
            self.after(0, self._job_finished)

    def _job_finished(self) -> None:
        self.run_button.configure(state="normal")
        self.stop_button.configure(state="disabled")

    def threadsafe_log(self, message: str) -> None:
        self.after(0, lambda: self.log(message))

    def log(self, message: str) -> None:
        logger.info(message)
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_box.insert("end", f"[{timestamp}] {message}\n")
        self.log_box.see("end")


def main() -> None:
    log_path = setup_logging()
    logger.info("Application starting. log_path=%s", log_path)
    configure_playwright_browser_path()
    try:
        app = PriceCrawlerApp()
        app.mainloop()
    except Exception:
        logger.exception("Unhandled application error")
        raise

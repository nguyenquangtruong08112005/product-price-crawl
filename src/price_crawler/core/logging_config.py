from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def runtime_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def logs_dir() -> Path:
    return runtime_base_dir() / "logs"


def log_file_path() -> Path:
    return logs_dir() / "app.log"


def setup_logging() -> Path:
    logs_dir().mkdir(parents=True, exist_ok=True)
    path = log_file_path()
    root_logger = logging.getLogger()

    if any(getattr(handler, "_price_crawler_handler", False) for handler in root_logger.handlers):
        return path

    root_logger.setLevel(logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        path,
        maxBytes=2_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler._price_crawler_handler = True  # type: ignore[attr-defined]
    root_logger.addHandler(file_handler)

    if not getattr(sys, "frozen", False):
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        stream_handler._price_crawler_handler = True  # type: ignore[attr-defined]
        root_logger.addHandler(stream_handler)

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    return path

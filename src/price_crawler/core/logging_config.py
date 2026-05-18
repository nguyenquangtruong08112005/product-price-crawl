from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from price_crawler.core.constants import (
    LOG_BACKUP_COUNT,
    LOG_DATE_FORMAT,
    LOG_FORMAT,
    LOG_MAX_BYTES,
)


def runtime_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    source_root = Path(__file__).resolve().parents[2]
    if source_root.name == "src":
        return source_root.parent
    return source_root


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
    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)

    file_handler = RotatingFileHandler(
        path,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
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

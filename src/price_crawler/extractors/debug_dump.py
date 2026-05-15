"""Debug HTML dump — saves raw HTML of failed/blocked pages for analysis."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# Where debug HTML files are saved (relative to project root).
_DEBUG_DIR = Path("debug") / "html"


def _safe_filename(url: str, suffix: str = "") -> str:
    """Build a filesystem-safe filename from a URL."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "unknown").replace("www.", "")
        path = parsed.path.strip("/").replace("/", "_")[:60]
    except Exception:
        host = "unknown"
        path = "page"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tag = f"_{suffix}" if suffix else ""
    name = re.sub(r"[^\w\-.]", "_", f"{host}_{path}")
    return f"{name}{tag}_{timestamp}.html"


def dump_html(url: str, html: str, *, reason: str = "no_price") -> Path:
    """Save HTML to debug folder and return the file path.

    Args:
        url: The URL the HTML was fetched from.
        html: The raw HTML content.
        reason: Tag for the dump — 'blocked', 'no_price', 'error'.

    Returns:
        Path to the saved file.
    """
    _DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    filename = _safe_filename(url, reason)
    filepath = _DEBUG_DIR / filename
    filepath.write_text(html, encoding="utf-8")
    logger.info("Debug HTML saved: %s (reason=%s, url=%s)", filepath, reason, url)
    return filepath

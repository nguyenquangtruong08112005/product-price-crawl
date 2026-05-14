"""Persistent cache for verified domain search routes and product URL patterns.

Stores a JSON mapping  domain → {search_route, product_pattern, verified_at}
so we don't have to rediscover working routes on every run.

File location: ``<app_data>/route_cache.json`` (next to the .env file).
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Default location: next to the running script / working dir
_DEFAULT_PATH = Path(os.getenv("ROUTE_CACHE_PATH", "route_cache.json"))

# How long before a cached route is considered stale (30 days)
_STALE_SECONDS = 30 * 24 * 3600


@dataclass(slots=True)
class RouteEntry:
    """A single cached route for a domain."""

    # The search URL template, e.g. "https://phongvu.vn/tim-kiem?q={q}"
    search_route: str | None = None

    # Product URL pattern (for future use), e.g. "/san-pham/{slug}"
    product_pattern: str | None = None

    # Unix timestamp of last successful verification
    verified_at: float = field(default_factory=time.time)

    @property
    def is_stale(self) -> bool:
        return (time.time() - self.verified_at) > _STALE_SECONDS


class RouteCache:
    """Thread-safe JSON-backed cache for domain search routes."""

    def __init__(self, path: Path | str | None = None) -> None:
        self._path = Path(path) if path else _DEFAULT_PATH
        self._data: dict[str, RouteEntry] = {}
        self._load()

    def _load(self) -> None:
        """Load cache from disk."""
        if not self._path.exists():
            logger.info("RouteCache: no cache file at %s — starting empty", self._path)
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            for domain, entry in raw.items():
                self._data[domain] = RouteEntry(
                    search_route=entry.get("search_route"),
                    product_pattern=entry.get("product_pattern"),
                    verified_at=entry.get("verified_at", 0),
                )
            logger.info("RouteCache: loaded %d entries from %s", len(self._data), self._path)
        except Exception:
            logger.exception("RouteCache: failed to load %s", self._path)

    def _save(self) -> None:
        """Persist cache to disk."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            serialisable = {
                domain: asdict(entry) for domain, entry in self._data.items()
            }
            self._path.write_text(
                json.dumps(serialisable, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            logger.exception("RouteCache: failed to save to %s", self._path)

    def get(self, domain: str) -> RouteEntry | None:
        """Return the cached entry for *domain*, or None."""
        entry = self._data.get(domain)
        if entry and entry.is_stale:
            logger.info("RouteCache: stale entry for %s — ignoring", domain)
            return None
        return entry

    def put(
        self,
        domain: str,
        *,
        search_route: str | None = None,
        product_pattern: str | None = None,
    ) -> None:
        """Store or update a verified route for *domain*."""
        existing = self._data.get(domain) or RouteEntry()
        if search_route:
            existing.search_route = search_route
        if product_pattern:
            existing.product_pattern = product_pattern
        existing.verified_at = time.time()
        self._data[domain] = existing
        self._save()
        logger.info(
            "RouteCache: saved route for %s — search=%s product=%s",
            domain, search_route, product_pattern,
        )

    def has(self, domain: str) -> bool:
        """Return True if a non-stale entry exists."""
        return self.get(domain) is not None

    def all_domains(self) -> list[str]:
        """Return all cached domains."""
        return list(self._data.keys())

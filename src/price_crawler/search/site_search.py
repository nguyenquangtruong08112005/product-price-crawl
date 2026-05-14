"""Direct site search — uses cached/verified search routes only.

If a domain has a verified search route (from route_cache.json),
build the search URL.  Otherwise, returns [] so the caller falls
through to Google ``site:domain`` via the provider chain.

**No more guessing routes** — the generic ``/search?q=`` fallback
has been removed.
"""

from __future__ import annotations

import logging
from urllib.parse import quote_plus

from price_crawler.input_parser import normalize_domain
from price_crawler.search.base import SearchProvider
from price_crawler.search.route_cache import RouteCache

logger = logging.getLogger(__name__)

# Built-in known search patterns for popular VN e-commerce sites.
# These are pre-verified and seeded into the cache on first run.
_BUILTIN_PATTERNS: dict[str, str] = {
    "phongvu.vn": "https://phongvu.vn/tim-kiem?q={q}",
    "cellphones.com.vn": "https://cellphones.com.vn/catalogsearch/result/?q={q}",
    "nguyenkim.com": "https://www.nguyenkim.com/tim-kiem?key={q}",
    "hanoicomputer.vn": "https://www.hanoicomputer.vn/tim-kiem?q={q}",
    "gearvn.com": "https://gearvn.com/search?q={q}",
    "anphatpc.com.vn": "https://www.anphatpc.com.vn/tim-kiem.html?q={q}",
    "memoryzone.com.vn": "https://memoryzone.com.vn/search?q={q}",
    "phucanh.vn": "https://www.phucanh.vn/search?q={q}",
}


class SiteSearchProvider(SearchProvider):
    """Return a direct search-result URL on a given domain.

    Only works when (a) a *domain* is supplied AND (b) we have a
    verified search route for that domain — either from the built-in
    list or from ``route_cache.json``.

    If no route is known, returns ``[]`` so the caller falls through
    to Google ``site:domain`` via the provider chain.
    """

    def __init__(self, cache: RouteCache | None = None) -> None:
        self._cache = cache or RouteCache()
        self._seed_builtins()

    def _seed_builtins(self) -> None:
        """Seed built-in patterns into the cache if not already there."""
        for domain, pattern in _BUILTIN_PATTERNS.items():
            if not self._cache.has(domain):
                self._cache.put(domain, search_route=pattern)

    @property
    def name(self) -> str:
        return "Direct Site Search"

    def is_available(self) -> bool:
        return True  # always available — no external dependency

    async def search(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        if not domain:
            return []  # only works with an explicit domain

        try:
            norm = normalize_domain(domain)
        except ValueError:
            return []

        # Look up verified route from cache
        entry = self._cache.get(norm)
        if not entry or not entry.search_route:
            logger.info(
                "SiteSearch: no verified route for %s → skip to Google site:domain",
                norm,
            )
            return []

        encoded_keyword = quote_plus(keyword)
        url = entry.search_route.replace("{q}", encoded_keyword)
        logger.info("SiteSearch: cached route → %s", url)
        return [url]


def known_domains(cache: RouteCache | None = None) -> list[str]:
    """Return the list of domains with known/cached search routes."""
    c = cache or RouteCache()
    return sorted(c.all_domains())

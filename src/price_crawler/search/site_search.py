"""Direct site search — build search URLs for known Vietnamese e-commerce sites."""

from __future__ import annotations

import logging
from urllib.parse import quote_plus

from price_crawler.core.input_parser import normalize_domain
from price_crawler.search.base import SearchProvider

logger = logging.getLogger(__name__)

# Known search-page URL templates for popular VN e-commerce sites.
# {q} is replaced with the URL-encoded keyword.
_PATTERNS: dict[str, str] = {
    "phongvu.vn": "https://phongvu.vn/search?querry={q}",
    "hacom.vn": "https://hacom.vn/tim?q={q}",
    "toannhan.com": "https://toannhan.com/shop?search={q}",
    "dinhvangcomputer.vn": "https://www.dinhvangcomputer.vn/tim-kiem.html?q={q}",
    "cellphones.com.vn": "https://cellphones.com.vn/catalogsearch/result/?q={q}",
    "nguyenkim.com": "https://www.nguyenkim.com/tim-kiem?key={q}",
    "hanoicomputer.vn": "https://www.hanoicomputer.vn/tim-kiem?q={q}",
    "gearvn.com": "https://gearvn.com/search?q={q}",
    "anphatpc.com.vn": "https://www.anphatpc.com.vn/tim-kiem.html?q={q}",
    "memoryzone.com.vn": "https://memoryzone.com.vn/search?q={q}",
    "phucanh.vn": "https://www.phucanh.vn/search?q={q}",
    "mai-nguyen.com": "https://www.mai-nguyen.com/catalogsearch/result/?q={q}",
}

# Generic fallback pattern if the domain is not in the known list.
_GENERIC_PATTERN = "https://{domain}/search?q={q}"


class SiteSearchProvider(SearchProvider):
    """Return a direct search-result URL on a given domain.

    This provider only works when a *domain* is supplied.  It builds a
    direct URL into the site's own search page — **no search API quota
    is consumed**.  The URL is then visited by the browser in the normal
    price-extraction flow.
    """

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

        encoded_keyword = quote_plus(keyword)

        pattern = _PATTERNS.get(norm)
        if pattern:
            url = pattern.replace("{q}", encoded_keyword)
        else:
            url = _GENERIC_PATTERN.replace("{domain}", norm).replace("{q}", encoded_keyword)

        logger.info("Direct site search → %s", url)
        return [url]


def known_domains() -> list[str]:
    """Return the list of domains with known search-page patterns."""
    return sorted(_PATTERNS.keys())

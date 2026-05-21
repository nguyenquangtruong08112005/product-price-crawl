"""Shared domain filters for all search providers.

Centralised so that adding/removing a domain applies everywhere.
"""

from __future__ import annotations

from urllib.parse import urlparse

# Domains that are NOT Vietnamese e-commerce product pages.
EXCLUDED_DOMAINS = frozenset(
    {
        # --- Dictionary / reference ---
        "bab.la",
        "vdict.com",
        "tratu.soha.vn",
        "wiktionary.org",
        "wikipedia.org",
        "translate.google.com",
        # --- Foreign e-commerce (prices in USD/EUR, not VND) ---
        "amazon.com",
        "ebay.com",
        "walmart.com",
        "aliexpress.com",
        "alibaba.com",
        "bestbuy.com",
        "newegg.com",
        "bhphotovideo.com",
        "target.com",
        "wish.com",
        "flipkart.com",
        "tokopedia.com",
        "rakuten.com",
        # --- SPA e-commerce (prices don't render via httpx) ---
        "shopee.vn",
        "lazada.vn",
        "tiki.vn",
        # --- Price comparison / aggregator (not direct sellers) ---
        "websosanh.vn",
        "vatgia.com",
        "sosanhgia.com",
        "meta.vn",
        # --- Blogs / forums / news / social ---
        "tinhte.vn",
        "vnreview.vn",
        "genk.vn",
        "youtube.com",
        "reddit.com",
        "facebook.com",
        "twitter.com",
        "x.com",
        "quora.com",
        "24h.com.vn",
        "vnexpress.net",
        "dantri.com.vn",
        "kenh14.vn",
        "voz.vn",
        "pinterest.com",
        "instagram.com",
        "linkedin.com",
        "medium.com",
        "zalo.me",
    }
)


_SHARED_REPO = None


def _get_repo():
    global _SHARED_REPO
    if _SHARED_REPO is None:
        try:
            from price_crawler.domain.knowledge import DomainKnowledgeRepository

            _SHARED_REPO = DomainKnowledgeRepository()
        except Exception:
            pass
    return _SHARED_REPO


def is_product_url(url: str) -> bool:
    """Return True if *url* points to a potential e-commerce product page.

    Checks exact domain and parent domains so that subdomains
    (e.g. ``en.wiktionary.org``) are also matched.
    """
    try:
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    except Exception:
        return False

    if host in EXCLUDED_DOMAINS:
        return False

    parts = host.split(".")
    for i in range(1, len(parts)):
        parent = ".".join(parts[i:])
        if parent in EXCLUDED_DOMAINS:
            return False

    # Check database blacklist
    repo = _get_repo()
    if repo is not None:
        try:
            if repo.is_domain_blocked(host):
                return False
        except Exception:
            pass

    return True

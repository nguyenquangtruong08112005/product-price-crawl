from __future__ import annotations

import logging
import re
import unicodedata
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

logger = logging.getLogger(__name__)

_TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "dclid",
    "gbraid",
    "wbraid",
    "mc_cid",
    "mc_eid",
    "msclkid",
    "srsltid",
}

_JUNK_PATH_PATTERNS = re.compile(
    r"/(blog|cong-nghe|tin-tuc|news|review|danh-gia|tu-van|huong-dan"
    r"|driver|drivers?|download-driver|drivers-cai-dat|tai-driver|download"
    r"|c/|category|danh-muc|tags?|tu-khoa"
    r"|tim-kiem|search|may-in\?page="
    r"|gioi-thieu|about|lien-he|contact"
    r"|chinh-sach|policy|dieu-khoan"
    r"|faq|ho-tro|support|tuyen-dung|recruitment)",
    re.IGNORECASE,
)


def remove_accents(text: str) -> str:
    """Remove Vietnamese accents and convert to lowercase."""
    decomposed = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("\u0111", "d").replace("\u0110", "D")
    return ascii_text.lower()


def url_identity_key(url: str | None) -> str:
    """Return a stable key for product URL de-duplication."""
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return url.strip()

    query_pairs = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        key_lower = key.lower()
        if key_lower.startswith("utm_") or key_lower in _TRACKING_QUERY_KEYS:
            continue
        query_pairs.append((key, value))

    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or parsed.path
    query = urlencode(sorted(query_pairs), doseq=True)
    return urlunparse((scheme, netloc, path, "", query, ""))


def rank_candidate_urls(keyword: str, urls: list[str]) -> list[str]:
    """Rank candidate URLs by product-likelihood, best first."""
    first_seen_idx: dict[str, int] = {}
    for idx, url in enumerate(urls):
        key = url_identity_key(url)
        if key not in first_seen_idx:
            first_seen_idx[key] = idx

    clean_urls = filter_search_urls(keyword, urls)
    if not clean_urls:
        return []

    deduped_clean: list[str] = []
    seen_keys: set[str] = set()
    for url in clean_urls:
        key = url_identity_key(url)
        if key not in seen_keys:
            seen_keys.add(key)
            deduped_clean.append(url)

    keyword_norm = remove_accents(keyword)
    kw_tokens = [t for t in keyword_norm.split() if t]
    scored: list[tuple[int, int, str]] = []

    for url in deduped_clean:
        try:
            path = unquote(urlparse(url).path).lower()
            path_norm = remove_accents(path)
        except Exception:
            key = url_identity_key(url)
            orig_idx = first_seen_idx.get(key, 99999)
            scored.append((orig_idx, 0, url))
            continue

        score = 0
        if all(token in path_norm for token in kw_tokens):
            score += 50
            slug = path.rstrip("/").rsplit("/", 1)[-1] if "/" in path else path
            score += max(0, 30 - len(slug))

        key = url_identity_key(url)
        orig_idx = first_seen_idx.get(key, 99999)
        scored.append((orig_idx, score, url))

    scored.sort(key=lambda x: (x[0], -x[1]))
    return [url for _, _, url in scored]



def rank_listing_candidate_urls(keyword: str, urls: list[str], domain: str) -> list[str]:
    """Return provider URLs worth parsing as category/listing pages."""
    from price_crawler.extractors.listing import _ACCESSORY_PATHS

    norm_domain = domain.lower().removeprefix("www.")
    kw_lower = keyword.lower().strip()
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()

    for url in urls:
        if url in seen:
            continue
        seen.add(url)
        try:
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower().removeprefix("www.")
            path = unquote(parsed.path).lower()
            searchable_url = unquote(f"{host}{parsed.path}?{parsed.query}").lower()
        except Exception:
            logger.info("LISTING_FILTER_SKIP url=%s reason=parse_error keyword=%s", url, keyword)
            continue

        if host != norm_domain and not host.endswith(f".{norm_domain}"):
            logger.info(
                "LISTING_FILTER_SKIP url=%s reason=domain_mismatch keyword=%s",
                url,
                keyword,
            )
            continue
        if _ACCESSORY_PATHS.search(path):
            logger.info("LISTING_FILTER_SKIP url=%s reason=accessory keyword=%s", url, keyword)
            continue
        if _JUNK_PATH_PATTERNS.search(path):
            logger.info("LISTING_FILTER_SKIP url=%s reason=junk_path keyword=%s", url, keyword)
            continue

        score = 0
        if kw_lower and kw_lower in searchable_url:
            score += 40
        if any(token in path for token in ("may-in", "printer", "laser", "brother", "canon")):
            score += 20
        if parsed.query:
            score += 5
        scored.append((score, url))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [url for _, url in scored]


def filter_search_urls(keyword: str, urls: list[str]) -> list[str]:
    """Filter out junk URLs from open-search provider results."""
    from price_crawler.extractors.listing import _ACCESSORY_PATHS

    filtered: list[str] = []

    keyword_norm = remove_accents(keyword)
    kw_tokens = [t for t in keyword_norm.split() if t]

    for url in urls:
        try:
            parsed = urlparse(url)
            path = unquote(parsed.path).lower()
            searchable_url = unquote(f"{parsed.hostname or ''}{parsed.path}?{parsed.query}").lower()
            searchable_url_norm = remove_accents(searchable_url)
        except Exception:
            logger.info("SEARCH_FILTER_SKIP url=%s reason=parse_error keyword=%s", url, keyword)
            continue

        if _JUNK_PATH_PATTERNS.search(path):
            logger.info("SEARCH_FILTER_SKIP url=%s reason=junk_path keyword=%s", url, keyword)
            continue

        if _ACCESSORY_PATHS.search(path):
            logger.info("SEARCH_FILTER_SKIP url=%s reason=accessory keyword=%s", url, keyword)
            continue

        if kw_tokens:
            has_all_tokens = True
            is_mismatch = False

            for token in kw_tokens:
                if token not in searchable_url_norm:
                    has_all_tokens = False
                    break

                if any(c.isdigit() for c in token):
                    start = 0
                    token_mismatched_everywhere = True
                    while True:
                        idx = searchable_url_norm.find(token, start)
                        if idx == -1:
                            break

                        next_char_idx = idx + len(token)
                        if next_char_idx < len(searchable_url_norm):
                            next_char = searchable_url_norm[next_char_idx]
                            if next_char.isalnum():
                                start = next_char_idx
                                continue

                        token_mismatched_everywhere = False
                        break

                    if token_mismatched_everywhere:
                        is_mismatch = True
                        break

            if not has_all_tokens:
                logger.info(
                    "SEARCH_FILTER_SKIP url=%s reason=keyword_not_in_url keyword=%s",
                    url,
                    keyword,
                )
                continue

            if is_mismatch:
                logger.info(
                    "SEARCH_FILTER_SKIP url=%s reason=model_variant_mismatch keyword=%s",
                    url,
                    keyword,
                )
                continue

        logger.info("SEARCH_FILTER_KEEP url=%s keyword=%s", url, keyword)
        filtered.append(url)

    logger.info(
        "Google URL filter: %d/%d passed for '%s'",
        len(filtered),
        len(urls),
        keyword,
    )
    return filtered

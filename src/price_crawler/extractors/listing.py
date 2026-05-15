"""Parse product links from search result / listing pages.

Given the rendered HTML of a site's internal search results page,
extract product-detail URLs by looking for common listing patterns.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# URL path segments that strongly suggest a product-detail page.
_PRODUCT_PATH_HINTS = re.compile(
    r"/(san-pham|product|may-in|laptop|p/|item|detail|sp/|d/|-s\d{6,})",
    re.IGNORECASE,
)

# URL path segments that indicate non-product pages (categories, blogs, etc.)
_NON_PRODUCT_PATHS = re.compile(
    r"/(c/|category|danh-muc|blog|tin-tuc|news|review|huong-dan|tu-van"
    r"|page=|tim-kiem|search|tag/|faq|support|ho-tro|lien-he|contact"
    r"|gioi-thieu|about|chinh-sach|policy|dieu-khoan)",
    re.IGNORECASE,
)

# URL path segments that indicate accessories/consumables — NOT the main product.
# These match ink cartridges, toner, drums, cables, etc. that appear in search
# results because they are compatible with the searched printer model.
_ACCESSORY_PATHS = re.compile(
    r"(hop-muc|muc-in|muc-may-in|cartridge|toner|trong-tu|drum|cuon-giay"
    r"|ribbon|head-in|dau-in|dau-phun|day-cap|cable|phu-kien|accessory"
    r"|giay-in|paper|linh-kien|part|roller|fuser|belt|waste"
    r"|tnb\d|tn-?\d|dr-?\d|ink-?\d|cl-?\d|pg-?\d)",
    re.IGNORECASE,
)


def extract_product_links(
    html: str,
    *,
    base_url: str,
    keyword: str,
    limit: int = 1,
) -> list[str]:
    """Extract product-detail URLs from a search-results page.

    Parameters
    ----------
    html : str
        Rendered HTML of the search-results page.
    base_url : str
        The URL of the listing page (used to resolve relative links).
    keyword : str
        The product keyword to match against link text and URLs.
    limit : int
        Maximum number of product links to return.

    Returns
    -------
    list[str]
        Up to *limit* product-page URLs, best matches first.
    """
    soup = BeautifulSoup(html, "lxml")
    domain = urlparse(base_url).netloc.lower().removeprefix("www.")
    kw_lower = keyword.lower().strip()

    candidates: list[tuple[int, str]] = []  # (score, url)

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue

        # Resolve relative URLs
        full_url = urljoin(base_url, href)
        parsed = urlparse(full_url)
        link_domain = parsed.netloc.lower().removeprefix("www.")

        # Must be same domain
        if link_domain != domain:
            continue

        path = unquote(parsed.path).lower()

        # Skip non-product paths
        if _NON_PRODUCT_PATHS.search(path):
            continue

        # Skip accessories/consumables (ink, toner, drum, etc.)
        if _ACCESSORY_PATHS.search(path):
            logger.debug(
                "listing_parser: skipping accessory URL %s", full_url,
            )
            continue

        # Skip root / very short paths
        if len(path.strip("/")) < 5:
            continue

        # Get link text for matching
        link_text = a_tag.get_text(separator=" ", strip=True).lower()

        # Score the link
        score = _score_link(kw_lower, path, link_text, full_url)
        if score > 0:
            candidates.append((score, full_url))

    if not candidates:
        logger.info("listing_parser: no product links found for '%s'", keyword)
        return []

    # Sort by score descending (higher = better match)
    candidates.sort(key=lambda x: x[0], reverse=True)

    # Deduplicate by URL (keep first/best occurrence)
    seen: set[str] = set()
    results: list[str] = []
    for _score, url in candidates:
        # Normalize: strip query params for dedup but keep original URL
        clean = urlparse(url)._replace(query="", fragment="").geturl()
        if clean not in seen:
            seen.add(clean)
            results.append(url)
            if len(results) >= limit:
                break

    logger.info(
        "listing_parser: found %d product links for '%s': %s",
        len(results), keyword, results,
    )
    return results


def _score_link(
    keyword: str,
    path: str,
    link_text: str,
    url: str,
) -> int:
    """Score a link based on keyword relevance and product-page signals.

    Returns 0 if the link should be skipped entirely.
    Higher scores = better matches.
    """
    score = 0

    # ---- Keyword matching (most important) ----
    kw_in_path = keyword in path
    kw_in_text = keyword in link_text

    if kw_in_path:
        score += 50  # Strong signal: keyword in URL slug
    if kw_in_text:
        score += 30  # Good signal: keyword in link text

    # If keyword matches neither path nor text, skip
    if score == 0:
        return 0

    # ---- Product-page signals ----
    if _PRODUCT_PATH_HINTS.search(path):
        score += 20  # Path looks like a product detail page

    # Shorter paths tend to be more specific product pages
    slug = path.rstrip("/").rsplit("/", 1)[-1] if "/" in path else path
    segments = slug.count("-")
    if segments < 15:
        score += 10  # Not a long compatibility/listing slug

    # Penalty for very long slugs (likely multi-product pages)
    if segments > 20:
        score -= 15

    return score

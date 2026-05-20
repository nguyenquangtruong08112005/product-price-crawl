"""Parse product cards (URL + listing price) from search / listing pages.

Given the rendered HTML of a site's internal search results page,
extract product-detail URLs **and visible listing prices** by looking
for common listing patterns.  This avoids opening every product detail
page — a detail page is only visited when the listing price is missing
or suspicious.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from price_crawler.core.constants import (
    MIN_CREDIBLE_PRICE,
    PRICE_CONTACT,
    PRICE_RANGE_MAX,
    PRICE_RANGE_MIN,
)
from price_crawler.extractors.price import clean_price_value

logger = logging.getLogger(__name__)

# URL path segments that strongly suggest a product-detail page.
_PRODUCT_PATH_HINTS = re.compile(
    r"/(san-pham|product|may-in|laptop|p/|item|detail|sp/|d/|-s\d{6,})",
    re.IGNORECASE,
)

# URL path segments that indicate non-product pages (categories, blogs, etc.)
_NON_PRODUCT_PATHS = re.compile(
    r"/(c/|category|danh-muc|blog|tin-tuc|news|review|huong-dan|tu-van"
    r"|page=|tim-kiem|search|tags?|tu-khoa|faq|support|ho-tro|lien-he|contact"
    r"|gioi-thieu|about|chinh-sach|policy|dieu-khoan)",
    re.IGNORECASE,
)

# URL path segments that indicate accessories/consumables — NOT the main product.
# These match ink cartridges, toner, drums, cables, etc. that appear in search
# results because they are compatible with the searched printer model.
_ACCESSORY_PATHS = re.compile(
    r"(hop-muc|muc-hop|muc-in|muc-may-in|cartridge|toner|trong-tu|drum|cuon-giay"
    r"|ribbon|head-in|dau-in|dau-phun|day-cap|cable|phu-kien|accessory"
    r"|giay-in|paper|linh-kien|part|roller|fuser|belt|waste"
    r"|tnb\d|tn-?\d|dr-?\d|ink-?\d|cl-?\d|pg-?\d)",
    re.IGNORECASE,
)

# Regex to find price-like text in listing card content.
_LISTING_PRICE_RE = re.compile(
    r"(\d{1,3}(?:[.,]\d{3}){1,2})\s*(?:₫|đ|VND|vnđ)?",
    re.IGNORECASE,
)

# Patterns that indicate a phone number, not a price.
_PHONE_RE = re.compile(
    r"(?:tel|phone|hotline|sdt|số điện thoại|tổng đài)\s*:?\s*\d",
    re.IGNORECASE,
)

# Vietnamese hotline prefixes (1900.xxxx, 1800.xxxx).
_HOTLINE_RE = re.compile(r"1[89]00[.\s-]?\d{4,}")

# Patterns for "old price" or "original price" that should be ignored.
_OLD_PRICE_CLASSES = re.compile(
    r"(old|original|was|strike|line-?through|before|goc|gia-?cu|thuong)",
    re.IGNORECASE,
)


# ── Value Object ──────────────────────────────────────────────────


@dataclass(slots=True)
class ProductCard:
    """A product extracted from a listing/search results page."""

    url: str
    name: str = ""
    listing_price: str | None = None
    score: int = 0
    needs_detail: bool = True

    @property
    def has_valid_price(self) -> bool:
        """True if listing_price is a credible numeric price."""
        if not self.listing_price:
            return False
        if self.listing_price == PRICE_CONTACT:
            return False
        try:
            return int(self.listing_price) >= MIN_CREDIBLE_PRICE
        except (ValueError, TypeError):
            return False


# ── Smart HTML parsing ────────────────────────────────────────────

# Maximum HTML size to parse with BeautifulSoup.
# Vietnamese e-commerce pages (hacom.vn, phongvu.vn) can be 2–3 MB
# with product cards positioned deep in the DOM.
_MAX_HTML_SIZE = 5_000_000

# Context window around discovered keyword region.
_REGION_MARGIN = 200_000


def _parse_listing_html(html: str, keyword: str) -> BeautifulSoup:
    """Parse listing HTML, focusing on the keyword-relevant region.

    Large e-commerce pages (2–3 MB) embed product cards deep in the
    HTML.  A naïve ``html[:500_000]`` truncation often cuts them off.

    Strategy:
    1. Fast regex scan for ``<a>`` tags whose ``href`` contains the
       keyword → extract the region around those hits.
    2. If no keyword-relevant links are found, parse the full HTML
       (up to ``_MAX_HTML_SIZE``).

    This keeps BeautifulSoup parsing fast (small region) while
    never silently discarding the product cards.
    """
    kw = keyword.lower().strip()

    if len(html) <= _MAX_HTML_SIZE:
        # Page is small enough — parse it all.
        return BeautifulSoup(html, "lxml")

    # ── Phase 1: locate keyword-relevant region ──────────────
    # Scan raw HTML for <a href="…keyword…"> hits.
    pattern = re.compile(
        rf'<a[^>]*href="[^"]*{re.escape(kw)}[^"]*"',
        re.IGNORECASE,
    )
    positions = [m.start() for m in pattern.finditer(html)]

    if positions:
        # Build a window that covers all keyword-relevant links
        # with generous margins on both sides.
        region_start = max(0, positions[0] - _REGION_MARGIN)
        region_end = min(len(html), positions[-1] + _REGION_MARGIN)
        region = html[region_start:region_end]
        logger.debug(
            "listing_parser: keyword '%s' found at %d positions, "
            "parsing region [%d:%d] (%d chars of %d total)",
            kw,
            len(positions),
            region_start,
            region_end,
            len(region),
            len(html),
        )
        return BeautifulSoup(region, "lxml")

    # ── Phase 2: no keyword in href — parse full HTML ────────
    # The keyword may appear in link text but not in URLs,
    # so we still need to parse.  Clamp to _MAX_HTML_SIZE.
    logger.debug(
        "listing_parser: no href matches for '%s' in %d chars, parsing full HTML (clamped to %d)",
        kw,
        len(html),
        _MAX_HTML_SIZE,
    )
    return BeautifulSoup(html[: len(html)], "lxml")


# ── Public API ────────────────────────────────────────────────────


def extract_product_cards(
    html: str,
    *,
    base_url: str,
    keyword: str,
    limit: int = 50,
) -> list[ProductCard]:
    """Extract product cards with URLs and listing prices from a search page.

    Parameters
    ----------
    html : str
        Rendered HTML of the search-results page.
    base_url : str
        The URL of the listing page (used to resolve relative links).
    keyword : str
        The product keyword to match against link text and URLs.
    limit : int
        Maximum number of product cards to return.

    Returns
    -------
    list[ProductCard]
        Up to *limit* cards, best matches first.
    """
    soup = _parse_listing_html(html, keyword)
    domain = urlparse(base_url).netloc.lower().removeprefix("www.")
    kw_lower = keyword.lower().strip()

    candidates: list[ProductCard] = []

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue

        full_url = urljoin(base_url, href)
        parsed = urlparse(full_url)
        link_domain = parsed.netloc.lower().removeprefix("www.")

        if link_domain != domain:
            continue

        path = unquote(parsed.path).lower()

        if _NON_PRODUCT_PATHS.search(path):
            continue

        if _ACCESSORY_PATHS.search(path):
            logger.debug("listing_parser: skipping accessory URL %s", full_url)
            continue

        if len(path.strip("/")) < 5:
            continue

        link_text = a_tag.get_text(separator=" ", strip=True).lower()
        score = _score_link(kw_lower, path, link_text, full_url)
        if score <= 0:
            continue

        # Extract listing price from the product card container.
        card_container = _find_card_container(a_tag)
        listing_price = _extract_card_price(card_container or a_tag)

        name = a_tag.get_text(separator=" ", strip=True)
        needs_detail = not _is_credible_listing_price(listing_price)

        candidates.append(
            ProductCard(
                url=full_url,
                name=name,
                listing_price=listing_price,
                score=score,
                needs_detail=needs_detail,
            )
        )

    if not candidates:
        logger.info("listing_parser: no product cards found for '%s'", keyword)
        return []

    candidates.sort(key=lambda c: c.score, reverse=True)

    # Deduplicate by URL
    seen: set[str] = set()
    results: list[ProductCard] = []
    for card in candidates:
        clean = urlparse(card.url)._replace(query="", fragment="").geturl()
        if clean not in seen:
            seen.add(clean)
            results.append(card)
            if len(results) >= limit:
                break

    logger.info(
        "listing_parser: %d cards for '%s' (%d with price, %d need detail)",
        len(results),
        keyword,
        sum(1 for c in results if c.has_valid_price),
        sum(1 for c in results if c.needs_detail),
    )
    return results


def extract_product_links(
    html: str,
    *,
    base_url: str,
    keyword: str,
    limit: int = 1,
) -> list[str]:
    """Legacy wrapper — returns just URLs for backward compatibility."""
    cards = extract_product_cards(
        html,
        base_url=base_url,
        keyword=keyword,
        limit=limit,
    )
    return [card.url for card in cards]


# ── Card container detection ──────────────────────────────────────


def _find_card_container(a_tag: Tag) -> Tag | None:
    """Walk up from an <a> tag to find the product card container.

    E-commerce sites typically wrap each product in a container element
    (li, div, article) that holds both the product link and price.
    """
    for _ in range(5):
        parent = a_tag.parent
        if parent is None or parent.name in ("body", "html", "[document]"):
            return None
        if parent.name in ("li", "article"):
            return parent
        # Common card class patterns
        class_str = " ".join(parent.get("class", []))
        if re.search(
            r"(product|card|item|pro-|sp-|grid|list-item)",
            class_str,
            re.IGNORECASE,
        ):
            return parent
        a_tag = parent
    return None


# ── Price extraction from card HTML ───────────────────────────────


def _extract_card_price(container: Tag) -> str | None:
    """Extract the current/sale price from a product card container.

    Strategy (waterfall):
    1. Structured data: ``[itemprop="price"]`` content or text.
    2. Dedicated price elements with price-like class names.
    3. First numeric price-like text in the card that passes validation.

    Avoids old/original/struck-through prices and phone numbers.
    """
    # ① itemprop="price"
    price_tag = container.find(attrs={"itemprop": "price"})
    if price_tag:
        raw = price_tag.get("content") or price_tag.get_text(strip=True)
        cleaned = clean_price_value(raw)
        if cleaned and cleaned != PRICE_CONTACT:
            return cleaned

    # ② Dedicated price elements (by class name)
    for tag in container.find_all(
        class_=re.compile(
            r"(price|gia|giá|money|amount|cost)",
            re.IGNORECASE,
        ),
    ):
        # Skip old/original price elements
        tag_classes = " ".join(tag.get("class", []))
        if _OLD_PRICE_CLASSES.search(tag_classes):
            continue
        # Skip struck-through text (old price styling)
        if tag.name in ("s", "strike", "del"):
            continue
        if tag.find_parent(["s", "strike", "del"]):
            continue

        text = tag.get_text(strip=True)
        cleaned = clean_price_value(text)
        if cleaned and cleaned != PRICE_CONTACT:
            return cleaned

    # ③ Fallback: scan card text for price-like numbers
    card_text = container.get_text(separator=" ", strip=True)

    # Remove hotline and phone numbers before scanning for prices.
    # Order matters: hotline regex first (catches 1900.xxxx), then
    # phone label regex (catches "Hotline: 0912.345.678").
    card_text = _HOTLINE_RE.sub("", card_text)
    card_text = _PHONE_RE.sub("", card_text)

    for match in _LISTING_PRICE_RE.finditer(card_text):
        raw_digits = re.sub(r"[^\d]", "", match.group(1))
        if not raw_digits or len(raw_digits) < 5:
            continue
        # Phone number check
        if len(raw_digits) in (10, 11) and raw_digits.startswith("0"):
            continue
        val = int(raw_digits)
        if PRICE_RANGE_MIN <= val <= PRICE_RANGE_MAX:
            return str(val)

    return None


def _is_credible_listing_price(price: str | None) -> bool:
    """Return True if the listing price is credible enough to skip detail page."""
    if not price:
        return False
    if price == PRICE_CONTACT:
        return False
    try:
        return int(price) >= MIN_CREDIBLE_PRICE
    except (ValueError, TypeError):
        return False


# ── Link scoring ──────────────────────────────────────────────────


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

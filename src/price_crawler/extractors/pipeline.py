"""Unified price extraction pipeline — deterministic, no LLM.

Extraction waterfall:
  ① extruct: JSON-LD / Microdata / OpenGraph (structured data)
  ② Smart scanner on cleaned content (trafilatura → regex)
  ③ Smart scanner on full HTML (fallback)

This module handles ONLY extraction from HTML.  Fetching is done
by the callers (http_extractor, cloak_extractor, browser extractor).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

from bs4 import BeautifulSoup, Tag

from price_crawler.core.constants import (
    CONTACT_PHRASES,
    DISCONTINUED_PHRASES,
    MIN_CREDIBLE_PRICE,
    PRICE_CONTACT,
    PRICE_DISCONTINUED,
)
from price_crawler.extractors.price import (
    _is_name_matching_keyword,
    clean_price_value,
    walk_json_ld,
)
from price_crawler.extractors.smart_scanner import smart_scan_price

logger = logging.getLogger(__name__)


def extract_price_from_html(html: str, *, url: str = "", keyword: str = "") -> str | None:
    """Extract a price from raw HTML using all deterministic methods.

    Returns a digit string (e.g. "2750000"), "Liên hệ", "Ngừng KD", or None.

    Waterfall (price-first, contact-last):
      ① extruct: JSON-LD / Microdata / OpenGraph
      ①b DOM itemprop="price" fallback
      ①c data-product-tracking-info (Odoo)
      ② trafilatura → smart scan
      ③ Full HTML smart scan
      ④ Contact-price detection ("Liên hệ") — only if no price found
    """
    # ⓪ Check if product is discontinued (strongest signal)
    logger.info(
        "PIPELINE_START url=%s html_len=%d title=%s",
        url,
        len(html),
        _html_title(html),
    )
    if _is_discontinued(html):
        logger.info("extract_pipeline: discontinued product → url=%s", url)
        return PRICE_DISCONTINUED

    # Try each extraction method.  If a method finds a price candidate,
    # validate it; only return if validation passes.  When validation
    # rejects (returns None), fall through to the next method.

    # ① extruct — structured data (JSON-LD, Microdata, OpenGraph)
    price = _try_explicit_price_dom(html, url=url)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    price = _try_primary_product_dom(html, url=url, keyword=keyword)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    price = _try_extruct(html, url=url, keyword=keyword)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    price = _try_manual_json_ld(html, keyword=keyword)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ①b DOM itemprop="price" fallback
    price = _try_dom_itemprop(html, url=url)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ①c data-product-tracking-info (Odoo e-commerce)
    price = _try_tracking_data(html, url=url)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ② trafilatura clean text → smart scan
    price = _try_trafilatura_scan(html, keyword=keyword)
    if price:
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ③ Full HTML smart scan (original fallback)
    soup = BeautifulSoup(html, "lxml")
    _remove_non_primary_sections(soup)
    price = smart_scan_price(soup, keyword=keyword)
    if price:
        logger.info("extract_pipeline: smart-scan (full) → %s", price)
        validated = _validate_price(price, html, url=url)
        if validated:
            return validated

    # ④ No numeric price found — check if page says "Liên hệ"
    if _is_contact_price(html):
        logger.info("extract_pipeline: contact-price (fallback) → url=%s", url)
        return PRICE_CONTACT

    logger.info("PIPELINE_NO_PRICE url=%s html_len=%d title=%s", url, len(html), _html_title(html))
    return None


_PRIMARY_SCOPE_HINTS = re.compile(
    r"product|detail|summary|main|content|item|pro-detail|product-detail",
    re.IGNORECASE,
)

_NON_PRIMARY_SCOPE_HINTS = re.compile(
    r"related|similar|recommend|suggest|upsell|cross|also|viewed|blog|news"
    r"|comment|review|footer|header|nav|menu|sidebar|banner"
    r"|\btabs?\b|\btab[-_]|content-page|title-list-detail|\bdesc-tab\b|\bspec-tab\b|\bdescription-tab\b|\btab-description\b"
    r"|combo|comboset|accessory|phu-kien|mua-kem|vat-tu|vattu|product-list|list-product"
    r"|pro-list|list-pro|pro-grid|grid-pro"
    r"|tuy-chon|tuychon|cung-thuong-hieu|cungthuonghieu|cung-loai|cungloai"
    r"|sanpham-box|sanpham_box|carousel|owl|slick|swiper|variant|option"
    r"|popup|modal|contact|support|hotline|showroom|\bstock\b|warehouse|address"
    r"|offer|promotion|promo|coupon|gift|tuong-tu|tuongtu|lien-quan|lienquan"
    r"|popular|seen|recent|history|best-seller|bestseller|hot",
    re.IGNORECASE,
)

_PRODUCT_LIST_IDENTITY_RE = re.compile(
    r"sanpham|product-list|list-product|product-grid|grid-product|category-products"
    r"|pro-list|list-pro|pro-grid|grid-pro"
    r"|items-variant|content-option|comboset|combo|accessory|phu-kien|vat-tu|vattu",
    re.IGNORECASE,
)

_PRIMARY_ACTION_RE = re.compile(
    r"mua\s*ngay|dat\s*mua|dat\s*hang|cho\s*vao\s*gio|them\s*gio"
    r"|add\s*to\s*cart|buy\s*now|checkout",
    re.IGNORECASE,
)

_PRICE_SCOPE_RE = re.compile(
    r"gia\s*(ban|khuyen|uu\s*dai|online|hien\s*tai)?|sale\s*price"
    r"|current\s*price|final\s*price|price",
    re.IGNORECASE,
)

_RELATED_TEXT_RE = re.compile(
    r"c[oó]\s*th[eể]\s*th[eê]m|s[aả]n\s*ph[aẩ]m\s*li[eê]n\s*quan"
    r"|s[aả]n\s*ph[aẩ]m\s*c[uù]ng\s*lo[aạ]i|s[aả]n\s*ph[aẩ]m\s*t[uư][oơ]ng\s*t[uự]",
    re.IGNORECASE,
)

_PRICE_TEXT_RE = re.compile(r"\d{1,3}(?:[.,]\d{3}){1,2}")

_NON_PRIMARY_TEXT_RE = re.compile(
    r"san\s*pham\s*(lien\s*quan|tuong\s*tu|cung\s*loai|cung\s*phan\s*khuc|cung\s*tam)"
    r"|uu\s*dai\s*khi\s*mua\s*kem|mua\s*kem|phu\s*kien|vat\s*tu|combo|chon\s*mua\s*san\s*pham\s*khac",
    re.IGNORECASE,
)

_RELATED_TEXT_RE = re.compile(
    _RELATED_TEXT_RE.pattern
    + r"|s[aả]n\s*ph[aẩ]m\s*c[uù]ng\s*ph[aâ]n\s*kh[uú]c\s*gi[aá]"
    + r"|san\s*pham\s*cung\s*phan\s*khuc\s*gia|cung\s*phan\s*khuc\s*gia|cung\s*tam\s*gia",
    re.IGNORECASE,
)


def _try_primary_product_dom(html: str, *, url: str = "", keyword: str = "") -> str | None:
    """Extract visible price from the primary product-detail area."""
    try:
        soup = BeautifulSoup(html[:500_000], "lxml")
    except Exception:
        logger.debug("Primary product DOM parse failed", exc_info=True)
        return None

    _remove_non_primary_sections(soup)

    for _score, tag in _primary_scope_candidates(soup):
        scoped = BeautifulSoup(str(tag), "lxml")
        price = _try_price_attrs_in_scope(scoped)
        if price:
            logger.info("extract_pipeline: primary-price-attr -> %s, url=%s", price, url)
            return price

        price = smart_scan_price(scoped, keyword=keyword)
        if price:
            if price.isdigit() and int(price) < MIN_CREDIBLE_PRICE:
                continue
            logger.info("extract_pipeline: primary-dom -> %s, url=%s", price, url)
            return price

    return None


def _get_text_head(tag: Tag, limit: int = 500) -> str:
    parts = []
    current_len = 0
    for s in tag.strings:
        stripped = s.strip()
        if stripped:
            parts.append(stripped)
            current_len += len(stripped) + 1
            if current_len >= limit:
                break
    return " ".join(parts)[:limit]


def _remove_non_primary_sections(soup: BeautifulSoup) -> None:
    """Drop sections that often contain related products or page chrome."""
    h1_el = soup.find("h1")
    tags_with_h1 = set()
    if h1_el:
        c = h1_el
        while c:
            tags_with_h1.add(id(c))
            c = c.parent

    CONTAINER_TAGS = {"div", "section", "aside", "footer", "header", "nav", "ul", "ol", "table"}

    def remove_dfs(tag: Tag) -> None:
        if tag.name in CONTAINER_TAGS and _is_non_primary_section(tag, tags_with_h1):
            tag.decompose()
            return

        children = [c for c in tag.children if isinstance(c, Tag)]
        for child in children:
            remove_dfs(child)

    body_el = soup.body or soup.html or soup
    remove_dfs(body_el)


def _is_non_primary_section(tag: Tag, tags_with_h1: set) -> bool:
    if tag.name in ("html", "body", "main", "[document]"):
        return False

    if id(tag) in tags_with_h1:
        return False

    ident = _tag_identity(tag)

    # Protect explicitly marked primary scope blocks from pruning/decomposition
    if _PRIMARY_SCOPE_HINTS.search(ident) and not _NON_PRIMARY_SCOPE_HINTS.search(ident):
        return False

    is_hint = bool(_NON_PRIMARY_SCOPE_HINTS.search(ident))

    text_head = _get_text_head(tag, 500)
    normalized_head = _normalize_text(text_head)

    has_product_title = id(tag) in tags_with_h1
    has_primary_action = bool(_PRIMARY_ACTION_RE.search(normalized_head))
    has_price_scope = bool(_PRICE_SCOPE_RE.search(normalized_head))

    if is_hint:
        if has_product_title and has_primary_action and has_price_scope:
            return False
        return True

    related_match = _RELATED_TEXT_RE.search(text_head) or _NON_PRIMARY_TEXT_RE.search(
        normalized_head
    )
    if related_match and (not has_product_title or not has_primary_action):
        if related_match.start() < 120:
            before_marker = normalized_head[: related_match.start()]
            if _PRICE_TEXT_RE.search(before_marker) or _PRICE_SCOPE_RE.search(before_marker):
                return False
            return True

    if _looks_like_product_collection(tag, ident, normalized_head, tags_with_h1):
        return True

    return False


def _looks_like_product_collection(
    tag: Tag, ident: str, normalized_head: str, tags_with_h1: set
) -> bool:
    if id(tag) in tags_with_h1:
        return False

    # A generic container with no product-list identity should
    # NEVER be decomposed as a product collection
    if not _PRODUCT_LIST_IDENTITY_RE.search(ident):
        return False

    unique_hrefs = set()
    product_links = 0
    price_nodes = 0
    for child in tag.find_all(["a", "h2", "h3", "li", "article", "div"], limit=80):
        if not isinstance(child, Tag):
            continue
        child_text = _get_text_head(child, 120)
        if child.name == "a" and child.get("href"):
            href = child.get("href")
            if href and len(href) > 5:
                base_href = href.split("?")[0].split("#")[0]
                unique_hrefs.add(base_href)
        elif child.name in ("h2", "h3") and len(child_text) >= 8:
            product_links += 1
        if _PRICE_TEXT_RE.search(child_text):
            price_nodes += 1

    # Must contain at least 2 unique product links and at least 2 prices to be a collection
    if (
        len(unique_hrefs) >= 2
        and price_nodes >= 2
        and not _PRIMARY_ACTION_RE.search(normalized_head)
    ):
        return True

    return False


def _primary_scope_candidates(soup: BeautifulSoup) -> list[tuple[int, Tag]]:
    candidates: list[tuple[int, Tag]] = []
    seen: set[int] = set()

    for tag in soup.find_all(["main", "article", "section", "div"]):
        if not isinstance(tag, Tag):
            continue
        ident = _tag_identity(tag)
        text = tag.get_text(" ", strip=True)
        if not text or len(text) > 25_000:
            continue
        text_for_scan = _truncate_related_tail(text)
        if len(text) < 80 and not tag.find(["h1", "h2"]):
            continue
        if not _PRICE_TEXT_RE.search(text_for_scan):
            continue
        if not (_PRIMARY_SCOPE_HINTS.search(ident) or tag.find(["h1", "h2"])):
            continue

        score = 0
        if _PRIMARY_SCOPE_HINTS.search(ident):
            score += 20
        if tag.find("h1"):
            score += 20
        elif tag.find("h2"):
            score += 8
        if re.search(r"price|gia|giá|sale|current|new|khuyen|khuyến", ident, re.IGNORECASE):
            score += 10
        if re.search(r"mua\s*ngay|add\s*to\s*cart|them\s*gio", text_for_scan, re.IGNORECASE):
            score += 10
        if len(text_for_scan) < 5_000:
            score += 8
        elif len(text_for_scan) < 12_000:
            score += 3

        marker = id(tag)
        if marker not in seen:
            seen.add(marker)
            candidates.append((score, tag))

    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates


def _truncate_related_tail(text: str) -> str:
    match = _RELATED_TEXT_RE.search(text) or _NON_PRIMARY_TEXT_RE.search(_normalize_text(text))
    if not match:
        return text
    return text[: match.start()]


def _normalize_text(text: str) -> str:
    try:
        text = text.encode("latin1").decode("utf-8")
    except UnicodeError:
        pass
    decomposed = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("\u0111", "d").replace("\u0110", "D")
    return re.sub(r"\s+", " ", ascii_text).casefold()


def _html_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html[:50_000], re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return re.sub(r"\s+", " ", match.group(1)).strip()[:180]


def _tag_identity(tag: Tag) -> str:
    if not getattr(tag, "attrs", None):
        return tag.name or ""
    classes = tag.get("class") or []
    if not isinstance(classes, list):
        classes = [str(classes)]
    return " ".join(
        [
            tag.name or "",
            str(tag.get("id") or ""),
            str(tag.get("name") or ""),
            *[str(c) for c in classes],
        ]
    )


# ------------------------------------------------------------------
# ⓪b Contact-price detection ("Liên hệ")
# ------------------------------------------------------------------


_CONTACT_PHONE_HINTS = re.compile(
    r"hotline|tong\s*dai|t[oổ]ng\s*d[aà]i|nhan\s*phim|nh[aấ]n\s*ph[ií]m"
    r"|tu\s*van|t[uư]\s*v[aấ]n|\b(?:1800|1900)[.,]?\d+",
    re.IGNORECASE,
)

# CSS classes / ids / itemprop that typically wrap the price on product pages.
_PRICE_ZONE_PATTERNS = (
    "price",
    "product-price",
    "special-price",
    "box-price",
    "gia",
    'itemprop="price"',
    'itemprop="offers"',
)

_PRIMARY_PRICE_HINTS_RE = re.compile(
    r"final|current|new|sale|special|main-price|price-current|price-new|price-final"
    r"|product_info_price_value-final|nk-price-final|final-price",
    re.IGNORECASE,
)

_NON_PRIMARY_PRICE_CONTEXT_RE = re.compile(
    r"old|real|regular|saved|discount|percent|promo|coupon|gift|option"
    r"|contact|confirm|ribbon|related|similar|suggest|carousel|owl|slide",
    re.IGNORECASE,
)

_PRIMARY_NUMERIC_PRICE_ZONE_RE = re.compile(
    r"price|gia|giá|amount|money|product-page-price|woocommerce-price-amount"
    r"|final|current|sale|special|new|khuyen|khuyến",
    re.IGNORECASE,
)

_PRIMARY_PRICE_ATTR_HINTS_RE = re.compile(
    r"price|gia|final|current|sale|special|new|khuyen|khuyen-mai|khuyenmai"
    r"|js-pro-total-price|nk-price-final|final-price|pro-total-price",
    re.IGNORECASE,
)

_NON_PRICE_ATTR_HINTS_RE = re.compile(
    r"old|regular|real|saved|amount|discount|percent|coupon|gift|promo"
    r"|phone|hotline|contact|popup|modal|related|similar|suggest|carousel|owl|slide"
    r"|line_id|lineid|variant_id|variantid|product_id|productid|item_id|itemid|sku_id|skuid|option_id|optionid"
    r"|hidden_price|qty|quantity",
    re.IGNORECASE,
)

_EXPLICIT_PRICE_ATTR_RE = re.compile(
    r"js-pro-total-price|nk-price-final|final-price|price-final|price-current"
    r"|current-price|special-price|sale-price|itemprop=.price",
    re.IGNORECASE,
)

_PLAIN_PRICE_ATTR_RE = re.compile(r"^\s*(?:\d{5,12}(?:\.0+)?|\d{1,3}(?:[.,]\d{3}){1,2})\s*$")

_EXPLICIT_DATA_PRICE_TAG_RE = re.compile(
    r"<(?P<tag>[a-z0-9]+)\b(?=[^>]*\bclass=(?P<q1>['\"]).*?"
    r"(?:js-pro-total-price|nk-price-final|final-price|price-current|current-price|sale-price|special-price)"
    r".*?(?P=q1))(?=[^>]*\bdata-price=(?P<q2>['\"])(?P<price>\d{5,12}(?:\.0+)?)(?P=q2))[^>]*>",
    re.IGNORECASE | re.DOTALL,
)


def _is_contact_price(html: str) -> bool:
    """Check if the page displays 'Liên hệ' instead of a numeric price.

    Only returns True when the contact phrase appears INSIDE or NEAR
    price-related HTML elements — not just anywhere on the page (like
    a footer "contact us" link).
    """
    import re

    # Use a large window — some sites have huge headers/CSS before
    # the actual product content (e.g. maytinhcdc.vn has JSON-LD at 114K)
    scan_limit = min(len(html), 300_000)
    lower = html[:scan_limit].lower()
    normalized_lower = _normalize_text(lower)

    # Quick exit: no contact phrase at all
    if not any(phrase in lower for phrase in CONTACT_PHRASES) and not re.search(
        r"\b(lien\s*he|hang\s*sap\s*ve|call\s*for\s*price|contact\s*for\s*price)\b",
        normalized_lower,
    ):
        return False

    # Strategy 1: DOM-based — parse HTML and check price-class elements
    # for contact text.  This is the most reliable approach.
    try:
        soup = BeautifulSoup(html[:scan_limit], "lxml")
        _price_class_re = re.compile(
            r"price|gia|giá|group-price|main-price|pro-price|box-price|status|tinh-trang|tinhtrang|avail",
            re.IGNORECASE,
        )
        for tag in soup.find_all(
            attrs={"class": _price_class_re},
        ):
            tag_text = tag.get_text(separator=" ", strip=True).lower()
            normalized_tag_text = _normalize_text(tag_text)
            # Short text in a price element containing contact phrase
            if len(tag_text) < 200:
                phrase_hit = any(phrase in tag_text for phrase in CONTACT_PHRASES) or bool(
                    re.search(
                        r"\b(lien\s*he|hang\s*sap\s*ve|call\s*for\s*price"
                        r"|contact\s*for\s*price)\b",
                        normalized_tag_text,
                    )
                )
                if phrase_hit:
                    # Make sure there's no actual numeric price in this element.
                    has_numeric = re.search(
                        r"\d{1,3}(?:[.,]\d{3}){1,2}",
                        tag_text,
                    )
                    if "hang sap ve" in normalized_tag_text:
                        return True
                    if has_numeric:
                        continue
                    if re.search(r"\bgia\s*:?\s*lien\s*he\b", normalized_tag_text):
                        return True
                    if _CONTACT_PHONE_HINTS.search(normalized_tag_text):
                        continue
                    if _PRICE_SCOPE_RE.search(normalized_tag_text):
                        return True
                    if any(phrase in tag_text for phrase in ("liên hệ", "lien he")):
                        return True
    except Exception:
        pass  # fallback to text-based below

    # Strategy 2: Structured data price of 0 or missing = contact
    # Some sites set price=0 or price="0" meaning "Liên hệ"
    _zero_patterns = (
        '"price":0',
        '"price": 0',
        '"price":"0"',
        '"price": "0"',
        "'price':0",
        "'price': 0",
    )
    for phrase in _zero_patterns:
        if phrase in lower:
            return True

    # Strategy 3: Text-based fallback — visible "Giá: Liên hệ" patterns
    # that are not inside a price-class element (e.g. huyhoang.vn)
    _contact_text_re = re.compile(
        r"\b(?:gia|price|tinh\s*trang)\s*:?\s*"
        r"(?:lien\s*he|lh|goi|call|contact)\b",
        re.IGNORECASE,
    )
    if _contact_text_re.search(normalized_lower):
        return True

    return False



def _has_primary_numeric_price(html: str) -> bool:
    """Return True when a primary visible price zone contains a numeric price."""
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        logger.debug("Primary numeric price scan failed", exc_info=True)
        return False

    _remove_non_primary_sections(soup)

    for tag in soup.find_all(True):
        if not isinstance(tag, Tag):
            continue
        ident = _ancestor_identity(tag, depth=4)
        if not (
            _PRIMARY_PRICE_HINTS_RE.search(ident) or _PRIMARY_NUMERIC_PRICE_ZONE_RE.search(ident)
        ):
            continue
        if _NON_PRIMARY_PRICE_CONTEXT_RE.search(ident):
            continue
        context = _normalize_text(tag.get_text(" ", strip=True)[:300])
        if _CONTACT_PHONE_HINTS.search(context) and not _PRICE_SCOPE_RE.search(context):
            continue
        if _tag_text_or_price_attr(tag):
            return True
    return False


def _ancestor_identity(tag: Tag, *, depth: int) -> str:
    parts: list[str] = []
    current: Tag | None = tag
    current_depth = 0
    while current and getattr(current, "name", None) and current_depth < depth:
        parts.append(_tag_identity(current))
        current = current.parent if hasattr(current, "parent") else None
        current_depth += 1
    return " ".join(parts)


def _tag_text_or_price_attr(tag: Tag) -> str | None:
    for attr in ("data-price", "content", "value"):
        raw = tag.get(attr)
        if raw:
            parsed = clean_price_value(raw)
            if parsed and parsed.isdigit() and int(parsed) >= MIN_CREDIBLE_PRICE:
                return parsed

    text = tag.get_text(" ", strip=True)
    for match in _PRICE_TEXT_RE.finditer(text):
        parsed = clean_price_value(match.group(0))
        if parsed and parsed.isdigit() and int(parsed) >= MIN_CREDIBLE_PRICE:
            return parsed
    return None


def _try_explicit_price_dom(html: str, *, url: str = "") -> str | None:
    """Extract high-confidence explicit DOM prices before generic text scan."""
    regex_price = _try_explicit_data_price_regex(html)
    if regex_price:
        logger.info("extract_pipeline: explicit-data-price-regex -> %s, url=%s", regex_price, url)
        return regex_price

    try:
        soup = BeautifulSoup(html[:500_000], "lxml")
    except Exception:
        logger.debug("Explicit price DOM parse failed", exc_info=True)
        return None

    _remove_non_primary_sections(soup)
    price = _try_price_attrs_in_scope(soup)
    if price:
        logger.info("extract_pipeline: explicit-price-attr -> %s, url=%s", price, url)
    return price


def _try_explicit_data_price_regex(html: str) -> str | None:
    """Safe, fast segment scanner for explicit data-price attributes."""
    if "data-price" not in html:
        return None
    # Use a simpler, non-backtracking regex search inside tag boundaries
    for match in re.finditer(r'data-price\s*=\s*[\'"](\d{5,12})(?:\.0+)?[\'"]', html[:150_000]):
        parsed = clean_price_value(match.group(1))
        if parsed and parsed.isdigit() and int(parsed) >= MIN_CREDIBLE_PRICE:
            # Locate the containing tag boundaries
            tag_start = html.rfind("<", 0, match.start())
            tag_end = html.find(">", match.end())
            if (
                tag_start != -1
                and tag_end != -1
                and tag_start < match.start()
                and tag_end >= match.end()
            ):
                tag_content = html[tag_start : tag_end + 1].lower()

                # Exclude if it's a combo, accessory, or option tag
                if any(
                    k in tag_content
                    for k in (
                        "combo",
                        "kem",
                        "kèm",
                        "accessory",
                        "phukien",
                        "option",
                        "variant",
                        "related",
                        "lien-quan",
                        "lienquan",
                        "suggest",
                        "buy-with",
                        "mua-kem",
                        "muakem",
                        "cung-loai",
                        "cungloai",
                        "owl-item",
                        "carousel-item",
                        "slide-item",
                        "product-item",
                        "item-option",
                        "gift",
                        "quà",
                        "vat-tu",
                        "vattu",
                        "vật tư",
                        "vậttư",
                    )
                ):
                    continue

                # Verify if class/tag contains a price keyword around the match
                start_idx = max(0, match.start() - 300)
                end_idx = min(len(html), match.end() + 300)
                snippet = html[start_idx:end_idx].lower()
                if any(
                    k in snippet for k in ("price", "gia", "giá", "final", "total", "total-price")
                ):
                    return parsed
    return None


def _try_price_attrs_in_scope(soup: BeautifulSoup) -> str | None:
    """Extract explicit price attributes from the primary product scope."""
    candidates: list[tuple[int, str]] = []
    for tag in soup.find_all(True):
        if not isinstance(tag, Tag):
            continue
        ident = _ancestor_identity(tag, depth=4)
        itemprop = str(tag.get("itemprop") or "")
        explicit_ident = f"{ident} itemprop={itemprop}"
        if not (
            _PRIMARY_PRICE_ATTR_HINTS_RE.search(ident)
            or _EXPLICIT_PRICE_ATTR_RE.search(explicit_ident)
        ):
            continue
        if _NON_PRICE_ATTR_HINTS_RE.search(ident):
            continue
        if _is_hidden_node(tag):
            continue

        score = 0
        if re.search(
            r"final|current|sale|special|new|khuyen|js-pro-total-price",
            ident,
            re.IGNORECASE,
        ):
            score += 30
        if re.search(r"price|gia", ident, re.IGNORECASE):
            score += 10
        if tag.get("itemprop") == "price":
            score += 20

        for attr in ("data-price", "content", "value"):
            raw = tag.get(attr)
            if not raw:
                continue
            if not _PLAIN_PRICE_ATTR_RE.match(str(raw)):
                continue
            parsed = clean_price_value(raw)
            if parsed and parsed.isdigit() and int(parsed) >= MIN_CREDIBLE_PRICE:
                candidates.append((score, parsed))

    if not candidates:
        return None

    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _is_hidden_node(tag: Tag) -> bool:
    current: Tag | None = tag
    depth = 0
    while current and getattr(current, "name", None) and depth < 4:
        style = str(current.get("style", "")).lower()
        if "display:none" in style or "display: none" in style:
            return True
        if "visibility:hidden" in style or "visibility: hidden" in style:
            return True
        classes = " ".join(current.get("class", []))
        if re.search(r"\b(hidden|hide|d-none|invisible)\b", classes, re.IGNORECASE):
            return True
        current = current.parent if hasattr(current, "parent") else None
        depth += 1
    return False


# ------------------------------------------------------------------
# Price validation
# ------------------------------------------------------------------


def _is_price_visible(price: str, html: str) -> bool:
    """Return True if the price value is visible in the page text."""
    if not price or not price.isdigit():
        return False

    val = int(price)
    formats = [
        price,
        f"{val:,}".replace(",", "."),  # 6.790.000
        f"{val:,}",  # 6,790,000
    ]

    try:
        soup = BeautifulSoup(html[:500_000], "lxml")
        for tag in soup(["script", "style", "meta", "link"]):
            tag.decompose()
        visible_text = soup.get_text(" ", strip=True)
    except Exception:
        visible_text = html

    normalized_text = _normalize_text(visible_text)

    for fmt in formats:
        if fmt in visible_text or fmt in normalized_text:
            return True

    return False


def _validate_price(price: str, html: str, *, url: str = "") -> str | None:
    """Validate an extracted price value.

    Returns the price if valid, "Liên hệ" if the page is actually
    contact-priced, or None if the price is suspicious garbage.
    """
    logger.info("PIPELINE_VALIDATE_CANDIDATE url=%s price=%s", url, price)
    # Non-numeric statuses pass through
    if not price or not price.isdigit():
        logger.info("PIPELINE_VALIDATE_ACCEPT_NON_NUMERIC url=%s price=%s", url, price)
        return price

    if _is_contact_price(html) and not _is_price_visible(price, html):
        logger.info("extract_pipeline: visible contact-price overrides %s, url=%s", price, url)
        logger.info("PIPELINE_VALIDATE_CONTACT_OVERRIDE url=%s price=%s", url, price)
        from price_crawler.core.constants import PRICE_CONTACT

        return PRICE_CONTACT

    value = int(price)

    # Suspiciously low → likely a spec number, not a real price
    if value < MIN_CREDIBLE_PRICE:
        logger.warning(
            "extract_pipeline: suspicious low price %s (< %d) → discarded, url=%s",
            price,
            MIN_CREDIBLE_PRICE,
            url,
        )
        logger.info(
            "PIPELINE_VALIDATE_REJECT url=%s price=%s reason=below_min_credible threshold=%d",
            url,
            price,
            MIN_CREDIBLE_PRICE,
        )
        return None

    logger.info("PIPELINE_VALIDATE_ACCEPT url=%s price=%s", url, price)
    return price


# ------------------------------------------------------------------
# ⓪a Discontinued product detection
# ------------------------------------------------------------------


def _is_discontinued(html: str) -> bool:
    """Check if the page indicates the product is permanently discontinued.

    Note: "hết hàng" (out of stock) is NOT treated as discontinued.
    Those pages may still display a price and we want to extract it.
    """
    import re

    # Only schema.org/Discontinued — NOT OutOfStock
    if re.search(r"schema\.org/Discontinued", html, re.IGNORECASE):
        return True

    # Check visible text in the main content area (first 50KB)
    lower = html[:50_000].lower()

    for phrase in DISCONTINUED_PHRASES:
        if phrase in lower:
            idx = lower.index(phrase)
            context = lower[max(0, idx - 200) : idx + 200]
            # Must be near product-related context, not in a review/comment
            if any(
                w in context
                for w in (
                    "sản phẩm",
                    "product",
                    "trạng thái",
                    "tình trạng",
                    "status",
                    "thông báo",
                    "notice",
                    "alert",
                    'class="',
                    "class='",
                )
            ):
                return True

    return False


# ------------------------------------------------------------------
# ① extruct — structured data
# ------------------------------------------------------------------


def _get_schema_item_name(item: Any) -> str | None:
    if not isinstance(item, dict):
        return None
    name = item.get("name")
    if not name:
        props = item.get("properties", {})
        if isinstance(props, dict):
            name = props.get("name")
    if isinstance(name, list):
        name = name[0] if name else None
    return str(name) if name else None


def _try_extruct(html: str, *, url: str = "", keyword: str = "") -> str | None:
    """Extract price from JSON-LD, Microdata, or OpenGraph via extruct."""
    try:
        import extruct
    except ImportError:
        logger.debug("extruct not installed, skipping")
        return None

    try:
        data = extruct.extract(
            html,
            base_url=url,
            syntaxes=["json-ld", "microdata", "opengraph"],
            uniform=True,
        )
    except Exception:
        logger.debug("extruct failed to parse HTML", exc_info=True)
        return None

    # JSON-LD — most reliable
    for item in data.get("json-ld", []):
        price = _extract_from_schema_item(item, keyword=keyword)
        if price:
            logger.info("extract_pipeline: extruct/json-ld → %s", price)
            return price

    # Microdata
    for item in data.get("microdata", []):
        price = _extract_from_schema_item(item, keyword=keyword)
        if price:
            logger.info("extract_pipeline: extruct/microdata → %s", price)
            return price

    # OpenGraph — product:price:amount
    for og in data.get("opengraph", []):
        for key in ("product:price:amount", "og:price:amount"):
            raw = og.get("properties", {}).get(key) or og.get(key)
            if raw:
                price = clean_price_value(raw)
                if price:
                    logger.info(
                        "extract_pipeline: extruct/opengraph → %s",
                        price,
                    )
                    return price

    return None


def _try_manual_json_ld(html: str, *, keyword: str = "") -> str | None:
    """Manual JSON-LD parsing fallback when extruct is not installed or fails."""
    try:
        soup = BeautifulSoup(html[:500_000], "lxml")
        scripts = []
        for tag in soup.find_all("script", type="application/ld+json"):
            text = tag.get_text()
            if text:
                scripts.append(text)
        if scripts:
            from price_crawler.extractors.price import extract_price_from_json_ld

            return extract_price_from_json_ld(scripts, keyword=keyword)
    except Exception:
        logger.debug("Manual JSON-LD parsing failed", exc_info=True)
    return None


def _extract_from_schema_item(item: Any, keyword: str = "") -> str | None:
    """Recursively extract price from a Schema.org item dict."""
    if not isinstance(item, dict):
        return None

    # If this is a Product node, verify name matches keyword
    node_type = str(item.get("@type") or item.get("type") or "").casefold()
    if "product" in node_type:
        name = _get_schema_item_name(item)
        if name and keyword and not _is_name_matching_keyword(name, keyword):
            logger.debug(
                "_extract_from_schema_item: skipping product with non-matching "
                "name=%s for keyword=%s",
                name,
                keyword,
            )
            return None

    # Use existing walk_json_ld which handles Product/Offer/AggregateOffer
    price = walk_json_ld(item, keyword=keyword)
    if price:
        return price

    # Also check flat microdata properties
    props = item.get("properties", {})
    if isinstance(props, dict):
        for key in ("lowPrice", "price", "highPrice"):
            raw = props.get(key)
            if isinstance(raw, list):
                raw = raw[0] if raw else None
            price = clean_price_value(raw)
            if price:
                return price

        # Check nested offers
        offers = props.get("offers", [])
        if isinstance(offers, list):
            for offer in offers:
                price = _extract_from_schema_item(offer, keyword=keyword)
                if price:
                    return price

    return None


# ------------------------------------------------------------------
# ①b DOM itemprop="price" fallback
# ------------------------------------------------------------------


def _try_dom_itemprop(html: str, *, url: str = "") -> str | None:
    """Directly find itemprop='price' elements in the DOM.

    extruct sometimes fails to parse microdata when the parent element
    has itemscope but no itemtype (common in Odoo / custom themes).
    This fallback uses BeautifulSoup to grab the price directly.
    """
    try:
        soup = BeautifulSoup(html[:300_000], "lxml")
        for tag in soup.find_all(attrs={"itemprop": "price"}):
            raw = tag.get("content") or tag.get_text(strip=True)
            if raw:
                price = clean_price_value(raw)
                if price and price != PRICE_CONTACT:
                    logger.info(
                        "extract_pipeline: dom-itemprop → %s, url=%s",
                        price,
                        url,
                    )
                    return price
    except Exception:
        logger.debug("DOM itemprop scan failed", exc_info=True)

    return None


# ------------------------------------------------------------------
# ①c data-product-tracking-info (Odoo e-commerce)
# ------------------------------------------------------------------


def _try_tracking_data(html: str, *, url: str = "") -> str | None:
    """Extract price from data-product-tracking-info attributes.

    Odoo e-commerce stores embed product info including price as JSON
    in data attributes like:
      data-product-tracking-info='{"price": 8950000.0, ...}'
    """
    import json as _json

    try:
        soup = BeautifulSoup(html[:300_000], "lxml")
        for tag in soup.find_all(
            attrs={"data-product-tracking-info": True},
        ):
            raw = tag["data-product-tracking-info"]
            try:
                data = _json.loads(raw)
            except (ValueError, _json.JSONDecodeError):
                continue
            raw_price = data.get("price")
            if raw_price is not None:
                price = clean_price_value(raw_price)
                if price and price != PRICE_CONTACT:
                    logger.info(
                        "extract_pipeline: tracking-data → %s, url=%s",
                        price,
                        url,
                    )
                    return price
    except Exception:
        logger.debug("tracking-data scan failed", exc_info=True)

    return None


# ------------------------------------------------------------------
# ② trafilatura cleaned text → smart scan
# ------------------------------------------------------------------


def _try_trafilatura_scan(html: str, *, keyword: str = "") -> str | None:
    """Clean HTML with trafilatura, then smart-scan the result."""
    try:
        import trafilatura
    except ImportError:
        logger.debug("trafilatura not installed, skipping")
        return None

    try:
        clean = trafilatura.extract(
            html,
            include_tables=True,
            include_links=False,
            include_images=False,
            include_formatting=False,
            no_fallback=True,
        )
    except Exception:
        logger.debug("trafilatura extraction failed", exc_info=True)
        return None

    if not clean or len(clean) < 20:
        return None

    # Wrap cleaned text in minimal HTML for BeautifulSoup
    wrapped = f"<div>{clean}</div>"
    soup = BeautifulSoup(wrapped, "lxml")
    price = smart_scan_price(soup, keyword=keyword)
    if price:
        logger.info("extract_pipeline: trafilatura+scan → %s", price)
        return price

    return None

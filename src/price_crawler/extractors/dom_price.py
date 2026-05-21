from __future__ import annotations

import logging
import re

from bs4 import BeautifulSoup, Tag

from price_crawler.core.constants import (
    CONTACT_PHRASES,
    DISCONTINUED_PHRASES,
    MIN_CREDIBLE_PRICE,
)
from price_crawler.extractors.dom_utils import (
    _PRICE_SCOPE_RE,
    _PRICE_TEXT_RE,
    _normalize_text,
    _primary_scope_candidates,
    _remove_non_primary_sections,
    _tag_identity,
)
from price_crawler.extractors.price import clean_price_value
from price_crawler.extractors.smart_scanner import smart_scan_price

logger = logging.getLogger(__name__)


def _try_primary_product_dom(html: str, *, url: str = "", keyword: str = "") -> str | None:
    """Extract visible price from the primary product-detail area."""
    try:
        soup = BeautifulSoup(html[:1_000_000], "lxml")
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
    scan_limit = min(len(html), 1_000_000)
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
    soup = None
    try:
        soup = BeautifulSoup(html[:scan_limit], "lxml")
        _price_class_re = re.compile(
            r"price|gia|giá|group-price|main-price|pro-price|box-price"
            r"|status|tinh-trang|tinhtrang|avail"
            r"|info-pro|detail-mid|khuyen.*mai|khuyenmai",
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
                        # Special case: promo/sale price is "Liên hệ" while
                        # the old/list price is numeric → page IS contact-priced.
                        if re.search(
                            r"(?:khuyen\s*m[aạ]i|uu\s*dai|sale|special)\s*"
                            r"(?::|\s)*\s*(?:lien\s*he|call|contact)",
                            normalized_tag_text,
                        ):
                            return True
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
        r"\b(?:gia(?:\s+[a-z]+){0,2}|price|tinh\s*trang)\s*:?\s*"
        r"(?:lien\s*he|lh|goi|call|contact)\b",
        re.IGNORECASE,
    )
    if soup:
        try:
            page_text = soup.get_text(" ", strip=True)
            normalized_page_text = _normalize_text(page_text)
            if _contact_text_re.search(normalized_page_text):
                return True
        except Exception:
            pass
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
        soup = BeautifulSoup(html[:1_000_000], "lxml")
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
    for match in re.finditer(r'data-price\s*=\s*[\'"](\d{5,12})(?:\.0+)?[\'"]', html[:1_000_000]):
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
        soup = BeautifulSoup(html[:1_000_000], "lxml")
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

"""Smart price scanner — finds prices by text pattern, not by CSS class.

Instead of hardcoding CSS selectors for each e-commerce site, this module
scans ALL visible elements on the page for text matching Vietnamese price
patterns (e.g. "2,750,000 VNĐ", "3.500.000₫").  Candidates are scored
by context (class/id hints, element depth, proximity to product markup)
and the best one is returned.

This makes the extractor site-agnostic — it works on ANY page that
displays a price in plain text, regardless of the CSS class names used.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass

from bs4 import BeautifulSoup, Tag

logger = logging.getLogger(__name__)

# Regex that matches Vietnamese price text in the wild.
# Captures formatted numbers like "2,750,000", "3.500.000", "2.990.000₫"
_VND_PRICE_RE = re.compile(
    r"""
    (\d{1,3}(?:[.,]\d{3}){1,2})   # formatted number: 2,750,000 or 3.500.000
    \s*(?:₫|đ|VNĐ|VND|vnđ|vnd)?   # optional currency suffix
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Words in class/id/attr that strongly suggest a price element.
_PRICE_HINTS = frozenset(
    {
        "price",
        "gia",
        "giá",
        "money",
        "amount",
        "cost",
        "sale",
        "special",
        "final",
        "current",
        "new",
        "product-price",
        "box-price",
        "pro-price",
        "price-show",
        "price_show",
    }
)

# Words in class/id that suggest it's NOT a product sale price.
# Words in class/id that suggest old/original price (before discount).
_OLD_PRICE_HINTS = frozenset(
    {
        "old",
        "original",
        "compare",
        "was",
        "regular",
        "list",
        "before",
        "gia-cu",
        "gia-goc",
        "price-old",
        "price-original",
        "price-compare",
        "price-was",
        "origin",
    }
)

_NEGATIVE_HINTS = frozenset(
    {
        "shipping",
        "fee",
        "total",
        "cart",
        "sum",
        "header",
        "footer",
        "nav",
        "menu",
        "sidebar",
        "banner",
        "comment",
        "review",
        "rating",
        "count",
        "qty",
        "phone",
        "tel",
        "hotline",
        "fax",
    }
)

_SALE_LABEL_RE = re.compile(
    r"\bgia\s*(?:khuyen\s*mai|uu\s*dai|sale|dac\s*biet|tot)\b"
    r"|\b(?:khuyen\s*mai|uu\s*dai)(?=\s*:?\s*\d)",
    re.IGNORECASE,
)

_CURRENT_PRICE_LABEL_RE = re.compile(
    r"gia\s*(ban|online|hien\s*tai)?\s*:|sale\s*price|current\s*price",
    re.IGNORECASE,
)

_OLD_LABEL_RE = re.compile(
    r"gia\s*(goc|niem\s*yet|thi\s*truong|cu)|regular\s*price|list\s*price",
    re.IGNORECASE,
)

_DISCOUNT_AMOUNT_LABEL_RE = re.compile(
    r"giam|tiet\s*kiem|voucher|coupon|qua\s*tang|tang\s*ngay|hoan\s*tien"
    r"|khuyen\s*mai(?!\s*:?\s*\d)|uu\s*dai(?!\s*:?\s*\d)",
    re.IGNORECASE,
)

_SPEC_TEXT_CLEANUP_RE = re.compile(
    r"\b\d+\s*(?:y|th|gb|g|mb|tb|d|v|in|tr|percent|%|đ|vnd|vnđ|am|pm|month|thang|tháng|nam|năm|year|ip|ah|mah|w|hz|khz|mhz|ghz|sheet|trang|anh|ảnh|phut|phút|ppm|ipm|s|min|page|tờ|to|t|ml|dpi|x|kb|mb/s|gb/s)\b",
    re.IGNORECASE,
)

_PHONE_LABEL_RE = re.compile(
    r"hotline|tong\s*dai|lien\s*he|tu\s*van|dien\s*thoai|phone|tel|call"
    r"|goi\s*mua|goi\s*hang|nhan\s*phim|showroom|ho\s*tro|fax",
    re.IGNORECASE,
)

_PHONE_NUMBER_CONTEXT_RE = re.compile(
    r"(?:\b(?:1800|1900)[.\s-]?\d{3,}|(?<![.\d,])0(?:2[48]|3|5|7|8|9)\d[.\s-]?\d)",
    re.IGNORECASE,
)


_DISCOUNT_ONLY_CONTEXT_RE = re.compile(
    r"\b(giam|tiet\s*kiem|tietkiem|save|saving|savings|voucher|coupon|qua\s*tang|tang\s*ngay|hoan\s*tien|qr|mua\s*kem"
    r"|phan\s*mem|may\s*huy|bo\s*luu\s*dien|ups|uu\s*dai(?!\s*:?\s*\d))\b",
    re.IGNORECASE,
)

_VIEWS_COUNT_RE = re.compile(
    r"\b(luot\s*xem|views?|click|truy\s*cap|views?\s*count|luot\s*truy\s*cap|luot\s*click|so\s*luot\s*xem)\b",
    re.IGNORECASE,
)

_ID_CONTEXT_RE = re.compile(
    r"\b(line_id|lineid|variant_id|variantid|product_id|productid|sku_id|skuid|option_id|optionid)\b",
    re.IGNORECASE,
)

# Common paper sizes and specifications that shouldn't be treated as product model conflicts
_IGNORED_MODEL_TOKENS = {
    # Paper sizes
    "a0",
    "a1",
    "a2",
    "a3",
    "a4",
    "a5",
    "a6",
    "a7",
    "a8",
    "a9",
    "b0",
    "b1",
    "b2",
    "b3",
    "b4",
    "b5",
    "b6",
    "f4",
    "letter",
    "legal",
    # Network/Wireless
    "2g",
    "3g",
    "4g",
    "5g",
    # Dimensions/Tech/Graphics
    "1d",
    "2d",
    "3d",
    "4k",
    "8k",
    # Voltage/Power/Current
    "12v",
    "24v",
    "110v",
    "220v",
}


@dataclass
class _Candidate:
    """A price candidate found on the page."""

    text: str  # raw text e.g. "2,750,000 VNĐ"
    value: int  # parsed numeric value e.g. 2750000
    score: float  # higher = more likely the real price
    source: str  # debug info: where it was found


def _get_element_tokens(tag: Tag) -> set[str]:
    """Collect class + id tokens of an element and its parents as a set.

    Returns individual tokens (words) so that 'bold' does NOT match 'old'.
    """
    tokens: set[str] = set()
    current: Tag | None = tag
    depth = 0
    while current and current.name and depth < 5:
        cls = current.get("class", [])
        if isinstance(cls, list):
            for c in cls:
                # Split compound classes like 'product-price' into
                # both 'product-price' and individual words.
                tokens.add(c.lower())
                for part in re.split(r"[-_]", c.lower()):
                    if part:
                        tokens.add(part)
        elif cls:
            tokens.add(str(cls).lower())
        tag_id = current.get("id", "")
        if tag_id:
            tokens.add(str(tag_id).lower())
            for part in re.split(r"[-_]", str(tag_id).lower()):
                if part:
                    tokens.add(part)
        current = current.parent if hasattr(current, "parent") else None
        depth += 1
    return tokens


def _score_candidate(tag: Tag, value: int) -> float:
    """Score a candidate element — higher is better."""
    score = 0.0
    tokens = _get_element_tokens(tag)

    # --- Hidden elements should be heavily penalized ---
    if _is_hidden(tag):
        score -= 50.0

    # --- Strikethrough / line-through = old price (strong signal) ---
    if _is_strikethrough(tag):
        score -= 40.0

    # --- <ins> tag = sale/new price (common HTML pattern) ---
    if _is_sale_tag(tag):
        score += 12.0

    nearby_text = _normalized_price_context(tag)
    if _PHONE_LABEL_RE.search(nearby_text):
        score -= 90.0
    elif _SALE_LABEL_RE.search(nearby_text):
        score += 75.0
    elif _CURRENT_PRICE_LABEL_RE.search(nearby_text):
        score += 18.0
    elif _DISCOUNT_AMOUNT_LABEL_RE.search(nearby_text):
        score -= 70.0
    elif _OLD_LABEL_RE.search(nearby_text):
        score -= 25.0

    score += _score_price_cluster(tag, value)

    # Positive hints in class/id
    if _PRICE_HINTS & tokens:
        score += 10.0

    # Negative hints — likely NOT the product price
    if _NEGATIVE_HINTS & tokens:
        score -= 15.0

    # "special" or "sale" in class → likely the current/discounted price
    if tokens & {
        "special",
        "sale",
        "new",
        "final",
        "current",
        "gia-km",
        "price-sale",
        "discount",
        "promo",
        "khuyen-mai",
        "khuyenmai",
        "gia-ban",
    }:
        score += 15.0

    # Old/original price class → the crossed-out price, penalize heavily
    if _OLD_PRICE_HINTS & tokens:
        score -= 30.0

    # Penalize very small or very large values (likely not product prices)
    if value < 10_000:
        score -= 10.0
    elif value > 200_000_000:
        score -= 5.0

    # Prefer values in the typical product price range (100k - 50M VND)
    if 100_000 <= value <= 50_000_000:
        score += 3.0

    # Prefer elements that are closer to body (shallow depth)
    depth = 0
    p = tag.parent
    while p and p.name:
        depth += 1
        p = p.parent
    if depth < 15:
        score += 1.0

    # Elements inside <main> or product-area get a bonus
    if tokens & {"product", "detail", "main", "content"}:
        score += 3.0

    # Has currency suffix in text → strong signal
    text = tag.get_text(strip=True)
    if any(c in text for c in ("₫", "đ", "VNĐ", "VND")):
        score += 8.0

    return score


def _is_spec_or_count_value(tag: Tag, raw: str) -> bool:
    """Return True if the candidate is immediately followed by a spec unit (e.g. 'trang', 'tờ')."""
    # Get the text of the tag and its parent
    texts = []
    if hasattr(tag, "get_text"):
        texts.append(tag.get_text(" ", strip=True))
    if tag.parent and hasattr(tag.parent, "get_text"):
        texts.append(tag.parent.get_text(" ", strip=True))

    # Normalize texts
    normalized_texts = [_normalize_label_text(t) for t in texts if t]

    # Clean up the raw price string to build a regex
    escaped_raw = re.escape(raw)
    clean_digits = re.sub(r"[^\d]", "", raw)
    patterns = [escaped_raw]
    if clean_digits != raw:
        patterns.append(re.escape(clean_digits))

    pattern_str = "|".join(patterns)

    # Regex to check if a spec unit or page unit follows the number.
    # E.g. "50.000 trang", "50.000 tờ", "50000/trang", "50000 page", "50000 sheets"
    unit_pattern = re.compile(
        rf"(?:{pattern_str})\s*(?:/|\\|-|−)?\s*(?:trang|to|sheet|page|pages|ban\s*in|clicks?|san\s*pham|sp|pcs|cai|chiếc|chiec|gr|kg|ml|l|m|met|mét|cm|mm|in|inch|inches|w|hz|dpi|gb|mb|tb|user|users|ban\s*ve|phut|phút|dong\s*phuc|dongphuc|tui|hop|hộp|thùng|thung|lon|chai|cặp|cap|set|bộ|bo)\b",
        re.IGNORECASE,
    )

    for nt in normalized_texts:
        if unit_pattern.search(nt):
            return True

    return False


def _is_noise_candidate(tag: Tag, raw: str) -> bool:
    """Return True for phone fragments or promo discount amounts."""
    if _is_spec_or_count_value(tag, raw):
        return True

    context = _normalized_price_context(tag)
    raw_digits = re.sub(r"[^\d]", "", raw)

    if _PHONE_LABEL_RE.search(context) or _PHONE_NUMBER_CONTEXT_RE.search(context):
        if not _has_price_sale_context(context):
            return True
        if raw_digits and len(raw_digits) <= 8:
            return True

    # Landline phone with area code: (024) 3747.1575, (028)3747.1575
    # These get parsed as 6-8 digit numbers that look like small prices.
    _landline = tag.get_text(" ", strip=True) if hasattr(tag, "get_text") else ""
    if re.search(r"\(\d{2,4}\)\s*\d{3,4}[.\-\s]\d{4}", _landline):
        return True
    # Also check the parent for landline context
    if tag.parent and hasattr(tag.parent, "get_text"):
        _parent_text = tag.parent.get_text(" ", strip=True)
        if re.search(r"\(\d{2,4}\)\s*\d{3,4}[.\-\s]\d{4}", _parent_text):
            return True

    if _DISCOUNT_ONLY_CONTEXT_RE.search(context) and not _has_price_sale_context(context):
        return True

    if _VIEWS_COUNT_RE.search(context):
        return True

    if _ID_CONTEXT_RE.search(context):
        return True

    return False


def _has_price_sale_context(context: str) -> bool:
    return bool(
        _SALE_LABEL_RE.search(context)
        or _CURRENT_PRICE_LABEL_RE.search(context)
        or re.search(r"\bgia\s*(ban|khuyen|online|sale|tot|dac\s*biet)\b", context)
    )


def _normalized_nearby_text(tag: Tag) -> str:
    """Return short accent-insensitive context around a price element."""
    for el in (tag.parent, getattr(tag.parent, "parent", None)):
        if el is None or not hasattr(el, "get_text"):
            continue
        text = el.get_text(" ", strip=True)
        if text and len(text) <= 300:
            context = text
            break
    else:
        context = ""

    decomposed = unicodedata.normalize("NFD", context)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("đ", "d").replace("Đ", "D")
    return re.sub(r"\s+", " ", ascii_text).casefold()


def _normalized_price_context(tag: Tag) -> str:
    """Return label context near the price, with mojibake repaired when possible."""
    context = ""
    fallback = tag.get_text(" ", strip=True) if hasattr(tag, "get_text") else ""
    current = tag
    for _ in range(4):
        if current is None or not hasattr(current, "get_text"):
            break
        text = current.get_text(" ", strip=True)
        if (
            text
            and len(text) <= 300
            and _has_meaningful_label_text(text)
            and len(_VND_PRICE_RE.findall(text)) == 1
        ):
            context = text
            break
        current = current.parent
    if not context:
        context = fallback

    try:
        context = context.encode("latin1").decode("utf-8")
    except UnicodeError:
        pass

    decomposed = unicodedata.normalize("NFD", context)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("\u0111", "d").replace("\u0110", "D")
    return re.sub(r"\s+", " ", ascii_text).casefold()


def _has_meaningful_label_text(text: str) -> bool:
    """Return True if text contains label words, not just a price + currency."""
    try:
        text = text.encode("latin1").decode("utf-8")
    except UnicodeError:
        pass

    decomposed = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("\u0111", "d").replace("\u0110", "D").casefold()
    ascii_text = _VND_PRICE_RE.sub(" ", ascii_text)
    ascii_text = re.sub(r"\b(vnd|vn?d)\b|[₫đ]", " ", ascii_text)
    ascii_text = re.sub(r"[^a-z]+", " ", ascii_text)
    return any(len(token) >= 2 for token in ascii_text.split())


def _is_value_labeled_as_discount(text: str, val: int) -> bool:
    """Return True only when a discount/savings label is *directly adjacent* to val.

    Uses a tight window (≤40 chars) between label and value to avoid false
    positives from two-column DOM layouts where ``get_text()`` flattens
    all labels first, then all values (e.g. "Tiết kiệm: 11.500.000 13.000.000 1.500.000").
    """
    normalized = _normalize_label_text(text)
    val_str = str(val)
    if len(val_str) < 4:
        return False
    parts = [val_str]
    parts.append(f"{val:,}".replace(",", "."))
    parts.append(f"{val:,}")
    escaped_parts = [re.escape(p) for p in parts]
    price_pattern = "|".join(escaped_parts)
    # Label keyword must appear within 40 chars before the value,
    # with NO other VND price in between.
    pattern = re.compile(
        rf"\b(?:tiet\s*kiem|tietkiem|giam|save|off|km|gift|voucher|coupon|uu\s*dai)\b"
        rf".{{0,40}}?(?:{price_pattern})",
        re.IGNORECASE,
    )
    for m in pattern.finditer(normalized):
        # Extract the text between label-end and value-start
        label_part = re.match(
            r"\b(?:tiet\s*kiem|tietkiem|giam|save|off|km|gift|voucher|coupon|uu\s*dai)\b",
            m.group(),
            re.IGNORECASE,
        )
        gap = m.group()[label_part.end() :]
        # Remove the value itself from the gap
        gap_before_val = re.sub(rf"(?:{price_pattern})$", "", gap)
        # If another VND price sits in the gap, the label is for that other price
        if _VND_PRICE_RE.search(gap_before_val):
            continue
        return True
    return False


def _score_price_cluster(tag: Tag, value: int) -> float:
    """Prefer the lower current price in compact old-price/discount clusters."""
    current: Tag | None = tag
    depth = 0
    while current and getattr(current, "name", None) and depth < 5:
        if hasattr(current, "get_text"):
            text = current.get_text(" ", strip=True)
            if text and len(text) <= 500 and _looks_like_discount_cluster(text):
                values = [
                    parsed
                    for raw in _VND_PRICE_RE.findall(text)
                    if (parsed := _parse_raw_price(raw)) is not None
                ]
                filtered_values = [v for v in values if not _is_value_labeled_as_discount(text, v)]
                unique_values = sorted(set(filtered_values))
                if 2 <= len(unique_values) <= 4:
                    if value == unique_values[0]:
                        return 35.0
                    if value > unique_values[0]:
                        return -25.0
        current = current.parent if hasattr(current, "parent") else None
        depth += 1
    return 0.0


def _looks_like_discount_cluster(text: str) -> bool:
    normalized = _normalize_label_text(text)
    return bool(
        re.search(r"[-−]?\s*\d{1,2}\s*%", normalized)
        or re.search(r"\bgiam\s*gia\b|\btiet\s*kiem\b|\bsale\b", normalized)
    )


def _normalize_label_text(text: str) -> str:
    try:
        text = text.encode("latin1").decode("utf-8")
    except UnicodeError:
        pass
    decomposed = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("\u0111", "d").replace("\u0110", "D")
    return re.sub(r"\s+", " ", ascii_text).casefold()


def _is_hidden(tag: Tag) -> bool:
    """Check if the element or a close ancestor is hidden."""
    for el in (tag, tag.parent, getattr(tag.parent, "parent", None)):
        if el is None or not hasattr(el, "attrs"):
            continue
        # Check style attribute for display:none or visibility:hidden
        style = str(el.get("style", "")).lower()
        if "display:none" in style or "display: none" in style:
            return True
        if "visibility:hidden" in style or "visibility: hidden" in style:
            return True
        # Check class names for hidden patterns
        classes = " ".join(el.get("class", [])).lower() if el.get("class") else ""
        if any(
            h in classes
            for h in ("hidden", "d-none", "hide", "invisible", "non_editable_mode_hidden")
        ):
            return True
    return False


def _is_strikethrough(tag: Tag) -> bool:
    """Check if the element has strikethrough styling (= old price)."""
    for el in (tag, tag.parent, getattr(tag.parent, "parent", None)):
        if el is None or not hasattr(el, "attrs"):
            continue
        style = str(el.get("style", "")).lower()
        if "line-through" in style:
            return True
        # <del>, <s>, <strike> tags
        if hasattr(el, "name") and el.name in ("del", "s", "strike"):
            return True
        # CSS class indicating strikethrough (e.g. Bootstrap
        # 'text-decoration-line-through' or custom 'line-through')
        classes = " ".join(el.get("class", [])).lower() if el.get("class") else ""
        if "line-through" in classes:
            return True
    return False


def _is_sale_tag(tag: Tag) -> bool:
    """Check if the element is inside a sale/discount wrapper.

    Common patterns:
    - <ins> tag (WordPress/WooCommerce sale price wrapper)
    - class containing 'sale', 'special', 'discount', 'promo'
    """
    for el in (tag, tag.parent, getattr(tag.parent, "parent", None)):
        if el is None or not hasattr(el, "attrs"):
            continue
        # <ins> tag is the standard sale price wrapper
        if hasattr(el, "name") and el.name == "ins":
            return True
        # Check class names for sale-related patterns
        classes = " ".join(el.get("class", [])).lower() if el.get("class") else ""
        if any(
            s in classes
            for s in (
                "sale",
                "special",
                "discount",
                "promo",
                "khuyen-mai",
                "gia-km",
                "price-new",
                "price-sale",
                "current-price",
            )
        ):
            return True
    return False


def _parse_raw_price(raw: str) -> int | None:
    """Parse a raw formatted price string to int, or None if invalid."""
    digits = re.sub(r"[^\d]", "", raw)
    if not digits or len(digits) < 4:
        return None
    # Filter phone numbers (10-11 digits starting with 0)
    if len(digits) in (10, 11) and digits.startswith("0"):
        return None
    value = int(digits)
    if value < 1_000 or value > 500_000_000:
        return None
    return value


def _get_significant_keyword_tokens(keyword: str) -> list[str]:
    # Normalize keyword
    kw = keyword.lower().strip()
    # Find model tokens (alphanumeric containing digits, e.g. "m211d", "2900")
    model_tokens = re.findall(r"\b[a-z]*\d+[a-z]*\b", kw)
    if model_tokens:
        return model_tokens
    # Fallback to significant words (length >= 3, skip generic terms like "may", "inn", "gia")
    skip_words = {"may", "in", "gia", "hp", "canon", "brother", "epson"}
    tokens = [t for t in re.findall(r"\b\w{3,}\b", kw) if t not in skip_words]
    return tokens


def _keyword_proximity_boost(tag: Tag, keyword: str) -> float:
    """Calculate proximity score and check for model conflicts."""
    if not keyword:
        return 0.0

    sig_tokens = _get_significant_keyword_tokens(keyword)
    if not sig_tokens:
        return 0.0

    # 1. Walk up to check for conflicts (shallow search)
    curr = tag
    for _level in range(4):  # Check up to 3 parent levels (level 0, 1, 2, 3)
        if curr is None:
            break
        if curr.name in ("main", "body", "html"):
            curr = curr.parent
            continue
        if hasattr(curr, "get_text"):
            text = curr.get_text(" ", strip=True).lower()
            if len(text) <= 1000:
                # Strip out formatted price patterns first
                clean_text = _VND_PRICE_RE.sub(" ", text)
                # Strip out specifications/units that could be mistaken
                # for model numbers (e.g. "12 tháng", "100 tờ")
                clean_text = _SPEC_TEXT_CLEANUP_RE.sub(" ", clean_text)
                all_models = re.findall(r"\b[a-z]*\d+[a-z]*\b", clean_text)
                # Ignore numeric tokens resembling prices (e.g. length >= 5 or starting with 0)
                # and ignore purely numeric tokens <= 2 digits (e.g. 1, 2, 12, 24)
                all_models = [
                    m
                    for m in all_models
                    if not (m.isdigit() and (len(m) >= 5 or m.startswith("0") or len(m) <= 2))
                    and m not in _IGNORED_MODEL_TOKENS
                ]

                conflicts = [m for m in all_models if m not in sig_tokens]
                if conflicts:
                    # Conflicting model found in a small nearby container -> related product!
                    return -35.0
        curr = curr.parent

    # 2. Walk up to find the target keyword (broader search)
    curr = tag
    for _level in range(6):
        if curr is None:
            break
        if hasattr(curr, "get_text"):
            text = curr.get_text(" ", strip=True).lower()
            if any(t in text for t in sig_tokens):
                # Target token found in ancestor!
                return 15.0
        curr = curr.parent

    # If target tokens are not found in any ancestor, it is likely far from
    # the main product details.
    return -15.0


def smart_scan_price(soup: BeautifulSoup, *, keyword: str = "") -> str | None:
    """Scan all elements for VND price text and return the best candidate.

    Returns the price as a digit string (e.g. "2750000"), or None.
    """
    candidates: list[_Candidate] = []

    # Scan all text-bearing elements
    for tag in soup.find_all(
        [
            "span",
            "p",
            "div",
            "strong",
            "b",
            "em",
            "ins",
            "del",
            "h1",
            "h2",
            "h3",
            "h4",
            "td",
            "li",
            "label",
            "a",
            "small",
            "bdi",
            "mark",
            "data",
            "time",
            "section",
        ],
    ):
        # Use tag.string for leaf nodes (no child tags) — avoids
        # parent containers aggregating text from ALL children which
        # would mix hidden/visible prices together.
        if tag.string:
            text = tag.string.strip()
        else:
            # For elements with children, only use direct text nodes
            direct_texts = [
                t.strip() for t in tag.find_all(string=True, recursive=False) if t.strip()
            ]
            text = " ".join(direct_texts) if direct_texts else None

        if not text or len(text) > 200:
            continue

        # Find all price-like patterns in this element's text
        for match in _VND_PRICE_RE.finditer(text):
            raw = match.group(1)
            value = _parse_raw_price(raw)
            if value is None:
                continue
            if _is_noise_candidate(tag, raw):
                continue

            score = _score_candidate(tag, value)
            if keyword:
                score += _keyword_proximity_boost(tag, keyword)

            source_tokens = ", ".join(sorted(_get_element_tokens(tag)))[:80]
            candidates.append(
                _Candidate(
                    text=text[:100],
                    value=value,
                    score=score,
                    source=f"<{tag.name}> tokens=[{source_tokens}]",
                )
            )

    if not candidates:
        return None

    # Sort by score desc only — among same-score candidates, keep
    # insertion order (first occurrence on page is usually the main price).
    candidates.sort(key=lambda c: -c.score)

    best = candidates[0]
    if best.score < 0:
        logger.info(
            "Smart scan: rejected %s (score=%.1f, source=%s) from %d candidates",
            best.value,
            best.score,
            best.source,
            len(candidates),
        )
        return None

    logger.info(
        "Smart scan: picked %s (score=%.1f, source=%s) from %d candidates",
        best.value,
        best.score,
        best.source,
        len(candidates),
    )

    # Log top 3 for debugging
    for i, c in enumerate(candidates[:3]):
        logger.debug(
            "  Candidate #%d: value=%d score=%.1f text='%s' source=%s",
            i,
            c.value,
            c.score,
            c.text,
            c.source,
        )

    return str(best.value)

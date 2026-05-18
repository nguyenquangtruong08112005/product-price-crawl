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
    r"gia\s*(khuyen\s*mai|uu\s*dai|sale|dac\s*biet|tot)",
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
    r"|khuyen\s*mai(?!\s*:?\s*\d)",
    re.IGNORECASE,
)

_PHONE_LABEL_RE = re.compile(
    r"hotline|tong\s*dai|lien\s*he|tu\s*van|dien\s*thoai|phone|tel|call"
    r"|goi\s*mua|goi\s*hang|nhan\s*phim|showroom|ho\s*tro|bao\s*hanh|fax",
    re.IGNORECASE,
)

_PHONE_NUMBER_CONTEXT_RE = re.compile(
    r"(?:\b(?:1800|1900)[.\s-]?\d{3,}|\b0(?:2[48]|3|5|7|8|9)\d[.\s-]?\d)",
    re.IGNORECASE,
)

_DISCOUNT_ONLY_CONTEXT_RE = re.compile(
    r"\b(giam|voucher|coupon|qua\s*tang|tang\s*ngay|hoan\s*tien|qr|mua\s*kem"
    r"|phan\s*mem|may\s*huy|bo\s*luu\s*dien|ups|uu\s*dai)\b",
    re.IGNORECASE,
)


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


def _is_noise_candidate(tag: Tag, raw: str) -> bool:
    """Return True for phone fragments or promo discount amounts."""
    context = _normalized_price_context(tag)
    raw_digits = re.sub(r"[^\d]", "", raw)

    if _PHONE_LABEL_RE.search(context) or _PHONE_NUMBER_CONTEXT_RE.search(context):
        if not _has_price_sale_context(context):
            return True
        if raw_digits and len(raw_digits) <= 8:
            return True

    if _DISCOUNT_ONLY_CONTEXT_RE.search(context) and not _has_price_sale_context(context):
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
    for el in (tag, tag.parent, getattr(tag.parent, "parent", None)):
        if el is None or not hasattr(el, "get_text"):
            continue
        text = el.get_text(" ", strip=True)
        if (
            text
            and len(text) <= 300
            and _has_meaningful_label_text(text)
            and len(_VND_PRICE_RE.findall(text)) == 1
        ):
            context = text
            break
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
                unique_values = sorted(set(values))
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


def smart_scan_price(soup: BeautifulSoup) -> str | None:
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

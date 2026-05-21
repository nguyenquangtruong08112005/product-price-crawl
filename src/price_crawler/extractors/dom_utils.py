from __future__ import annotations

import re
import unicodedata

from bs4 import BeautifulSoup, Tag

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
    r"|popular|seen|recent|history|best-seller|bestseller|hot"
    r"|product-layout|product-thumb|product-card",
    re.IGNORECASE,
)

_PRODUCT_LIST_IDENTITY_RE = re.compile(
    r"sanpham|product-list|list-product|product-grid|grid-product|category-products"
    r"|pro-list|list-pro|pro-grid|grid-pro|product-item"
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
    r"san\s*pham\s*(lien\s*quan|tuong\s*tu|cung\s*loai|cung\s*phan\s*khuc|cung\s*tam"
    r"|thuong\s*duoc\s*mua\s*kem|thuong\s*mua\s*kem)"
    r"|uu\s*dai\s*khi\s*mua\s*kem|mua\s*kem|phu\s*kien|vat\s*tu|combo|chon\s*mua\s*san\s*pham\s*khac",
    re.IGNORECASE,
)

_RELATED_TEXT_RE = re.compile(
    _RELATED_TEXT_RE.pattern
    + r"|s[aả]n\s*ph[aẩ]m\s*c[uù]ng\s*ph[aâ]n\s*kh[uú]c\s*gi[aá]"
    + r"|san\s*pham\s*cung\s*phan\s*khuc\s*gia|cung\s*phan\s*khuc\s*gia|cung\s*tam\s*gia",
    re.IGNORECASE,
)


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

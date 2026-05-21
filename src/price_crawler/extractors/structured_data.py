from __future__ import annotations

import logging
from typing import Any

from bs4 import BeautifulSoup, Tag

from price_crawler.core.constants import PRICE_CONTACT
from price_crawler.extractors.dom_utils import (
    _PRIMARY_SCOPE_HINTS,
    _get_text_head,
    _html_title,
    _remove_non_primary_sections,
)
from price_crawler.extractors.price import (
    _is_name_matching_keyword,
    clean_price_value,
    walk_json_ld,
)

logger = logging.getLogger(__name__)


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
            raw = _get_opengraph_value(og, key)
            if raw:
                title = (
                    _get_opengraph_value(og, "og:title")
                    or _get_opengraph_value(og, "title")
                    or _html_title(html)
                )
                if title and keyword and not _is_name_matching_keyword(str(title), keyword):
                    logger.debug(
                        "extract_pipeline: skip opengraph price for "
                        "non-matching title=%s keyword=%s",
                        title,
                        keyword,
                    )
                    continue
                price = clean_price_value(raw)
                if price:
                    logger.info(
                        "extract_pipeline: extruct/opengraph → %s",
                        price,
                    )
                    return price

    return None


def _get_opengraph_value(og: Any, key: str) -> Any:
    """Return one OpenGraph property value from extruct's varying shapes."""
    if not isinstance(og, dict):
        return None

    direct = og.get(key)
    if direct:
        return direct[0] if isinstance(direct, list) and direct else direct

    props = og.get("properties", {})
    if isinstance(props, dict):
        raw = props.get(key)
        return raw[0] if isinstance(raw, list) and raw else raw

    if isinstance(props, list):
        for item in props:
            if isinstance(item, (list, tuple)) and len(item) >= 2 and item[0] == key:
                raw = item[1]
                return raw[0] if isinstance(raw, list) and raw else raw
            if isinstance(item, dict) and item.get("property") == key:
                raw = item.get("content") or item.get("value")
                return raw[0] if isinstance(raw, list) and raw else raw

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


def _try_dom_itemprop(html: str, *, url: str = "", keyword: str = "") -> str | None:
    """Directly find itemprop='price' elements in the DOM.

    extruct sometimes fails to parse microdata when the parent element
    has itemscope but no itemtype (common in Odoo / custom themes).
    This fallback uses BeautifulSoup to grab the price directly.
    """
    try:
        soup = BeautifulSoup(html[:300_000], "lxml")
        _remove_non_primary_sections(soup)
        for tag in soup.find_all(attrs={"itemprop": "price"}):
            if not _itemprop_price_matches_keyword(tag, soup, keyword):
                logger.debug(
                    "extract_pipeline: skip dom-itemprop price outside keyword scope url=%s",
                    url,
                )
                continue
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


def _itemprop_price_matches_keyword(tag: Tag, soup: BeautifulSoup, keyword: str = "") -> bool:
    if not keyword:
        return True

    for ancestor in tag.parents:
        if not isinstance(ancestor, Tag):
            continue
        if ancestor.name in ("body", "html", "[document]"):
            break

        attrs = " ".join(
            str(value)
            for value in (
                ancestor.get("id", ""),
                " ".join(ancestor.get("class", [])),
                ancestor.get("itemtype", ""),
                ancestor.get("itemprop", ""),
            )
        )
        productish = (
            ancestor.has_attr("itemscope")
            or "product" in attrs.casefold()
            or bool(_PRIMARY_SCOPE_HINTS.search(attrs))
        )
        if not productish:
            continue

        name = _extract_scope_name(ancestor)
        if name:
            return _is_name_matching_keyword(name, keyword)

        return _is_name_matching_keyword(_get_text_head(ancestor, 800), keyword)

    h1_el = soup.find("h1")
    if h1_el:
        return _is_name_matching_keyword(h1_el.get_text(" ", strip=True), keyword)

    return False


def _extract_scope_name(scope: Tag) -> str | None:
    for selector in (
        '[itemprop="name"]',
        "h1",
        ".product-name",
        ".product-title",
        ".pro-name",
        ".p-name",
        ".title-product",
    ):
        name_el = scope.select_one(selector)
        if name_el:
            name = (
                name_el.get("content") or name_el.get("title") or name_el.get_text(" ", strip=True)
            )
            if name:
                return str(name)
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

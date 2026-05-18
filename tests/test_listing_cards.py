"""Tests for Phase 4: listing extraction with product cards and prices."""

from price_crawler.extractors.listing import (
    ProductCard,
    extract_product_cards,
    extract_product_links,
)


def _card_html(products: list[dict]) -> str:
    """Build a realistic listing page with product cards.

    Each product dict can have: href, name, price, old_price, phone.
    """
    cards = []
    for p in products:
        parts = []
        parts.append(f'<a href="{p["href"]}">{p.get("name", "Product")}</a>')
        if p.get("old_price"):
            parts.append(f'<span class="price-old"><del>{p["old_price"]}</del></span>')
        if p.get("price"):
            parts.append(f'<span class="price">{p["price"]}</span>')
        if p.get("phone"):
            parts.append(f"<span>Hotline: {p['phone']}</span>")
        if p.get("itemprop_price"):
            parts.append(f'<span itemprop="price" content="{p["itemprop_price"]}"></span>')
        cards.append(f'<div class="product-card">{"".join(parts)}</div>')
    return f"<html><body>{''.join(cards)}</body></html>"


# ── ProductCard extraction ────────────────────────────────────────


def test_extract_product_cards_with_listing_prices():
    """Cards with visible prices should have listing_price populated."""
    html = _card_html(
        [
            {
                "href": "/may-in-canon-lbp-246dw",
                "name": "Máy in Canon LBP 246DW",
                "price": "3.990.000₫",
            },
            {
                "href": "/may-in-canon-lbp-246dw-nk",
                "name": "Máy in Canon LBP 246DW NK",
                "price": "4.250.000₫",
            },
        ]
    )
    cards = extract_product_cards(
        html,
        base_url="https://hacom.vn/search?q=246dw",
        keyword="246dw",
        limit=10,
    )
    assert len(cards) == 2
    assert cards[0].listing_price == "3990000"
    assert cards[1].listing_price == "4250000"
    assert not cards[0].needs_detail
    assert not cards[1].needs_detail


def test_card_without_price_needs_detail():
    """Cards without a price should be marked needs_detail=True."""
    html = _card_html(
        [
            {
                "href": "/may-in-canon-lbp-246dw",
                "name": "Máy in Canon LBP 246DW",
            },
        ]
    )
    cards = extract_product_cards(
        html,
        base_url="https://hacom.vn/search?q=246dw",
        keyword="246dw",
        limit=10,
    )
    assert len(cards) == 1
    assert cards[0].listing_price is None
    assert cards[0].needs_detail is True


def test_itemprop_price_is_preferred():
    """itemprop='price' should be extracted even without a price class."""
    html = _card_html(
        [
            {
                "href": "/may-in-canon-lbp-246dw",
                "name": "Máy in Canon LBP 246DW",
                "itemprop_price": "3990000",
            },
        ]
    )
    cards = extract_product_cards(
        html,
        base_url="https://hacom.vn/search?q=246dw",
        keyword="246dw",
        limit=10,
    )
    assert len(cards) == 1
    assert cards[0].listing_price == "3990000"
    assert not cards[0].needs_detail


# ── Old price / current price pair ────────────────────────────────


def test_old_price_is_ignored_current_price_used():
    """Struck-through old prices should be skipped; current price kept."""
    html = _card_html(
        [
            {
                "href": "/may-in-canon-lbp-246dw",
                "name": "Máy in Canon LBP 246DW",
                "old_price": "5.500.000₫",
                "price": "3.990.000₫",
            },
        ]
    )
    cards = extract_product_cards(
        html,
        base_url="https://hacom.vn/search?q=246dw",
        keyword="246dw",
        limit=10,
    )
    assert len(cards) == 1
    # Should use the current price, NOT the old one
    assert cards[0].listing_price == "3990000"


# ── Hotline / phone number avoidance ──────────────────────────────


def test_phone_number_not_mistaken_for_price():
    """Phone numbers (10-11 digits starting with 0) must not be treated as prices."""
    html = _card_html(
        [
            {
                "href": "/may-in-canon-lbp-246dw",
                "name": "Máy in Canon LBP 246DW",
                "phone": "0912.345.678",
                "price": "3.990.000₫",
            },
        ]
    )
    cards = extract_product_cards(
        html,
        base_url="https://hacom.vn/search?q=246dw",
        keyword="246dw",
        limit=10,
    )
    assert len(cards) == 1
    assert cards[0].listing_price == "3990000"


def test_card_with_only_phone_needs_detail():
    """A card containing only a phone number should need detail page."""
    html = """
    <html><body>
    <div class="product-card">
        <a href="/may-in-canon-lbp-246dw">Máy in Canon LBP 246DW</a>
        <span>Hotline: 1900.6026</span>
    </div>
    </body></html>
    """
    cards = extract_product_cards(
        html,
        base_url="https://hacom.vn/search?q=246dw",
        keyword="246dw",
        limit=10,
    )
    assert len(cards) == 1
    assert cards[0].needs_detail is True


# ── Accessory filtering ──────────────────────────────────────────


def test_accessory_cards_are_filtered_out():
    """Ink, toner, drum accessories should not appear in results."""
    html = _card_html(
        [
            {
                "href": "/may-in/may-in-laser-brother-dcp-b7640dw/",
                "name": "Máy in Brother DCP-B7640DW",
                "price": "5.990.000₫",
            },
            {
                "href": "/may-in/hop-muc-brother-tnb027/",
                "name": "Hộp mực Brother TNB027",
                "price": "990.000₫",
            },
            {
                "href": "/may-in/trong-tu-brother-drb027/",
                "name": "Trống từ Brother DRB027",
                "price": "1.200.000₫",
            },
        ]
    )
    cards = extract_product_cards(
        html,
        base_url="https://shop.test/search?q=7640dw",
        keyword="7640dw",
        limit=10,
    )
    assert len(cards) == 1
    assert "b7640dw" in cards[0].url.lower()


# ── ProductCard.has_valid_price ───────────────────────────────────


def test_product_card_has_valid_price():
    card = ProductCard(url="https://x.test/p", listing_price="3990000")
    assert card.has_valid_price is True


def test_product_card_contact_price_is_invalid():
    card = ProductCard(url="https://x.test/p", listing_price="Liên hệ")
    assert card.has_valid_price is False


def test_product_card_low_price_is_invalid():
    card = ProductCard(url="https://x.test/p", listing_price="10000")
    assert card.has_valid_price is False


def test_product_card_no_price_is_invalid():
    card = ProductCard(url="https://x.test/p", listing_price=None)
    assert card.has_valid_price is False


# ── Legacy wrapper backward compatibility ─────────────────────────


def test_extract_product_links_backward_compatible():
    """The old extract_product_links API should still work."""
    html = _card_html(
        [
            {
                "href": "/may-in-canon-lbp-246dw",
                "name": "Máy in Canon LBP 246DW",
                "price": "3.990.000₫",
            },
        ]
    )
    urls = extract_product_links(
        html,
        base_url="https://hacom.vn/search?q=246dw",
        keyword="246dw",
        limit=5,
    )
    assert len(urls) == 1
    assert "246dw" in urls[0].lower()
    assert isinstance(urls[0], str)

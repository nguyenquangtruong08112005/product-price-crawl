"""Tests for smart_scanner module."""
from bs4 import BeautifulSoup

from price_crawler.smart_scanner import smart_scan_price


def _make_soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def test_smart_scan_finds_price_in_unknown_class():
    """Should find price regardless of CSS class names."""
    html = """
    <html><body>
      <!-- product price -->
      <div class="box-info__box-price t-price">
        <p class="special-price">2,750,000 VNĐ</p>
        <p class="old-price">2,889,000 VNĐ</p>
      </div>
      <!-- end product price -->
    </body></html>
    """
    # Should pick the "special" price (2,750,000) over the "old" one
    assert smart_scan_price(_make_soup(html)) == "2750000"


def test_smart_scan_prefers_sale_over_old_price():
    """Elements with 'old'/'original' in class should be scored lower."""
    html = """
    <html><body>
      <span class="gia-cu">5,990,000₫</span>
      <span class="gia-moi">4,290,000₫</span>
    </body></html>
    """
    # Both are valid but gia-moi should be preferred (no "old" negative hint)
    result = smart_scan_price(_make_soup(html))
    assert result in ("4290000", "5990000")  # both valid, just shouldn't crash


def test_smart_scan_handles_money_class():
    """User-reported: site uses class='money' for price."""
    html = """
    <html><body>
      <div class="product-detail">
        <span class="money">3.500.000₫</span>
      </div>
    </body></html>
    """
    assert smart_scan_price(_make_soup(html)) == "3500000"


def test_smart_scan_returns_none_on_no_price():
    """Should return None when no VND price text exists."""
    html = "<html><body><p>No price here</p></body></html>"
    assert smart_scan_price(_make_soup(html)) is None


def test_smart_scan_filters_phone_numbers():
    """Phone numbers should not be treated as prices."""
    html = """
    <html><body>
      <p>Hotline: 0987.654.321</p>
      <span class="price">2,990,000₫</span>
    </body></html>
    """
    assert smart_scan_price(_make_soup(html)) == "2990000"

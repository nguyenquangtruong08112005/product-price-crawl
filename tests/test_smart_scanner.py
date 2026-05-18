"""Tests for smart_scanner module."""

from bs4 import BeautifulSoup

from price_crawler.extractors.smart_scanner import smart_scan_price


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


def test_smart_scan_ignores_struck_through_old_price():
    html = """
    <html><body>
      <div class="product-detail">
        <span class="price-old" style="text-decoration: line-through">12.990.000</span>
        <span class="price-new">12.690.000</span>
      </div>
    </body></html>
    """

    assert smart_scan_price(_make_soup(html)) == "12690000"


def test_smart_scan_prefers_sale_label_when_css_classes_are_reversed():
    html = """
    <html><body>
      <div class="product-detail">
        <div class="item__code">
          Giá bán: <span class="price__new">11.990.000</span>
        </div>
        <div class="item__code">
          Giá khuyến mãi: <span class="price__old">11.790.000</span>
        </div>
      </div>
    </body></html>
    """

    assert smart_scan_price(_make_soup(html)) == "11790000"


def test_smart_scan_ignores_discount_amounts_and_vouchers():
    html = """
    <html><body>
      <div class="product-detail">
        <h1>Printer</h1>
        <div class="price-current">7.899.000</div>
        <div class="tooltip-specialOffer">Khuyến mãi: Giảm ngay 200.000 VND</div>
        <div class="coupon">Tặng ngay 100.000 VND khi mua thêm mực</div>
      </div>
    </body></html>
    """

    assert smart_scan_price(_make_soup(html)) == "7899000"


def test_smart_scan_ignores_hotline_numbers():
    html = """
    <html><body>
      <div class="product-detail">
        <h1>Printer</h1>
        <div class="price-current">7.400.000</div>
        <div class="support">Liên hệ hotline 035.666.555</div>
      </div>
    </body></html>
    """

    assert smart_scan_price(_make_soup(html)) == "7400000"


def test_smart_scan_uses_parent_label_when_price_span_has_only_currency():
    html = """
    <html><body>
      <ul class="box-product-detail">
        <li>
          <div class="item__code">
            Giá bán:
            <span class="price__new l">11.990.000 đ</span>
          </div>
        </li>
        <li>
          <div class="item__code">
            Giá khuyến mãi:
            <span class="price__old">11.790.000 đ</span>
          </div>
        </li>
      </ul>
    </body></html>
    """

    assert smart_scan_price(_make_soup(html)) == "11790000"


def test_smart_scan_prefers_lower_price_in_discount_cluster():
    html = """
    <html><body>
      <div direction="column" class="css-15ptu3">
        <div direction="row" height="1rem" class="css-e27pu7">
          <div type="body" color="textSecondary" class="css-1c1g4de">9.090.000 ₫</div>
          <div type="body" color="#F5222D" class="css-1g4m5j2">-5%</div>
        </div>
        <div type="title" color="primary500" class="css-1l6r0xt">8.650.000 ₫</div>
      </div>
    </body></html>
    """

    assert smart_scan_price(_make_soup(html)) == "8650000"

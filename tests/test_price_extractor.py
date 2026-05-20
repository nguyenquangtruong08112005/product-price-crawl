from price_crawler.extractors.pipeline import extract_price_from_html
from price_crawler.extractors.price import (
    clean_price_value,
    extract_price_from_json_ld,
    extract_price_from_text,
    format_vnd,
)


def test_extract_price_from_json_ld_product_offer():
    scripts = [
        """
        {
          "@context": "https://schema.org",
          "@type": "Product",
          "name": "Printer",
          "offers": {"@type": "Offer", "price": "3500000"}
        }
        """
    ]

    assert extract_price_from_json_ld(scripts) == "3500000"


def test_extract_price_from_json_ld_aggregate_offer():
    scripts = [
        """
        {
          "@type": "AggregateOffer",
          "lowPrice": "3.490.000"
        }
        """
    ]

    assert extract_price_from_json_ld(scripts) == "3490000"


def test_clean_price_value_handles_million_text():
    assert clean_price_value("3.5 triệu") == "3500000"


def test_extract_price_from_text_formats():
    assert extract_price_from_text("Giá bán: 3.500.000đ") == "3500000"
    assert extract_price_from_text("Price 3,500,000 VND") == "3500000"
    assert extract_price_from_text("Chỉ từ 3.5 triệu") == "3500000"


def test_extract_price_from_text_contact_and_na():
    assert extract_price_from_text("Vui lòng liên hệ để biết giá") == "Liên hệ"
    assert extract_price_from_text("Bài review máy in không có giá") == "Không có sản phẩm"


def test_clean_price_value_handles_price_range():
    """Shopee-style price ranges should extract the first (lower) price."""
    assert clean_price_value("2,990,000 - 3,500,000") == "2990000"
    assert clean_price_value("2.990.000 – 3.500.000₫") == "2990000"
    assert clean_price_value("1.200.000 ~ 1.500.000") == "1200000"


def test_clean_price_value_filters_phone_numbers():
    """Phone numbers (10-11 digits starting with 0) should not be treated as prices."""
    assert clean_price_value("0987654321") is None
    assert clean_price_value("02412345678") is None
    # But a real 7-digit price is fine
    assert clean_price_value("3500000") == "3500000"


def test_clean_price_value_does_not_concatenate_multiple_prices():
    assert clean_price_value("9.290.0004.990.000") == "9290000"
    assert clean_price_value("6.690.000.125.890.000") == "6690000"
    assert clean_price_value("7.490.000.106.790.000") == "7490000"


def test_extract_price_from_text_handles_adjacent_price_tokens():
    assert extract_price_from_text("Gia niem yet 9.290.000 Gia khuyen mai 4.990.000") == "4990000"
    assert extract_price_from_text("Gia ban 6.690.000.125.890.000") == "6690000"


def test_format_vnd():
    assert format_vnd("3500000") == "3.500.000"
    assert format_vnd("Liên hệ") == "Liên hệ"


def test_extract_price_prefers_primary_dom_sale_price_over_bad_json_ld_and_related():
    html = """
    <html><body>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org/",
        "@type": "Product",
        "name": "Canon MF657Cdw",
        "offers": {
          "@type": "Offer",
          "priceCurrency": "VND",
          "price": "10200000"
        }
      }
      </script>
      <div class="grid-pro-detail content-cart">
        <div class="right-pro-detail">
          <h1>Canon MF657Cdw</h1>
          <div class="attr-content-pro-detail old-price">Gia ban: 12.990.000</div>
          <div class="attr-content-pro-detail">
            <span class="price-new-pro-detail">12.690.000</span>
          </div>
        </div>
      </div>
      <section class="related-products">
        <div class="product-price1">
          <span class="price-old">10.200.000</span>
          <span class="price-new">9.900.000</span>
        </div>
      </section>
    </body></html>
    """

    assert extract_price_from_html(html) == "12690000"


def test_extract_price_ignores_related_products_inside_main_scope():
    html = """
    <html><body>
      <main id="main">
        <div class="main-content">
          <h1>Canon MF657Cdw</h1>
          <div>Gia niem yet: 14,750,000 vn</div>
          <div>Giam gia: 29%</div>
          <div>Gia ban: 10,500,000</div>
          <button>Mua ngay</button>
          <div id="splq">
            San pham lien quan
            <div>Canon LBP 456W Gia uu dai: 22,500,000</div>
          </div>
        </div>
      </main>
    </body></html>
    """

    assert extract_price_from_html(html) == "10500000"


def test_extract_price_contact_zone_overrides_stale_json_ld():
    html = """
    <html><body>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org/",
        "@type": "Product",
        "name": "Brother MFC-B7810DW",
        "offers": {"@type": "Offer", "price": "6790000"}
      }
      </script>
      <main>
        <h1>Brother MFC-B7810DW</h1>
        <a class="product_price_confirm">Hang sap ve lien he 1800.6800 nhan phim 1</a>
      </main>
    </body></html>
    """

    assert extract_price_from_html(html) == "Liên hệ"


def test_extract_price_primary_price_beats_secondary_contact_zone():
    html = """
    <html><body>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org/",
        "@type": "Product",
        "name": "Brother MFC-B7810DW",
        "offers": {"@type": "Offer", "price": "6790000"}
      }
      </script>
      <main>
        <h1>Brother MFC-B7810DW</h1>
        <div class="nk2020-pdp-price">
          <div class="product_info_price_value-final">
            <span class="nk-price-final" data-price="6790000.000000">6.790.000đ</span>
          </div>
          <div class="price_promotion">
            <span class="nk-product-discount-percent">-6%</span>
            <div class="product_info_price_value-real"><span>7.190.000đ</span></div>
          </div>
        </div>
        <div class="product_price_confirm s-flag">
          <p class="contact">LIÊN HỆ <a href="tel:1800.6800">1800.6800</a> NHẤN PHÍM 1</p>
        </div>
      </main>
    </body></html>
    """

    assert extract_price_from_html(html) == "6790000"


def test_extract_price_support_hotline_does_not_override_real_price():
    html = """
    <html><body>
      <main>
        <h1>Canon LBP 243DW</h1>
        <div class="product-detail">
          <p class="price-current">7.400.000</p>
          <div class="support">Lien he hotline 035.666.555</div>
        </div>
      </main>
    </body></html>
    """

    assert extract_price_from_html(html) == "7400000"


def test_extract_price_prefers_promotional_label_over_plain_sale_label():
    html = """
    <html><body>
      <main>
        <h1>Canon MF657CDW</h1>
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
      </main>
    </body></html>
    """

    assert extract_price_from_html(html) == "11790000"


def test_extract_price_ignores_same_price_segment_related_products():
    html = """
    <html><body>
      <main>
        <div class="product-detail">
          <h1>Brother DCP-B7620DW</h1>
          <div class="product-price">
            <span class="price-old">6.450.000đ</span>
            <span class="price-new">5.250.000đ</span>
          </div>
          <button>Mua ngay</button>
          <div class="mt-4 w-100">
            <div class="title-detail1"><span>Sản phẩm cùng phân khúc giá</span></div>
            <div class="slick_price">
              <div class="item-product-price">
                <h3>Brother MFC-B7810DW</h3>
                <div class="product-price1">
                  <span class="price-old">6.790.000đ</span>
                  <span class="price-new">6.450.000đ</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </main>
    </body></html>
    """

    assert extract_price_from_html(html) == "5250000"


def test_extract_price_supports_gia_uu_dai_and_uu_dai():
    # 1. Test "Giá ưu đãi" prefix
    html_1 = """
    <html><body>
      <main>
        <h1>HP LaserJet M211dw</h1>
        <div class="product-price">
          <span>Giá ưu đãi: 3.250.000đ</span>
        </div>
      </main>
    </body></html>
    """
    assert extract_price_from_html(html_1) == "3250000"

    # 2. Test "Ưu đãi" prefix
    html_2 = """
    <html><body>
      <main>
        <h1>HP LaserJet M211dw</h1>
        <div class="product-price">
          <span>Ưu đãi: 3.150.000đ</span>
        </div>
      </main>
    </body></html>
    """
    assert extract_price_from_html(html_2) == "3150000"

    # 3. Test "Ưu đãi" in discount context does not match if it's a coupon/voucher
    html_3 = """
    <html><body>
      <main>
        <h1>HP LaserJet M211dw</h1>
        <div class="price-box">Giá: 3.500.000đ</div>
        <div class="discount-box">Ưu đãi: Giảm ngay 300.000đ khi thanh toán online</div>
      </main>
    </body></html>
    """
    assert extract_price_from_html(html_3) == "3500000"


def test_extract_price_uses_keyword_proximity_and_conflict_penalty():
    # 1. Product page for HP M211d, but a related item HP M404dn is listed first.
    # Without keyword, it might take the first price (related).
    # With keyword="HP M211d", it should penalty M404dn and boost M211d.
    html = """
    <html><body>
      <main>
        <div class="product-item" id="other-product">
          <h3>Máy in HP LaserJet Pro M404dn</h3>
          <span class="price">7.500.000đ</span>
        </div>
        <div class="product-detail">
          <h1>Máy in HP LaserJet M211d chính hãng</h1>
          <span class="price">3.250.000đ</span>
        </div>
      </main>
    </body></html>
    """
    # Without keyword it takes the first matched price (7500000)
    assert extract_price_from_html(html) == "7500000"
    # With keyword="HP M211d" it correctly identifies 3250000
    assert extract_price_from_html(html, keyword="HP M211d") == "3250000"


def test_extract_price_json_ld_name_matching_and_accessory_filtering():
    # 1. Mismatched model name in JSON-LD
    html_mismatch = """
    <html><body>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org/",
        "@type": "Product",
        "name": "Máy in Brother HL-L2321D",
        "offers": {
          "@type": "Offer",
          "priceCurrency": "VND",
          "price": "2990000"
        }
      }
      </script>
    </body></html>
    """
    # Without keyword, it accepts the JSON-LD price
    assert extract_price_from_html(html_mismatch) == "2990000"
    # With mismatched keyword, it ignores it
    assert extract_price_from_html(html_mismatch, keyword="Canon LBP2900") is None
    # With matching keyword, it accepts it
    assert extract_price_from_html(html_mismatch, keyword="Brother L2321D") == "2990000"

    # 2. Accessory/Toner filtering in JSON-LD when searching for a printer
    html_accessory = """
    <html><body>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org/",
        "@type": "Product",
        "name": "Hộp mực máy in Canon LBP 2900 (Cartridge 303)",
        "offers": {
          "@type": "Offer",
          "priceCurrency": "VND",
          "price": "250000"
        }
      }
      </script>
    </body></html>
    """
    # Without keyword, it returns the accessory price
    assert extract_price_from_html(html_accessory) == "250000"
    # With keyword for the printer itself ("Canon 2900"), it should filter out the toner price
    assert extract_price_from_html(html_accessory, keyword="Canon LBP 2900") is None
    # But if the user is explicitly searching for the toner, it should be allowed
    assert extract_price_from_html(html_accessory, keyword="Hộp mực Canon 2900") == "250000"

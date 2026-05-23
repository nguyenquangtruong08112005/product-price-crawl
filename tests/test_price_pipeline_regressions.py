"""Regression tests for reported product-detail price extraction bugs."""

from bs4 import BeautifulSoup

from price_crawler.core.constants import PRICE_DISCONTINUED, PRICE_NOT_FOUND
from price_crawler.extractors.pipeline import extract_price_from_html
from price_crawler.extractors.price import extract_price_from_text
from price_crawler.extractors.smart_scanner import smart_scan_price


def test_discontinued_product_status_overrides_stale_price():
    html = """
    <html>
      <body>
        <main class="product-detail">
          <h1>May in Canon LBP2900</h1>
          <div class="product-status">San pham ngung kinh doanh</div>
          <section class="product-pricing">
            <strong>3.990.000 VND</strong>
          </section>
        </main>
      </body>
    </html>
    """

    assert extract_price_from_html(html) == PRICE_DISCONTINUED


def test_anphat_primary_data_price_beats_promo_discount_amounts():
    html = """
    <html><body>
      <div class="pro-info-center">
        <h1 class="pro-name js-product-name">Canon MF445DW</h1>
        <div class="pro_info-price-container">
          <table>
            <tr>
              <td>Gia niem yet:</td>
              <td><del>25.990.000 d</del></td>
            </tr>
            <tr>
              <td>Gia khuyen mai:</td>
              <td>
                <b class="text-18 js-pro-total-price" data-price="20990000">
                  20.990.000 d
                </b>
              </td>
            </tr>
          </table>
        </div>
        <div class="pro-special-offer-container">
          <span>Giam ngay 500.000 VND khi mua san pham</span>
          <span>Uu dai giam toi 200.000 VND khi mua phan mem</span>
          <span>Uu dai giam toi 1.000.000 VND khi mua UPS</span>
        </div>
      </div>
    </body></html>
    """

    assert extract_price_from_html(html) == "20990000"


def test_smart_scanner_rejects_header_hotline_when_no_price_exists():
    html = """
    <html><body>
      <div class="header">
        <div>Goi mua hang: <b>1900.1903</b></div>
      </div>
    </body></html>
    """

    assert smart_scan_price(BeautifulSoup(html, "lxml")) is None


def test_pipeline_rejects_contact_popup_phone_numbers():
    html = """
    <html><body>
      <div class="popup-common" id="popup-address" style="display: none;">
        <div class="title-popup">Dia chi lien he mua hang</div>
        <div class="content-popup">
          <p><b>Phong Ban Hang Truc Tuyen</b><br>
            Dien thoai: <span class="red">(024) 3516.0888 - 1900 0323</span></p>
          <p><b>Ho Tro Bao Hanh</b><br>
            Dien thoai: <span class="red">1900.0323 phim 6 - 0918.420.480</span></p>
        </div>
      </div>
    </body></html>
    """

    assert extract_price_from_html(html) is None


def test_text_fallback_rejects_hotline_and_discount_amounts():
    text = """
    Goi mua hang: 1900.1903
    Uu dai giam toi 200.000 VND khi mua phan mem
    Tu van tra gop: 0936.021.377
    """

    assert extract_price_from_text(text) == PRICE_NOT_FOUND


def test_pipeline_prefers_detail_price_over_product_collection_before_it():
    html = """
    <html><body>
      <div class="sanpham_box">
        <ul>
          <li>
            <h2><a href="may-in-epson-sc-t3250-kho-a1-id693.html">
              May in Epson SC T3250 Kho A1 da qua su dung
            </a></h2>
            <div class="gia"><strong>48.200.000</strong> <span>d</span></div>
          </li>
          <li>
            <h2><a href="may-in-epson-l6390-id678.html">May in Epson L6390</a></h2>
            <div class="gia"><strong>10.200.000</strong> <span>d</span></div>
          </li>
        </ul>
      </div>
      <div class="product-detail">
        <h1>May in Canon MF452DW da chuc nang</h1>
        <p class="gia dtct" id="giachitiet">
          <span class="nhan">Gia ban</span>
          <span class="giatri">9.450.000<span> d</span></span>
          <input type="hidden" id="price_raw" value="9.450.000">
        </p>
        <a class="btn-buy">Mua ngay</a>
      </div>
    </body></html>
    """

    assert extract_price_from_html(html) == "9450000"


def test_pipeline_rejects_combo_accessory_price_after_main_price():
    html = """
    <html><body>
      <div id="overview">
        <h1>Brother MFC-B7810DW</h1>
        <div id="product-info-price">
          <div class="pd-price-group">
            <p>Gia Khuyen mai:</p>
            <div class="pd-special-price">
              <p class="sale-price pd-price">6.790.000 d</p>
              <del class="base-price pd-market-price">10.117.000 d</del>
              <p class="tietkiem">-33%</p>
            </div>
          </div>
        </div>
        <div id="new-config-2">
          <b class="title-option">San pham cung loai</b>
          <a class="item-option"><b class="variant-price">5.519.000 d</b></a>
        </div>
        <a class="btn-buy">Mua ngay</a>
      </div>
      <div id="comboset">
        <div class="comboset-title">Uu dai khi mua kem</div>
        <div class="c-pro-item js-pro-53699">
          <input class="js-price js-check-select js-combo-set" data-price="203700">
          <span class="c-pro-price">203.700d</span>
        </div>
      </div>
    </body></html>
    """

    assert extract_price_from_html(html) == "6790000"


def test_pipeline_keeps_woocommerce_product_price_inside_instock_wrapper():
    html = """
    <html><body>
      <main id="main">
        <div id="product-667" class="product type-product instock product_cat-may-in-brother">
          <div class="product-container">
            <div class="product-main">
              <div class="product-info summary entry-summary product-summary">
                <h1 class="product-title">May in Brother DCP-B7640DW</h1>
                <div class="price-wrapper">
                  <p class="price product-page-price">
                    <small>Gia ban:</small>
                    <span class="woocommerce-Price-amount amount">
                      <bdi>6.200.000 <span class="woocommerce-Price-currencySymbol">d</span></bdi>
                    </span>
                    <small>con hang</small>
                  </p>
                </div>
                <form class="cart"><button>Mua ngay</button></form>
              </div>
            </div>
          </div>
        </div>
        <section class="related products">
          <h2>San pham lien quan</h2>
          <span class="price">
            <span class="woocommerce-Price-amount amount"><bdi>5.850.000 d</bdi></span>
          </span>
        </section>
      </main>
    </body></html>
    """

    assert extract_price_from_html(html) == "6200000"


def test_pipeline_does_not_let_support_contact_override_visible_price():
    html = """
    <html><body>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org/",
        "@type": "Product",
        "name": "Brother MFC-B7810DW",
        "offers": {"@type": "Offer", "price": "6289000", "priceCurrency": "VND"}
      }
      </script>
      <main>
        <h1>Brother MFC-B7810DW</h1>
        <div class="product-summary">
          <p class="price product-page-price">
            <span class="woocommerce-Price-amount amount"><bdi>6.289.000 d</bdi></span>
          </p>
        </div>
        <div class="support hotline">Lien he hotline 1900.0000 de tu van</div>
      </main>
    </body></html>
    """

    assert extract_price_from_html(html) == "6289000"


def test_pipeline_does_not_let_phone_contact_override_structured_price():
    html = """
    <html><body>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org/",
        "@type": "Product",
        "name": "Brother MFC-B7810DW",
        "offers": {"@type": "Offer", "price": "6289000", "priceCurrency": "VND"}
      }
      </script>
      <main>
        <h1>Brother MFC-B7810DW</h1>
        <div class="product_price_confirm">
          <p class="contact">Lien he <a href="tel:19000000">1900.0000</a> de tu van</p>
        </div>
      </main>
    </body></html>
    """

    assert extract_price_from_html(html) == "6289000"


def test_pipeline_rejects_line_id_attributes_before_price():
    html = """
    <html><body>
      <main>
        <h1>May in Laser Canon LBP2900</h1>
        <input type="hidden" name="P3_PRICE_LINE_ID" id="P3_PRICE_LINE_ID" value="3256866">
        <input type="hidden" name="P3_PRICE" id="P3_PRICE" value="4290000">
      </main>
    </body></html>
    """
    assert extract_price_from_html(html) == "4290000"


def test_pipeline_rejects_page_yields_and_resolves_contact_prices():
    # Test yield rejection
    html_yield = """
    <html><body>
      <div class="product-detail">
        <h1>May in Canon LBP6230dw</h1>
        <div class="specs">
          <p>Cong suat in: 50.000 trang/thang</p>
        </div>
        <div class="price-box">
          <span class="price">7.090.000đ</span>
        </div>
      </div>
    </body></html>
    """
    assert extract_price_from_html(html_yield) == "7090000"

    # Test contact price extraction (no numeric price, status says Liên hệ)
    html_contact = """
    <html><body>
      <div class="product-detail">
        <h1>May in HP LaserJet Pro M501dn</h1>
        <div class="status-box">
          <span class="status">Tinh trang: Liên hệ</span>
        </div>
      </div>
    </body></html>
    """
    assert extract_price_from_html(html_contact) == "Liên hệ"


def test_pipeline_prefers_sale_price_over_savings_amount_dienmaytonghop():
    """dienmaytonghop.com.vn: two-column layout with labels in col-1 and values
    in col-2.  Flattened text puts "Tiết kiệm:" far from the actual savings
    amount (1.500.000₫).  The pipeline must return the sale price 11.500.000₫,
    NOT the savings amount."""
    html = """
    <html><body>
      <div class="product-detail">
        <h1>Máy ép nhựa BOSSER 330R</h1>
        <div class="pm-box">
          <div class="pm-col col-1">
            <div class="line-1"><b>Giá khuyến mãi:</b></div>
            <div class="line-2 detail">Giá thường:</div>
            <div class="line-2 detail">Tiết kiệm:</div>
          </div>
          <div class="pm-col col-2">
            <div class="line-1">
              <strong class="price"><span>11.500.000 ₫</span></strong>
            </div>
            <div class="old-price line-2"><span>13.000.000 ₫</span></div>
            <div class="line-2"><span>1.500.000 ₫</span></div>
          </div>
        </div>
      </div>
    </body></html>
    """
    assert extract_price_from_html(html) == "11500000"


def test_pipeline_prunes_gh_pro_list_related_products():
    """dienmaytonghop.com.vn: related product grid in gh-pro-list must be
    pruned so its prices don't leak into the main product extraction."""
    html = """
    <html><body>
      <div class="product-detail">
        <h1>Máy ép nhựa BOSSER 330R</h1>
        <div class="price-box">
          <strong class="price">11.500.000 ₫</strong>
        </div>
      </div>
      <div class="gh-pro-list">
        <div class="item">
          <h3><a href="/may-khac.html">Máy khác</a></h3>
          <div class="price-box">
            <strong class="price">450.000 ₫</strong>
          </div>
        </div>
      </div>
    </body></html>
    """
    assert extract_price_from_html(html) == "11500000"


def test_pipeline_prunes_tuy_chon_option_list_returns_contact():
    """dinhvangcomputer.vn: when the main product has no numeric price (Liên hệ),
    option lists in tuy-chon-san-pham containers must be pruned so their prices
    don't get extracted instead."""
    html = """
    <html><body>
      <div class="product-detail">
        <h1>Máy in Canon LBP 6230dn</h1>
        <div class="price-box">
          <span class="price">Giá: Liên hệ</span>
        </div>
      </div>
      <ul class="tuy-chon-san-pham">
        <li class="san-pham-list">
          <a><span class="config-price"><div class="detail-n-price">4.100.000đ</div></span></a>
        </li>
        <li class="san-pham-list">
          <a><span class="config-price"><div class="detail-n-price">5.200.000đ</div></span></a>
        </li>
      </ul>
    </body></html>
    """
    assert extract_price_from_html(html) == "Liên hệ"


def test_pipeline_prunes_swiper_carousel_related_products():
    """thietbivip.com: related product swiper carousel must be pruned
    so its prices don't beat the main product price."""
    html = """
    <html><body>
      <div class="product-detail">
        <h1>Máy in Canon MF 631cn</h1>
        <div class="price-wrapper">
          <div class="price-detail">
            <span class="real-price ml-10">15,730,000 ₫</span>
          </div>
        </div>
      </div>
      <div class="swiper-container list-inline-swiper-max-4">
        <div class="swiper-wrapper">
          <div class="swiper-slide p-item">
            <div class="p-price">
              <span class="p-current-price">15,500,000 ₫</span>
            </div>
          </div>
          <div class="swiper-slide p-item">
            <div class="p-price">
              <span class="p-current-price">12,000,000 ₫</span>
            </div>
          </div>
        </div>
      </div>
    </body></html>
    """
    assert extract_price_from_html(html) == "15730000"


def test_pipeline_rejects_hidden_price_accessory_inputs():
    """huyhoang.vn: hidden_price inputs for accessory combos must be
    excluded by _NON_PRICE_ATTR_HINTS_RE, and text-based contact detection
    must catch 'Giá: Liên hệ' patterns."""
    html = """
    <html><body>
      <div class="product-detail">
        <h1>Máy in Canon MF451dw</h1>
        <div class="price-box">
          <span class="price">Giá: Liên hệ</span>
        </div>
        <input type="hidden" name="hidden_price" value="1500000">
        <input type="hidden" name="hidden_price" value="2300000">
      </div>
    </body></html>
    """
    assert extract_price_from_html(html) == "Liên hệ"


def test_pipeline_rejects_mismatched_opengraph_price_when_keyword_is_known():
    html = """
    <html>
      <head>
        <meta property="og:title" content="Hop muc HP 151A W1510A">
        <meta property="product:price:amount" content="250000">
      </head>
      <body>
        <h1>May in HP LaserJet Pro 4003dn</h1>
      </body>
    </html>
    """

    assert extract_price_from_html(html, keyword="HP 4003dn") is None


def test_dom_itemprop_price_requires_matching_product_scope_with_keyword():
    html = """
    <html><body>
      <main>
        <h1>May in HP LaserJet Pro 4003dn</h1>
        <div itemscope itemtype="https://schema.org/Product">
          <span itemprop="name">Hop muc HP 151A W1510A</span>
          <span itemprop="price" content="250000">250.000 d</span>
        </div>
      </main>
    </body></html>
    """

    assert extract_price_from_html(html, keyword="HP 4003dn") is None


def test_pipeline_rejects_related_prices_on_contact_page_thanhlinh():
    html = """
    <html><body>
      <div id="content">
        <h1>Máy in Canon LBP 2900</h1>
        <div class="product-info">
          <div class="price-box">
            <span class="price">Giá: Liên hệ</span>
          </div>
        </div>
        <h3>Sản phẩm liên quan</h3>
        <div class="row">
          <div class="product-layout">
            <div class="product-thumb">
              <div class="caption">
                <h4><a href="#">Máy in Canon LBP 6030</a></h4>
                <p class="price">9.734.000 đ</p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </body></html>
    """
    assert extract_price_from_html(html) == "Liên hệ"


def test_pipeline_handles_old_price_penalty_and_contact_price_havietpro():
    html = """
    <html><body>
      <div id="content">
        <h1>Máy in HP LaserJet Pro M404dn</h1>
        <div class="detail-product">
          <div class="detail-row">
            <span>Giá khuyến mại:</span>
            <span>Liên hệ</span>
          </div>
          <div class="detail-row">
            <span>Giá bán:</span>
            <div class="old-price black">9.450.000 VNĐ</div>
          </div>
        </div>
      </div>
    </body></html>
    """
    assert extract_price_from_html(html) == "Liên hệ"


def test_pipeline_prefers_promo_price_mayinchinhhang():
    html = """
    <html><body>
      <div id="content">
        <h1>Máy in Canon LBP 2900</h1>
        <div class="product-info">
          <span class="text-decoration-line-through sale_price">10.000.000đ</span>
          <span id="price_show">8.700.000đ</span>
        </div>
      </div>
    </body></html>
    """
    assert extract_price_from_html(html) == "8700000"


def test_pipeline_prunes_huyhoang_related_products_table():
    html = """
    <html><body>
      <div id="content">
        <h1>Máy in Canon MF452dw</h1>
        <div class="product-info">
          <span class="price">Giá: Liên hệ</span>
        </div>
        <div class="table-responsive">
          <h2>Sản phẩm thường được mua kèm</h2>
          <table class="product-item">
            <tr>
              <td>Mực in 12A</td>
              <td class="price">450.000đ</td>
            </tr>
            <tr>
              <td>Khay giấy Canon</td>
              <td class="price">1.200.000đ</td>
            </tr>
          </table>
        </div>
      </div>
    </body></html>
    """
    assert extract_price_from_html(html) == "Liên hệ"

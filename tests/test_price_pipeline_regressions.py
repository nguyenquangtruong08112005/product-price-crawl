"""Regression tests for reported product-detail price extraction bugs."""

from bs4 import BeautifulSoup

from price_crawler.core.constants import PRICE_NOT_FOUND
from price_crawler.extractors.pipeline import extract_price_from_html
from price_crawler.extractors.price import extract_price_from_text
from price_crawler.extractors.smart_scanner import smart_scan_price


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

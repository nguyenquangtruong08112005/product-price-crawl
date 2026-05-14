"""Offline verification of all price extraction fixes."""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from price_crawler.price_extractor import clean_price_value, walk_json_ld
from price_crawler.extract_pipeline import extract_price_from_html
from price_crawler.search.domain_filter import is_product_url

print("=== 1. Float price fix (thegioididong bug) ===")
tests = [
    (2990000.0, "2990000"),      # was returning "29900000"
    (3290000.0, "3290000"),
    ("2990000.0", "2990000"),
    (150000, "150000"),
    (0.5, None),                 # too small
    (999999999, None),           # too large
]
for val, expected in tests:
    result = clean_price_value(val)
    ok = "✓" if result == expected else "✗"
    print(f"  {ok} clean_price_value({val!r}) → {result} (expected {expected})")

print("\n=== 2. Currency filtering (USD/EUR skip) ===")
usd_json_ld = {
    "@type": "Product",
    "name": "HP LaserJet",
    "offers": {
        "@type": "Offer",
        "priceCurrency": "USD",
        "price": 445.0,
    }
}
result = walk_json_ld(usd_json_ld)
ok = "✓" if result is None else "✗"
print(f"  {ok} USD offer → {result} (expected None)")

vnd_json_ld = {
    "@type": "Product",
    "offers": {
        "@type": "Offer",
        "priceCurrency": "VND",
        "price": 2990000.0,
    }
}
result = walk_json_ld(vnd_json_ld)
ok = "✓" if result == "2990000" else "✗"
print(f"  {ok} VND offer → {result} (expected 2990000)")

print("\n=== 3. Discontinued product detection ===")
html_disco = """
<html><body>
<div class="product-info">
    <h1>Máy in HP M404DN</h1>
    <div class="alert-warning">Sản phẩm đã ngừng kinh doanh - vui lòng liên hệ</div>
    <div class="suggest">Gợi ý sản phẩm thay thế</div>
    <div class="price">6.990.000 ₫</div>
</div>
</body></html>
"""
result = extract_price_from_html(html_disco, url="https://phucanh.vn/test")
ok = "✓" if result == "Ngừng KD" else "✗"
print(f"  {ok} Discontinued page → {result} (expected Ngừng KD)")

html_active = """
<html><body>
<div class="product-detail">
    <h1>Máy in HP M211D</h1>
    <span class="price">2.990.000 ₫</span>
</div>
</body></html>
"""
result = extract_price_from_html(html_active, url="https://example.com/test")
ok = "✓" if result and result != "Ngừng KD" else "✗"
print(f"  {ok} Active product → {result} (expected a price)")

print("\n=== 4. Domain filtering ===")
domain_tests = [
    ("https://en.wiktionary.org/wiki/máy", False),
    ("https://bab.la/dictionary/vietnamese-english/máy", False),
    ("https://www.ebay.com/p/18032510697", False),
    ("https://www.walmart.com/ip/something", False),
    ("https://websosanh.vn/compare", False),
    ("https://www.amazon.com/dp/B08XX", False),
    ("https://www.anphatpc.com.vn/may-in.html", True),
    ("https://www.thegioididong.com/may-in/test", True),
    ("https://phucanhpc.vn/test", True),
]
for url, expected in domain_tests:
    result = is_product_url(url)
    ok = "✓" if result == expected else "✗"
    host = url.split("/")[2]
    print(f"  {ok} {host:40} → {result} (expected {expected})")

print("\n=== 5. Hidden element handling (Odoo case) ===")
from bs4 import BeautifulSoup
from price_crawler.smart_scanner import smart_scan_price

html_odoo = """
<html><body>
<div itemprop="offers" class="product_price">
    <h3>
        <span class="oe_price"><span class="oe_currency_value">9.000.000</span>&nbsp;₫</span>
        <span itemprop="price" style="display:none;">9000000.0</span>
        <span style="text-decoration: line-through;"><span class="oe_currency_value">10.000.000</span>&nbsp;₫</span>
    </h3>
    <h3 class="css_non_editable_mode_hidden">
        <span><span class="oe_currency_value">8.333.333</span>&nbsp;₫</span>
    </h3>
</div>
</body></html>
"""
soup = BeautifulSoup(html_odoo, "lxml")
result = smart_scan_price(soup)
# Should pick 9000000 (visible), not 8333333 (hidden) or 10000000 (strikethrough)
ok = "✓" if result == "9000000" else "✗"
print(f"  {ok} Odoo visible price → {result} (expected 9000000)")

# Also test via full pipeline (extruct should find itemprop first)
result2 = extract_price_from_html(html_odoo, url="https://example.com")
ok2 = "✓" if result2 == "9000000" else "✗"
print(f"  {ok2} Odoo pipeline result → {result2} (expected 9000000)")

print("\nDone!")

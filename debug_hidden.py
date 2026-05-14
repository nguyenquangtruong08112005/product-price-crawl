import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from price_crawler.extract_pipeline import extract_price_from_html

# Test toannhan.com (real page)
html = open("debug_toannhan.html", "r", encoding="utf-8").read()
r = extract_price_from_html(html, url='https://toannhan.com/test')
print(f"{'OK' if r == '8950000' else 'FAIL'}  toannhan.com -> {r} (expected 8950000)")

# Test maytinhcdc.vn (real page - Lien he)
html2 = open("debug_lienhe.html", "r", encoding="utf-8").read()
r2 = extract_price_from_html(html2, url='https://maytinhcdc.vn/test')
print(f"{'OK' if r2 == 'Liên hệ' else 'FAIL'}  maytinhcdc.vn -> {r2} (expected Liên hệ)")

# Test synthetic cases from debug_price.py
html3 = '<div class="price-box"><span class="product-price" style="color:red;">Liên hệ</span></div>'
r3 = extract_price_from_html(html3)
print(f"{'OK' if r3 == 'Liên hệ' else 'FAIL'}  synthetic Lien he -> {r3}")

html4 = '<div class="price"><span>2.990.000 d</span></div><footer><a href="/lien-he">Lien he</a></footer>'
r4 = extract_price_from_html(html4)
print(f"{'OK' if r4 == '2990000' else 'FAIL'}  footer lien he -> {r4}")

html5 = '<div class="product-info"><span>Tốc độ in tới 7.700 trang/phút</span></div>'
r5 = extract_price_from_html(html5)
print(f"{'OK' if r5 is None else 'FAIL'}  spec number 7700 -> {r5} (expected None)")

html6 = '<div class="product"><span class="price">79.000 đ</span></div>'
r6 = extract_price_from_html(html6)
print(f"{'OK' if r6 == '79000' else 'FAIL'}  real 79k -> {r6}")

html7 = '<div class="status">Het hang</div><div class="price"><span class="product-price">3.290.000 d</span></div>'
r7 = extract_price_from_html(html7)
print(f"{'OK' if r7 == '3290000' else 'FAIL'}  het hang + price -> {r7}")

html8 = '<div class="price"><span class="sale-price">13.500.000 đ</span></div>'
r8 = extract_price_from_html(html8)
print(f"{'OK' if r8 == '13500000' else 'FAIL'}  normal 13.5M -> {r8}")

# Test itemprop fallback directly
html9 = '''<div itemscope>
  <span itemprop="price" style="display:none;">4990000.0</span>
  <span itemprop="priceCurrency" style="display:none;">VND</span>
</div>'''
r9 = extract_price_from_html(html9)
print(f"{'OK' if r9 == '4990000' else 'FAIL'}  itemprop fallback -> {r9} (expected 4990000)")

# Test tracking-data directly  
html10 = """<section data-product-tracking-info='{"item_id": 123, "price": 7500000.0}'><p>Product</p></section>"""
r10 = extract_price_from_html(html10)
print(f"{'OK' if r10 == '7500000' else 'FAIL'}  tracking data -> {r10} (expected 7500000)")

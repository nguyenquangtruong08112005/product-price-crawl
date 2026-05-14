"""Verify Lien he detection + price validation."""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from price_crawler.extract_pipeline import extract_price_from_html

# Case 1: Real maytinhcdc.vn page (Lien he)
html1 = open("debug_lienhe.html", "r", encoding="utf-8").read()
r1 = extract_price_from_html(html1, url="https://maytinhcdc.vn/test")
print(f"{'OK' if r1 == 'Liên hệ' else 'FAIL'}  maytinhcdc.vn real page -> {r1}")

# Case 2: Synthetic Lien he in price zone
html2 = '<div class="price-box"><span class="product-price" style="color:red;">Liên hệ</span></div>'
r2 = extract_price_from_html(html2)
print(f"{'OK' if r2 == 'Liên hệ' else 'FAIL'}  synthetic price-zone Lien he -> {r2}")

# Case 3: Lien he ONLY in footer (not price zone) - should NOT trigger
html3 = '<div class="price"><span>2.990.000 d</span></div><footer><a href="/lien-he">Lien he</a></footer>'
r3 = extract_price_from_html(html3)
print(f"{'OK' if r3 == '2990000' else 'FAIL'}  footer lien he (should extract price) -> {r3}")

# Case 4: Low price (spec number, not real price)
html4 = '<div><p>So trang in: 7.700 trang</p></div>'
r4 = extract_price_from_html(html4)
print(f"{'OK' if r4 is None else 'FAIL'}  spec number 7700 -> {r4} (expected None)")

# Case 5: Real low-price product (e.g. USB cable 79k) — should pass
html5 = '<div class="price"><span class="product-price">79.000 d</span></div>'
r5 = extract_price_from_html(html5)
print(f"{'OK' if r5 == '79000' else 'FAIL'}  real 79k product -> {r5}")

# Case 6: price=0 in structured data WITHOUT contact text → None (no info)
html6 = '<script type="application/ld+json">{"@type":"Offer","price":0,"priceCurrency":"VND"}</script>'
r6 = extract_price_from_html(html6)
print(f"{'OK' if r6 is None else 'FAIL'}  JSON-LD price=0 (no contact text) -> {r6}")

# Case 6b: price=0 in structured data WITH contact text → Liên hệ
html6b = '<script type="application/ld+json">{"@type":"Offer","price": "0","priceCurrency":"VND"}</script><div class="price">Liên hệ</div>'
r6b = extract_price_from_html(html6b)
print(f"{'OK' if r6b == 'Liên hệ' else 'FAIL'}  JSON-LD price=0 + contact text -> {r6b}")

# Case 7: Het hang but has price (should extract price, NOT lien he)
html7 = '<div class="status">Het hang</div><div class="price"><span class="product-price">3.290.000 d</span></div>'
r7 = extract_price_from_html(html7)
print(f"{'OK' if r7 == '3290000' else 'FAIL'}  het hang + price -> {r7}")

# Case 8: Normal product (all 11 patterns from before still work)
html8 = '<span class="price product-price">13,500,000d</span>'
r8 = extract_price_from_html(html8)
print(f"{'OK' if r8 == '13500000' else 'FAIL'}  normal 13.5M -> {r8}")

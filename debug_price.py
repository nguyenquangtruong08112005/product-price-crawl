"""Verify: discontinued vs out-of-stock."""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from price_crawler.extract_pipeline import extract_price_from_html

# Case 1: Ngung kinh doanh -> "Ngung KD"
html1 = '<div class="alert">San pham da ngung kinh doanh</div><span class="price">6.990.000 d</span>'
r1 = extract_price_from_html(html1)
print(f"{'OK' if r1 and 'KD' in r1 else 'FAIL'}  Discontinued -> {r1}")

# Case 2: Het hang + co gia -> van lay gia
html2 = '<div class="status">San pham tam het hang</div><span class="price">6.990.000 d</span>'
r2 = extract_price_from_html(html2)
print(f"{'OK' if r2 == '6990000' else 'FAIL'}  Out-of-stock with price -> {r2}")

# Case 3: Schema.org/OutOfStock + co gia -> van lay gia
html3 = '<script type="application/ld+json">{"@type":"Offer","availability":"https://schema.org/OutOfStock","price":2990000,"priceCurrency":"VND"}</script>'
r3 = extract_price_from_html(html3)
print(f"{'OK' if r3 == '2990000' else 'FAIL'}  Schema OutOfStock -> {r3}")

# Case 4: Schema.org/Discontinued -> "Ngung KD"
html4 = '<script type="application/ld+json">{"@type":"Offer","availability":"https://schema.org/Discontinued","price":2990000,"priceCurrency":"VND"}</script>'
r4 = extract_price_from_html(html4)
print(f"{'OK' if r4 and 'KD' in r4 else 'FAIL'}  Schema Discontinued -> {r4}")

"""Debug smart_scan_price for the Odoo case."""
from bs4 import BeautifulSoup
from price_crawler.smart_scanner import smart_scan_price, _VND_PRICE_RE, _parse_raw_price, _score_candidate
import logging
logging.basicConfig(level=logging.DEBUG)

html = """
<html><body>
<div itemprop="offers" class="product_price">
    <h3>
        <span class="oe_price"><span class="oe_currency_value">9.000.000</span>&nbsp;</span>
        <span itemprop="price" style="display:none;">9000000.0</span>
        <span style="text-decoration: line-through;"><span class="oe_currency_value">10.000.000</span>&nbsp;</span>
    </h3>
    <h3 class="css_non_editable_mode_hidden">
        <span><span class="oe_currency_value">8.333.333</span>&nbsp;</span>
    </h3>
</div>
</body></html>
"""
soup = BeautifulSoup(html, "lxml")

# Manually scan like smart_scan_price does
for tag in soup.find_all(
    ["span", "p", "div", "strong", "b", "em", "ins", "del",
     "h1", "h2", "h3", "h4", "td", "li", "label", "a", "small"],
):
    text = tag.string or tag.get_text(strip=True)
    if not text or len(text) > 200:
        continue
    for match in _VND_PRICE_RE.finditer(text):
        raw = match.group(1)
        value = _parse_raw_price(raw)
        if value is None:
            continue
        score = _score_candidate(tag, value)
        cls = tag.get("class", [])
        parent_cls = tag.parent.get("class", []) if tag.parent and hasattr(tag.parent, "get") else []
        print(f"  tag=<{tag.name}> class={cls} parent_class={parent_cls} text={text[:40]!r} value={value} score={score}")

print("\n--- smart_scan_price result ---")
result = smart_scan_price(soup)
print(f"Result: {result}")

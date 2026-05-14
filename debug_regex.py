import re, json, html as htmlmod

# Test with single-quoted JSON attribute
test = """<section data-product-tracking-info='{"item_id": 123, "price": 7500000.0}'><p>Product</p></section>"""

# The regex
pattern = re.compile(r"""data-product-tracking-info=['"](.*?)['"]""", re.DOTALL)
m = pattern.search(test)
print(f"match: {m}")
if m:
    raw = htmlmod.unescape(m.group(1))
    print(f"raw: {raw!r}")
    data = json.loads(raw)
    print(f"data: {data}")
    print(f"price: {data.get('price')}")
else:
    # Maybe the issue is the non-greedy match stopping at the first '
    # Let's try findall
    matches = pattern.findall(test)
    print(f"findall: {matches}")
    
    # Or the issue is that ' inside the JSON value counts as ending quote
    # Single-quoted attr: data='{"price": 7500000.0}'
    # The .*? will stop at the first ' which is inside the JSON!
    # Fix: we need to be smarter
    
    # Better approach: match by tag attribute
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(test, "lxml")
    for tag in soup.find_all(attrs={"data-product-tracking-info": True}):
        raw = tag["data-product-tracking-info"]
        print(f"BS4 raw: {raw!r}")
        data = json.loads(raw)
        print(f"BS4 price: {data.get('price')}")

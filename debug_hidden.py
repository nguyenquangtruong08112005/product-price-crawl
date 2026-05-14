html = open("debug_lienhe.html", "r", encoding="utf-8").read()
lower = html.lower()
idx = lower.find('"price"')
print(f"price at char {idx}")
# Check around it
print(lower[idx:idx+30])
# Check the 80k boundary
print(f"HTML length: {len(html)}, 80k boundary: {80000}")
# Is JSON-LD within 80k?
idx2 = lower.find('application/ld+json')
print(f"JSON-LD at char {idx2}")

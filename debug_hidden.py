"""Debug the Tailwind del/p case."""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from bs4 import BeautifulSoup
from price_crawler.smart_scanner import smart_scan_price, _score_candidate, _parse_raw_price, _is_strikethrough, _is_hidden, _VND_PRICE_RE
import logging
logging.basicConfig(level=logging.DEBUG)

html = '<div class="flex flex-wrap"><p class="text-[24px] font-bold text-white">7.399.000<u class="align-text-top text-[14px]">đ</u></p><del class="text-[20px] font-medium text-white">7.499.000<u>đ</u></del><p class="text-white"><span class="text-[15px]">Tiet kiem</span> <strong class="text-[20px] font-bold">100.000<u>đ</u></strong></p></div>'
soup = BeautifulSoup(html, "lxml")

for tag in soup.find_all(["span", "p", "div", "strong", "b", "em", "ins", "del",
     "h1", "h2", "h3", "h4", "td", "li", "label", "a", "small", "u", "bdi"]):
    if tag.string:
        text = tag.string.strip()
    else:
        direct_texts = [t.strip() for t in tag.find_all(string=True, recursive=False) if t.strip()]
        text = " ".join(direct_texts) if direct_texts else None
    if not text:
        continue
    for match in _VND_PRICE_RE.finditer(text):
        raw = match.group(1)
        value = _parse_raw_price(raw)
        if value is None:
            continue
        strike = _is_strikethrough(tag)
        hidden = _is_hidden(tag)
        score = _score_candidate(tag, value)
        print(f"  <{tag.name}> text={text!r:25} val={value:>10,} strike={strike} hidden={hidden} score={score:.1f}")

print()
result = smart_scan_price(soup)
print(f"Result: {result}")

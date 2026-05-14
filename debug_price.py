"""Test all HTML patterns from the user's report."""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from price_crawler.extract_pipeline import extract_price_from_html

cases = [
    # === Group 1: No clear selectors (Tailwind/CSS modules) ===
    (
        "Tailwind del/p",
        '<div class="flex flex-wrap"><p class="text-[24px] font-bold text-white">7.399.000<u class="align-text-top text-[14px]">đ</u></p><del class="text-[20px] font-medium text-white">7.499.000<u>đ</u></del><p class="text-white"><span class="text-[15px]">Tiết kiệm</span> <strong class="text-[20px] font-bold">100.000<u>đ</u></strong></p></div>',
        "7399000",
    ),
    (
        "CSS module div",
        '<div class="css-1l6r0xt">7.190.000\u00a0₫</div>',
        "7190000",
    ),

    # === Group 2: itemprop/meta based (comma separator) ===
    (
        "itemprop comma 13.5M",
        '<div class="price-box"><div class="special-price"><span class="price product-price">13,500,000₫</span><meta itemprop="price" content="13,500,000₫"><meta itemprop="priceCurrency" content="VND"></div></div>',
        "13500000",
    ),
    (
        "product-price inline",
        '<span class="product-price mb--15 d-block" style="color: #DC2626; font-weight: 600">14,045,000 đ<p><i>( Chú ý: Giá trên chưa bao gồm phí lắp đặt và vận chuyển )</i></p></span>',
        "14045000",
    ),
    (
        "special-price 4.5M",
        '<div class="price-box"><div class="special-price"><span class="price product-price">4.500.000₫</span></div><span class="old-price"><del class="price product-price-old sale"></del></span></div>',
        "4500000",
    ),
    (
        "product-price 5.7M",
        '<span class="product-price mb--15 d-block" style="color: #DC2626; font-weight: 600">5,701,000 đ<p><i>( Chú ý: Giá )</i></p></span>',
        "5701000",
    ),
    (
        "special-price 2.8M",
        '<div class="special-price"><span class="price product-price">2,800,000₫</span></div>',
        "2800000",
    ),

    # === Group 3: WooCommerce del/ins with bdi ===
    (
        "WooCommerce del/ins/bdi",
        '<p class="price"><del aria-hidden="true"><span class="woocommerce-Price-amount amount"><bdi>7,900,000<span class="woocommerce-Price-currencySymbol">₫</span></bdi></span></del><ins aria-hidden="true"><span class="woocommerce-Price-amount amount"><bdi>7,150,000<span class="woocommerce-Price-currencySymbol">₫</span></bdi></span></ins><span class="screen-reader-text">Giá hiện tại là: 7,150,000₫.</span></p>',
        "7150000",
    ),

    # === Group 4: HTML entity encoding ===
    (
        "nbsp entity",
        '<div class="price">7.190.000&nbsp;₫</div>',
        "7190000",
    ),
    (
        "&#8363; numeric ref",
        '<span class="price">3.500.000&#8363;</span>',
        "3500000",
    ),
    (
        "&#x20AB; hex ref",
        '<span class="price">3.500.000&#x20AB;</span>',
        "3500000",
    ),
]

passed = 0
failed = 0
for name, html, expected in cases:
    result = extract_price_from_html(html)
    ok = result == expected
    status = "OK" if ok else "FAIL"
    if ok:
        passed += 1
    else:
        failed += 1
    print(f"  {status:4}  {name:30} expected={expected:>10}  got={str(result):>10}")

print(f"\n{passed}/{passed+failed} passed, {failed} failed")

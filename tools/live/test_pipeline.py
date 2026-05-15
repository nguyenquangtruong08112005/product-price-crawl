"""Quick test: extruct vs old parser on real e-commerce pages."""

import asyncio

import httpx

URLS = [
    "https://www.anphatpc.com.vn/may-in-da-chuc-nang-canon-pixma-g3020.html",
    "https://phongvu.vn/may-in-phun-mau-canon-g3020--s220502510",
    "https://www.phucanh.vn/may-in-phun-mau-da-nang-canon-pixma-g3020-in-scan-copy-wifi.html",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/125.0.0.0",
    "Accept-Language": "vi-VN,vi;q=0.9",
}


async def test_url(url: str) -> None:
    print(f"\n{'='*60}")
    print(f"URL: {url}")
    try:
        async with httpx.AsyncClient(
            timeout=15, follow_redirects=True, headers=HEADERS
        ) as client:
            resp = await client.get(url)
        html = resp.text
        print(f"  HTML length: {len(html)}")

        # Test new pipeline
        from price_crawler.extractors.pipeline import extract_price_from_html

        price = extract_price_from_html(html, url=url)
        print(f"  Pipeline result: {price}")

    except Exception as e:
        print(f"  ERROR: {e}")


async def main() -> None:
    for url in URLS:
        await test_url(url)


asyncio.run(main())

"""Quick live test — CloakBrowser Google search."""

import asyncio
import logging
import os

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s: %(message)s",
)

# Show browser for visual verification
os.environ["PRICE_CRAWLER_HEADLESS"] = "false"


async def main() -> None:
    from price_crawler.search.cloak_google import CloakGoogleProvider

    provider = CloakGoogleProvider()
    if not provider.is_available():
        print("CloakBrowser not installed!")
        return

    keyword = "Máy in Canon G3020"
    print(f"\nSearching for: {keyword}")
    print("=" * 50)

    urls = await provider.search(keyword, limit=5)

    if urls:
        for i, url in enumerate(urls, 1):
            print(f"  {i}. {url}")
    else:
        print("  No results found!")

    print(f"\nTotal: {len(urls)} URLs")
    await provider.close()


asyncio.run(main())

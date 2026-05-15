"""Check Tavily credit usage for all configured API keys."""

import asyncio
import os

from dotenv import load_dotenv

from price_crawler.search.tavily_provider import check_tavily_credits

load_dotenv()
raw = os.getenv("TAVILY_API_KEYS", "")
keys = [k.strip() for k in raw.replace("\n", ",").split(",") if k.strip()]


async def main():
    if not keys:
        print("No TAVILY_API_KEYS found in .env")
        return
    print(f"Checking {len(keys)} Tavily API key(s)...\n")
    results = await check_tavily_credits(keys)
    for r in results:
        if "error" in r:
            print(f"  Key #{r['key_index']} ({r['key_hint']}): ERROR - {r['error']}")
        else:
            bar_len = 20
            pct = r["used"] / max(r["limit"], 1)
            filled = int(bar_len * pct)
            bar = "#" * filled + "-" * (bar_len - filled)
            print(
                f"  Key #{r['key_index']} ({r['key_hint']}): "
                f"[{bar}] {r['used']}/{r['limit']} used, "
                f"{r['remaining']} remaining"
            )


asyncio.run(main())

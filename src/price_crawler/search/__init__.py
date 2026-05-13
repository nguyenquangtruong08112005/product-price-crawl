"""Multi-provider search chain with automatic fallback."""

from __future__ import annotations

from price_crawler.search.base import ProviderChain, QuotaExhaustedError, SearchProvider
from price_crawler.search.cloak_google import CloakGoogleProvider
from price_crawler.search.duckduckgo import DuckDuckGoProvider
from price_crawler.search.google_cse import GoogleCSEProvider
from price_crawler.search.tavily_provider import TavilyProvider

__all__ = [
    "CloakGoogleProvider",
    "DuckDuckGoProvider",
    "GoogleCSEProvider",
    "ProviderChain",
    "QuotaExhaustedError",
    "SearchProvider",
    "TavilyProvider",
    "build_provider_chain",
]


def build_provider_chain(
    *,
    google_api_key: str | None = None,
    google_cse_cx: str | None = None,
    tavily_api_keys: list[str] | None = None,
) -> ProviderChain:
    """Build a provider chain ordered by quality, all 100% free."""
    providers: list[SearchProvider] = []

    # ⓪ CloakBrowser Google — unlimited, no API key, stealth browser
    providers.append(CloakGoogleProvider())

    # ① Google CSE — best structured results, 100/day free
    providers.append(GoogleCSEProvider(api_key=google_api_key, cse_cx=google_cse_cx))

    # ② Tavily — 1000/month/key free, multi-key rotation
    keys = [k for k in (tavily_api_keys or []) if k.strip()]
    if keys:
        providers.append(TavilyProvider(api_keys=keys))

    # ③ DuckDuckGo — unlimited, no API key, always last
    providers.append(DuckDuckGoProvider())

    return ProviderChain(providers)


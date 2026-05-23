"""Abstract base classes and chain logic for search providers."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable

logger = logging.getLogger(__name__)


class QuotaExhaustedError(Exception):
    """All quota for this provider has been used up."""


class SearchProvider(ABC):
    """Interface every search provider must implement."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable provider name for logs and UI."""

    @abstractmethod
    async def search(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
    ) -> list[str]:
        """Return up to *limit* product-page URLs for *keyword*.

        If *domain* is set, results should be restricted to that domain.
        Raise ``QuotaExhaustedError`` when the provider cannot serve
        any more requests.
        """

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the provider is configured and has remaining quota."""


ProgressCallback = Callable[[str], None]


class ProviderChain:
    """Try each provider in order; fall through on quota / errors."""

    def __init__(self, providers: list[SearchProvider]) -> None:
        self._providers = providers

    @property
    def available_names(self) -> list[str]:
        return [p.name for p in self._providers if p.is_available()]

    async def search(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
        on_status: ProgressCallback | None = None,
    ) -> list[str]:
        for provider in self._providers:
            if not provider.is_available():
                logger.debug("Skipping unavailable provider: %s", provider.name)
                continue
            try:
                urls = await provider.search(keyword, domain=domain, limit=limit)
                if urls:
                    logger.info(
                        "%s → %d URLs for '%s'",
                        provider.name,
                        len(urls),
                        keyword,
                    )
                    if on_status:
                        on_status(f"[{provider.name}] Tìm thấy {len(urls)} kết quả")
                    return urls
                logger.info("%s → 0 URLs for '%s', trying next", provider.name, keyword)
            except QuotaExhaustedError:
                logger.warning("%s quota exhausted, falling through", provider.name)
                if on_status:
                    on_status(f"[{provider.name}] Hết quota → chuyển provider tiếp")
                continue
            except Exception:
                logger.exception("%s failed for '%s'", provider.name, keyword)
                if on_status:
                    on_status(f"[{provider.name}] Lỗi → thử provider tiếp")
                continue

        logger.warning("All providers exhausted for '%s'", keyword)
        return []

    async def iter_search(
        self,
        keyword: str,
        *,
        domain: str | None = None,
        limit: int = 5,
        on_status: ProgressCallback | None = None,
    ) -> AsyncIterator[tuple[str, list[str]]]:
        """Yield provider results one provider at a time.

        Unlike ``search()``, this does not stop the fallback flow just because a
        provider returned URLs. Callers can validate those URLs first and only
        continue to the next provider when the candidates are weak.
        """
        for provider in self._providers:
            if not provider.is_available():
                logger.debug("Skipping unavailable provider: %s", provider.name)
                continue
            try:
                urls = await provider.search(keyword, domain=domain, limit=limit)
                if urls:
                    logger.info(
                        "%s -> %d candidate URLs for '%s'",
                        provider.name,
                        len(urls),
                        keyword,
                    )
                    if on_status:
                        on_status(f"[{provider.name}] Tim thay {len(urls)} URL ung vien")
                    yield provider.name, urls
                    continue

                logger.info("%s -> 0 URLs for '%s', trying next", provider.name, keyword)
            except QuotaExhaustedError:
                logger.warning("%s quota exhausted, falling through", provider.name)
                if on_status:
                    on_status(f"[{provider.name}] Het quota -> chuyen provider tiep")
                continue
            except Exception:
                logger.exception("%s failed for '%s'", provider.name, keyword)
                if on_status:
                    on_status(f"[{provider.name}] Loi -> thu provider tiep")
                continue

        logger.warning("All providers exhausted for '%s'", keyword)


class SerpPriceRegistry:
    """In-memory cache for prices extracted directly from Search Engine Results Pages (SERP).

    This registry stores extracted price values paired with their source evidence text
    during search page parsing. The crawler pipeline reads from this registry to skip
    fetching target domain product pages when the price has already been parsed.
    """
    # Maps (normalized_keyword, url_identity_key) -> (price_digits_str, evidence_text)
    _prices: dict[tuple[str, str], tuple[str, str]] = {}

    @classmethod
    def set(cls, keyword: str, url: str, price: str, evidence: str) -> None:
        """Store the price for a URL key under a normalized keyword."""
        from price_crawler.services.url_filter import remove_accents, url_identity_key

        normalized_keyword = remove_accents(keyword)
        identity_key = url_identity_key(url)
        cls._prices[(normalized_keyword, identity_key)] = (price, evidence)

    @classmethod
    def get(cls, keyword: str, url: str) -> tuple[str, str] | None:
        """Retrieve the stored price and evidence for a URL key under a normalized keyword."""
        from price_crawler.services.url_filter import remove_accents, url_identity_key

        normalized_keyword = remove_accents(keyword)
        identity_key = url_identity_key(url)
        return cls._prices.get((normalized_keyword, identity_key))

    @classmethod
    def clear(cls) -> None:
        """Reset the registry to prevent cross-run query pollution."""
        cls._prices.clear()

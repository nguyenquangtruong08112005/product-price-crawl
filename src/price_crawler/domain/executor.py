"""Executors for learned domain search patterns."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from price_crawler.domain.knowledge import DomainKnowledgeRepository, SearchPattern

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CachedSearchAttempt:
    """A cached search URL generated from a stored pattern."""

    url: str
    pattern: SearchPattern


class CachedSearchPatternExecutor:
    """Build listing URLs from high-confidence stored search patterns."""

    def __init__(
        self,
        repository: DomainKnowledgeRepository,
        *,
        min_confidence: float = 0.35,
    ) -> None:
        self._repository = repository
        self._min_confidence = min_confidence

    def build(self, domain: str, keyword: str) -> CachedSearchAttempt | None:
        """Return a cached search URL for *domain* and *keyword* if possible."""
        pattern = self._repository.get_best_search_pattern(
            domain,
            min_confidence=self._min_confidence,
        )
        if pattern is None:
            return None

        url = pattern.build_url(keyword)
        if not url:
            logger.info("Cached pattern cannot build URL. domain=%s id=%s", domain, pattern.id)
            return None

        return CachedSearchAttempt(url=url, pattern=pattern)

    def record_success(self, attempt: CachedSearchAttempt) -> None:
        """Reward a cached pattern after it produces useful results."""
        if attempt.pattern.id is not None:
            self._repository.record_pattern_success(attempt.pattern.id)
        self._repository.record_success(attempt.pattern.domain)

    def record_failure(self, attempt: CachedSearchAttempt) -> None:
        """Penalize a cached pattern after validation fails."""
        if attempt.pattern.id is not None:
            self._repository.record_pattern_failure(attempt.pattern.id)
        self._repository.record_failure(attempt.pattern.domain)

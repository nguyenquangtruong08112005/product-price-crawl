"""Domain package for learned site behavior and domain-mode crawling."""

from price_crawler.domain.discovery import (
    SearchDiscoveryResult,
    SearchPatternDiscoverer,
    pattern_from_url,
)
from price_crawler.domain.executor import CachedSearchAttempt, CachedSearchPatternExecutor
from price_crawler.domain.knowledge import (
    CrawlObservation,
    DomainKnowledgeRepository,
    DomainProfile,
    ProductUrlPattern,
    SearchPattern,
)
from price_crawler.domain.modal import ModalDismissalResult, ModalDismissalService

__all__ = [
    "CachedSearchAttempt",
    "CachedSearchPatternExecutor",
    "CrawlObservation",
    "DomainKnowledgeRepository",
    "DomainProfile",
    "ModalDismissalResult",
    "ModalDismissalService",
    "ProductUrlPattern",
    "SearchDiscoveryResult",
    "SearchPatternDiscoverer",
    "SearchPattern",
    "pattern_from_url",
]

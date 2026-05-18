from price_crawler.domain import (
    CachedSearchPatternExecutor,
    DomainKnowledgeRepository,
    SearchPattern,
)


def test_cached_search_pattern_executor_builds_and_updates_confidence(tmp_path):
    repo = DomainKnowledgeRepository(tmp_path / "knowledge.sqlite3")
    try:
        pattern = repo.add_search_pattern(
            SearchPattern(
                domain="shop.test",
                url_template="https://shop.test/search?q={q}",
                confidence=0.6,
                source="discovered",
            )
        )
        executor = CachedSearchPatternExecutor(repo, min_confidence=0.5)

        attempt = executor.build("shop.test", "canon 246dw")

        assert attempt is not None
        assert attempt.pattern.id == pattern.id
        assert attempt.url == "https://shop.test/search?q=canon+246dw"

        executor.record_success(attempt)
        stored = repo.get_best_search_pattern("shop.test")
        profile = repo.get_profile("shop.test")

        assert stored is not None
        assert stored.success_count == 1
        assert profile is not None
        assert profile.total_success_count == 1

        executor.record_failure(attempt)
        stored = repo.get_best_search_pattern("shop.test", min_confidence=0.0)
        profile = repo.get_profile("shop.test")

        assert stored is not None
        assert stored.fail_count == 1
        assert profile is not None
        assert profile.total_fail_count == 1
    finally:
        repo.close()


def test_cached_search_pattern_executor_skips_low_confidence(tmp_path):
    repo = DomainKnowledgeRepository(tmp_path / "knowledge.sqlite3")
    try:
        repo.add_search_pattern(
            SearchPattern(
                domain="shop.test",
                url_template="https://shop.test/search?q={q}",
                confidence=0.2,
                source="discovered",
            )
        )
        executor = CachedSearchPatternExecutor(repo, min_confidence=0.5)

        assert executor.build("shop.test", "246dw") is None
    finally:
        repo.close()

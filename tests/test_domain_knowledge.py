from price_crawler.domain import (
    CrawlObservation,
    DomainKnowledgeRepository,
    DomainProfile,
    ProductUrlPattern,
    SearchPattern,
)


def _repo(tmp_path):
    return DomainKnowledgeRepository(tmp_path / "knowledge.sqlite3")


def test_repository_creates_schema_and_reports_stats(tmp_path):
    repo = _repo(tmp_path)
    try:
        stats = repo.stats()

        assert stats["domain_profiles"] == 0
        assert stats["search_patterns"] == 0
        assert stats["crawl_observations"] == 0
        assert stats["product_url_patterns"] == 0
        assert stats["db_path"].endswith("knowledge.sqlite3")
    finally:
        repo.close()


def test_profile_success_and_failure_auto_create_domain(tmp_path):
    repo = _repo(tmp_path)
    try:
        repo.record_success("example.com")
        repo.record_failure("example.com")

        profile = repo.get_profile("example.com")
        assert profile is not None
        assert profile.total_success_count == 1
        assert profile.total_fail_count == 1
        assert 0.0 <= profile.confidence <= 1.0
    finally:
        repo.close()


def test_search_pattern_auto_creates_profile_and_builds_url(tmp_path):
    repo = _repo(tmp_path)
    try:
        pattern = repo.add_search_pattern(
            SearchPattern(
                domain="phongvu.vn",
                path="/search",
                query_param="query",
                url_template="https://phongvu.vn/search?query={q}",
                confidence=0.8,
                source="discovered",
            )
        )

        assert pattern.id is not None
        assert pattern.build_url("canon 246dw") == "https://phongvu.vn/search?query=canon+246dw"
        assert repo.get_profile("phongvu.vn") is not None
        assert repo.get_best_search_pattern("phongvu.vn").id == pattern.id

        repo.record_pattern_success(pattern.id)
        repo.record_pattern_failure(pattern.id)
        stored = repo.get_best_search_pattern("phongvu.vn", min_confidence=0.0)

        assert stored is not None
        assert stored.success_count == 1
        assert stored.fail_count == 1
    finally:
        repo.close()


def test_search_pattern_upsert_reuses_existing_template(tmp_path):
    repo = _repo(tmp_path)
    try:
        first = repo.upsert_search_pattern(
            SearchPattern(
                domain="shop.test",
                url_template="https://shop.test/search?q={q}",
                confidence=0.4,
                source="discovered",
            )
        )
        second = repo.upsert_search_pattern(
            SearchPattern(
                domain="shop.test",
                path="/search",
                query_param="q",
                url_template="https://shop.test/search?q={q}",
                confidence=0.8,
                source="discovered",
            )
        )

        assert second.id == first.id
        assert second.path == "/search"
        assert second.confidence == 0.8
        assert repo.stats()["search_patterns"] == 1
    finally:
        repo.close()


def test_seed_from_legacy_patterns_is_idempotent(tmp_path):
    repo = _repo(tmp_path)
    try:
        patterns = {
            "a.test": "https://a.test/search?q={q}",
            "b.test": "https://b.test/tim-kiem?keyword={q}",
        }

        assert repo.seed_from_site_search_patterns(patterns) == 2
        assert repo.seed_from_site_search_patterns(patterns) == 0
        assert repo.stats()["domain_profiles"] == 2
        assert repo.stats()["search_patterns"] == 2
    finally:
        repo.close()


def test_observations_and_product_url_patterns_round_trip(tmp_path):
    repo = _repo(tmp_path)
    try:
        repo.upsert_profile(DomainProfile(domain="shop.test"))
        repo.add_observation(
            CrawlObservation(
                domain="shop.test",
                keyword="246dw",
                listing_url="https://shop.test/search?q=246dw",
                product_count=4,
                extracted_count=3,
                status="ok",
            )
        )
        repo.add_product_url_pattern(
            ProductUrlPattern(
                domain="shop.test",
                positive_path_hint="/san-pham/",
                negative_path_hint="/tin-tuc/",
                confidence=0.75,
                source="discovered",
            )
        )

        observations = repo.get_observations("shop.test", keyword="246dw")
        url_patterns = repo.get_product_url_patterns("shop.test")

        assert len(observations) == 1
        assert observations[0].product_count == 4
        assert len(url_patterns) == 1
        assert url_patterns[0].positive_path_hint == "/san-pham/"
    finally:
        repo.close()


def test_delete_domain_removes_learned_knowledge(tmp_path):
    repo = _repo(tmp_path)
    try:
        repo.add_search_pattern(
            SearchPattern(
                domain="shop.test",
                url_template="https://shop.test/search?q={q}",
            )
        )
        repo.add_observation(CrawlObservation(domain="shop.test", keyword="246dw", status="ok"))
        repo.add_product_url_pattern(
            ProductUrlPattern(domain="shop.test", positive_path_hint="/san-pham/")
        )

        counts = repo.delete_domain("shop.test")

        assert counts["domain_profiles"] == 1
        assert counts["search_patterns"] == 1
        assert counts["crawl_observations"] == 1
        assert counts["product_url_patterns"] == 1
        assert repo.get_profile("shop.test") is None
        assert repo.get_search_patterns("shop.test") == []
    finally:
        repo.close()


def test_blocked_domains(tmp_path):
    repo = _repo(tmp_path)
    try:
        assert repo.get_blocked_domains() == []
        assert not repo.is_domain_blocked("lahacopier.vn")

        repo.add_blocked_domain("lahacopier.vn", "not useful")
        repo.add_blocked_domain("https://www.google.com/test", "google too")

        assert "lahacopier.vn" in repo.get_blocked_domains()
        assert "google.com" in repo.get_blocked_domains()

        assert repo.is_domain_blocked("lahacopier.vn")
        assert repo.is_domain_blocked("www.lahacopier.vn")
        assert repo.is_domain_blocked("sub.lahacopier.vn")
        assert repo.is_domain_blocked("google.com")
        assert repo.is_domain_blocked("https://google.com/foo")

        repo.remove_blocked_domain("lahacopier.vn")
        assert not repo.is_domain_blocked("lahacopier.vn")
        assert repo.is_domain_blocked("google.com")
    finally:
        repo.close()


def test_domain_filter_respects_blacklist(tmp_path):
    from price_crawler.search import domain_filter

    repo = DomainKnowledgeRepository(tmp_path / "knowledge.sqlite3")
    domain_filter._SHARED_REPO = repo
    try:
        assert domain_filter.is_product_url("https://lahacopier.vn/canon-2900")
        repo.add_blocked_domain("lahacopier.vn", "test block")
        assert not domain_filter.is_product_url("https://lahacopier.vn/canon-2900")
        assert not domain_filter.is_product_url("https://sub.lahacopier.vn/canon-2900")
    finally:
        domain_filter._SHARED_REPO = None
        repo.close()


def test_domain_profile_serp_metrics(tmp_path):
    repo = _repo(tmp_path)
    try:
        repo.record_serp_match("match.com")
        repo.record_serp_fail("fail.com")
        repo.record_serp_match("match.com")

        profile_match = repo.get_profile("match.com")
        profile_fail = repo.get_profile("fail.com")

        assert profile_match is not None
        assert profile_match.serp_verified_count == 2
        assert profile_match.serp_match_count == 2
        assert profile_match.serp_fail_count == 0
        assert profile_match.confidence > 0.5

        assert profile_fail is not None
        assert profile_fail.serp_verified_count == 1
        assert profile_fail.serp_match_count == 0
        assert profile_fail.serp_fail_count == 1
        assert profile_fail.confidence < 0.5
    finally:
        repo.close()

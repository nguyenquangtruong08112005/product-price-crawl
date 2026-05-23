import asyncio
from contextlib import asynccontextmanager

from price_crawler.core.models import STATUS_OK, CrawlResult
from price_crawler.domain import DomainKnowledgeRepository, SearchPattern
from price_crawler.services import crawl
from price_crawler.services.url_filter import filter_search_urls


def test_domain_first_processes_all_domains(monkeypatch, tmp_path):
    domains = [f"d{i}.test" for i in range(6)]
    seen_domains = []

    async def fake_crawl_keyword(**kwargs):
        seen_domains.append(kwargs["domain"])
        return []

    monkeypatch.setattr(crawl, "_crawl_keyword_in_session", fake_crawl_keyword)
    repo = DomainKnowledgeRepository(tmp_path / "knowledge.sqlite3")
    try:
        asyncio.run(
            crawl._crawl_domain_first(
                keywords=["246dw"],
                domains=domains,
                chain=object(),
                site_search=object(),
                domain_repo=repo,
                browser=object(),
                cloak=_FakeCloak(),
                writer=_FakeWriter(),
                progress=None,
                should_stop=None,
            )
        )
    finally:
        repo.close()

    assert seen_domains == domains


def test_domain_keyword_uses_cached_pattern_before_legacy_provider(monkeypatch, tmp_path):
    repo = DomainKnowledgeRepository(tmp_path / "knowledge.sqlite3")
    try:
        repo.add_search_pattern(
            SearchPattern(
                domain="shop.test",
                url_template="https://shop.test/search?q={q}",
                confidence=0.8,
                source="discovered",
            )
        )

        async def fake_extract_product_price(url, *_args, **kwargs):
            return CrawlResult(url=url, price="1.000.000", status=STATUS_OK)

        monkeypatch.setattr(crawl, "_extract_product_price", fake_extract_product_price)

        results = asyncio.run(
            crawl._crawl_keyword_in_session(
                keyword="246dw",
                domain="shop.test",
                session=_FakeSession(),
                site_search=_ForbiddenSiteSearch(),
                domain_repo=repo,
                chain=object(),
                browser=object(),
                cloak=object(),
                progress=None,
            )
        )

        assert len(results) == 1
        assert results[0].url == "https://shop.test/san-pham/may-in-canon-246dw"
        assert repo.get_profile("shop.test").total_success_count == 1
    finally:
        repo.close()


def test_run_crawl_job_does_not_write_excel_during_crawl(monkeypatch, tmp_path):
    captured = {}

    class FakeWriter:
        def __init__(self, path, *, max_results_per_keyword):
            raise AssertionError("ExcelWriter should only run from explicit export")

        def append_keyword_result(self, *_args):
            return None

    class FakeBrowserManager:
        def __init__(self, **_kwargs):
            return None

        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return None

    class FakeCloak:
        async def close(self):
            return None

    class FakeDomainKnowledgeRepository:
        def close(self):
            return None

    class FakeResultStore:
        def create_run(self, *, total_keywords, **kwargs):
            captured["total_keywords"] = total_keywords
            captured["run_meta"] = kwargs
            return 123

        def finish_run(self, run_id, *, status="completed"):
            captured["run_id"] = run_id
            captured["status"] = status

        def close(self):
            captured["store_closed"] = True

    async def fake_open_search(**_kwargs):
        return []

    monkeypatch.setattr(crawl, "ExcelWriter", FakeWriter)
    monkeypatch.setattr(crawl, "BrowserManager", FakeBrowserManager)
    monkeypatch.setattr(crawl, "CloakExtractor", FakeCloak)
    monkeypatch.setattr(crawl, "DomainKnowledgeRepository", FakeDomainKnowledgeRepository)
    monkeypatch.setattr(crawl, "CrawlResultStore", FakeResultStore)
    monkeypatch.setattr(crawl, "_crawl_open_search", fake_open_search)

    config = crawl.AppConfig(max_results_per_keyword=7)
    asyncio.run(
        crawl.run_crawl_job(
            raw_keywords="246dw",
            raw_domains="",
            output_path=str(tmp_path / "prices.xlsx"),
            config=config,
        )
    )

    assert captured["total_keywords"] == 1
    assert captured["run_meta"]["mode"] == "open_search"
    assert captured["run_meta"]["domain_count"] == 0
    assert captured["run_id"] == 123
    assert captured["status"] == "completed"
    assert captured["store_closed"] is True


class _FakeWriter:
    def __init__(self):
        self.write_count = 0

    def write_all(self, *_args):
        self.write_count += 1


class _FakeCloak:
    @asynccontextmanager
    async def domain_session(self):
        yield None


class _FakeSession:
    async def fetch_listing_html(self, url):
        assert url == "https://shop.test/search?q=246dw"
        return """
        <html><body>
          <a href="/san-pham/may-in-canon-246dw">May in Canon 246dw</a>
        </body></html>
        """


class _ForbiddenSiteSearch:
    async def search(self, *_args, **_kwargs):
        raise AssertionError("legacy site search should not be called")


def test_open_search_stops_after_needed_candidate_batch(monkeypatch):
    attempted_batches = []

    class FakeProviderChain:
        async def iter_search(self, *_args, **_kwargs):
            yield "fake", [f"https://shop{i}.test/246dw" for i in range(10)]

    async def fake_try_candidates_parallel(urls, **_kwargs):
        attempted_batches.append(list(urls))
        return [
            CrawlResult(url=url, price=str(1_000_000 + idx), status=STATUS_OK)
            for idx, url in enumerate(urls)
        ]

    monkeypatch.setattr(crawl, "_try_candidates_parallel", fake_try_candidates_parallel)

    results = asyncio.run(
        crawl._search_with_quality_gate(
            chain=FakeProviderChain(),
            keyword="246dw",
            domain=None,
            session=None,
            browser=object(),
            cloak=object(),
            progress=None,
            min_valid=5,
            candidate_concurrency=3,
            candidate_limit=10,
        )
    )

    assert len(results) == 5
    assert attempted_batches == [[f"https://shop{i}.test/246dw" for i in range(5)]]


def test_open_search_continues_only_for_missing_candidates(monkeypatch):
    attempted_batches = []

    class FakeProviderChain:
        async def iter_search(self, *_args, **_kwargs):
            yield "fake", [f"https://shop{i}.test/246dw" for i in range(10)]

    async def fake_try_candidates_parallel(urls, **_kwargs):
        attempted_batches.append(list(urls))
        if len(attempted_batches) == 1:
            return [
                CrawlResult(url=urls[0], price="1000000", status=STATUS_OK),
                CrawlResult(url=urls[1], price="1000001", status=STATUS_OK),
                CrawlResult(url=urls[2], price="Không có sản phẩm"),
            ]
        return [
            CrawlResult(url=url, price=str(1_000_010 + idx), status=STATUS_OK)
            for idx, url in enumerate(urls)
        ]

    monkeypatch.setattr(crawl, "_try_candidates_parallel", fake_try_candidates_parallel)

    results = asyncio.run(
        crawl._search_with_quality_gate(
            chain=FakeProviderChain(),
            keyword="246dw",
            domain=None,
            session=None,
            browser=object(),
            cloak=object(),
            progress=None,
            min_valid=4,
            candidate_concurrency=3,
            candidate_limit=10,
        )
    )

    assert len(results) == 4
    assert attempted_batches == [
        [f"https://shop{i}.test/246dw" for i in range(4)],
        [f"https://shop{i}.test/246dw" for i in range(4, 6)],
    ]


def test_quality_gate_replacement_skips_already_seen_urls(monkeypatch):
    attempted_batches = []

    class FakeProviderChain:
        async def iter_search(self, *_args, **_kwargs):
            yield "fake", [f"https://shop{i}.test/246dw" for i in range(6)]

    async def fake_try_candidates_parallel(urls, **_kwargs):
        attempted_batches.append(list(urls))
        return [
            CrawlResult(url=url, price=str(1_000_000 + idx), status=STATUS_OK)
            for idx, url in enumerate(urls)
        ]

    monkeypatch.setattr(crawl, "_try_candidates_parallel", fake_try_candidates_parallel)

    results = asyncio.run(
        crawl._search_with_quality_gate(
            chain=FakeProviderChain(),
            keyword="246dw",
            domain=None,
            session=None,
            browser=object(),
            cloak=object(),
            progress=None,
            min_valid=2,
            candidate_concurrency=3,
            candidate_limit=6,
            exclude_urls={f"https://shop{i}.test/246dw" for i in range(4)},
        )
    )

    assert [r.url for r in results] == [
        "https://shop4.test/246dw",
        "https://shop5.test/246dw",
    ]
    assert attempted_batches == [
        [
            "https://shop4.test/246dw",
            "https://shop5.test/246dw",
        ]
    ]


def test_open_search_drops_outlier_when_no_replacement(monkeypatch, tmp_path):
    class FakeProviderChain:
        available_names = ["fake"]

    async def fake_search_with_quality_gate(**kwargs):
        if kwargs.get("exclude_urls"):
            return []
        return [
            CrawlResult(url="https://shop1.test/7810dw", price="6750000", status=STATUS_OK),
            CrawlResult(url="https://shop2.test/7810dw", price="6350000", status=STATUS_OK),
            CrawlResult(url="https://shop3.test/7810dw", price="6750000", status=STATUS_OK),
            CrawlResult(url="https://shop4.test/7810dw", price="6845000", status=STATUS_OK),
            CrawlResult(url="https://bad.test/7810dw", price="250000", status=STATUS_OK),
        ]

    monkeypatch.setattr(crawl, "_search_with_quality_gate", fake_search_with_quality_gate)
    store = crawl.CrawlResultStore(tmp_path / "results.sqlite3")
    try:
        results = asyncio.run(
            crawl._crawl_open_search(
                keywords=["7810dw"],
                chain=FakeProviderChain(),
                site_search=object(),
                browser=object(),
                cloak=object(),
                result_store=store,
                run_id=store.create_run(total_keywords=1),
                open_search_target_results=5,
            )
        )
    finally:
        store.close()

    assert len(results[0].results) == 4
    assert all("bad.test" not in item.url for item in results[0].results)


def test_open_search_rejects_outlier_replacement_immediately(monkeypatch, tmp_path):
    class FakeProviderChain:
        available_names = ["fake"]

    bad_1 = "https://bad1.test/7640dw"
    bad_2 = "https://bad2.test/7640dw"
    good_5 = "https://shop5.test/7640dw"
    calls: list[set[str]] = []

    async def fake_search_with_quality_gate(**kwargs):
        exclude_urls = set(kwargs.get("exclude_urls") or set())
        calls.append(exclude_urls)
        if not exclude_urls:
            return [
                CrawlResult(url="https://shop1.test/7640dw", price="5650000", status=STATUS_OK),
                CrawlResult(url="https://shop2.test/7640dw", price="5890000", status=STATUS_OK),
                CrawlResult(url="https://shop3.test/7640dw", price="5890000", status=STATUS_OK),
                CrawlResult(url="https://shop4.test/7640dw", price="5900000", status=STATUS_OK),
                CrawlResult(url=bad_1, price="72000", status=STATUS_OK),
            ]
        if bad_2 not in exclude_urls:
            return [CrawlResult(url=bad_2, price="490834", status=STATUS_OK)]
        return [CrawlResult(url=good_5, price="5880000", status=STATUS_OK)]

    monkeypatch.setattr(crawl, "_search_with_quality_gate", fake_search_with_quality_gate)
    store = crawl.CrawlResultStore(tmp_path / "results.sqlite3")
    try:
        results = asyncio.run(
            crawl._crawl_open_search(
                keywords=["7640dw"],
                chain=FakeProviderChain(),
                site_search=object(),
                browser=object(),
                cloak=object(),
                result_store=store,
                run_id=store.create_run(total_keywords=1),
                open_search_target_results=5,
            )
        )
    finally:
        store.close()

    urls = [item.url for item in results[0].results]
    assert bad_1 not in urls
    assert bad_2 not in urls
    assert good_5 in urls
    assert len(results[0].results) == 5
    assert any(bad_1 in excluded for excluded in calls[1:])
    assert any(bad_2 in excluded for excluded in calls[2:])


def test_open_search_keyword_concurrency_is_adaptive():
    assert crawl._open_search_keyword_concurrency(1) == 1
    assert crawl._open_search_keyword_concurrency(20) == 3
    assert crawl._open_search_keyword_concurrency(30) == 4
    assert crawl._open_search_keyword_concurrency(31) == 1
    assert crawl._open_search_keyword_concurrency(2_000) == 1


def test_open_search_keyword_concurrency_resolver_respects_modes():
    assert (
        crawl.resolve_open_search_keyword_concurrency(
            20,
            "auto",
            has_domains=False,
            persistent_profile=False,
        )
        == 3
    )
    assert (
        crawl.resolve_open_search_keyword_concurrency(
            2_000,
            "4",
            has_domains=False,
            persistent_profile=False,
        )
        == 4
    )
    assert (
        crawl.resolve_open_search_keyword_concurrency(
            20,
            "4",
            has_domains=True,
            persistent_profile=False,
        )
        == 1
    )
    assert (
        crawl.resolve_open_search_keyword_concurrency(
            20,
            "4",
            has_domains=False,
            persistent_profile=True,
        )
        == 1
    )
    assert (
        crawl.resolve_open_search_keyword_concurrency(
            20,
            "invalid",
            has_domains=False,
            persistent_profile=False,
        )
        == 3
    )


def test_open_search_parallel_limits_active_keywords(monkeypatch):
    active = 0
    max_active = 0
    completed_indexes = []

    async def fake_crawl_one(**kwargs):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return CrawlResult(
            url=f"https://shop.test/{kwargs['keyword']}",
            price="1000000",
            status=STATUS_OK,
        )

    async def fake_keyword_result(**kwargs):
        item = await fake_crawl_one(**kwargs)
        return crawl.KeywordResult(keyword=kwargs["keyword"], results=[item])

    monkeypatch.setattr(crawl, "_crawl_one_open_search_keyword", fake_keyword_result)

    def on_keyword_result(index, _result):
        completed_indexes.append(index)

    results = asyncio.run(
        crawl._crawl_open_search(
            keywords=[f"k{i}" for i in range(1, 11)],
            chain=object(),
            site_search=object(),
            browser=object(),
            cloak=object(),
            on_keyword_result=on_keyword_result,
            candidate_concurrency=3,
            open_search_keyword_concurrency="auto",
        )
    )

    assert max_active == 3
    assert [result.keyword for result in results] == [f"k{i}" for i in range(1, 11)]
    assert sorted(completed_indexes) == list(range(1, 11))


def test_filter_google_urls_excludes_tag_pages():
    urls = [
        "https://chauapc.com.vn/tu-khoa/canon-mf-443dw-gia-re",
        "https://mucinsaigon.com/tu-khoa-san-pham/b7810dw",
        "https://thiensoncomputer.vn/tags/may-in-hp-laserjet-pro-m404dn-gia-re/",
        "https://other.com/may-in-hp-laserjet-pro-m404dn",
    ]
    filtered = filter_search_urls("m404dn", urls)
    # Only the last one should remain, since the first three are tag/keyword/tags pages
    assert len(filtered) == 1
    assert filtered[0] == "https://other.com/may-in-hp-laserjet-pro-m404dn"

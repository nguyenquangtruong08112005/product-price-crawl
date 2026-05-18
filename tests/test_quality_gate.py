"""Tests for Phase 5: Provider Fallback Quality Gate.

Verifies candidate ranking, quality validation, and the iterative
try-candidates loop.
"""

import asyncio

from price_crawler.core.constants import (
    MIN_CREDIBLE_PRICE,
    PRICE_BLOCKED,
    PRICE_CONTACT,
    PRICE_ERROR,
    PRICE_NOT_FOUND,
)
from price_crawler.core.models import (
    STATUS_BLOCKED,
    STATUS_ERROR,
    STATUS_OK,
    CrawlResult,
)
from price_crawler.search.base import ProviderChain, SearchProvider
from price_crawler.services.crawl import (
    _extract_results_from_listing,
    _is_validated_result,
    _rank_candidate_urls,
    _rank_listing_candidate_urls,
    _rejection_reason,
    _search_with_quality_gate,
    _try_candidates,
    _try_candidates_parallel,
)

# ── _is_validated_result ──────────────────────────────────────────


def test_valid_numeric_price_passes_quality_gate():
    result = CrawlResult(url="https://x.test/p", price="3990000", status=STATUS_OK)
    assert _is_validated_result(result) is True


def test_blocked_status_fails_quality_gate():
    result = CrawlResult(url="https://x.test/p", price="3990000", status=STATUS_BLOCKED)
    assert _is_validated_result(result) is False


def test_error_status_fails_quality_gate():
    result = CrawlResult(
        url="https://x.test/p",
        price=PRICE_ERROR,
        status=STATUS_ERROR,
        error="timeout",
    )
    assert _is_validated_result(result) is False


def test_not_found_price_fails_quality_gate():
    result = CrawlResult(url="https://x.test/p", price=PRICE_NOT_FOUND)
    assert _is_validated_result(result) is False


def test_contact_price_fails_quality_gate():
    result = CrawlResult(url="https://x.test/p", price=PRICE_CONTACT, status=STATUS_OK)
    assert _is_validated_result(result) is False


def test_below_threshold_price_fails_quality_gate():
    low_price = str(MIN_CREDIBLE_PRICE - 1)
    result = CrawlResult(url="https://x.test/p", price=low_price, status=STATUS_OK)
    assert _is_validated_result(result) is False


def test_threshold_price_passes_quality_gate():
    result = CrawlResult(
        url="https://x.test/p",
        price=str(MIN_CREDIBLE_PRICE),
        status=STATUS_OK,
    )
    assert _is_validated_result(result) is True


def test_dotted_numeric_price_passes_quality_gate():
    result = CrawlResult(url="https://x.test/p", price="3.990.000 đ", status=STATUS_OK)
    assert _is_validated_result(result) is True


def test_call_text_fails_quality_gate():
    result = CrawlResult(url="https://x.test/p", price="call", status=STATUS_OK)
    assert _is_validated_result(result) is False


# ── _rejection_reason ─────────────────────────────────────────────


def test_rejection_reason_blocked():
    result = CrawlResult(url="u", price="x", status=STATUS_BLOCKED)
    assert _rejection_reason(result) == "blocked"


def test_rejection_reason_error():
    result = CrawlResult(url="u", price=PRICE_ERROR, status=STATUS_ERROR, error="timeout")
    assert "timeout" in _rejection_reason(result)


def test_rejection_reason_contact():
    result = CrawlResult(url="u", price=PRICE_CONTACT, status=STATUS_OK)
    assert _rejection_reason(result) == "contact_only"


def test_rejection_reason_below_threshold():
    result = CrawlResult(url="u", price="100", status=STATUS_OK)
    assert "below_threshold" in _rejection_reason(result)


# ── _rank_candidate_urls ──────────────────────────────────────────


def test_rank_puts_keyword_in_path_first():
    urls = [
        "https://shop.test/other-product",
        "https://shop.test/may-in-canon-lbp-246dw",
        "https://shop.test/may-in-hp-246dw-nk",
    ]
    ranked = _rank_candidate_urls("246dw", urls)
    # Only URLs containing the keyword in path survive filtering
    assert len(ranked) == 2
    assert all("246dw" in url for url in ranked)
    # "other-product" is filtered out because it doesn't contain keyword
    assert "https://shop.test/other-product" not in ranked


def test_rank_filters_out_junk_urls():
    urls = [
        "https://shop.test/blog/review-246dw",
        "https://shop.test/may-in-canon-246dw",
    ]
    ranked = _rank_candidate_urls("246dw", urls)
    assert len(ranked) == 1
    assert "may-in-canon" in ranked[0]


def test_rank_returns_empty_when_all_junk():
    urls = [
        "https://shop.test/blog/review-246dw",
        "https://shop.test/tin-tuc/246dw-moi",
    ]
    ranked = _rank_candidate_urls("246dw", urls)
    assert ranked == []


def test_rank_rejects_unrelated_search_results_even_if_provider_returns_them():
    urls = [
        "https://www.astrologyanswers.com/horoscopes/",
        "https://mynursingadmission.com/college/example/",
        "https://shop.test/may-in-canon-mf-452dw",
    ]

    ranked = _rank_candidate_urls("452dw", urls)

    assert ranked == ["https://shop.test/may-in-canon-mf-452dw"]


def test_rank_rejects_consumable_accessory_results():
    urls = [
        "https://www.anphatpc.com.vn/muc-hop-may-in-laser-canon-070-black-chinh-hang.html?search=246dw",
        "https://www.anphatpc.com.vn/may-in-laser-den-trang-lbp246dw.html",
    ]

    ranked = _rank_candidate_urls("246dw", urls)

    assert ranked == ["https://www.anphatpc.com.vn/may-in-laser-den-trang-lbp246dw.html"]


def test_rank_listing_candidate_keeps_same_domain_category_without_keyword():
    urls = [
        "https://hacom.vn/may-in-laser",
        "https://hacom.vn/muc-may-in?brand=brother",
        "https://other.test/may-in-laser",
    ]

    ranked = _rank_listing_candidate_urls("7810dw", urls, "hacom.vn")

    assert ranked == ["https://hacom.vn/may-in-laser"]


# ── _try_candidates ───────────────────────────────────────────────


def test_try_candidates_stops_after_min_valid():
    """Should stop iterating after finding min_valid good results."""
    call_count = 0

    async def fake_extract(url, *_args, **_kwargs):
        nonlocal call_count
        call_count += 1
        return CrawlResult(url=url, price="3990000", status=STATUS_OK)

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price

    try:
        crawl_module._extract_product_price = fake_extract

        results = asyncio.run(
            _try_candidates(
                ["https://a.test/p1", "https://a.test/p2", "https://a.test/p3"],
                keyword="246dw",
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
                min_valid=2,
            )
        )

        assert len(results) == 2
        assert call_count == 2  # Should stop after 2, not try all 3
    finally:
        crawl_module._extract_product_price = original


def test_try_candidates_skips_blocked_tries_next():
    """Blocked results should be skipped and next candidate tried."""
    responses = [
        CrawlResult(url="https://a.test/p1", price=PRICE_BLOCKED, status=STATUS_BLOCKED),
        CrawlResult(url="https://a.test/p2", price="3990000", status=STATUS_OK),
    ]
    call_idx = 0

    async def fake_extract(url, *_args, **_kwargs):
        nonlocal call_idx
        result = responses[call_idx]
        call_idx += 1
        return result

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price

    try:
        crawl_module._extract_product_price = fake_extract

        results = asyncio.run(
            _try_candidates(
                ["https://a.test/p1", "https://a.test/p2"],
                keyword="246dw",
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
                min_valid=1,
            )
        )

        assert len(results) == 1
        assert results[0].price == "3990000"
    finally:
        crawl_module._extract_product_price = original


def test_try_candidates_returns_best_invalid_when_all_fail():
    """When all candidates fail, return the first invalid result for reporting."""

    async def fake_extract(url, *_args, **_kwargs):
        return CrawlResult(url=url, price=PRICE_NOT_FOUND, status=STATUS_OK)

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price

    try:
        crawl_module._extract_product_price = fake_extract

        results = asyncio.run(
            _try_candidates(
                ["https://a.test/p1", "https://a.test/p2"],
                keyword="246dw",
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
                min_valid=1,
            )
        )

        assert len(results) == 1
        assert results[0].price == PRICE_NOT_FOUND
    finally:
        crawl_module._extract_product_price = original


def test_try_candidates_parallel_collects_ranked_valid_results():
    """Parallel candidate mode should still return results in candidate order."""

    async def fake_extract(url, *_args, **_kwargs):
        await asyncio.sleep(0.01 if url.endswith("2") else 0)
        return CrawlResult(url=url, price="3990000", status=STATUS_OK)

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price

    try:
        crawl_module._extract_product_price = fake_extract

        results = asyncio.run(
            _try_candidates_parallel(
                ["https://a.test/p1", "https://a.test/p2", "https://a.test/p3"],
                keyword="246dw",
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
                min_valid=3,
                candidate_concurrency=3,
            )
        )

        assert [r.url for r in results] == [
            "https://a.test/p1",
            "https://a.test/p2",
            "https://a.test/p3",
        ]
    finally:
        crawl_module._extract_product_price = original


def test_listing_results_return_empty_when_no_valid_price():
    """Internal listing search should not count as success without valid prices."""

    async def fake_extract(url, *_args, **_kwargs):
        return CrawlResult(url=url, price=PRICE_NOT_FOUND, status=STATUS_OK)

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price

    try:
        crawl_module._extract_product_price = fake_extract

        results = asyncio.run(
            _extract_results_from_listing(
                keyword="246dw",
                listing_url="https://shop.test/search?q=246dw",
                html="""
                <div class="product-card">
                  <a href="/may-in-canon-246dw">Canon 246dw</a>
                </div>
                """,
                limit=5,
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
            )
        )

        assert results == []
    finally:
        crawl_module._extract_product_price = original


def test_provider_chain_iter_search_is_lazy():
    """Consumers can stop after validating one provider without calling later ones."""
    first = _FakeProvider("first", ["https://shop.test/may-in-canon-246dw"])
    second = _FakeProvider("second", ["https://shop.test/may-in-canon-246dw-2"])
    chain = ProviderChain([first, second])

    async def consume_one():
        async for item in chain.iter_search("246dw"):
            return item
        return None

    provider_name, urls = asyncio.run(consume_one())

    assert provider_name == "first"
    assert urls == ["https://shop.test/may-in-canon-246dw"]
    assert first.calls == 1
    assert second.calls == 0


def test_search_with_quality_gate_continues_after_invalid_provider():
    first = _FakeProvider("first", ["https://shop.test/may-in-canon-246dw"])
    second = _FakeProvider("second", ["https://shop.test/may-in-canon-246dw-2"])
    chain = ProviderChain([first, second])

    async def fake_extract(url, *_args, **_kwargs):
        if url.endswith("246dw"):
            return CrawlResult(url=url, price=PRICE_BLOCKED, status=STATUS_BLOCKED)
        return CrawlResult(url=url, price="3990000", status=STATUS_OK)

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price

    try:
        crawl_module._extract_product_price = fake_extract

        results = asyncio.run(
            _search_with_quality_gate(
                chain=chain,
                keyword="246dw",
                domain="shop.test",
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
                min_valid=1,
            )
        )

        assert len(results) == 1
        assert results[0].price == "3990000"
        assert first.calls == 1
        assert second.calls == 1
    finally:
        crawl_module._extract_product_price = original


class _FakeProvider(SearchProvider):
    def __init__(self, name: str, urls: list[str]) -> None:
        self._name = name
        self._urls = urls
        self.calls = 0

    @property
    def name(self) -> str:
        return self._name

    async def search(self, keyword: str, *, domain: str | None = None, limit: int = 5):
        self.calls += 1
        return self._urls[:limit]

    def is_available(self) -> bool:
        return True

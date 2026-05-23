"""Tests for Phase 5: Provider Fallback Quality Gate.

Verifies candidate ranking, quality validation, and the iterative
try-candidates loop.
"""

import asyncio

from price_crawler.core.constants import (
    MIN_CREDIBLE_PRICE,
    PRICE_BLOCKED,
    PRICE_CONTACT,
    PRICE_DISCONTINUED,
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
    _search_with_quality_gate,
    _serp_fallback_or_result,
    _try_candidates,
    _try_candidates_parallel,
)
from price_crawler.services.quality import (
    has_numeric_price as _has_numeric_price,
)
from price_crawler.services.quality import (
    is_displayable_result as _is_displayable_result,
)
from price_crawler.services.quality import (
    rejection_reason as _rejection_reason,
)
from price_crawler.services.url_filter import (
    filter_search_urls as _filter_google_urls,
)
from price_crawler.services.url_filter import (
    rank_candidate_urls as _rank_candidate_urls,
)
from price_crawler.services.url_filter import (
    rank_listing_candidate_urls as _rank_listing_candidate_urls,
)
from price_crawler.services.url_filter import (
    url_identity_key as _url_identity_key,
)

# ── _is_displayable_result ──────────────────────────────────────────


def test_valid_numeric_price_is_displayable():
    result = CrawlResult(url="https://x.test/p", price="3990000", status=STATUS_OK)
    assert _is_displayable_result(result) is True


def test_blocked_status_not_displayable():
    result = CrawlResult(url="https://x.test/p", price="3990000", status=STATUS_BLOCKED)
    assert _is_displayable_result(result) is False


def test_error_status_not_displayable():
    result = CrawlResult(
        url="https://x.test/p",
        price=PRICE_ERROR,
        status=STATUS_ERROR,
        error="timeout",
    )
    assert _is_displayable_result(result) is False


def test_not_found_price_not_displayable():
    result = CrawlResult(url="https://x.test/p", price=PRICE_NOT_FOUND)
    assert _is_displayable_result(result) is False


def test_contact_price_is_displayable():
    result = CrawlResult(url="https://x.test/p", price=PRICE_CONTACT, status=STATUS_OK)
    assert _is_displayable_result(result) is True


def test_discontinued_price_is_displayable_by_default():
    result = CrawlResult(url="https://x.test/p", price=PRICE_DISCONTINUED, status=STATUS_OK)
    assert _is_displayable_result(result) is True


def test_status_only_prices_can_be_filtered_out():
    contact = CrawlResult(url="https://x.test/p1", price=PRICE_CONTACT, status=STATUS_OK)
    discontinued = CrawlResult(
        url="https://x.test/p2",
        price=PRICE_DISCONTINUED,
        status=STATUS_OK,
    )

    assert _is_displayable_result(contact, result_filter_mode="priced_only") is False
    assert _is_displayable_result(discontinued, result_filter_mode="priced_only") is False


def test_serp_fallback_does_not_override_discontinued_page():
    fallback = CrawlResult(
        url="https://x.test/p",
        price=PRICE_DISCONTINUED,
        status=STATUS_OK,
    )

    result = _serp_fallback_or_result(
        fallback,
        serp_data=("3990000", "google_serp"),
        url=fallback.url,
        keyword="246dw",
        crawl_mode="balanced",
    )

    assert result is fallback
    assert result.price == PRICE_DISCONTINUED


def test_below_threshold_price_not_displayable():
    low_price = str(MIN_CREDIBLE_PRICE - 1)
    result = CrawlResult(url="https://x.test/p", price=low_price, status=STATUS_OK)
    assert _is_displayable_result(result) is False


def test_threshold_price_is_displayable():
    result = CrawlResult(
        url="https://x.test/p",
        price=str(MIN_CREDIBLE_PRICE),
        status=STATUS_OK,
    )
    assert _is_displayable_result(result) is True


def test_dotted_numeric_price_is_displayable():
    result = CrawlResult(url="https://x.test/p", price="3.990.000 đ", status=STATUS_OK)
    assert _is_displayable_result(result) is True


def test_url_identity_ignores_search_tracking_query():
    base = "https://www.dienmayxanh.com/may-in/laser-trang-den-hp-laserjet-m211d-9yf82a"
    tracked = (
        "https://www.dienmayxanh.com/may-in/laser-trang-den-hp-laserjet-m211d-9yf82a"
        "?srsltid=AfmBOorgQY5xmzxPn9k1vDskNaJMoQSdzQrC5z7sTr4N31h1Tv4AvbgS"
    )

    assert _url_identity_key(base) == _url_identity_key(tracked)


def test_url_identity_keeps_meaningful_query():
    first = "https://shop.test/product.php?id=1&utm_source=google"
    second = "https://shop.test/product.php?id=2&utm_source=google"

    assert _url_identity_key(first) != _url_identity_key(second)


def test_call_text_is_displayable():
    result = CrawlResult(url="https://x.test/p", price="call", status=STATUS_OK)
    assert _is_displayable_result(result) is True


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


def test_rejection_reason_discontinued():
    result = CrawlResult(url="u", price=PRICE_DISCONTINUED, status=STATUS_OK)
    assert _rejection_reason(result) == "discontinued"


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


def test_rank_preserves_google_order_after_filtering():
    urls = [
        "https://known.test/product/canon-lbp-246dw-long-seo-title-with-many-words",
        "https://small.test/246dw",
    ]

    ranked = _rank_candidate_urls("246dw", urls)

    assert ranked == urls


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


def test_rank_accent_insensitive_vietnamese():
    urls = [
        "https://phongvu.vn/may-in-phun-mau-canon-pixma-g3020--s210300185",
        "https://hacom.vn/may-in-phun-mau-canon-pixma-g3020",
        "https://shop.test/unrelated-item",
    ]
    ranked = _rank_candidate_urls("máy in Canon G3020", urls)
    assert len(ranked) == 2
    assert "phongvu.vn" in ranked[0]
    assert "hacom.vn" in ranked[1]


def test_filter_accent_insensitive_vietnamese():
    urls = [
        "https://phucanh.vn/may-in-phun-mau-da-nang-canon-pixma-g3020.html",
        "https://dinhvangcomputer.vn/san-pham/may-in-phun-mau-canon-pixma-g3020/",
        "https://shop.test/some-other-slug",
    ]
    filtered = _filter_google_urls("máy in Canon G3020", urls)
    assert len(filtered) == 2
    assert "phucanh.vn" in filtered[0]
    assert "dinhvangcomputer.vn" in filtered[1]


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


def test_try_candidates_skips_duplicate_tracking_url():
    """Same product URL with only tracking query should not be crawled twice."""
    call_count = 0

    async def fake_extract(url, *_args, **_kwargs):
        nonlocal call_count
        call_count += 1
        return CrawlResult(url=url, price="2990000", status=STATUS_OK)

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price

    try:
        crawl_module._extract_product_price = fake_extract
        base = "https://www.dienmayxanh.com/may-in/laser-trang-den-hp-laserjet-m211d-9yf82a"
        tracked = f"{base}?srsltid=AfmBOorgQY5xmzxPn9k1vDskNaJMoQSdzQrC5z7sTr4N31h1Tv4AvbgS"

        results = asyncio.run(
            _try_candidates(
                [base, tracked],
                keyword="m211d",
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
                min_valid=2,
            )
        )

        assert len(results) == 1
        assert call_count == 1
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
        self.limits: list[int] = []

    @property
    def name(self) -> str:
        return self._name

    async def search(self, keyword: str, *, domain: str | None = None, limit: int = 5):
        self.calls += 1
        self.limits.append(limit)
        return self._urls[:limit]

    def is_available(self) -> bool:
        return True


def test_open_search_fetches_next_five_for_backfill_when_candidate_limit_is_five():
    urls = [f"https://shop.test/p{i}-246dw" for i in range(1, 11)]
    provider = _FakeProvider("first", urls)
    chain = ProviderChain([provider])

    async def fake_extract(url, *_args, **_kwargs):
        if url.endswith(tuple(f"p{i}-246dw" for i in range(1, 6))):
            return CrawlResult(url=url, price=PRICE_NOT_FOUND, status=STATUS_OK)
        return CrawlResult(url=url, price="3990000", status=STATUS_OK)

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price
    try:
        crawl_module._extract_product_price = fake_extract
        results = asyncio.run(
            _search_with_quality_gate(
                chain=chain,
                keyword="246dw",
                domain=None,
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
                min_valid=5,
                candidate_limit=5,
                candidate_concurrency=1,
            )
        )

        assert provider.limits == [10]
        assert [result.url for result in results if result.price == "3990000"] == urls[5:10]
    finally:
        crawl_module._extract_product_price = original


def test_priced_only_quality_gate_skips_contact_and_discontinued_results():
    urls = [
        "https://shop.test/p1-246dw",
        "https://shop.test/p2-246dw",
        "https://shop.test/p3-246dw",
        "https://shop.test/p4-246dw",
    ]
    provider = _FakeProvider("first", urls)
    chain = ProviderChain([provider])

    async def fake_extract(url, *_args, **_kwargs):
        if url.endswith("p1-246dw"):
            return CrawlResult(url=url, price=PRICE_CONTACT, status=STATUS_OK)
        if url.endswith("p2-246dw"):
            return CrawlResult(url=url, price=PRICE_DISCONTINUED, status=STATUS_OK)
        return CrawlResult(url=url, price="3990000", status=STATUS_OK)

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price
    try:
        crawl_module._extract_product_price = fake_extract
        results = asyncio.run(
            _search_with_quality_gate(
                chain=chain,
                keyword="246dw",
                domain=None,
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
                min_valid=2,
                candidate_limit=2,
                candidate_concurrency=1,
                result_filter_mode="priced_only",
            )
        )

        assert [result.url for result in results] == urls[2:4]
        assert all(result.price == "3990000" for result in results)
    finally:
        crawl_module._extract_product_price = original


def test_has_numeric_price():
    # Valid numeric price
    assert _has_numeric_price(CrawlResult(url="u", price="3990000", status=STATUS_OK)) is True
    assert _has_numeric_price(CrawlResult(url="u", price="2.990.000₫", status=STATUS_OK)) is True

    # Contact status/call should NOT have numeric price
    assert _has_numeric_price(CrawlResult(url="u", price=PRICE_CONTACT, status=STATUS_OK)) is False
    assert (
        _has_numeric_price(CrawlResult(url="u", price=PRICE_DISCONTINUED, status=STATUS_OK))
        is False
    )
    assert _has_numeric_price(CrawlResult(url="u", price="Liên hệ", status=STATUS_OK)) is False
    assert _has_numeric_price(CrawlResult(url="u", price="call 123", status=STATUS_OK)) is False

    # Blocked/Error should NOT have numeric price
    assert _has_numeric_price(CrawlResult(url="u", price="3990000", status=STATUS_BLOCKED)) is False
    assert _has_numeric_price(CrawlResult(url="u", price="3990000", status=STATUS_ERROR)) is False
    assert (
        _has_numeric_price(CrawlResult(url="u", price=PRICE_NOT_FOUND, status=STATUS_OK)) is False
    )


def test_try_candidates_does_not_stop_early_for_contact():
    """Should NOT stop after finding contact-only results if min_valid is not reached."""
    responses = [
        CrawlResult(url="https://a.test/p1", price=PRICE_CONTACT, status=STATUS_OK),
        CrawlResult(url="https://a.test/p2", price="3990000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p3", price="4990000", status=STATUS_OK),
    ]
    call_idx = 0

    async def fake_extract(url, *_args, **_kwargs):
        nonlocal call_idx
        res = responses[call_idx]
        call_idx += 1
        return res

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
                min_valid=1,
            )
        )

        # It found p1 (contact) and p2 (numeric).
        # Since min_valid is 1 numeric price, it has to crawl p2 to get a numeric price.
        # So it should return both p1 and p2, and call count should be 2.
        assert len(results) == 2
        assert call_idx == 2
        assert results[0].price == PRICE_CONTACT
        assert results[1].price == "3990000"
    finally:
        crawl_module._extract_product_price = original


def test_try_candidates_parallel_does_not_stop_early_for_contact():
    """Parallel mode should NOT stop early if min_valid numeric price is not reached."""
    responses = [
        CrawlResult(url="https://a.test/p1", price=PRICE_CONTACT, status=STATUS_OK),
        CrawlResult(url="https://a.test/p2", price="3990000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p3", price="4990000", status=STATUS_OK),
    ]
    call_idx = 0

    async def fake_extract(url, *_args, **_kwargs):
        nonlocal call_idx
        # Sleep to simulate async concurrency
        await asyncio.sleep(0.01)
        res = responses[call_idx]
        call_idx += 1
        return res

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
                min_valid=1,
                candidate_concurrency=1,  # sequential inside parallel implementation
            )
        )

        assert len(results) == 2
        assert call_idx == 2
    finally:
        crawl_module._extract_product_price = original


def test_try_candidates_parallel_passes_keyword_to_extractor():
    seen_keywords: list[str] = []

    async def fake_extract(url, *_args, **kwargs):
        await asyncio.sleep(0.01)
        seen_keywords.append(kwargs.get("keyword"))
        return CrawlResult(url=url, price="3990000", status=STATUS_OK)

    import price_crawler.services.crawl as crawl_module

    original = crawl_module._extract_product_price

    try:
        crawl_module._extract_product_price = fake_extract

        results = asyncio.run(
            _try_candidates_parallel(
                ["https://a.test/p1", "https://a.test/p2"],
                keyword="246dw",
                session=None,
                browser=object(),
                cloak=object(),
                progress=None,
                min_valid=2,
                candidate_concurrency=2,
            )
        )

        assert len(results) == 2
        assert seen_keywords == ["246dw", "246dw"]
    finally:
        crawl_module._extract_product_price = original


def test_filter_google_urls_rejects_driver_download_pages():
    urls = [
        "https://inkdtex.com/download-driver/drivers-cai-dat-may-in-hp-laserjet-pro-m404dn.html",
        "https://shop.test/may-in-hp-laserjet-pro-m404dn",
    ]

    assert _filter_google_urls("m404dn", urls) == [
        "https://shop.test/may-in-hp-laserjet-pro-m404dn"
    ]

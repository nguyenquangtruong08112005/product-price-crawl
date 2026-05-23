import httpx
import pytest
import respx

from price_crawler.search.google_playwright import (
    SearchClient,
    build_query,
    normalize_google_href,
    parse_google_api_items,
    url_matches_domain,
)


def test_build_query_with_and_without_domain():
    assert build_query("Máy in Canon G3020") == 'Máy in Canon G3020'
    assert build_query("Máy in Canon G3020", "www.example.com") == (
        'Máy in Canon G3020 site:example.com'
    )


def test_parse_google_api_items_filters_domain():
    data = {
        "items": [
            {"link": "https://example.com/a"},
            {"link": "https://other.com/b"},
            {"link": "https://shop.example.com/c"},
        ]
    }

    assert parse_google_api_items(data, domain="example.com", limit=5) == [
        "https://example.com/a",
        "https://shop.example.com/c",
    ]


def test_normalize_google_href_unwraps_google_redirect():
    href = "/url?q=https%3A%2F%2Fexample.com%2Fproduct&sa=U"
    assert normalize_google_href(href) == "https://example.com/product"


def test_url_matches_domain_supports_subdomain():
    assert url_matches_domain("https://shop.example.com/p", "example.com")
    assert not url_matches_domain("https://fakeexample.com/p", "example.com")


@respx.mock
async def test_search_api_calls_google_custom_search():
    route = respx.get("https://www.googleapis.com/customsearch/v1").mock(
        return_value=httpx.Response(200, json={"items": [{"link": "https://example.com/p"}]})
    )

    client = SearchClient(api_key="key", cse_cx="cx")
    result = await client.search_api("Máy in", domain="example.com", limit=1)

    assert route.called
    assert result == ["https://example.com/p"]


def test_extract_price_from_snippet():
    from price_crawler.search.cloak_google import _extract_price_from_snippet

    # Test case 1: The user's exact HTML pattern
    html_user = (
        '<div style="margin-top:0px" class="jC6vSe xFKRoe">'
        '<span class="LI0TWe wHYlTd RES9jf BBwThe">4.089.000&nbsp;₫</span>'
        '<span aria-hidden="true">&nbsp;·&nbsp;</span>'
        '<span class="QU4hqb"><span><span class="N3KC6d" style="background-color:#146c2e"></span>'
        "</span>Còn hàng</span><h3>Máy in Canon G3020</h3></div>"
    )
    assert _extract_price_from_snippet("Máy in Canon G3020", html_user) == "4089000"

    # Test case 2: Simple text price
    html_simple = "Giá: 3.990.000đ tại cửa hàng"
    assert _extract_price_from_snippet("Máy in HP", html_simple) == "3990000"

    # Test case 3: Price in vnd
    html_vnd = "Giá bán sỉ: 150.000 VNĐ"
    assert _extract_price_from_snippet("Máy in HP", html_vnd) == "150000"

    # Test case 4: Price out of range (too low)
    html_too_low = "Liên hệ 50.000 đ"
    assert _extract_price_from_snippet("Máy in HP", html_too_low) is None

    # Test case 5: Price out of range (too high)
    html_too_high = "Biệt thự 300.000.000 đ"
    assert _extract_price_from_snippet("Máy in HP", html_too_high) is None

    # Test case 6: No price
    html_none = "Sản phẩm chính hãng chất lượng cao"
    assert _extract_price_from_snippet("Máy in HP", html_none) is None

    # Phân tích ngữ cảnh - trả góp / tháng
    html_installment = "Trả góp chỉ từ 500.000 đ / tháng"
    assert _extract_price_from_snippet("Máy in HP", html_installment) is None

    # Phân tích ngữ cảnh - tiết kiệm / giảm ngay
    html_saving = "Tiết kiệm 500.000 đ khi mua hôm nay"
    assert _extract_price_from_snippet("Máy in HP", html_saving) is None

    # Lọc nhiễu phụ kiện máy in: mực, toner, drum
    html_accessory = "Hộp mực Canon Cartridge 057 cho LBP223dw - 1.200.000 đ"
    # Mismatch: keyword does NOT contain accessory terms
    assert _extract_price_from_snippet("Máy in Canon LBP223dw", html_accessory) is None
    # Matching: keyword DOES contain accessory terms
    assert _extract_price_from_snippet("Mực máy in Canon LBP223dw", html_accessory) == "1200000"


def test_google_serp_page_count_defaults_to_first_page(monkeypatch):
    from price_crawler.search.cloak_google import _google_serp_page_count

    monkeypatch.delenv("PRICE_CRAWLER_GOOGLE_SERP_PAGES", raising=False)
    assert _google_serp_page_count() == 1

    monkeypatch.setenv("PRICE_CRAWLER_GOOGLE_SERP_PAGES", "2")
    assert _google_serp_page_count() == 2

    monkeypatch.setenv("PRICE_CRAWLER_GOOGLE_SERP_PAGES", "99")
    assert _google_serp_page_count() == 3

    monkeypatch.setenv("PRICE_CRAWLER_GOOGLE_SERP_PAGES", "bad")
    assert _google_serp_page_count() == 1


def test_serp_price_registry():
    from price_crawler.search.base import SerpPriceRegistry

    SerpPriceRegistry.clear()
    assert SerpPriceRegistry.get("Máy in HP", "https://phongvu.vn/p1") is None

    SerpPriceRegistry.set("Máy in HP", "https://phongvu.vn/p1", "4089000", "Google SERP")
    assert SerpPriceRegistry.get("Máy in HP", "https://phongvu.vn/p1") == ("4089000", "Google SERP")

    SerpPriceRegistry.clear()
    assert SerpPriceRegistry.get("Máy in HP", "https://phongvu.vn/p1") is None


@pytest.mark.asyncio
async def test_fast_mode_uses_serp_price_without_product_page(monkeypatch):
    from price_crawler.core.models import STATUS_OK
    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.services.crawl import _extract_product_price

    SerpPriceRegistry.clear()
    url = "https://phongvu.vn/test-product"
    SerpPriceRegistry.set("test", url, "4089000", "Google SERP Test")

    called = False

    async def dummy_extract(*args, **kwargs):
        nonlocal called
        called = True
        return None

    monkeypatch.setattr("price_crawler.services.crawl.extract_price_http", dummy_extract)

    cloak_mock = type("FakeCloak", (), {"available": False})()
    result = await _extract_product_price(
        url=url,
        session=None,
        browser=object(),
        cloak=cloak_mock,
        keyword="test",
        crawl_mode="fast",
        verify_ratio=0,
        allow_browser_fallback=True,
        http_timeout_s=5,
    )

    assert not called
    assert result.status == STATUS_OK
    assert result.price == "4089000"
    assert result.evidence == "Google SERP Test"
    assert result.source == "google_serp"
    assert not result.verified
    assert result.serp_price == 4089000

    SerpPriceRegistry.clear()


@pytest.mark.asyncio
async def test_fast_mode_can_sample_verify_serp_price(monkeypatch):
    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.services.crawl import _extract_product_price

    SerpPriceRegistry.clear()
    url = "https://phongvu.vn/test-product"
    SerpPriceRegistry.set("test", url, "4089000", "Google SERP Test")

    async def dummy_extract(*args, **kwargs):
        return "4090000"

    monkeypatch.setattr("price_crawler.services.crawl.extract_price_http", dummy_extract)

    cloak_mock = type("FakeCloak", (), {"available": False})()
    result = await _extract_product_price(
        url=url,
        session=None,
        browser=object(),
        cloak=cloak_mock,
        keyword="test",
        crawl_mode="fast",
        verify_ratio=1,
        allow_browser_fallback=True,
        http_timeout_s=5,
    )

    assert result.price == "4090000"
    assert result.source == "product_page"
    assert result.verified
    assert result.serp_price == 4089000
    assert result.product_page_price == 4090000

    SerpPriceRegistry.clear()


@pytest.mark.asyncio
async def test_serp_verification_updates_domain_knowledge(monkeypatch, tmp_path):
    from price_crawler.domain.knowledge import DomainKnowledgeRepository
    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.services.crawl import _extract_product_price

    SerpPriceRegistry.clear()
    url = "https://phongvu.vn/test-product"
    SerpPriceRegistry.set("test", url, "4089000", "Google SERP Test")

    async def dummy_extract(*args, **kwargs):
        return "4090000"

    monkeypatch.setattr("price_crawler.services.crawl.extract_price_http", dummy_extract)

    repo = DomainKnowledgeRepository(tmp_path / "knowledge.sqlite3")
    try:
        cloak_mock = type("FakeCloak", (), {"available": False})()
        await _extract_product_price(
            url=url,
            session=None,
            browser=object(),
            cloak=cloak_mock,
            keyword="test",
            crawl_mode="balanced",
            allow_browser_fallback=True,
            http_timeout_s=5,
            domain_repo=repo,
        )

        profile = repo.get_profile("phongvu.vn")
        assert profile is not None
        assert profile.serp_verified_count == 1
        assert profile.serp_match_count == 1
        assert profile.serp_fail_count == 0
    finally:
        repo.close()
        SerpPriceRegistry.clear()


@pytest.mark.asyncio
async def test_product_page_price_overrides_serp_price(monkeypatch):
    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.services.crawl import _extract_product_price

    SerpPriceRegistry.clear()
    url = "https://phongvu.vn/test-product"
    SerpPriceRegistry.set("test", url, "4089000", "Google SERP Test")

    async def dummy_extract(*args, **kwargs):
        return "4500000"

    monkeypatch.setattr("price_crawler.services.crawl.extract_price_http", dummy_extract)

    cloak_mock = type("FakeCloak", (), {"available": False})()
    result = await _extract_product_price(
        url=url,
        session=None,
        browser=object(),
        cloak=cloak_mock,
        keyword="test",
        crawl_mode="balanced",
        allow_browser_fallback=True,
        http_timeout_s=5,
    )

    assert result.price == "4500000"
    assert result.source == "product_page"
    assert result.verified
    assert result.serp_price == 4089000
    assert result.product_page_price == 4500000
    assert result.price_delta_percent is not None

    SerpPriceRegistry.clear()


@pytest.mark.asyncio
async def test_accuracy_mode_does_not_accept_unverified_serp_price(monkeypatch):
    from price_crawler.core.models import STATUS_OK
    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.services.crawl import _extract_product_price

    SerpPriceRegistry.clear()
    url = "https://phongvu.vn/test-product"
    SerpPriceRegistry.set("test", url, "4089000", "Google SERP Test")

    async def dummy_extract(*args, **kwargs):
        return None

    monkeypatch.setattr("price_crawler.services.crawl.extract_price_http", dummy_extract)

    cloak_mock = type("FakeCloak", (), {"available": False})()
    result = await _extract_product_price(
        url=url,
        session=None,
        browser=object(),
        cloak=cloak_mock,
        keyword="test",
        crawl_mode="accuracy",
        allow_browser_fallback=False,
        http_timeout_s=5,
    )

    assert result.status != STATUS_OK
    assert result.source != "google_serp"

    SerpPriceRegistry.clear()


@pytest.mark.asyncio
async def test_parse_serp_extracts_prices():
    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.search.cloak_google import CloakGoogleProvider

    SerpPriceRegistry.clear()

    # Define mock locators
    class MockLocator:
        def __init__(self, items):
            self.items = items

        async def count(self):
            return len(self.items)

        def nth(self, i):
            # Return a MockLocator wrapping the single item
            return MockLocator(self.items[i])

        def locator(self, selector):
            if "xpath=" in selector:
                # If self.items is a dict, it represents a single search result element
                if isinstance(self.items, dict) and "parent_html" in self.items:
                    return MockLocator([self.items["parent_html"]])
                return MockLocator([])
            if selector == "a[href]":
                return self
            return MockLocator([])

        @property
        def first(self):
            return self

        async def get_attribute(self, attr):
            if isinstance(self.items, dict):
                return self.items.get(attr)
            return None

        async def inner_html(self):
            if isinstance(self.items, list) and self.items:
                return self.items[0]
            if isinstance(self.items, dict):
                return self.items.get("parent_html", "")
            return str(self.items)

    class MockPage:
        def __init__(self, title_items, div_items):
            self.title_locator = MockLocator(title_items)
            self.div_locator = MockLocator(div_items)

        def locator(self, selector):
            if "h3" in selector:
                return self.title_locator
            if "div.g" in selector:
                return self.div_locator
            return MockLocator([])

        async def content(self):
            return ""

    # Setup mock items
    title_items = [
        {
            "href": "https://phongvu.vn/may-in-canon-g3020",
                "parent_html": (
                    '<div class="tF2Cxc">'
                    '<h3>Máy in Canon G3020</h3>'
                    '<span class="LI0TWe">4.089.000 ₫</span>'
                    '<span>Còn hàng</span>'
                    '</div>'
            )
        }
    ]
    div_items = [
        {
            "href": "https://hacom.vn/may-in-hp",
            "parent_html": (
                '<div class="g">'
                '<h3>Máy in Canon G3020 tại Hacom</h3>'
                '<span>3.990.000đ</span>'
                '<span>Còn hàng</span>'
                '</div>'
            )
        }
    ]

    mock_page = MockPage(title_items, div_items)
    provider = CloakGoogleProvider()

    urls = await provider._parse_serp("Máy in Canon G3020", mock_page, limit=5)

    assert "https://phongvu.vn/may-in-canon-g3020" in urls
    assert "https://hacom.vn/may-in-hp" in urls

    price_pv = SerpPriceRegistry.get("Máy in Canon G3020", "https://phongvu.vn/may-in-canon-g3020")
    assert price_pv is not None
    assert price_pv[0] == "4089000"

    price_hc = SerpPriceRegistry.get("Máy in Canon G3020", "https://hacom.vn/may-in-hp")
    assert price_hc is not None
    assert price_hc[0] == "3990000"

    SerpPriceRegistry.clear()

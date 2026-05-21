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
        "</span>Còn hàng</span></div>"
    )
    assert _extract_price_from_snippet(html_user) == "4089000"

    # Test case 2: Simple text price
    html_simple = "Giá: 3.990.000đ tại cửa hàng"
    assert _extract_price_from_snippet(html_simple) == "3990000"

    # Test case 3: Price in vnd
    html_vnd = "Giá bán sỉ: 150.000 VNĐ"
    assert _extract_price_from_snippet(html_vnd) == "150000"

    # Test case 4: Price out of range (too low)
    html_too_low = "Liên hệ 5.000 đ"
    assert _extract_price_from_snippet(html_too_low) is None

    # Test case 5: Price out of range (too high)
    html_too_high = "Biệt thự 300.000.000 đ"
    assert _extract_price_from_snippet(html_too_high) is None

    # Test case 6: No price
    html_none = "Sản phẩm chính hãng chất lượng cao"
    assert _extract_price_from_snippet(html_none) is None


def test_serp_price_registry():
    from price_crawler.search.base import SerpPriceRegistry

    SerpPriceRegistry.clear()
    assert SerpPriceRegistry.get("https://phongvu.vn/p1") is None

    SerpPriceRegistry.set("https://phongvu.vn/p1", "4089000", "Google SERP")
    assert SerpPriceRegistry.get("https://phongvu.vn/p1") == ("4089000", "Google SERP")

    SerpPriceRegistry.clear()
    assert SerpPriceRegistry.get("https://phongvu.vn/p1") is None

@pytest.mark.asyncio
async def test_extract_product_price_cache_hit(monkeypatch):
    from price_crawler.core.models import STATUS_OK
    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.services.crawl import _extract_product_price

    SerpPriceRegistry.clear()
    url = "https://phongvu.vn/test-product"
    SerpPriceRegistry.set(url, "4089000", "Google SERP Test")

    # We mock http and browser calls, but they shouldn't even be called
    called = False
    async def dummy_extract(*args, **kwargs):
        nonlocal called
        called = True
        return None

    # Try to extract the price, it should hit the registry first and return immediately
    cloak_mock = type("FakeCloak", (), {"available": False})()
    result = await _extract_product_price(
        url=url,
        session=None,
        browser=object(),
        cloak=cloak_mock,
        keyword="test",
        allow_browser_fallback=True,
        http_timeout_s=5,
    )

    assert not called
    assert result.status == STATUS_OK
    assert result.price == "4089000"
    assert result.evidence == "Google SERP Test"
    assert result.confidence == 0.85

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
                '<span>3.990.000đ</span>'
                '<span>Còn hàng</span>'
                '</div>'
            )
        }
    ]

    mock_page = MockPage(title_items, div_items)
    provider = CloakGoogleProvider()

    urls = await provider._parse_serp(mock_page, limit=5)

    assert "https://phongvu.vn/may-in-canon-g3020" in urls
    assert "https://hacom.vn/may-in-hp" in urls

    price_pv = SerpPriceRegistry.get("https://phongvu.vn/may-in-canon-g3020")
    assert price_pv is not None
    assert price_pv[0] == "4089000"

    price_hc = SerpPriceRegistry.get("https://hacom.vn/may-in-hp")
    assert price_hc is not None
    assert price_hc[0] == "3990000"

    SerpPriceRegistry.clear()


def test_extract_price_from_cse_item():
    from price_crawler.search.google_playwright import extract_price_from_cse_item

    # Case 1: pagemap / offer / price
    item1 = {
        "pagemap": {
            "offer": [{"price": "4.089.000"}]
        }
    }
    assert extract_price_from_cse_item(item1) == "4089000"

    # Case 2: pagemap / product / price
    item2 = {
        "pagemap": {
            "product": [{"price": "3990000 ₫"}]
        }
    }
    assert extract_price_from_cse_item(item2) == "3990000"

    # Case 3: pagemap / metatags / og:price:amount
    item3 = {
        "pagemap": {
            "metatags": [{"og:price:amount": "150.000"}]
        }
    }
    assert extract_price_from_cse_item(item3) == "150000"

    # Case 4: snippet fallback
    item4 = {
        "snippet": "Máy in Canon G3020 ... Giá: 4.089.000 đ. Còn hàng"
    }
    assert extract_price_from_cse_item(item4) == "4089000"


def test_parse_google_api_items_populates_registry():
    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.search.google_playwright import parse_google_api_items

    SerpPriceRegistry.clear()
    data = {
        "items": [
            {
                "link": "https://example.com/p1",
                "pagemap": {
                    "offer": [{"price": "4089000"}]
                }
            }
        ]
    }
    urls = parse_google_api_items(data, limit=5)
    assert "https://example.com/p1" in urls
    val = SerpPriceRegistry.get("https://example.com/p1")
    assert val is not None
    assert val[0] == "4089000"
    assert "Google CSE" in val[1]
    SerpPriceRegistry.clear()


@pytest.mark.asyncio
async def test_ddg_provider_populates_registry(monkeypatch):
    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.search.duckduckgo import DuckDuckGoProvider

    class DummyDDGS:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def text(self, *args, **kwargs):
            return [
                {
                    "href": "https://example.com/p2",
                    "title": "Máy in HP",
                    "body": "Bán Máy in HP giá rẻ chỉ 3.990.000đ. Còn hàng."
                }
            ]

    monkeypatch.setattr("ddgs.DDGS", DummyDDGS)
    provider = DuckDuckGoProvider()
    
    SerpPriceRegistry.clear()
    urls = await provider.search("Máy in", limit=5)
    assert "https://example.com/p2" in urls
    val = SerpPriceRegistry.get("https://example.com/p2")
    assert val is not None
    assert val[0] == "3990000"
    assert "DuckDuckGo SERP" in val[1]
    SerpPriceRegistry.clear()


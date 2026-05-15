import httpx
import respx

from price_crawler.search.google_playwright import (
    SearchClient,
    build_query,
    normalize_google_href,
    parse_google_api_items,
    url_matches_domain,
)


def test_build_query_with_and_without_domain():
    assert build_query("Máy in Canon G3020") == '"Máy in Canon G3020"'
    assert build_query("Máy in Canon G3020", "www.example.com") == (
        '"Máy in Canon G3020" site:example.com'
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

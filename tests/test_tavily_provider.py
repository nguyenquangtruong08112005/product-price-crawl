import pytest

from price_crawler.search.tavily_provider import _parse_usage_payload


def test_parse_usage_payload_current_schema():
    data = {
        "key": {"usage": 89, "limit": None},
        "account": {"plan_usage": 89, "plan_limit": 1000},
    }

    assert _parse_usage_payload(data) == (89, 1000)


def test_parse_usage_payload_legacy_schema():
    data = {"total_credits_used": 12, "total_credits_limit": 1000}

    assert _parse_usage_payload(data) == (12, 1000)


@pytest.mark.asyncio
async def test_tavily_provider_populates_registry(monkeypatch):
    import httpx

    from price_crawler.search.base import SerpPriceRegistry
    from price_crawler.search.tavily_provider import TavilyProvider

    provider = TavilyProvider(api_keys=["dummy-key"])

    # Mock the post request response
    dummy_response_data = {
        "results": [
            {
                "url": "https://example.com/tavily-prod",
                "title": "Máy in HP",
                "content": "Sản phẩm Máy in HP chính hãng giá 4.089.000đ. Còn hàng."
            }
        ]
    }

    class DummyResponse:
        status_code = 200
        def json(self):
            return dummy_response_data
        def raise_for_status(self):
            pass

    async def mock_post(*args, **kwargs):
        return DummyResponse()

    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)

    SerpPriceRegistry.clear()
    urls = await provider.search("Máy in", limit=5)
    
    assert "https://example.com/tavily-prod" in urls
    val = SerpPriceRegistry.get("https://example.com/tavily-prod")
    assert val is not None
    assert val[0] == "4089000"
    assert "Tavily SERP" in val[1]
    SerpPriceRegistry.clear()

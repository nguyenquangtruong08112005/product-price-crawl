from price_crawler.core.config import load_config


def test_api_providers_are_disabled_by_default_even_when_keys_are_passed(monkeypatch):
    monkeypatch.setenv("PRICE_CRAWLER_ENABLE_GOOGLE_CSE", "false")
    monkeypatch.setenv("PRICE_CRAWLER_ENABLE_TAVILY", "false")

    config = load_config(
        google_api_key="google-key",
        google_cse_cx="cx",
        tavily_api_keys=["tavily-key"],
    )

    assert not config.has_google_api
    assert not config.has_tavily
    assert config.google_api_key is None
    assert config.google_cse_cx is None
    assert config.tavily_api_keys == []


def test_api_providers_require_explicit_internal_enable_flags(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEYS", "")

    config = load_config(
        google_api_key="google-key",
        google_cse_cx="cx",
        tavily_api_keys=["tavily-key"],
        enable_google_cse=True,
        enable_tavily=True,
    )

    assert config.has_google_api
    assert config.has_tavily
    assert config.google_api_key == "google-key"
    assert config.google_cse_cx == "cx"
    assert config.tavily_api_keys == ["tavily-key"]

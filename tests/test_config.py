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


def test_max_results_per_keyword_uses_env_and_clamps_invalid_values(monkeypatch):
    monkeypatch.setenv("PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD", "12")
    assert load_config().max_results_per_keyword == 12

    monkeypatch.setenv("PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD", "0")
    assert load_config().max_results_per_keyword == 1

    monkeypatch.setenv("PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD", "invalid")
    assert load_config().max_results_per_keyword == 50


def test_runtime_tuning_uses_env_and_clamps_invalid_values(monkeypatch):
    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_CANDIDATE_LIMIT", "20")
    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_TARGET_RESULTS", "6")
    monkeypatch.setenv("PRICE_CRAWLER_CANDIDATE_EXTRACTION_TIMEOUT_S", "180")
    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_HTTP_TIMEOUT_S", "12.5")
    monkeypatch.setenv("PRICE_CRAWLER_MAX_PRODUCTS_PER_DOMAIN_KEYWORD", "80")

    config = load_config()

    assert config.open_search_candidate_limit == 20
    assert config.open_search_target_results == 6
    assert config.candidate_extraction_timeout_s == 180
    assert config.open_search_http_timeout_s == 12.5
    assert config.max_products_per_domain_keyword == 80

    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_CANDIDATE_LIMIT", "0")
    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_TARGET_RESULTS", "0")
    monkeypatch.setenv("PRICE_CRAWLER_CANDIDATE_EXTRACTION_TIMEOUT_S", "0")
    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_HTTP_TIMEOUT_S", "0")
    monkeypatch.setenv("PRICE_CRAWLER_MAX_PRODUCTS_PER_DOMAIN_KEYWORD", "0")

    config = load_config()

    assert config.open_search_candidate_limit == 1
    assert config.open_search_target_results == 1
    assert config.candidate_extraction_timeout_s == 0.1
    assert config.open_search_http_timeout_s == 0.1
    assert config.max_products_per_domain_keyword == 1


def test_open_search_keyword_concurrency_uses_env_and_clamps(monkeypatch):
    assert load_config().open_search_keyword_concurrency == "auto"

    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY", "3")
    assert load_config().open_search_keyword_concurrency == "3"

    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY", "99")
    assert load_config().open_search_keyword_concurrency == "4"

    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY", "0")
    assert load_config().open_search_keyword_concurrency == "1"

    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY", "invalid")
    assert load_config().open_search_keyword_concurrency == "auto"


def test_open_search_keyword_concurrency_argument_overrides_env(monkeypatch):
    monkeypatch.setenv("PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY", "4")

    config = load_config(open_search_keyword_concurrency="auto")
    assert config.open_search_keyword_concurrency == "auto"

    config = load_config(open_search_keyword_concurrency=2)
    assert config.open_search_keyword_concurrency == "2"


def test_crawl_mode_uses_env_and_argument(monkeypatch):
    assert load_config().crawl_mode == "balanced"

    monkeypatch.setenv("PRICE_CRAWLER_CRAWL_MODE", "fast")
    assert load_config().crawl_mode == "fast"

    assert load_config(crawl_mode="accuracy").crawl_mode == "accuracy"
    assert load_config(crawl_mode="bad").crawl_mode == "fast"


def test_result_filter_mode_uses_env_and_argument(monkeypatch):
    assert load_config().result_filter_mode == "top_pages"

    monkeypatch.setenv("PRICE_CRAWLER_RESULT_FILTER_MODE", "priced_only")
    assert load_config().result_filter_mode == "priced_only"

    assert load_config(result_filter_mode="top_pages").result_filter_mode == "top_pages"
    assert load_config(result_filter_mode="bad").result_filter_mode == "priced_only"

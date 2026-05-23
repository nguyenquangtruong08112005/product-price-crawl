from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

from price_crawler.core.constants import DEFAULT_CONCURRENCY, MAX_EXCEL_RESULTS

DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT = 15
DEFAULT_OPEN_SEARCH_TARGET_RESULTS = 5
DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S = 120.0
DEFAULT_OPEN_SEARCH_HTTP_TIMEOUT_S = 8.0
DEFAULT_MAX_PRODUCTS_PER_DOMAIN_KEYWORD = 50
DEFAULT_OUTLIER_LOW_RATIO = 0.55
DEFAULT_OUTLIER_HIGH_RATIO = 1.75
DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY = "auto"
DEFAULT_RESULT_FILTER_MODE = "top_pages"
RESULT_FILTER_MODES = {"top_pages", "priced_only"}


@dataclass(frozen=True, slots=True)
class AppConfig:
    google_api_key: str | None = None
    google_cse_cx: str | None = None
    tavily_api_keys: list[str] = field(default_factory=list)
    enable_google_cse: bool = False
    enable_tavily: bool = False
    headless: bool = True
    concurrency: int = 3
    user_data_dir: str | None = None
    browser_channel: str | None = None
    max_results_per_keyword: int = MAX_EXCEL_RESULTS
    open_search_candidate_limit: int = DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT
    open_search_target_results: int = DEFAULT_OPEN_SEARCH_TARGET_RESULTS
    candidate_extraction_timeout_s: float = DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S
    open_search_http_timeout_s: float = DEFAULT_OPEN_SEARCH_HTTP_TIMEOUT_S
    max_products_per_domain_keyword: int = DEFAULT_MAX_PRODUCTS_PER_DOMAIN_KEYWORD
    outlier_low_ratio: float = DEFAULT_OUTLIER_LOW_RATIO
    outlier_high_ratio: float = DEFAULT_OUTLIER_HIGH_RATIO
    open_search_keyword_concurrency: str = DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY
    crawl_mode: str = "balanced"
    verify_ratio: float = 0.1
    result_filter_mode: str = DEFAULT_RESULT_FILTER_MODE


    @property
    def has_google_api(self) -> bool:
        return self.enable_google_cse and bool(self.google_api_key and self.google_cse_cx)

    @property
    def has_tavily(self) -> bool:
        return self.enable_tavily and bool(self.tavily_api_keys)


def _bool_env(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _parse_keys(raw: str | None) -> list[str]:
    """Parse comma-separated or newline-separated API keys."""
    if not raw:
        return []
    keys: list[str] = []
    for part in raw.replace(",", "\n").splitlines():
        part = part.strip()
        if part:
            keys.append(part)
    return keys


def _int_env(value: str | None, default: int, *, minimum: int = 1) -> int:
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return max(minimum, parsed)


def _float_env(value: str | None, default: float, *, minimum: float = 0.1) -> float:
    if value is None or not value.strip():
        return default
    try:
        parsed = float(value)
    except ValueError:
        return default
    return max(minimum, parsed)


def _keyword_concurrency_setting(
    value: str | int | None,
    default: str = DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
) -> str:
    if value is None:
        return default
    raw = str(value).strip().lower()
    if not raw:
        return default
    if raw == DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY:
        return DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY
    try:
        parsed = int(raw)
    except ValueError:
        return default
    return str(max(1, min(4, parsed)))


def load_config(
    google_api_key: str | None = None,
    google_cse_cx: str | None = None,
    tavily_api_keys: list[str] | None = None,
    headless: bool | None = None,
    concurrency: int | None = None,
    user_data_dir: str | None = None,
    browser_channel: str | None = None,
    enable_google_cse: bool | None = None,
    enable_tavily: bool | None = None,
    max_results_per_keyword: int | None = None,
    open_search_candidate_limit: int | None = None,
    open_search_target_results: int | None = None,
    candidate_extraction_timeout_s: float | None = None,
    open_search_http_timeout_s: float | None = None,
    max_products_per_domain_keyword: int | None = None,
    outlier_low_ratio: float | None = None,
    outlier_high_ratio: float | None = None,
    open_search_keyword_concurrency: str | int | None = None,
    crawl_mode: str | None = None,
    verify_ratio: float | None = None,
    result_filter_mode: str | None = None,
) -> AppConfig:
    load_dotenv()
    env_concurrency = os.getenv("PRICE_CRAWLER_CONCURRENCY")
    env_max_results = os.getenv("PRICE_CRAWLER_MAX_RESULTS_PER_KEYWORD")
    google_cse_enabled = (
        _bool_env(os.getenv("PRICE_CRAWLER_ENABLE_GOOGLE_CSE"), False)
        if enable_google_cse is None
        else enable_google_cse
    )
    tavily_enabled = (
        _bool_env(os.getenv("PRICE_CRAWLER_ENABLE_TAVILY"), False)
        if enable_tavily is None
        else enable_tavily
    )

    google_key = None
    google_cx = None
    if google_cse_enabled:
        google_key = google_api_key or os.getenv("GOOGLE_API_KEY") or None
        google_cx = google_cse_cx or os.getenv("GOOGLE_CSE_CX") or None

    unique_tavily: list[str] = []
    if tavily_enabled:
        # Merge tavily keys from argument and env only when internal API mode is enabled.
        env_tavily_keys = _parse_keys(os.getenv("TAVILY_API_KEYS"))
        merged_tavily = list(tavily_api_keys or []) + env_tavily_keys
        # Dedupe while preserving order.
        seen: set[str] = set()
        for k in merged_tavily:
            if k and k not in seen:
                seen.add(k)
                unique_tavily.append(k)

    return AppConfig(
        google_api_key=google_key,
        google_cse_cx=google_cx,
        tavily_api_keys=unique_tavily,
        enable_google_cse=google_cse_enabled,
        enable_tavily=tavily_enabled,
        headless=_bool_env(os.getenv("PRICE_CRAWLER_HEADLESS"), True)
        if headless is None
        else headless,
        concurrency=(
            max(1, concurrency)
            if concurrency is not None
            else _int_env(env_concurrency, DEFAULT_CONCURRENCY)
        ),
        user_data_dir=user_data_dir or os.getenv("PRICE_CRAWLER_USER_DATA_DIR") or None,
        browser_channel=browser_channel or os.getenv("PRICE_CRAWLER_BROWSER_CHANNEL") or None,
        max_results_per_keyword=(
            max(1, max_results_per_keyword)
            if max_results_per_keyword is not None
            else _int_env(env_max_results, MAX_EXCEL_RESULTS)
        ),
        open_search_candidate_limit=(
            max(1, open_search_candidate_limit)
            if open_search_candidate_limit is not None
            else _int_env(
                os.getenv("PRICE_CRAWLER_OPEN_SEARCH_CANDIDATE_LIMIT"),
                DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
            )
        ),
        open_search_target_results=(
            max(1, open_search_target_results)
            if open_search_target_results is not None
            else _int_env(
                os.getenv("PRICE_CRAWLER_OPEN_SEARCH_TARGET_RESULTS"),
                DEFAULT_OPEN_SEARCH_TARGET_RESULTS,
            )
        ),
        candidate_extraction_timeout_s=(
            max(0.1, candidate_extraction_timeout_s)
            if candidate_extraction_timeout_s is not None
            else _float_env(
                os.getenv("PRICE_CRAWLER_CANDIDATE_EXTRACTION_TIMEOUT_S"),
                DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
            )
        ),
        open_search_http_timeout_s=(
            max(0.1, open_search_http_timeout_s)
            if open_search_http_timeout_s is not None
            else _float_env(
                os.getenv("PRICE_CRAWLER_OPEN_SEARCH_HTTP_TIMEOUT_S"),
                DEFAULT_OPEN_SEARCH_HTTP_TIMEOUT_S,
            )
        ),
        max_products_per_domain_keyword=(
            max(1, max_products_per_domain_keyword)
            if max_products_per_domain_keyword is not None
            else _int_env(
                os.getenv("PRICE_CRAWLER_MAX_PRODUCTS_PER_DOMAIN_KEYWORD"),
                DEFAULT_MAX_PRODUCTS_PER_DOMAIN_KEYWORD,
            )
        ),
        outlier_low_ratio=(
            max(0.1, min(0.99, outlier_low_ratio))
            if outlier_low_ratio is not None
            else _float_env(
                os.getenv("PRICE_CRAWLER_OUTLIER_LOW_RATIO"),
                DEFAULT_OUTLIER_LOW_RATIO,
                minimum=0.1,
            )
        ),
        outlier_high_ratio=(
            max(1.01, outlier_high_ratio)
            if outlier_high_ratio is not None
            else _float_env(
                os.getenv("PRICE_CRAWLER_OUTLIER_HIGH_RATIO"),
                DEFAULT_OUTLIER_HIGH_RATIO,
                minimum=1.01,
            )
        ),
        open_search_keyword_concurrency=_keyword_concurrency_setting(
            open_search_keyword_concurrency
            if open_search_keyword_concurrency is not None
            else os.getenv("PRICE_CRAWLER_OPEN_SEARCH_KEYWORD_CONCURRENCY")
        ),
        crawl_mode=(
            crawl_mode
            if crawl_mode in {"accuracy", "balanced", "fast"}
            else (
                os.getenv("PRICE_CRAWLER_CRAWL_MODE")
                if os.getenv("PRICE_CRAWLER_CRAWL_MODE") in {"accuracy", "balanced", "fast"}
                else "balanced"
            )
        ),
        verify_ratio=max(0.0, min(1.0, (
            verify_ratio
            if verify_ratio is not None
            else _float_env(
                os.getenv("PRICE_CRAWLER_VERIFY_RATIO"),
                0.1,
                minimum=0.0,
            )
        ))),
        result_filter_mode=(
            result_filter_mode
            if result_filter_mode in RESULT_FILTER_MODES
            else (
                os.getenv("PRICE_CRAWLER_RESULT_FILTER_MODE")
                if os.getenv("PRICE_CRAWLER_RESULT_FILTER_MODE") in RESULT_FILTER_MODES
                else DEFAULT_RESULT_FILTER_MODE
            )
        ),
    )

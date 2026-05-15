from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv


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
) -> AppConfig:
    load_dotenv()
    env_concurrency = os.getenv("PRICE_CRAWLER_CONCURRENCY")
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
        concurrency=concurrency or int(env_concurrency or "3"),
        user_data_dir=user_data_dir or os.getenv("PRICE_CRAWLER_USER_DATA_DIR") or None,
        browser_channel=browser_channel or os.getenv("PRICE_CRAWLER_BROWSER_CHANNEL") or None,
    )

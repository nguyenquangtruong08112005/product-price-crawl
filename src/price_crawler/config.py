from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class AppConfig:
    google_api_key: str | None = None
    google_cse_cx: str | None = None
    tavily_api_keys: list[str] = field(default_factory=list)
    headless: bool = True
    concurrency: int = 3
    user_data_dir: str | None = None
    browser_channel: str | None = None

    @property
    def has_google_api(self) -> bool:
        return bool(self.google_api_key and self.google_cse_cx)

    @property
    def has_tavily(self) -> bool:
        return bool(self.tavily_api_keys)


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
) -> AppConfig:
    load_dotenv()
    env_concurrency = os.getenv("PRICE_CRAWLER_CONCURRENCY")

    # Merge tavily keys from argument and env
    env_tavily_keys = _parse_keys(os.getenv("TAVILY_API_KEYS"))
    merged_tavily = list(tavily_api_keys or []) + env_tavily_keys
    # Dedupe while preserving order
    seen: set[str] = set()
    unique_tavily: list[str] = []
    for k in merged_tavily:
        if k and k not in seen:
            seen.add(k)
            unique_tavily.append(k)

    return AppConfig(
        google_api_key=google_api_key or os.getenv("GOOGLE_API_KEY") or None,
        google_cse_cx=google_cse_cx or os.getenv("GOOGLE_CSE_CX") or None,
        tavily_api_keys=unique_tavily,
        headless=_bool_env(os.getenv("PRICE_CRAWLER_HEADLESS"), True)
        if headless is None
        else headless,
        concurrency=concurrency or int(env_concurrency or "3"),
        user_data_dir=user_data_dir or os.getenv("PRICE_CRAWLER_USER_DATA_DIR") or None,
        browser_channel=browser_channel or os.getenv("PRICE_CRAWLER_BROWSER_CHANNEL") or None,
    )

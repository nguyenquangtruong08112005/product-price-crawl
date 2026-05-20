from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from playwright.async_api import Browser, BrowserContext, Playwright, async_playwright

from price_crawler.core.constants import (
    BLOCKED_RESOURCE_TYPES,
    BROWSER,
    MAX_CONCURRENCY,
)

T = TypeVar("T")
logger = logging.getLogger(__name__)


def _debug_enabled() -> bool:
    value = os.getenv("PRICE_CRAWLER_PLAYWRIGHT_DEBUG", "true")
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _safe_name(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9_.-]+", "-", value.strip())[:90].strip("-")
    return value or "playwright-task"


def _reports_root() -> Path:
    return Path.cwd() / "reports" / "playwright"


class BrowserManager:
    def __init__(
        self,
        *,
        headless: bool = True,
        concurrency: int = 3,
        user_data_dir: str | None = None,
        browser_channel: str | None = None,
    ) -> None:
        self.headless = headless
        self.user_data_dir = Path(user_data_dir).resolve() if user_data_dir else None
        self.browser_channel = browser_channel
        self.concurrency = 1 if self.user_data_dir else max(1, min(concurrency, MAX_CONCURRENCY))
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._persistent_context: BrowserContext | None = None
        self._route_configured = False
        self._sem = asyncio.Semaphore(self.concurrency)

    async def __aenter__(self) -> BrowserManager:
        self._playwright = await async_playwright().start()
        launch_options = {
            "headless": self.headless,
            "args": [
                "--disable-background-networking",
                "--disable-dev-shm-usage",
                "--disable-renderer-backgrounding",
            ],
        }
        if self.browser_channel:
            launch_options["channel"] = self.browser_channel

        if self.user_data_dir:
            self.user_data_dir.mkdir(parents=True, exist_ok=True)
            logger.info(
                "Launching persistent browser context. user_data_dir=%s channel=%s headless=%s",
                self.user_data_dir,
                self.browser_channel,
                self.headless,
            )
            self._persistent_context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.user_data_dir),
                locale=BROWSER.locale,
                timezone_id=BROWSER.timezone,
                viewport={"width": BROWSER.viewport_width, "height": BROWSER.viewport_height},
                user_agent=BROWSER.user_agent,
                **launch_options,
            )
            await self._configure_route(self._persistent_context)
        else:
            self._browser = await self._playwright.chromium.launch(**launch_options)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._persistent_context:
            await self._persistent_context.close()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def _configure_route(self, context: BrowserContext) -> None:
        if self._route_configured and context is self._persistent_context:
            return

        TRACKING_DOMAINS = (
            "google-analytics.com",
            "googletagmanager.com",
            "facebook.net",
            "facebook.com",
            "doubleclick.net",
            "zopim.com",
            "tawk.to",
            "crisp.chat",
            "hotjar.com",
            "mixpanel.com",
            "segment.io",
            "criteo.com",
            "adnxs.com",
            "amazon-adsystem.com",
            "connect.facebook.net",
        )

        async def route_handler(route):
            url = route.request.url.lower()
            if route.request.resource_type in BLOCKED_RESOURCE_TYPES:
                await route.abort()
            elif any(domain in url for domain in TRACKING_DOMAINS):
                await route.abort()
            else:
                await route.continue_()

        await context.route("**/*", route_handler)
        if context is self._persistent_context:
            self._route_configured = True

    async def _new_context(self) -> BrowserContext:
        if self._persistent_context:
            return self._persistent_context
        if self._browser is None:
            raise RuntimeError("BrowserManager is not started")

        context = await self._browser.new_context(
            locale=BROWSER.locale,
            timezone_id=BROWSER.timezone,
            viewport={"width": BROWSER.viewport_width, "height": BROWSER.viewport_height},
            user_agent=BROWSER.user_agent,
        )
        await self._configure_route(context)
        return context

    async def with_page(
        self,
        task: Callable[[object], Awaitable[T]],
        *,
        trace_name: str = "playwright-task",
    ) -> T:
        if self._browser is None and self._persistent_context is None:
            raise RuntimeError("BrowserManager is not started")

        async with self._sem:
            context = await self._new_context()
            page = await context.new_page()
            trace_started = False
            if _debug_enabled():
                await context.tracing.start(screenshots=True, snapshots=True, sources=True)
                trace_started = True

            try:
                return await task(page)
            except Exception as exc:
                if _debug_enabled():
                    artifact_dir = _reports_root() / (
                        f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{_safe_name(trace_name)}"
                    )
                    artifact_dir.mkdir(parents=True, exist_ok=True)
                    trace_path = artifact_dir / "trace.zip"
                    screenshot_path = artifact_dir / "screenshot.png"
                    html_path = artifact_dir / "page.html"
                    error_path = artifact_dir / "error.txt"

                    try:
                        await page.screenshot(path=str(screenshot_path), full_page=True)
                    except Exception:
                        logger.exception("Failed to save Playwright screenshot")

                    try:
                        html_path.write_text(await page.content(), encoding="utf-8")
                    except Exception:
                        logger.exception("Failed to save Playwright HTML")

                    error_path.write_text(repr(exc), encoding="utf-8")

                    if trace_started:
                        try:
                            await context.tracing.stop(path=str(trace_path))
                            trace_started = False
                        except Exception:
                            logger.exception("Failed to save Playwright trace")

                    logger.error("Playwright debug report saved: %s", artifact_dir)
                raise
            finally:
                if trace_started:
                    try:
                        await context.tracing.stop()
                    except Exception:
                        logger.exception("Failed to stop Playwright trace")
                await page.close()
                if context is not self._persistent_context:
                    await context.close()

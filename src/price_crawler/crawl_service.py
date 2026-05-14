from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable

from price_crawler.browser_manager import BrowserManager
from price_crawler.cloak_extractor import CloakExtractor
from price_crawler.config import AppConfig
from price_crawler.excel_writer import ExcelWriter
from price_crawler.http_extractor import extract_price_http
from price_crawler.input_parser import parse_domains, parse_keywords
from price_crawler.models import (
    STATUS_BLOCKED,
    STATUS_ERROR,
    STATUS_OK,
    CrawlResult,
    KeywordResult,
)
from price_crawler.price_extractor import extract_price
from price_crawler.search import build_provider_chain
from price_crawler.search.base import ProviderChain
from price_crawler.search.site_search import SiteSearchProvider

ProgressCallback = Callable[[str], None]
StopCallback = Callable[[], bool]
logger = logging.getLogger(__name__)


def _trace_name(prefix: str, *parts: str | None) -> str:
    raw = "-".join(part for part in parts if part)
    raw = re.sub(r"\s+", "-", raw.strip())
    return f"{prefix}-{raw}" if raw else prefix


async def run_crawl_job(
    *,
    raw_keywords: str,
    raw_domains: str,
    output_path: str,
    config: AppConfig,
    progress: ProgressCallback | None = None,
    should_stop: StopCallback | None = None,
) -> list[KeywordResult]:
    keywords = parse_keywords(raw_keywords)
    domains = parse_domains(raw_domains) if raw_domains.strip() else []
    if not keywords:
        raise ValueError("Please enter at least one keyword.")

    # Build search provider chain
    chain = build_provider_chain(
        google_api_key=config.google_api_key,
        google_cse_cx=config.google_cse_cx,
        tavily_api_keys=config.tavily_api_keys,
    )
    site_search = SiteSearchProvider()
    cloak = CloakExtractor()

    logger.info(
        "Crawl job started. keywords=%d domains=%d providers=%s output=%s",
        len(keywords),
        len(domains),
        chain.available_names,
        output_path,
    )
    _emit(progress, f"Search providers: {', '.join(chain.available_names)}")

    writer = ExcelWriter(output_path)
    results: list[KeywordResult] = []

    async with BrowserManager(
        headless=config.headless,
        concurrency=config.concurrency,
        user_data_dir=config.user_data_dir,
        browser_channel=config.browser_channel,
    ) as browser:
        for index, keyword in enumerate(keywords, start=1):
            if should_stop and should_stop():
                _emit(progress, "Stopped by user request.")
                logger.info("Crawl job stopped by user at keyword index=%s", index)
                break

            _emit(progress, f"Processing {index}/{len(keywords)}: {keyword}")
            logger.info("Processing keyword %s/%s: %s", index, len(keywords), keyword)
            keyword_result = await _crawl_keyword(
                keyword=keyword,
                domains=domains,
                chain=chain,
                site_search=site_search,
                browser=browser,
                cloak=cloak,
                progress=progress,
            )
            writer.append_keyword_result(index, keyword_result)
            results.append(keyword_result)
            logger.info("Finished keyword: %s results=%s", keyword, keyword_result.results)
            _emit(progress, f"Wrote Excel row for: {keyword}")

    await cloak.close()
    return results


async def _crawl_keyword(
    *,
    keyword: str,
    domains: list[str],
    chain: ProviderChain,
    site_search: SiteSearchProvider,
    browser: BrowserManager,
    cloak: CloakExtractor,
    progress: ProgressCallback | None,
) -> KeywordResult:
    if domains:
        logger.info("Domain mode. keyword=%s domains=%s", keyword, domains[:5])
        tasks = [
            _crawl_domain_result(
                keyword, domain, chain, site_search, browser, cloak, progress,
            )
            for domain in domains[:5]
        ]
    else:
        logger.info("Open search mode. keyword=%s", keyword)
        urls = await _search_urls(keyword, None, 5, chain, site_search, progress)
        logger.info("Open search URLs. keyword=%s urls=%s", keyword, urls[:5])
        tasks = [_crawl_url(url, browser, cloak) for url in urls[:5]]

    results = await asyncio.gather(*tasks) if tasks else []
    return KeywordResult(keyword=keyword, results=_pad_results(results))


async def _crawl_domain_result(
    keyword: str,
    domain: str,
    chain: ProviderChain,
    site_search: SiteSearchProvider,
    browser: BrowserManager,
    cloak: CloakExtractor,
    progress: ProgressCallback | None,
) -> CrawlResult:
    urls = await _search_urls(keyword, domain, 1, chain, site_search, progress)
    logger.info("Domain search result. keyword=%s domain=%s urls=%s", keyword, domain, urls)
    if not urls:
        return CrawlResult(url="N/A", price="N/A")
    return await _crawl_url(urls[0], browser, cloak)


async def _search_urls(
    keyword: str,
    domain: str | None,
    limit: int,
    chain: ProviderChain,
    site_search: SiteSearchProvider,
    progress: ProgressCallback | None,
) -> list[str]:
    # --- Domain-specific search ---
    # Priority: Google "keyword site:domain" via the provider chain.
    # This returns DIRECT product-page URLs (not listing pages).
    # The chain (CloakGoogle → CSE → Tavily → DDG) already appends
    # "site:{domain}" when domain is set.
    #
    # SiteSearchProvider (direct route) is NOT used by default because:
    # 1. It returns LISTING pages that need further parsing
    # 2. It guesses routes for unknown domains
    # Google site:domain returns direct product URLs → much better.

    urls = await chain.search(
        keyword,
        domain=domain,
        limit=limit,
        on_status=progress,
    )
    if urls:
        return urls

    # If the chain found nothing and we have a domain with a verified
    # direct search route, try that as a last resort.
    if domain:
        direct_urls = await site_search.search(keyword, domain=domain, limit=limit)
        if direct_urls:
            _emit(progress, f"[Direct] {domain} → thử trang tìm kiếm nội bộ")
            return direct_urls

    return []


async def _crawl_url(
    url: str,
    browser: BrowserManager,
    cloak: CloakExtractor,
) -> CrawlResult:
    try:
        # ① HTTP first — fast, no bot detection
        logger.info("Extracting price (HTTP). url=%s", url)
        price = await extract_price_http(url)
        if price:
            logger.info("HTTP price OK. url=%s price=%s", url, price)
            return CrawlResult(url=url, price=price, status=STATUS_OK)

        # ② CloakBrowser — stealth browser, bypasses most anti-bot
        if cloak.available:
            logger.info("HTTP failed, trying CloakBrowser. url=%s", url)
            price = await cloak.extract_price(url)
            if price:
                logger.info("Cloak price OK. url=%s price=%s", url, price)
                return CrawlResult(url=url, price=price, status=STATUS_OK)

        # ③ Playwright fallback — with retry on block
        logger.info("Cloak failed, trying Playwright. url=%s", url)

        async def extract_task(page):
            return await extract_price(page, url)

        price = await browser.with_page(
            extract_task, trace_name=_trace_name("extract", url),
        )

        # If blocked, retry once after a brief delay
        if price == "Bị chặn":
            import random
            wait = 2 + random.random() * 2  # 2–4 seconds
            logger.info(
                "Blocked on first try, retrying in %.1fs. url=%s", wait, url,
            )
            await asyncio.sleep(wait)
            price = await browser.with_page(
                extract_task, trace_name=_trace_name("retry", url),
            )

        blocked = price in ("Bị chặn",)
        status = STATUS_BLOCKED if blocked else STATUS_OK
        logger.info(
            "Browser price. url=%s price=%s status=%s",
            url, price, status,
        )
        return CrawlResult(url=url, price=price, status=status)
    except Exception as exc:
        logger.exception("Price extraction failed. url=%s", url)
        return CrawlResult(
            url=url, price="Lỗi", status=STATUS_ERROR, error=str(exc),
        )


def _pad_results(results: list[CrawlResult]) -> list[CrawlResult]:
    padded = results[:5]
    while len(padded) < 5:
        padded.append(CrawlResult())
    return padded


def _emit(progress: ProgressCallback | None, message: str) -> None:
    if progress:
        progress(message)

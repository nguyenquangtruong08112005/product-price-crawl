from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from urllib.parse import unquote, urlparse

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
    browser: BrowserManager,
    cloak: CloakExtractor,
    progress: ProgressCallback | None,
) -> KeywordResult:
    if domains:
        logger.info("Domain mode. keyword=%s domains=%s", keyword, domains[:5])
        tasks = [
            _crawl_domain_result(
                keyword, domain, chain, browser, cloak, progress,
            )
            for domain in domains[:5]
        ]
    else:
        logger.info("Open search mode. keyword=%s", keyword)
        urls = await _search_urls(keyword, None, 5, chain, progress)
        logger.info("Open search URLs. keyword=%s urls=%s", keyword, urls[:5])
        tasks = [_crawl_url(url, browser, cloak) for url in urls[:5]]

    results = await asyncio.gather(*tasks) if tasks else []
    return KeywordResult(keyword=keyword, results=_pad_results(results))


async def _crawl_domain_result(
    keyword: str,
    domain: str,
    chain: ProviderChain,
    browser: BrowserManager,
    cloak: CloakExtractor,
    progress: ProgressCallback | None,
) -> CrawlResult:
    urls = await _search_urls(keyword, domain, 3, chain, progress)
    logger.info("Domain search result. keyword=%s domain=%s urls=%s", keyword, domain, urls)
    if not urls:
        return CrawlResult(url="N/A", price="N/A")

    # Pick the best URL — prefer ones whose slug contains the keyword
    best = _pick_relevant_url(keyword, urls)
    if best:
        logger.info("Keyword-URL match. keyword=%s url=%s", keyword, best)
        return await _crawl_url(best, browser, cloak)

    # No slug match — use the first result but warn
    logger.warning(
        "No URL slug matches keyword '%s'. Using first result: %s",
        keyword, urls[0],
    )
    return await _crawl_url(urls[0], browser, cloak)


def _pick_relevant_url(keyword: str, urls: list[str]) -> str | None:
    """Return the URL that best matches the keyword.

    Scores each URL based on how prominent the keyword is in the slug.
    A keyword that IS the product name (e.g. '7640dw' in '…-b7640dw-…')
    scores higher than one buried in a long compatibility list
    (e.g. '7810dw' in '…drb027-drum-cho-may-…-mfc-b7810dw-12000-trang').

    Heuristics:
    - keyword_position / slug_length  → closer to front = better
    - slug_length inverse             → shorter slug = more focused product
    - slug segment count              → fewer segments = more focused product
    """
    kw_lower = keyword.lower().strip()
    if not kw_lower:
        return urls[0] if urls else None

    scored: list[tuple[float, str]] = []
    for url in urls:
        try:
            path = unquote(urlparse(url).path).lower()
            url_lower = unquote(url).lower()
        except Exception:
            continue

        if kw_lower not in path and kw_lower not in url_lower:
            continue

        # Use path slug for scoring
        slug = path.rstrip("/").rsplit("/", 1)[-1] if "/" in path else path
        pos = slug.find(kw_lower)
        if pos < 0:
            pos = len(slug)  # keyword only in query string, lower priority

        # Score: lower is better
        # Position ratio: where keyword appears (0.0 = start, 1.0 = end)
        pos_ratio = pos / max(len(slug), 1)
        # Length penalty: longer slugs are likely listing/compatibility pages
        len_penalty = len(slug) / 200.0
        # Segment count: slugs with many '-' segments are multi-product
        segments = slug.count("-")
        seg_penalty = segments / 20.0

        score = pos_ratio + len_penalty + seg_penalty
        scored.append((score, url))

    if not scored:
        return None

    # Best = lowest score
    scored.sort(key=lambda x: x[0])
    best_score, best_url = scored[0]

    logger.debug(
        "URL relevance scores for '%s': %s",
        kw_lower,
        [(f"{s:.3f}", u.split("/")[-1][:50]) for s, u in scored],
    )
    return best_url


async def _search_urls(
    keyword: str,
    domain: str | None,
    limit: int,
    chain: ProviderChain,
    progress: ProgressCallback | None,
) -> list[str]:
    """Search for product URLs using the provider chain only.

    Google ``site:domain`` returns DIRECT product-page URLs.
    No more SiteSearchProvider fallback (listing pages are useless
    because the pipeline cannot parse search result pages).
    """
    return await chain.search(
        keyword,
        domain=domain,
        limit=limit,
        on_status=progress,
    )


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

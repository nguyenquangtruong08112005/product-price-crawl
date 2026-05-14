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
    """Find a product page on *domain* for *keyword* and extract its price.

    Strategy (Hướng A — Browser Search + Parse Listing):
    1. Build the domain's internal search URL via SiteSearchProvider
    2. Render the search-results page in a stealth browser (SPA support)
    3. Parse rendered HTML to find product-detail links matching keyword
    4. Navigate to the best product link → extract price
    5. If site search fails → fall back to Google site:domain
    """
    from price_crawler.listing_parser import extract_product_links

    # ---- Step 1: Try internal site search ----
    listing_urls = await site_search.search(keyword, domain=domain, limit=1)
    if listing_urls:
        listing_url = listing_urls[0]
        _emit(progress, f"[{domain}] Đang tìm kiếm trên trang...")
        logger.info(
            "Site search listing. keyword=%s domain=%s url=%s",
            keyword, domain, listing_url,
        )

        # ---- Step 2: Render listing page with browser ----
        html = await cloak.fetch_html(listing_url)
        if html:
            # ---- Step 3: Parse product links from listing ----
            product_urls = extract_product_links(
                html,
                base_url=listing_url,
                keyword=keyword,
                limit=3,
            )
            if product_urls:
                # ---- Step 4: Pick best and extract price ----
                best = _pick_best_product_url(keyword, product_urls)
                logger.info(
                    "Listing parse OK. keyword=%s url=%s",
                    keyword, best,
                )
                _emit(progress, f"[{domain}] Tìm thấy trang sản phẩm → trích xuất giá")
                return await _crawl_url(best, browser, cloak)

            logger.info(
                "No product links found in listing. keyword=%s url=%s",
                keyword, listing_url,
            )
        else:
            logger.info(
                "Failed to render listing page. keyword=%s url=%s",
                keyword, listing_url,
            )

    # ---- Step 5: Fall back to Google site:domain ----
    _emit(progress, f"[{domain}] Site search thất bại → thử Google")
    google_urls = await chain.search(
        keyword, domain=domain, limit=5, on_status=progress,
    )
    logger.info(
        "Google fallback. keyword=%s domain=%s urls=%s",
        keyword, domain, google_urls,
    )
    if google_urls:
        # Filter out junk URLs (blogs, categories, listing pages, wrong products)
        clean_urls = _filter_google_urls(keyword, google_urls)
        if clean_urls:
            best = _pick_best_product_url(keyword, clean_urls)
            return await _crawl_url(best, browser, cloak)
        logger.warning(
            "All Google URLs filtered out. keyword=%s domain=%s",
            keyword, domain,
        )

    return CrawlResult(url="N/A", price="N/A")


def _pick_best_product_url(keyword: str, urls: list[str]) -> str:
    """Pick the URL whose slug best matches the keyword.

    Prefers URLs where the keyword appears in the path and
    the slug is short (= focused product page).
    Falls back to the first URL if none match.
    """
    kw_lower = keyword.lower().strip()
    best_url = urls[0]
    best_score = -1

    for url in urls:
        try:
            path = unquote(urlparse(url).path).lower()
        except Exception:
            continue

        if kw_lower not in path:
            continue

        slug = path.rstrip("/").rsplit("/", 1)[-1] if "/" in path else path
        # Score: keyword presence + shorter slug = better
        score = 100 - len(slug)
        if score > best_score:
            best_score = score
            best_url = url

    return best_url


# Paths that indicate non-product pages (used to filter Google results)
_JUNK_PATH_PATTERNS = re.compile(
    r"/(blog|cong-nghe|tin-tuc|news|review|danh-gia|tu-van|huong-dan"
    r"|c/|category|danh-muc|tag/"
    r"|tim-kiem|search|may-in\?page="
    r"|gioi-thieu|about|lien-he|contact"
    r"|chinh-sach|policy|dieu-khoan"
    r"|faq|ho-tro|support|tuyen-dung|recruitment)",
    re.IGNORECASE,
)


def _filter_google_urls(keyword: str, urls: list[str]) -> list[str]:
    """Filter out junk URLs from Google results.

    Rejects:
    - Blog/review/news/category pages
    - Listing pages with ?page=
    - URLs where the keyword is not in the path (wrong product)
    """
    kw_lower = keyword.lower().strip()
    filtered: list[str] = []

    for url in urls:
        try:
            path = unquote(urlparse(url).path).lower()
        except Exception:
            continue

        # Reject known non-product paths
        if _JUNK_PATH_PATTERNS.search(path):
            logger.debug("Filtered junk URL: %s", url)
            continue

        # Reject URLs where keyword is not in the path
        if kw_lower and kw_lower not in path:
            logger.debug("Filtered no-keyword URL: %s (keyword=%s)", url, kw_lower)
            continue

        filtered.append(url)

    logger.info(
        "Google URL filter: %d/%d passed for '%s'",
        len(filtered), len(urls), keyword,
    )
    return filtered

async def _search_urls(
    keyword: str,
    domain: str | None,
    limit: int,
    chain: ProviderChain,
    site_search: SiteSearchProvider,
    progress: ProgressCallback | None,
) -> list[str]:
    """Search for product URLs — used for open-search (no domain) mode."""
    # In open-search mode, use the provider chain directly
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

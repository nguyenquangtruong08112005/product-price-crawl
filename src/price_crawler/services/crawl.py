from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from urllib.parse import unquote, urlparse

from price_crawler.browser.manager import BrowserManager
from price_crawler.core.config import AppConfig
from price_crawler.core.input_parser import parse_domains, parse_keywords
from price_crawler.core.models import (
    STATUS_BLOCKED,
    STATUS_ERROR,
    STATUS_OK,
    CrawlResult,
    KeywordResult,
)
from price_crawler.extractors.cloak import CloakExtractor, DomainPage
from price_crawler.extractors.http import extract_price_http
from price_crawler.extractors.price import extract_price
from price_crawler.output.excel import ExcelWriter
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

    async with BrowserManager(
        headless=config.headless,
        concurrency=config.concurrency,
        user_data_dir=config.user_data_dir,
        browser_channel=config.browser_channel,
    ) as browser:
        if domains:
            results = await _crawl_domain_first(
                keywords=keywords,
                domains=domains,
                chain=chain,
                site_search=site_search,
                browser=browser,
                cloak=cloak,
                writer=writer,
                progress=progress,
                should_stop=should_stop,
            )
        else:
            results = await _crawl_open_search(
                keywords=keywords,
                chain=chain,
                site_search=site_search,
                browser=browser,
                cloak=cloak,
                writer=writer,
                progress=progress,
                should_stop=should_stop,
            )

    await cloak.close()
    return results


# ------------------------------------------------------------------
# Domain-first batch processing  (page reuse per domain)
# ------------------------------------------------------------------

async def _crawl_domain_first(
    *,
    keywords: list[str],
    domains: list[str],
    chain: ProviderChain,
    site_search: SiteSearchProvider,
    browser: BrowserManager,
    cloak: CloakExtractor,
    writer: ExcelWriter,
    progress: ProgressCallback | None,
    should_stop: StopCallback | None,
) -> list[KeywordResult]:
    """Process all keywords per domain using a single reusable browser tab.

    For each domain:
    1. Open ONE browser tab via domain_session()
    2. For each keyword → navigate to search URL → parse listing → extract prices
    3. Close tab when all keywords are done
    4. Save Excel incrementally after each domain

    This minimises tab open/close overhead, keeps cookies warm,
    and behaves more like a real user browsing a site.
    """
    results_matrix: dict[str, list[CrawlResult]] = {kw: [] for kw in keywords}
    stopped = False

    for d_idx, domain in enumerate(domains[:5], start=1):
        if should_stop and should_stop():
            stopped = True
            _emit(progress, "Stopped by user request.")
            break

        _emit(
            progress,
            f"═══ Domain {d_idx}/{min(len(domains), 5)}: {domain} "
            f"({len(keywords)} keywords) ═══",
        )
        logger.info("Domain batch start. domain=%s keywords=%d", domain, len(keywords))

        # Open ONE tab for this entire domain
        async with cloak.domain_session() as session:
            for kw_idx, keyword in enumerate(keywords, start=1):
                if should_stop and should_stop():
                    stopped = True
                    _emit(progress, "Stopped by user request.")
                    break

                _emit(progress, f"  [{domain}] {kw_idx}/{len(keywords)}: {keyword}")
                logger.info(
                    "Domain batch. domain=%s keyword=%s (%d/%d)",
                    domain, keyword, kw_idx, len(keywords),
                )

                domain_results = await _crawl_keyword_in_session(
                    keyword=keyword,
                    domain=domain,
                    session=session,
                    site_search=site_search,
                    chain=chain,
                    browser=browser,
                    cloak=cloak,
                    progress=progress,
                )
                results_matrix[keyword].extend(domain_results)

        if stopped:
            break

        # Save incremental Excel after each domain completes
        _emit(progress, f"Lưu kết quả sau khi hoàn thành {domain}")
        writer.write_all(keywords, results_matrix)
        logger.info("Excel saved after domain=%s", domain)

    # Final save
    writer.write_all(keywords, results_matrix)

    return [
        KeywordResult(keyword=kw, results=results_matrix[kw])
        for kw in keywords
    ]


# ------------------------------------------------------------------
# Per-keyword extraction within a domain session
# ------------------------------------------------------------------

async def _crawl_keyword_in_session(
    *,
    keyword: str,
    domain: str,
    session: DomainPage | None,
    site_search: SiteSearchProvider,
    chain: ProviderChain,
    browser: BrowserManager,
    cloak: CloakExtractor,
    progress: ProgressCallback | None,
) -> list[CrawlResult]:
    """Search for a keyword on a domain and extract prices.

    Uses the shared DomainPage session for navigation — no new tabs.
    Falls back to Google + standalone _crawl_url if session is unavailable.
    """
    from price_crawler.extractors.listing import extract_product_links

    max_per_domain = 2

    # ---- Step 1: Try internal site search ----
    listing_urls = await site_search.search(keyword, domain=domain, limit=1)
    if listing_urls:
        listing_url = listing_urls[0]
        _emit(progress, "    Đang tìm kiếm trên trang...")

        if session is not None:
            # ---- Step 2: Navigate to search page (REUSES TAB) ----
            html = await session.fetch_listing_html(listing_url)
        else:
            # Fallback: single-shot fetch (opens new tab)
            html = await cloak.fetch_html(listing_url)

        if html:
            # ---- Step 3: Parse product links from listing ----
            product_urls = extract_product_links(
                html,
                base_url=listing_url,
                keyword=keyword,
                limit=max_per_domain + 1,
            )
            if product_urls:
                top_urls = product_urls[:max_per_domain]
                _emit(
                    progress,
                    f"    Tìm thấy {len(top_urls)} sản phẩm → trích xuất giá",
                )

                # ---- Step 4: Extract price from each product ----
                results: list[CrawlResult] = []
                for url in top_urls:
                    result = await _extract_product_price(
                        url, session, browser, cloak,
                    )
                    results.append(result)

                ok_results = [r for r in results if r.status == STATUS_OK]
                return ok_results if ok_results else results[:1]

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
    _emit(progress, "    Site search thất bại → thử Google")
    google_urls = await chain.search(
        keyword, domain=domain, limit=5, on_status=progress,
    )
    if google_urls:
        clean_urls = _filter_google_urls(keyword, google_urls)
        if clean_urls:
            best = _pick_best_product_url(keyword, clean_urls)
            result = await _extract_product_price(
                best, session, browser, cloak,
            )
            return [result]

    return [CrawlResult(
        url=f"Không tìm thấy trên {domain}",
        price="Không có sản phẩm",
    )]


async def _extract_product_price(
    url: str,
    session: DomainPage | None,
    browser: BrowserManager,
    cloak: CloakExtractor,
) -> CrawlResult:
    """Extract price from a product page URL.

    Tries in order:
    1. HTTP extraction (httpx, fastest — no browser)
    2. DomainPage session (reuses existing tab — same domain)
    3. Playwright BrowserManager fallback (opens new tab)
    """
    try:
        # ① HTTP first — fast, no browser overhead
        logger.info("Extracting price (HTTP). url=%s", url)
        price = await extract_price_http(url)
        if price:
            logger.info("HTTP price OK. url=%s price=%s", url, price)
            return CrawlResult(url=url, price=price, status=STATUS_OK)

        # ② DomainPage session — reuses existing tab (no new tab)
        if session is not None:
            logger.info("HTTP failed, trying DomainPage session. url=%s", url)
            price = await session.extract_price(url)
            if price:
                logger.info("Session price OK. url=%s price=%s", url, price)
                return CrawlResult(url=url, price=price, status=STATUS_OK)

        # ③ CloakBrowser single-shot — opens new tab
        if cloak.available:
            logger.info("Session failed, trying CloakBrowser. url=%s", url)
            price = await cloak.extract_price(url)
            if price:
                logger.info("Cloak price OK. url=%s price=%s", url, price)
                return CrawlResult(url=url, price=price, status=STATUS_OK)

        # ④ Playwright fallback — last resort
        logger.info("All stealth methods failed, trying Playwright. url=%s", url)

        async def extract_task(page):
            return await extract_price(page, url)

        price = await browser.with_page(
            extract_task, trace_name=_trace_name("extract", url),
        )

        if price == "Bị chặn":
            import random
            wait = 2 + random.random() * 2
            logger.info("Blocked, retrying in %.1fs. url=%s", wait, url)
            await asyncio.sleep(wait)
            price = await browser.with_page(
                extract_task, trace_name=_trace_name("retry", url),
            )

        blocked = price in ("Bị chặn",)
        status = STATUS_BLOCKED if blocked else STATUS_OK
        return CrawlResult(url=url, price=price, status=status)

    except Exception as exc:
        logger.exception("Price extraction failed. url=%s", url)
        return CrawlResult(
            url=url, price="Lỗi", status=STATUS_ERROR, error=str(exc),
        )


# ------------------------------------------------------------------
# Open-search mode  (no domain list — unchanged logic)
# ------------------------------------------------------------------

async def _crawl_open_search(
    *,
    keywords: list[str],
    chain: ProviderChain,
    site_search: SiteSearchProvider,
    browser: BrowserManager,
    cloak: CloakExtractor,
    writer: ExcelWriter,
    progress: ProgressCallback | None,
    should_stop: StopCallback | None,
) -> list[KeywordResult]:
    """Fallback: keyword-first open search when no domains specified."""
    results: list[KeywordResult] = []
    for index, keyword in enumerate(keywords, start=1):
        if should_stop and should_stop():
            _emit(progress, "Stopped by user request.")
            break

        _emit(progress, f"Processing {index}/{len(keywords)}: {keyword}")
        urls = await chain.search(
            keyword, domain=None, limit=5, on_status=progress,
        )
        gather = await asyncio.gather(
            *[
                _extract_product_price(url, None, browser, cloak)
                for url in (urls or [])[:5]
            ],
        ) if urls else []
        flat_results = list(gather)

        kr = KeywordResult(keyword=keyword, results=flat_results)
        writer.append_keyword_result(index, kr)
        results.append(kr)
        _emit(progress, f"Wrote Excel row for: {keyword}")

    return results


# ------------------------------------------------------------------
# URL scoring / filtering helpers
# ------------------------------------------------------------------

def _pick_best_product_url(keyword: str, urls: list[str]) -> str:
    """Pick the URL whose slug best matches the keyword."""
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
        score = 100 - len(slug)
        if score > best_score:
            best_score = score
            best_url = url

    return best_url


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
    """Filter out junk URLs from Google results."""
    from price_crawler.extractors.listing import _ACCESSORY_PATHS

    kw_lower = keyword.lower().strip()
    filtered: list[str] = []

    for url in urls:
        try:
            path = unquote(urlparse(url).path).lower()
        except Exception:
            continue

        if _JUNK_PATH_PATTERNS.search(path):
            continue

        # Skip accessories (ink, toner, drum, etc.)
        if _ACCESSORY_PATHS.search(path):
            logger.debug("Google filter: skipping accessory %s", url)
            continue

        if kw_lower and kw_lower not in path:
            continue

        filtered.append(url)

    logger.info(
        "Google URL filter: %d/%d passed for '%s'",
        len(filtered), len(urls), keyword,
    )
    return filtered


def _emit(progress: ProgressCallback | None, message: str) -> None:
    if progress:
        progress(message)

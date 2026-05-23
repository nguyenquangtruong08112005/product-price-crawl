from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime

from price_crawler.browser.manager import BrowserManager
from price_crawler.core.config import (
    DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
    DEFAULT_MAX_PRODUCTS_PER_DOMAIN_KEYWORD,
    DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
    DEFAULT_OPEN_SEARCH_HTTP_TIMEOUT_S,
    DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
    DEFAULT_OPEN_SEARCH_TARGET_RESULTS,
    AppConfig,
)
from price_crawler.core.constants import (
    MIN_CREDIBLE_PRICE,
    PRICE_BLOCKED,
    PRICE_CONTACT,
    PRICE_DISCONTINUED,
    PRICE_ERROR,
    PRICE_NOT_FOUND,
)
from price_crawler.core.input_parser import parse_domains, parse_keywords
from price_crawler.core.models import (
    STATUS_BLOCKED,
    STATUS_ERROR,
    STATUS_NOT_FOUND,
    STATUS_OK,
    CrawlResult,
    KeywordResult,
)
from price_crawler.core.price_quality import (
    annotate_price_outliers,
    parse_price_value,
    set_price_evidence,
)
from price_crawler.core.result_grouping import result_domain
from price_crawler.domain import (
    CachedSearchPatternExecutor,
    CrawlObservation,
    DomainKnowledgeRepository,
    SearchPatternDiscoverer,
)
from price_crawler.extractors.cloak import CloakExtractor, DomainPage
from price_crawler.extractors.http import extract_price_http
from price_crawler.extractors.price import extract_price
from price_crawler.output.excel import ExcelWriter
from price_crawler.output.results_store import CrawlResultStore
from price_crawler.search import build_provider_chain
from price_crawler.search.base import ProviderChain, SerpPriceRegistry
from price_crawler.search.site_search import SiteSearchProvider
from price_crawler.services.quality import (
    RESULT_FILTER_PRICED_ONLY,
    RESULT_FILTER_TOP_PAGES,
    as_visible_failure,
    has_numeric_price,
    is_displayable_result,
    rejection_reason,
)
from price_crawler.services.url_filter import (
    rank_candidate_urls as _rank_candidate_urls,
)
from price_crawler.services.url_filter import (
    rank_listing_candidate_urls as _rank_listing_candidate_urls,
)
from price_crawler.services.url_filter import (
    url_identity_key as _url_identity_key,
)

ProgressCallback = Callable[[str], None]
StopCallback = Callable[[], bool]
KeywordResultCallback = Callable[[int, KeywordResult], None]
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
    on_keyword_result: KeywordResultCallback | None = None,
) -> list[KeywordResult]:
    keywords = parse_keywords(raw_keywords)
    SerpPriceRegistry.clear()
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
    _emit(progress, f"Chế độ dò giá: {config.crawl_mode}")
    _emit(progress, f"Cách chọn kết quả: {config.result_filter_mode}")
    logger.info(
        "Crawl policy. crawl_mode=%s verify_ratio=%.3f result_filter_mode=%s",
        config.crawl_mode,
        config.verify_ratio,
        config.result_filter_mode,
    )

    del output_path  # Excel export is user-triggered from the UI, not during crawl.
    result_store = CrawlResultStore()
    run_id = result_store.create_run(
        total_keywords=len(keywords),
        mode="domain" if domains else "open_search",
        domain_count=len(domains),
    )
    _add_run_event(
        result_store,
        run_id,
        "RUN_STARTED",
        f"Bắt đầu crawl {len(keywords)} keyword.",
    )
    domain_repo = DomainKnowledgeRepository()
    run_status = "completed"

    try:
        try:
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
                        domain_repo=domain_repo,
                        browser=browser,
                        cloak=cloak,
                        writer=None,
                        result_store=result_store,
                        run_id=run_id,
                        max_products_per_domain_keyword=config.max_products_per_domain_keyword,
                        open_search_candidate_limit=config.open_search_candidate_limit,
                        candidate_extraction_timeout_s=config.candidate_extraction_timeout_s,
                        result_filter_mode=config.result_filter_mode,
                        progress=progress,
                        should_stop=should_stop,
                        on_keyword_result=on_keyword_result,
                    )
                else:
                    results = await _crawl_open_search(
                        keywords=keywords,
                        chain=chain,
                        site_search=site_search,
                        browser=browser,
                        cloak=cloak,
                        writer=None,
                        result_store=result_store,
                        run_id=run_id,
                        domain_repo=domain_repo,
                        progress=progress,
                        should_stop=should_stop,
                        on_keyword_result=on_keyword_result,
                        candidate_concurrency=config.concurrency,
                        open_search_candidate_limit=config.open_search_candidate_limit,
                        open_search_target_results=config.open_search_target_results,
                        candidate_extraction_timeout_s=config.candidate_extraction_timeout_s,
                        open_search_http_timeout_s=config.open_search_http_timeout_s,
                        outlier_low_ratio=config.outlier_low_ratio,
                        outlier_high_ratio=config.outlier_high_ratio,
                        open_search_keyword_concurrency=config.open_search_keyword_concurrency,
                        crawl_mode=config.crawl_mode,
                        verify_ratio=config.verify_ratio,
                        result_filter_mode=config.result_filter_mode,
                        persistent_profile=bool(config.user_data_dir),
                    )
        finally:
            domain_repo.close()
    except Exception:
        run_status = "error"
        _add_run_event(
            result_store,
            run_id,
            "RUN_FAILED",
            "Crawl gặp lỗi trước khi hoàn tất.",
            level="error",
        )
        raise
    finally:
        result_store.finish_run(run_id, status=run_status)
        if run_status == "completed":
            _add_run_event(result_store, run_id, "RUN_COMPLETED", "Hoàn tất crawl.")
        result_store.close()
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
    domain_repo: DomainKnowledgeRepository,
    browser: BrowserManager,
    cloak: CloakExtractor,
    writer: ExcelWriter | None = None,
    result_store: CrawlResultStore | None = None,
    run_id: int | None = None,
    max_products_per_domain_keyword: int = DEFAULT_MAX_PRODUCTS_PER_DOMAIN_KEYWORD,
    open_search_candidate_limit: int = DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
    candidate_extraction_timeout_s: float = DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
    progress: ProgressCallback | None = None,
    should_stop: StopCallback | None = None,
    on_keyword_result: KeywordResultCallback | None = None,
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

    for d_idx, domain in enumerate(domains, start=1):
        if should_stop and should_stop():
            stopped = True
            _emit(progress, "Stopped by user request.")
            break

        _emit(
            progress,
            f"═══ Domain {d_idx}/{len(domains)}: {domain} ({len(keywords)} keywords) ═══",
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
                    domain,
                    keyword,
                    kw_idx,
                    len(keywords),
                )

                domain_results = await _crawl_keyword_in_session(
                    keyword=keyword,
                    domain=domain,
                    session=session,
                    site_search=site_search,
                    domain_repo=domain_repo,
                    chain=chain,
                    browser=browser,
                    cloak=cloak,
                    max_products_per_domain_keyword=max_products_per_domain_keyword,
                    open_search_candidate_limit=open_search_candidate_limit,
                    candidate_extraction_timeout_s=candidate_extraction_timeout_s,
                    result_filter_mode=result_filter_mode,
                    progress=progress,
                )
                results_matrix[keyword].extend(domain_results)

        if stopped:
            break

        _emit(progress, f"Lưu kết quả sau khi hoàn thành {domain}")
        if writer is not None:
            writer.write_all(keywords, results_matrix)
            logger.info("Excel saved after domain=%s", domain)

    # Final save
    if writer is not None:
        writer.write_all(keywords, results_matrix)

    results = [
        KeywordResult(
            keyword=kw,
            results=annotate_price_outliers(kw, results_matrix[kw]),
            completed_at=_completed_at(),
        )
        for kw in keywords
    ]
    if result_store is not None and run_id is not None:
        for idx, result in enumerate(results, start=1):
            result_store.save_keyword_result(
                run_id=run_id,
                row_index=idx,
                result=result,
            )
            ok_count = sum(1 for item in result.results if item.status == STATUS_OK)
            _add_run_event(
                result_store,
                run_id,
                "KEYWORD_COMPLETED",
                f"Hoàn tất {result.keyword}: tìm được {ok_count} kết quả có giá.",
            )
    if on_keyword_result:
        for idx, result in enumerate(results, start=1):
            on_keyword_result(idx, result)
    return results


# ------------------------------------------------------------------
# Per-keyword extraction within a domain session
# ------------------------------------------------------------------


async def _crawl_keyword_in_session(
    *,
    keyword: str,
    domain: str,
    session: DomainPage | None,
    site_search: SiteSearchProvider,
    domain_repo: DomainKnowledgeRepository,
    chain: ProviderChain,
    browser: BrowserManager,
    cloak: CloakExtractor,
    max_products_per_domain_keyword: int = DEFAULT_MAX_PRODUCTS_PER_DOMAIN_KEYWORD,
    open_search_candidate_limit: int = DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
    candidate_extraction_timeout_s: float = DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
    progress: ProgressCallback | None,
) -> list[CrawlResult]:
    """Search for a keyword on a domain and extract prices.

    Uses the shared DomainPage session for navigation — no new tabs.
    Falls back to Google + standalone _crawl_url if session is unavailable.
    """
    max_per_domain = max_products_per_domain_keyword
    cached_executor = CachedSearchPatternExecutor(domain_repo)

    # ---- Step 1: Try learned internal search pattern ----
    cached_attempt = cached_executor.build(domain, keyword)
    if cached_attempt:
        _emit(progress, "    Dung search pattern da hoc...")
        html = await _fetch_listing_html(cached_attempt.url, session, cloak)
        if html:
            results = await _extract_results_from_listing(
                keyword=keyword,
                listing_url=cached_attempt.url,
                html=html,
                limit=max_per_domain,
                session=session,
                browser=browser,
                cloak=cloak,
                result_filter_mode=result_filter_mode,
                progress=progress,
            )
            if results:
                cached_executor.record_success(cached_attempt)
                _record_domain_observation(
                    domain_repo,
                    domain=domain,
                    keyword=keyword,
                    listing_url=cached_attempt.url,
                    product_count=len(results),
                    extracted_count=sum(1 for r in results if r.status == STATUS_OK),
                    status="cached_ok",
                )
                return results
        cached_executor.record_failure(cached_attempt)

    # ---- Step 2: Discover search UI from homepage ----
    if session is not None:
        _emit(progress, "    Thu tim search box tren trang chu...")
        discovery = await SearchPatternDiscoverer().discover(session.page, domain, keyword)
        if discovery.ok and discovery.html:
            results = await _extract_results_from_listing(
                keyword=keyword,
                listing_url=discovery.listing_url,
                html=discovery.html,
                limit=max_per_domain,
                session=session,
                browser=browser,
                cloak=cloak,
                result_filter_mode=result_filter_mode,
                progress=progress,
            )
            if results:
                if discovery.pattern:
                    stored = domain_repo.upsert_search_pattern(discovery.pattern)
                    if stored.id is not None:
                        domain_repo.record_pattern_success(stored.id)
                domain_repo.record_success(domain)
                _record_domain_observation(
                    domain_repo,
                    domain=domain,
                    keyword=keyword,
                    listing_url=discovery.listing_url,
                    product_count=len(results),
                    extracted_count=sum(1 for r in results if r.status == STATUS_OK),
                    status="discovery_ok",
                )
                return results

            _record_domain_observation(
                domain_repo,
                domain=domain,
                keyword=keyword,
                listing_url=discovery.listing_url,
                product_count=0,
                extracted_count=0,
                status="discovery_no_products",
            )
        elif discovery.status:
            logger.info(
                "Search UI discovery failed. domain=%s keyword=%s status=%s",
                domain,
                keyword,
                discovery.status,
            )

    # ---- Step 3: Try internal site search legacy fallback ----
    listing_urls = await site_search.search(keyword, domain=domain, limit=3)
    for listing_url in listing_urls:
        _emit(progress, "    Đang tìm kiếm trên trang...")
        html = await _fetch_listing_html(listing_url, session, cloak)
        if html:
            results = await _extract_results_from_listing(
                keyword=keyword,
                listing_url=listing_url,
                html=html,
                limit=max_per_domain,
                session=session,
                browser=browser,
                cloak=cloak,
                result_filter_mode=result_filter_mode,
                progress=progress,
            )
            if results:
                return results
            logger.info(
                "No product links found in listing. keyword=%s url=%s",
                keyword,
                listing_url,
            )
        else:
            logger.info(
                "Failed to render listing page. keyword=%s url=%s",
                keyword,
                listing_url,
            )

    # ---- Step 4: Fall back to Google site:domain (candidate ranking) ----
    _emit(progress, "    Site search thất bại → thử Google")
    results = await _search_domain_with_listing_fallback(
        chain=chain,
        keyword=keyword,
        domain=domain,
        session=session,
        browser=browser,
        cloak=cloak,
        progress=progress,
        min_valid=1,
        candidate_limit=open_search_candidate_limit,
        candidate_timeout_s=candidate_extraction_timeout_s,
        result_filter_mode=result_filter_mode,
    )
    if results:
        return results

    return [
        CrawlResult(
            url=f"Không tìm thấy trên {domain}",
            price=PRICE_NOT_FOUND,
        )
    ]


async def _fetch_listing_html(
    listing_url: str,
    session: DomainPage | None,
    cloak: CloakExtractor,
) -> str | None:
    if session is not None:
        return await session.fetch_listing_html(listing_url)
    return await cloak.fetch_html(listing_url)


async def _extract_results_from_listing(
    *,
    keyword: str,
    listing_url: str,
    html: str,
    limit: int,
    session: DomainPage | None,
    browser: BrowserManager,
    cloak: CloakExtractor,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
    progress: ProgressCallback | None,
) -> list[CrawlResult]:
    """Extract prices from a listing page, using listing prices first.

    Phase 4 "Listing Extraction First" strategy:
    1. Parse product cards (URL + visible listing price).
    2. For cards with a valid listing price → create CrawlResult directly.
    3. For cards with missing/suspicious prices → open detail page.
    """
    from price_crawler.extractors.listing import extract_product_cards

    cards = extract_product_cards(
        html,
        base_url=listing_url,
        keyword=keyword,
        limit=limit,
    )
    if not cards:
        from price_crawler.extractors.debug_dump import dump_html

        dump_path = dump_html(
            listing_url,
            html,
            reason=f"listing_no_cards_{keyword}",
        )
        logger.info(
            "No product cards found in listing. keyword=%s url=%s dump=%s html_len=%d",
            keyword,
            listing_url,
            dump_path,
            len(html),
        )
        return []

    from_listing = sum(1 for c in cards if not c.needs_detail)
    from_detail = sum(1 for c in cards if c.needs_detail)
    _emit(
        progress,
        f"    {len(cards)} cards: {from_listing} with price, {from_detail} need detail page",
    )

    results: list[CrawlResult] = []
    for card in cards:
        if card.has_valid_price:
            # ✓ Listing price is credible — no detail page needed
            results.append(
                CrawlResult(
                    url=card.url,
                    price=card.listing_price,
                    status=STATUS_OK,
                    evidence="listing_card_price",
                    confidence=0.72,
                )
            )
        else:
            # ✗ No listing price — open detail page
            result = await _extract_product_price(
                card.url,
                session,
                browser,
                cloak,
                keyword=keyword,
            )
            results.append(result)

    return [
        r
        for r in results
        if _is_displayable_result(r, result_filter_mode=result_filter_mode)
    ]


def _record_domain_observation(
    repo: DomainKnowledgeRepository,
    *,
    domain: str,
    keyword: str,
    listing_url: str,
    product_count: int,
    extracted_count: int,
    status: str,
) -> None:
    try:
        repo.add_observation(
            CrawlObservation(
                domain=domain,
                keyword=keyword,
                listing_url=listing_url,
                product_count=product_count,
                extracted_count=extracted_count,
                status=status,
            )
        )
    except Exception:
        logger.debug("Failed to record domain observation", exc_info=True)


async def _extract_product_price(
    url: str,
    session: DomainPage | None,
    browser: BrowserManager,
    cloak: CloakExtractor,
    *,
    allow_browser_fallback: bool = True,
    http_timeout_s: float | None = None,
    keyword: str = "",
    crawl_mode: str = "balanced",
    verify_ratio: float = 0.1,
    domain_repo: DomainKnowledgeRepository | None = None,
) -> CrawlResult:
    """Extract price from a product page URL.

    Tries in order:
    1. HTTP extraction (httpx, fastest — no browser)
    2. DomainPage session (reuses existing tab — same domain)
    3. Playwright BrowserManager fallback (opens new tab)
    """
    started_at = time.perf_counter()
    logger.info(
        "EXTRACT_START url=%s allow_browser_fallback=%s http_timeout_s=%s "
        "has_session=%s cloak_available=%s",
        url,
        allow_browser_fallback,
        http_timeout_s,
        session is not None,
        cloak.available,
    )
    # SERP price is useful for large jobs, but it is not equal to a product-page
    # observation. Only fast mode may short-circuit before opening the page.
    serp_data = SerpPriceRegistry.get(keyword, url)
    if (
        serp_data
        and crawl_mode == "fast"
        and not _should_verify_serp_price(
            keyword=keyword,
            url=url,
            verify_ratio=verify_ratio,
        )
    ):
        price, evidence = serp_data
        logger.info("SERP_ACCEPT_FAST_MODE keyword=%s url=%s price=%s", keyword, url, price)
        return _serp_price_result(url=url, price=price, evidence=evidence, confidence=0.78)
    if serp_data and crawl_mode == "fast":
        logger.info(
            "SERP_SAMPLE_VERIFY keyword=%s url=%s verify_ratio=%.3f",
            keyword,
            url,
            verify_ratio,
        )

    metadata = {"warning": ""}
    try:
        # ① HTTP first — fast, no browser overhead
        logger.info("Extracting price (HTTP). url=%s", url)
        price = await extract_price_http(
            url, timeout_s=http_timeout_s, keyword=keyword, metadata=metadata
        )
        if price:
            logger.info(
                "EXTRACT_STAGE_OK stage=http url=%s price=%s elapsed_s=%.2f",
                url,
                price,
                time.perf_counter() - started_at,
            )
            return _mark_product_page_result(
                set_price_evidence(
                    CrawlResult(
                        url=url, price=price, status=STATUS_OK, warning=metadata.get("warning", "")
                    ),
                    evidence="http_product_page",
                    confidence=0.9,
                ),
                serp_data=serp_data,
                domain_repo=domain_repo,
            )

        if not allow_browser_fallback:
            logger.info(
                "EXTRACT_STAGE_STOP stage=http url=%s "
                "reason=no_price_browser_fallback_disabled elapsed_s=%.2f",
                url,
                time.perf_counter() - started_at,
            )
            fallback = CrawlResult(
                url=url,
                price=PRICE_NOT_FOUND,
                status=STATUS_NOT_FOUND,
                warning=metadata.get("warning", ""),
            )
            return _serp_fallback_or_result(
                fallback,
                serp_data=serp_data,
                url=url,
                keyword=keyword,
                crawl_mode=crawl_mode,
            )

        # ② DomainPage session — reuses existing tab (no new tab)
        if session is not None:
            logger.info("EXTRACT_STAGE_START stage=session url=%s", url)
            price = await session.extract_price(url, keyword=keyword, metadata=metadata)
            if price:
                logger.info(
                    "EXTRACT_STAGE_OK stage=session url=%s price=%s elapsed_s=%.2f",
                    url,
                    price,
                    time.perf_counter() - started_at,
                )
                return _mark_product_page_result(
                    set_price_evidence(
                        CrawlResult(
                            url=url,
                            price=price,
                            status=STATUS_OK,
                            warning=metadata.get("warning", ""),
                        ),
                        evidence="browser_session_product_page",
                        confidence=0.85,
                    ),
                    serp_data=serp_data,
                    domain_repo=domain_repo,
                )
            logger.info("EXTRACT_STAGE_MISS stage=session url=%s", url)

        # ③ CloakBrowser single-shot — opens new tab
        if cloak.available:
            logger.info("EXTRACT_STAGE_START stage=cloak url=%s", url)
            price = await cloak.extract_price(
                url, timeout_s=http_timeout_s, keyword=keyword, metadata=metadata
            )
            if price:
                logger.info(
                    "EXTRACT_STAGE_OK stage=cloak url=%s price=%s elapsed_s=%.2f",
                    url,
                    price,
                    time.perf_counter() - started_at,
                )
                return _mark_product_page_result(
                    set_price_evidence(
                        CrawlResult(
                            url=url,
                            price=price,
                            status=STATUS_OK,
                            warning=metadata.get("warning", ""),
                        ),
                        evidence="cloak_product_page",
                        confidence=0.8,
                    ),
                    serp_data=serp_data,
                    domain_repo=domain_repo,
                )
            logger.info("EXTRACT_STAGE_MISS stage=cloak url=%s", url)

        # ④ Playwright fallback — last resort
        logger.info("EXTRACT_STAGE_START stage=playwright url=%s", url)

        async def extract_task(page):
            return await extract_price(
                page, url, timeout_s=http_timeout_s, keyword=keyword, metadata=metadata
            )

        price = await browser.with_page(
            extract_task,
            trace_name=_trace_name("extract", url),
        )

        if price == PRICE_BLOCKED:
            import random

            wait = 2 + random.random() * 2
            logger.info("Blocked, retrying in %.1fs. url=%s", wait, url)
            await asyncio.sleep(wait)
            price = await browser.with_page(
                extract_task,
                trace_name=_trace_name("retry", url),
            )

        blocked = price in (PRICE_BLOCKED,)
        status = STATUS_BLOCKED if blocked else STATUS_OK
        logger.info(
            "EXTRACT_STAGE_DONE stage=playwright url=%s price=%s status=%s elapsed_s=%.2f",
            url,
            price,
            status,
            time.perf_counter() - started_at,
        )
        result = set_price_evidence(
            CrawlResult(
                url=url,
                price=price,
                status=status,
                warning=metadata.get("warning", ""),
            ),
            evidence="playwright_product_page" if status == STATUS_OK else "playwright_failed",
            confidence=0.75 if status == STATUS_OK else 0.0,
        )
        if _is_displayable_result(result):
            return _mark_product_page_result(
                result,
                serp_data=serp_data,
                domain_repo=domain_repo,
            )
        return _serp_fallback_or_result(
            result,
            serp_data=serp_data,
            url=url,
            keyword=keyword,
            crawl_mode=crawl_mode,
        )

    except Exception as exc:
        logger.exception(
            "EXTRACT_ERROR url=%s elapsed_s=%.2f",
            url,
            time.perf_counter() - started_at,
        )
        fallback = CrawlResult(
            url=url,
            price=PRICE_ERROR,
            status=STATUS_ERROR,
            error=str(exc),
        )
        return _serp_fallback_or_result(
            fallback,
            serp_data=serp_data,
            url=url,
            keyword=keyword,
            crawl_mode=crawl_mode,
        )


# ------------------------------------------------------------------
# Quality gate — validate CrawlResult before accepting it
# ------------------------------------------------------------------


def _serp_price_result(
    *,
    url: str,
    price: str,
    evidence: str,
    confidence: float,
) -> CrawlResult:
    numeric_price = parse_price_value(price)
    return CrawlResult(
        url=url,
        price=price,
        status=STATUS_OK,
        evidence=evidence,
        confidence=confidence,
        warning="Giá từ Google, chưa xác minh trực tiếp",
        source="google_serp",
        verified=False,
        extracted_at=_completed_at(),
        serp_price=numeric_price,
    )


def _serp_fallback_or_result(
    fallback: CrawlResult,
    *,
    serp_data: tuple[str, str] | None,
    url: str,
    keyword: str,
    crawl_mode: str,
) -> CrawlResult:
    if fallback.price in (PRICE_CONTACT, PRICE_DISCONTINUED):
        logger.info(
            "SERP_FALLBACK_SKIPPED_STATUS_ONLY keyword=%s url=%s price=%s mode=%s",
            keyword,
            url,
            fallback.price,
            crawl_mode,
        )
        return fallback
    if serp_data and crawl_mode in {"balanced", "fast"}:
        price, evidence = serp_data
        logger.info(
            "SERP_ACCEPT_FALLBACK keyword=%s url=%s price=%s fallback_status=%s mode=%s",
            keyword,
            url,
            price,
            fallback.status,
            crawl_mode,
        )
        return _serp_price_result(url=url, price=price, evidence=evidence, confidence=0.68)
    return fallback


def _should_verify_serp_price(*, keyword: str, url: str, verify_ratio: float) -> bool:
    if verify_ratio <= 0:
        return False
    if verify_ratio >= 1:
        return True
    raw = f"{keyword}\n{_url_identity_key(url)}".encode("utf-8", errors="ignore")
    bucket = int.from_bytes(hashlib.sha256(raw).digest()[:4], "big") / 0xFFFFFFFF
    return bucket < verify_ratio


def _mark_product_page_result(
    result: CrawlResult,
    *,
    serp_data: tuple[str, str] | None,
    domain_repo: DomainKnowledgeRepository | None = None,
) -> CrawlResult:
    result.source = "product_page"
    result.verified = True
    result.extracted_at = result.extracted_at or _completed_at()
    result.verified_at = result.verified_at or result.extracted_at
    result.product_page_price = parse_price_value(result.price)

    if serp_data:
        serp_price, _evidence = serp_data
        result.serp_price = parse_price_value(serp_price)
        if result.product_page_price and result.serp_price:
            delta = abs(result.product_page_price - result.serp_price) / result.serp_price * 100
            result.price_delta_percent = round(delta, 2)
            if delta > 7:
                warning = f"Giá Google lệch {delta:.1f}% so với trang sản phẩm"
                result.warning = f"{result.warning}; {warning}" if result.warning else warning
                logger.info(
                    "SERP_VERIFY_MISMATCH url=%s serp_price=%s page_price=%s delta=%.2f",
                    result.url,
                    result.serp_price,
                    result.product_page_price,
                    delta,
                )
            else:
                logger.info(
                    "SERP_VERIFY_MATCH url=%s serp_price=%s page_price=%s delta=%.2f",
                    result.url,
                    result.serp_price,
                    result.product_page_price,
                    delta,
                )
            if domain_repo is not None:
                _record_serp_verification(domain_repo, result)
    return result


def _record_serp_verification(
    domain_repo: DomainKnowledgeRepository,
    result: CrawlResult,
) -> None:
    domain = result_domain(result)
    if not domain or domain == "unknown" or result.price_delta_percent is None:
        return
    try:
        if result.price_delta_percent <= 7:
            domain_repo.record_serp_match(domain)
        else:
            domain_repo.record_serp_fail(domain)
    except Exception:
        logger.debug("Failed to record SERP verification for domain=%s", domain, exc_info=True)


def _is_displayable_result(
    result: CrawlResult,
    *,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
) -> bool:
    """Return True if the CrawlResult is valid/displayable (includes contact info).

    A result is rejected when:
    - Status is blocked or error.
    - Price is missing or indicates a block/error.
    - Price is a number below the credible threshold.
    """
    return is_displayable_result(result, result_filter_mode=result_filter_mode)
    if result.status in (STATUS_BLOCKED, STATUS_ERROR):
        return False
    if not result.price:
        return False
    if result.price in (PRICE_NOT_FOUND, PRICE_BLOCKED, PRICE_ERROR):
        return False
    # "Liên hệ" is a valid state for out-of-stock or contact-to-buy items
    from price_crawler.core.constants import PRICE_CONTACT

    if result.price == PRICE_CONTACT:
        return True
    price_text = str(result.price).strip().lower()
    if any(token in price_text for token in ("call", "contact", "liên hệ", "lien he")):
        return True
    try:
        return parse_price_value(result.price) is not None
    except (ValueError, TypeError):
        # Non-numeric price string — treat as valid (e.g. "2.990.000₫")
        digits = re.sub(r"\D", "", price_text)
        return bool(digits) and int(digits) >= MIN_CREDIBLE_PRICE


def _has_numeric_price(result: CrawlResult) -> bool:
    return has_numeric_price(result)
    """Return True if the result has a valid numeric price (not Contact/Call/Liên hệ)."""
    if result.status in (STATUS_BLOCKED, STATUS_ERROR):
        return False
    if not result.price:
        return False
    if result.price in (PRICE_NOT_FOUND, PRICE_BLOCKED, PRICE_ERROR, PRICE_CONTACT):
        return False
    price_text = str(result.price).strip().lower()
    if any(token in price_text for token in ("call", "contact", "liên hệ", "lien he")):
        return False
    try:
        return parse_price_value(result.price) is not None
    except (ValueError, TypeError):
        digits = re.sub(r"\D", "", price_text)
        return bool(digits) and int(digits) >= MIN_CREDIBLE_PRICE


async def _try_candidates(
    urls: list[str],
    *,
    keyword: str,
    session: DomainPage | None,
    browser: BrowserManager,
    cloak: CloakExtractor,
    progress: ProgressCallback | None,
    min_valid: int = 1,
    allow_browser_fallback: bool = True,
    http_timeout_s: float | None = None,
    candidate_timeout_s: float | None = None,
    crawl_mode: str = "balanced",
    verify_ratio: float = 0.1,
    domain_repo: DomainKnowledgeRepository | None = None,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
) -> list[CrawlResult]:
    """Try candidate URLs one-by-one until *min_valid* good results are found.

    Unlike the old "first URL wins" approach, this function:
    1. Iterates through *ranked* candidates (best first).
    2. Extracts price from each.
    3. Checks if the result is displayable via ``_is_displayable_result()``.
    4. Logs the exact reason for skipping invalid candidates.
    5. Stops when enough valid results are collected.
    """
    valid: list[CrawlResult] = []
    invalid: list[CrawlResult] = []

    seen_candidate_urls: set[str] = set()
    for idx, url in enumerate(urls, start=1):
        url_key = _url_identity_key(url)
        if url_key and url_key in seen_candidate_urls:
            logger.info("CANDIDATE_SKIP_DUPLICATE url=%s key=%s", url, url_key)
            continue
        if url_key:
            seen_candidate_urls.add(url_key)
        _emit(progress, f"    Candidate {idx}/{len(urls)}: {url}")
        try:
            result = await asyncio.wait_for(
                _extract_product_price(
                    url,
                    session,
                    browser,
                    cloak,
                    allow_browser_fallback=allow_browser_fallback,
                    http_timeout_s=http_timeout_s,
                    keyword=keyword,
                    crawl_mode=crawl_mode,
                    verify_ratio=verify_ratio,
                    domain_repo=domain_repo,
                ),
                timeout=candidate_timeout_s,
            )
        except TimeoutError:
            logger.info(
                "CANDIDATE_TIMEOUT idx=%d total=%d url=%s timeout_s=%s",
                idx,
                len(urls),
                url,
                candidate_timeout_s,
            )
            result = CrawlResult(
                url=url,
                price=PRICE_ERROR,
                status=STATUS_ERROR,
                error="candidate_timeout",
            )

        if _is_displayable_result(result, result_filter_mode=result_filter_mode):
            valid.append(result)
            numeric_count = sum(1 for r in valid if _has_numeric_price(r))
            logger.info(
                "CANDIDATE_ACCEPT valid=%d (numeric=%d/%d) url=%s price=%s status=%s",
                len(valid),
                numeric_count,
                min_valid,
                url,
                result.price,
                result.status,
            )
            if numeric_count >= min_valid:
                break
        else:
            invalid.append(result)
            logger.info(
                "CANDIDATE_REJECT url=%s status=%s price=%s reason=%s error=%s",
                url,
                result.status,
                result.price,
                _rejection_reason(result),
                result.error or "",
            )

    if valid:
        return valid
    # If no candidate validated, return the best invalid result (for reporting)
    return invalid[:1] if invalid else []


async def _try_candidates_parallel(
    urls: list[str],
    *,
    keyword: str,
    session: DomainPage | None,
    browser: BrowserManager,
    cloak: CloakExtractor,
    progress: ProgressCallback | None,
    min_valid: int = 1,
    candidate_concurrency: int = 1,
    allow_browser_fallback: bool = True,
    http_timeout_s: float | None = None,
    candidate_timeout_s: float | None = None,
    crawl_mode: str = "balanced",
    verify_ratio: float = 0.1,
    domain_repo: DomainKnowledgeRepository | None = None,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
) -> list[CrawlResult]:
    """Try candidate URLs concurrently with a small cap.

    Open-search mode needs up to 5 prices per keyword. Running every detail page
    strictly one-by-one makes large keyword lists impractical, while a small
    concurrency cap still avoids opening an unbounded number of tabs.
    """
    if candidate_concurrency <= 1 or len(urls) <= 1:
        return await _try_candidates(
            urls,
            keyword=keyword,
            session=session,
            browser=browser,
            cloak=cloak,
            progress=progress,
            min_valid=min_valid,
            allow_browser_fallback=allow_browser_fallback,
            http_timeout_s=http_timeout_s,
            candidate_timeout_s=candidate_timeout_s,
            crawl_mode=crawl_mode,
            verify_ratio=verify_ratio,
            domain_repo=domain_repo,
            result_filter_mode=result_filter_mode,
        )

    semaphore = asyncio.Semaphore(candidate_concurrency)

    async def extract_one(idx: int, url: str) -> tuple[int, CrawlResult]:
        async with semaphore:
            _emit(progress, f"    Candidate {idx}/{len(urls)}: {url}")
            try:
                result = await asyncio.wait_for(
                    _extract_product_price(
                        url,
                        session,
                        browser,
                        cloak,
                        allow_browser_fallback=allow_browser_fallback,
                        http_timeout_s=http_timeout_s,
                        keyword=keyword,
                        crawl_mode=crawl_mode,
                        verify_ratio=verify_ratio,
                        domain_repo=domain_repo,
                    ),
                    timeout=candidate_timeout_s,
                )
            except TimeoutError:
                logger.info(
                    "CANDIDATE_TIMEOUT idx=%d total=%d url=%s timeout_s=%s",
                    idx,
                    len(urls),
                    url,
                    candidate_timeout_s,
                )
                result = CrawlResult(
                    url=url,
                    price=PRICE_ERROR,
                    status=STATUS_ERROR,
                    error="candidate_timeout",
                )
            return idx, result

    unique_urls: list[str] = []
    seen_candidate_urls: set[str] = set()
    for url in urls:
        url_key = _url_identity_key(url)
        if url_key and url_key in seen_candidate_urls:
            logger.info("CANDIDATE_SKIP_DUPLICATE url=%s key=%s", url, url_key)
            continue
        if url_key:
            seen_candidate_urls.add(url_key)
        unique_urls.append(url)

    tasks = [
        asyncio.create_task(extract_one(idx, url)) for idx, url in enumerate(unique_urls, start=1)
    ]
    valid: list[tuple[int, CrawlResult]] = []
    invalid: list[tuple[int, CrawlResult]] = []

    try:
        for completed in asyncio.as_completed(tasks):
            idx, result = await completed
            if _is_displayable_result(result, result_filter_mode=result_filter_mode):
                valid.append((idx, result))
                numeric_count = sum(1 for _, r in valid if _has_numeric_price(r))
                logger.info(
                    "CANDIDATE_ACCEPT valid=%d (numeric=%d/%d) url=%s price=%s status=%s",
                    len(valid),
                    numeric_count,
                    min_valid,
                    result.url,
                    result.price,
                    result.status,
                )
                if numeric_count >= min_valid:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    break
            else:
                invalid.append((idx, result))
                logger.info(
                    "CANDIDATE_REJECT url=%s status=%s price=%s reason=%s error=%s",
                    result.url,
                    result.status,
                    result.price,
                    _rejection_reason(result),
                    result.error or "",
                )
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()

    if valid:
        completed = [*valid, *invalid]
        return [result for _, result in sorted(completed, key=lambda item: item[0])]
    return [result for _, result in sorted(invalid, key=lambda item: item[0])][:1]


async def _search_domain_with_listing_fallback(
    *,
    chain: ProviderChain,
    keyword: str,
    domain: str,
    session: DomainPage | None,
    browser: BrowserManager,
    cloak: CloakExtractor,
    progress: ProgressCallback | None,
    min_valid: int,
    candidate_limit: int = DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
    candidate_timeout_s: float | None = DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
) -> list[CrawlResult]:
    """Search one domain, then parse provider category/listing URLs if needed.

    Short model codes often appear in a category page body but not in the
    category URL. Strict product-URL ranking can therefore miss real products.
    This helper keeps the strict product-page quality gate first, then tries
    provider URLs as listing pages and lets the listing parser validate cards
    by keyword/title/price.
    """
    valid: list[CrawlResult] = []
    invalid_fillers: list[CrawlResult] = []
    seen_urls: set[str] = set()

    provider_candidate_limit = max(candidate_limit, min_valid * 2)
    async for provider_name, urls in chain.iter_search(
        keyword,
        domain=domain,
        limit=provider_candidate_limit,
        on_status=progress,
    ):
        logger.info(
            "DOMAIN_SEARCH_PROVIDER provider=%s keyword=%s domain=%s raw_count=%d raw_urls=%s",
            provider_name,
            keyword,
            domain,
            len(urls),
            urls,
        )

        ranked = _rank_candidate_urls(keyword, urls)
        if ranked:
            numeric_count = sum(1 for r in valid if _has_numeric_price(r))
            provider_results = await _try_candidates(
                ranked[:candidate_limit],
                keyword=keyword,
                session=session,
                browser=browser,
                cloak=cloak,
                progress=progress,
                min_valid=max(1, min_valid - numeric_count),
                candidate_timeout_s=candidate_timeout_s,
                result_filter_mode=result_filter_mode,
            )
            provider_valid = [
                r
                for r in provider_results
                if _is_displayable_result(r, result_filter_mode=result_filter_mode)
            ]
            provider_invalid = [
                r
                for r in provider_results
                if not _is_displayable_result(r, result_filter_mode=result_filter_mode)
            ]
            for result in provider_valid:
                result_key = _url_identity_key(result.url)
                if result_key not in seen_urls:
                    seen_urls.add(result_key)
                    valid.append(result)
            numeric_count = sum(1 for r in valid if _has_numeric_price(r))
            if numeric_count >= min_valid:
                return valid
            for result in provider_invalid:
                result_key = _url_identity_key(result.url)
                if result.url and result_key not in seen_urls:
                    seen_urls.add(result_key)
                    invalid_fillers.append(_as_visible_failure(result))

        listing_candidates = _rank_listing_candidate_urls(keyword, urls, domain)
        logger.info(
            "DOMAIN_LISTING_FALLBACK provider=%s keyword=%s domain=%s count=%d urls=%s",
            provider_name,
            keyword,
            domain,
            len(listing_candidates),
            listing_candidates,
        )
        for listing_url in listing_candidates[: min(5, candidate_limit)]:
            listing_key = _url_identity_key(listing_url)
            if listing_key in seen_urls:
                continue
            seen_urls.add(listing_key)
            _emit(progress, f"    Thử đọc listing liên quan: {listing_url}")
            html = await _fetch_listing_html(listing_url, session, cloak)
            if not html:
                logger.info(
                    "DOMAIN_LISTING_FETCH_FAIL keyword=%s domain=%s url=%s",
                    keyword,
                    domain,
                    listing_url,
                )
                continue
            numeric_count = sum(1 for r in valid if _has_numeric_price(r))
            listing_results = await _extract_results_from_listing(
                keyword=keyword,
                listing_url=listing_url,
                html=html,
                limit=max(1, min_valid - numeric_count),
                session=session,
                browser=browser,
                cloak=cloak,
                result_filter_mode=result_filter_mode,
                progress=progress,
            )
            if listing_results:
                valid.extend(listing_results)
                logger.info(
                    "DOMAIN_LISTING_ACCEPT keyword=%s domain=%s url=%s count=%d",
                    keyword,
                    domain,
                    listing_url,
                    len(listing_results),
                )
                numeric_count = sum(1 for r in valid if _has_numeric_price(r))
                if numeric_count >= min_valid:
                    return valid

    numeric_count = sum(1 for r in valid if _has_numeric_price(r))
    if numeric_count >= min_valid:
        return valid
    needed = max(0, min_valid - numeric_count)
    if result_filter_mode == RESULT_FILTER_PRICED_ONLY:
        return valid
    return [*valid, *invalid_fillers[:needed]]


async def _search_with_quality_gate(
    *,
    chain: ProviderChain,
    keyword: str,
    domain: str | None,
    session: DomainPage | None,
    browser: BrowserManager,
    cloak: CloakExtractor,
    progress: ProgressCallback | None,
    min_valid: int,
    candidate_concurrency: int = 1,
    allow_browser_fallback: bool = True,
    http_timeout_s: float | None = None,
    candidate_limit: int = DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
    candidate_timeout_s: float | None = DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
    exclude_urls: set[str] | None = None,
    crawl_mode: str = "balanced",
    verify_ratio: float = 0.1,
    domain_repo: DomainKnowledgeRepository | None = None,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
) -> list[CrawlResult]:
    """Search providers sequentially and stop only after validated prices."""
    valid: list[CrawlResult] = []
    invalid_fillers: list[CrawlResult] = []
    seen_urls: set[str] = {_url_identity_key(url) for url in exclude_urls or set()}
    provider_candidate_limit = max(candidate_limit, min_valid * 2)

    async for provider_name, urls in chain.iter_search(
        keyword,
        domain=domain,
        limit=provider_candidate_limit,
        on_status=progress,
    ):
        logger.info(
            "SEARCH_PROVIDER_RESULT provider=%s keyword=%s domain=%s raw_count=%d raw_urls=%s",
            provider_name,
            keyword,
            domain or "",
            len(urls),
            urls,
        )
        ranked = _rank_candidate_urls(keyword, urls)
        logger.info(
            "SEARCH_PROVIDER_RANKED provider=%s keyword=%s domain=%s "
            "ranked_count=%d ranked_urls=%s",
            provider_name,
            keyword,
            domain or "",
            len(ranked),
            ranked,
        )
        if not ranked:
            logger.info(
                "Provider %s returned no URL matching keyword=%s after filtering",
                provider_name,
                keyword,
            )
            continue
        provider_valid_count = 0
        provider_attempted = 0
        ranked_candidates = [
            url for url in ranked if _url_identity_key(url) not in seen_urls
        ][:provider_candidate_limit]
        if not ranked_candidates:
            logger.info(
                "Provider %s has no unseen URL candidates for keyword=%s",
                provider_name,
                keyword,
            )
            continue
        numeric_count = sum(1 for r in valid if _has_numeric_price(r))
        while ranked_candidates and numeric_count < min_valid:
            remaining_needed = max(1, min_valid - numeric_count)
            batch = ranked_candidates[:remaining_needed]
            ranked_candidates = ranked_candidates[remaining_needed:]
            provider_attempted += len(batch)
            logger.info(
                "SEARCH_PROVIDER_BATCH provider=%s keyword=%s domain=%s "
                "batch_size=%d remaining_needed=%d attempted=%d/%d",
                provider_name,
                keyword,
                domain or "",
                len(batch),
                remaining_needed,
                provider_attempted,
                min(provider_candidate_limit, len(ranked)),
            )
            provider_results = await _try_candidates_parallel(
                batch,
                keyword=keyword,
                session=session,
                browser=browser,
                cloak=cloak,
                progress=progress,
                min_valid=remaining_needed,
                candidate_concurrency=candidate_concurrency,
                allow_browser_fallback=allow_browser_fallback,
                http_timeout_s=http_timeout_s,
                candidate_timeout_s=candidate_timeout_s,
                crawl_mode=crawl_mode,
                verify_ratio=verify_ratio,
                domain_repo=domain_repo,
                result_filter_mode=result_filter_mode,
            )

            provider_valid = [
                r
                for r in provider_results
                if _is_displayable_result(r, result_filter_mode=result_filter_mode)
            ]
            provider_invalid = [
                r
                for r in provider_results
                if not _is_displayable_result(r, result_filter_mode=result_filter_mode)
            ]
            if provider_valid:
                provider_valid_count += len(provider_valid)
                for result in provider_valid:
                    result_key = _url_identity_key(result.url)
                    if result_key not in seen_urls:
                        seen_urls.add(result_key)
                        valid.append(result)
                numeric_count = sum(1 for r in valid if _has_numeric_price(r))
                if numeric_count >= min_valid:
                    logger.info(
                        "Provider fallback satisfied by %s. valid=%d (numeric=%d/%d) attempted=%d",
                        provider_name,
                        len(valid),
                        numeric_count,
                        min_valid,
                        provider_attempted,
                    )
                    return valid
            for result in provider_invalid:
                result_key = _url_identity_key(result.url)
                if result.url and result_key not in seen_urls:
                    seen_urls.add(result_key)
                    invalid_fillers.append(_as_visible_failure(result))
                    _emit(
                        progress,
                        f"    Bỏ giá: {result.url} ({_rejection_reason(result)})",
                    )
            if not provider_valid and not ranked_candidates:
                logger.info(
                    "Provider %s returned no validated prices for keyword=%s",
                    provider_name,
                    keyword,
                )
            numeric_count = sum(1 for r in valid if _has_numeric_price(r))
        numeric_count = sum(1 for r in valid if _has_numeric_price(r))
        if provider_valid_count and numeric_count < min_valid:
            logger.info(
                "Provider %s exhausted candidates for keyword=%s with valid=%d (numeric=%d/%d)",
                provider_name,
                keyword,
                len(valid),
                numeric_count,
                min_valid,
            )

    numeric_count = sum(1 for r in valid if _has_numeric_price(r))
    if numeric_count >= min_valid:
        return valid

    needed = max(0, min_valid - numeric_count)
    if result_filter_mode == RESULT_FILTER_PRICED_ONLY:
        if needed:
            _emit(
                progress,
                f"    Chỉ lấy được {numeric_count}/{min_valid} trang có giá; "
                "đã bỏ qua trang Liên hệ hoặc Ngừng kinh doanh.",
            )
        return valid
    if needed:
        fill_count = min(needed, len(invalid_fillers))
        _emit(
            progress,
            f"    Chỉ lấy được {len(valid)} ({numeric_count} số)"
            f" /{min_valid} giá hợp lệ; điền thêm {fill_count}"
            " URL liên quan bị thiếu giá.",
        )
    return [*valid, *invalid_fillers[:needed]]


def _rejection_reason(result: CrawlResult) -> str:
    return rejection_reason(result)
    """Human-readable reason why a CrawlResult was rejected."""
    if result.status == STATUS_BLOCKED:
        return "blocked"
    if result.status == STATUS_ERROR:
        return f"error: {result.error or 'unknown'}"
    if result.price in (PRICE_NOT_FOUND, PRICE_BLOCKED, PRICE_ERROR):
        return f"bad_price: {result.price}"
    from price_crawler.core.constants import PRICE_CONTACT

    if result.price == PRICE_CONTACT:
        return "contact_only"
    try:
        if int(result.price) < MIN_CREDIBLE_PRICE:
            return f"below_threshold: {result.price}"
    except (ValueError, TypeError):
        pass
    return "unknown"


def _as_visible_failure(result: CrawlResult) -> CrawlResult:
    return as_visible_failure(result)
    """Keep a relevant URL visible when price extraction failed."""
    if result.status == STATUS_BLOCKED:
        price = PRICE_BLOCKED
    elif result.status == STATUS_ERROR:
        price = PRICE_ERROR
    else:
        price = PRICE_NOT_FOUND
    return CrawlResult(
        url=result.url,
        price=price,
        status=result.status,
        error=result.error,
        evidence=result.evidence,
        confidence=0.0,
        warning=result.warning,
    )


# ------------------------------------------------------------------
# Open-search outlier detection + replacement
# ------------------------------------------------------------------


def _detect_outlier_results(
    results: list[CrawlResult],
    *,
    outlier_low_ratio: float = 0.55,
    outlier_high_ratio: float = 1.75,
) -> list[CrawlResult]:
    """Return results whose price deviates significantly from the peer median.

    Uses the same thresholds as ``annotate_price_outliers`` but returns
    the actual outlier CrawlResult objects instead of just annotating.
    """
    from price_crawler.core.price_quality import parse_price_value

    priced: list[tuple[CrawlResult, int]] = []
    for result in results:
        if result.status != STATUS_OK:
            continue
        value = parse_price_value(result.price)
        if value is not None:
            priced.append((result, value))

    # Need at least 3 valid prices to compute a meaningful median.
    if len(priced) < 3:
        return []

    from statistics import median as _median

    peer_median = int(_median(value for _, value in priced))
    if peer_median <= 0:
        return []

    low_cutoff = int(peer_median * outlier_low_ratio)
    high_cutoff = int(peer_median * outlier_high_ratio)

    outliers: list[CrawlResult] = []
    for result, value in priced:
        if value < low_cutoff or value > high_cutoff:
            outliers.append(result)
            logger.info(
                "OUTLIER_DETECTED price=%s median=%s url=%s",
                value,
                peer_median,
                result.url,
            )
    return outliers


def _peer_price_window(
    results: list[CrawlResult],
    *,
    outlier_low_ratio: float,
    outlier_high_ratio: float,
) -> tuple[int, int, int] | None:
    values: list[int] = []
    for result in results:
        if result.status != STATUS_OK:
            continue
        value = parse_price_value(result.price)
        if value is not None:
            values.append(value)

    if len(values) < 3:
        return None

    from statistics import median as _median

    peer_median = int(_median(values))
    if peer_median <= 0:
        return None
    return (
        peer_median,
        int(peer_median * outlier_low_ratio),
        int(peer_median * outlier_high_ratio),
    )


def _fails_peer_median_guard(
    result: CrawlResult,
    peer_window: tuple[int, int, int] | None,
) -> tuple[bool, int | None]:
    if peer_window is None:
        return False, None
    value = parse_price_value(result.price)
    if value is None:
        return False, None
    peer_median, low_cutoff, high_cutoff = peer_window
    return value < low_cutoff or value > high_cutoff, peer_median


async def _replace_open_search_outliers(
    *,
    keyword: str,
    kw_results: list[CrawlResult],
    chain: ProviderChain,
    browser: BrowserManager,
    cloak: CloakExtractor,
    domain_repo: DomainKnowledgeRepository | None,
    progress: ProgressCallback | None,
    candidate_concurrency: int,
    open_search_candidate_limit: int,
    candidate_extraction_timeout_s: float,
    open_search_http_timeout_s: float,
    outlier_low_ratio: float,
    outlier_high_ratio: float,
    crawl_mode: str,
    verify_ratio: float,
    result_filter_mode: str,
) -> list[CrawlResult]:
    rejected_outlier_keys: set[str] = set()
    max_rounds = 2
    max_replacement_attempts = max(2, open_search_candidate_limit)

    for _round in range(1, max_rounds + 1):
        outliers = _detect_outlier_results(
            kw_results,
            outlier_low_ratio=outlier_low_ratio,
            outlier_high_ratio=outlier_high_ratio,
        )
        if not outliers:
            break

        current_outlier_keys = {_url_identity_key(r.url) for r in outliers if r.url}
        rejected_outlier_keys.update(current_outlier_keys)
        outlier_urls = {r.url for r in outliers}
        kept = [
            r
            for r in kw_results
            if not r.url or _url_identity_key(r.url) not in current_outlier_keys
        ]
        need = len(outliers)

        _emit(
            progress,
            f"    Phát hiện {need} giá bất thường (round {_round}), tìm thay thế...",
        )
        logger.info(
            "OUTLIER_REPLACE_START keyword=%s round=%d outlier_count=%d outlier_urls=%s",
            keyword,
            _round,
            need,
            list(outlier_urls),
        )

        new_valid: list[CrawlResult] = []
        attempts = 0
        while len(new_valid) < need and attempts < max_replacement_attempts:
            attempts += 1
            already_seen = {
                _url_identity_key(r.url)
                for r in [*kw_results, *new_valid]
                if r.url
            }
            already_seen.update(rejected_outlier_keys)
            before_rejected_count = len(rejected_outlier_keys)

            replacements = await _search_with_quality_gate(
                chain=chain,
                keyword=keyword,
                domain=None,
                session=None,
                browser=browser,
                cloak=cloak,
                progress=progress,
                min_valid=need - len(new_valid),
                candidate_concurrency=max(1, candidate_concurrency),
                allow_browser_fallback=True,
                http_timeout_s=open_search_http_timeout_s,
                candidate_limit=open_search_candidate_limit,
                candidate_timeout_s=candidate_extraction_timeout_s,
                exclude_urls=already_seen,
                crawl_mode=crawl_mode,
                verify_ratio=verify_ratio,
                domain_repo=domain_repo,
                result_filter_mode=result_filter_mode,
            )
            if not replacements:
                break

            accepted_this_attempt = 0
            peer_window = _peer_price_window(
                [*kept, *new_valid],
                outlier_low_ratio=outlier_low_ratio,
                outlier_high_ratio=outlier_high_ratio,
            )
            for replacement in replacements:
                replacement_key = _url_identity_key(replacement.url)
                if not replacement_key or replacement_key in already_seen:
                    continue
                if not _is_displayable_result(
                    replacement,
                    result_filter_mode=result_filter_mode,
                ):
                    continue

                is_outlier, peer_median = _fails_peer_median_guard(
                    replacement,
                    peer_window,
                )
                if is_outlier:
                    rejected_outlier_keys.add(replacement_key)
                    logger.info(
                        "OUTLIER_REPLACE_REJECT_PEER_GUARD "
                        "keyword=%s round=%d price=%s median=%s url=%s",
                        keyword,
                        _round,
                        replacement.price,
                        peer_median,
                        replacement.url,
                    )
                    continue

                new_valid.append(replacement)
                accepted_this_attempt += 1
                if len(new_valid) >= need:
                    break

            if accepted_this_attempt == 0 and len(rejected_outlier_keys) == before_rejected_count:
                break

        logger.info(
            "OUTLIER_REPLACE_DONE keyword=%s round=%d replacements_found=%d rejected_keys=%d",
            keyword,
            _round,
            len(new_valid),
            len(rejected_outlier_keys),
        )

        kw_results = kept + new_valid
        if not new_valid:
            _emit(
                progress,
                "    Không tìm được giá thay thế; "
                f"loại {need} giá bất thường khỏi Summary.",
            )
            logger.info(
                "OUTLIER_REPLACE_MISSING keyword=%s round=%d dropped=%d",
                keyword,
                _round,
                need,
            )
            break

    return kw_results


# ------------------------------------------------------------------
# Open-search mode  (no domain list — with quality gate)
# ------------------------------------------------------------------


async def _crawl_open_search(
    *,
    keywords: list[str],
    chain: ProviderChain,
    site_search: SiteSearchProvider,
    browser: BrowserManager,
    cloak: CloakExtractor,
    writer: ExcelWriter | None = None,
    result_store: CrawlResultStore | None = None,
    run_id: int | None = None,
    domain_repo: DomainKnowledgeRepository | None = None,
    progress: ProgressCallback | None = None,
    should_stop: StopCallback | None = None,
    on_keyword_result: KeywordResultCallback | None = None,
    candidate_concurrency: int = 1,
    open_search_candidate_limit: int = DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
    open_search_target_results: int = DEFAULT_OPEN_SEARCH_TARGET_RESULTS,
    candidate_extraction_timeout_s: float = DEFAULT_CANDIDATE_EXTRACTION_TIMEOUT_S,
    open_search_http_timeout_s: float = DEFAULT_OPEN_SEARCH_HTTP_TIMEOUT_S,
    outlier_low_ratio: float = 0.55,
    outlier_high_ratio: float = 1.75,
    open_search_keyword_concurrency: str | int = DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
    crawl_mode: str = "balanced",
    verify_ratio: float = 0.1,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
    persistent_profile: bool = False,
) -> list[KeywordResult]:
    """Fallback: keyword-first open search when no domains specified."""
    keyword_concurrency = resolve_open_search_keyword_concurrency(
        len(keywords),
        open_search_keyword_concurrency,
        has_domains=False,
        persistent_profile=persistent_profile,
    )
    if keyword_concurrency > 1:
        return await _crawl_open_search_parallel(
            keywords=keywords,
            chain=chain,
            browser=browser,
            cloak=cloak,
            writer=writer,
            result_store=result_store,
            run_id=run_id,
            domain_repo=domain_repo,
            progress=progress,
            should_stop=should_stop,
            on_keyword_result=on_keyword_result,
            keyword_concurrency=keyword_concurrency,
            candidate_concurrency=max(1, candidate_concurrency),
            open_search_candidate_limit=open_search_candidate_limit,
            open_search_target_results=open_search_target_results,
            candidate_extraction_timeout_s=candidate_extraction_timeout_s,
            open_search_http_timeout_s=open_search_http_timeout_s,
            outlier_low_ratio=outlier_low_ratio,
            outlier_high_ratio=outlier_high_ratio,
            crawl_mode=crawl_mode,
            verify_ratio=verify_ratio,
            result_filter_mode=result_filter_mode,
        )
    logger.info(
        "OPEN_SEARCH_SCHEDULER keywords=%d keyword_concurrency=1 "
        "candidate_concurrency_per_keyword=%d",
        len(keywords),
        max(1, candidate_concurrency),
    )
    _emit(
        progress,
        f"Open search scheduler: {len(keywords)} keyword, 1 keyword song song.",
    )
    results: list[KeywordResult] = []
    for index, keyword in enumerate(keywords, start=1):
        if should_stop and should_stop():
            _emit(progress, "Stopped by user request.")
            break

        _emit(progress, f"Processing {index}/{len(keywords)}: {keyword}")
        started_at = time.perf_counter()
        kw_results = await _search_with_quality_gate(
            chain=chain,
            keyword=keyword,
            domain=None,
            session=None,
            browser=browser,
            cloak=cloak,
            progress=progress,
            min_valid=open_search_target_results,
            candidate_concurrency=max(1, candidate_concurrency),
            allow_browser_fallback=True,
            http_timeout_s=open_search_http_timeout_s,
            candidate_limit=open_search_candidate_limit,
            candidate_timeout_s=candidate_extraction_timeout_s,
            crawl_mode=crawl_mode,
            verify_ratio=verify_ratio,
            result_filter_mode=result_filter_mode,
        )

        # Outlier replacement (max 2 rounds).
        kw_results = await _replace_open_search_outliers(
            keyword=keyword,
            kw_results=kw_results,
            chain=chain,
            browser=browser,
            cloak=cloak,
            domain_repo=domain_repo,
            progress=progress,
            candidate_concurrency=max(1, candidate_concurrency),
            open_search_candidate_limit=open_search_candidate_limit,
            candidate_extraction_timeout_s=candidate_extraction_timeout_s,
            open_search_http_timeout_s=open_search_http_timeout_s,
            outlier_low_ratio=outlier_low_ratio,
            outlier_high_ratio=outlier_high_ratio,
            crawl_mode=crawl_mode,
            verify_ratio=verify_ratio,
            result_filter_mode=result_filter_mode,
        )
        elapsed = time.perf_counter() - started_at
        kw_results = annotate_price_outliers(
            keyword,
            kw_results,
            outlier_low_ratio=outlier_low_ratio,
            outlier_high_ratio=outlier_high_ratio,
        )
        kr = KeywordResult(
            keyword=keyword,
            results=kw_results,
            elapsed_seconds=elapsed,
            completed_at=_completed_at(),
        )
        if writer is not None:
            writer.append_keyword_result(index, kr)
        if result_store is not None and run_id is not None:
            result_store.save_keyword_result(
                run_id=run_id,
                row_index=index,
                result=kr,
            )
        results.append(kr)
        if on_keyword_result:
            on_keyword_result(index, kr)
        _emit(progress, f"Wrote Excel row for: {keyword} ({elapsed:.1f}s)")

    return results


def _open_search_keyword_concurrency(keyword_count: int) -> int:
    """Pick keyword-level parallelism from input size.

    Small open-search batches can overlap provider waits. Larger batches stay
    sequential to avoid looking like a high-rate bot and to keep memory stable.
    """
    if keyword_count <= 1:
        return 1
    if keyword_count <= 20:
        return min(keyword_count, 3)
    if keyword_count <= 30:
        return min(keyword_count, 4)
    return 1


def resolve_open_search_keyword_concurrency(
    keyword_count: int,
    setting: str | int | None,
    *,
    has_domains: bool,
    persistent_profile: bool,
) -> int:
    if has_domains or persistent_profile:
        return 1
    raw = DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY if setting is None else str(setting).strip()
    if raw.lower() == DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY or not raw:
        return _open_search_keyword_concurrency(keyword_count)
    try:
        parsed = int(raw)
    except ValueError:
        return _open_search_keyword_concurrency(keyword_count)
    return max(1, min(4, parsed))


async def _crawl_open_search_parallel(
    *,
    keywords: list[str],
    chain: ProviderChain,
    browser: BrowserManager,
    cloak: CloakExtractor,
    writer: ExcelWriter | None,
    result_store: CrawlResultStore | None,
    run_id: int | None,
    domain_repo: DomainKnowledgeRepository | None,
    progress: ProgressCallback | None,
    should_stop: StopCallback | None,
    on_keyword_result: KeywordResultCallback | None,
    keyword_concurrency: int,
    candidate_concurrency: int,
    open_search_candidate_limit: int,
    open_search_target_results: int,
    candidate_extraction_timeout_s: float,
    open_search_http_timeout_s: float,
    outlier_low_ratio: float,
    outlier_high_ratio: float,
    crawl_mode: str,
    verify_ratio: float,
    result_filter_mode: str,
) -> list[KeywordResult]:
    per_keyword_candidate_concurrency = max(1, candidate_concurrency // keyword_concurrency)
    logger.info(
        "OPEN_SEARCH_SCHEDULER keywords=%d keyword_concurrency=%d "
        "candidate_concurrency_per_keyword=%d raw_candidate_concurrency=%d",
        len(keywords),
        keyword_concurrency,
        per_keyword_candidate_concurrency,
        candidate_concurrency,
    )
    _emit(
        progress,
        "Open search scheduler: "
        f"{len(keywords)} keyword, {keyword_concurrency} keyword song song, "
        f"{per_keyword_candidate_concurrency} candidate/keyword.",
    )

    queue: asyncio.Queue[tuple[int, str]] = asyncio.Queue()
    for index, keyword in enumerate(keywords, start=1):
        queue.put_nowait((index, keyword))

    results_by_index: dict[int, KeywordResult] = {}

    async def finish_keyword(index: int, result: KeywordResult) -> None:
        if writer is not None:
            writer.append_keyword_result(index, result)
        if result_store is not None and run_id is not None:
            result_store.save_keyword_result(
                run_id=run_id,
                row_index=index,
                result=result,
            )
            ok_count = sum(1 for item in result.results if item.status == STATUS_OK)
            _add_run_event(
                result_store,
                run_id,
                "KEYWORD_COMPLETED",
                f"Hoàn tất {result.keyword}: tìm được {ok_count} kết quả có giá.",
            )
        results_by_index[index] = result
        if on_keyword_result:
            on_keyword_result(index, result)

    async def worker(worker_id: int) -> None:
        while not queue.empty():
            if should_stop and should_stop():
                _emit(progress, "Stopped by user request.")
                return
            index, keyword = await queue.get()
            try:
                logger.info(
                    "OPEN_SEARCH_KEYWORD_WORKER worker=%d index=%d keyword=%s",
                    worker_id,
                    index,
                    keyword,
                )
                result = await _crawl_one_open_search_keyword(
                    index=index,
                    total=len(keywords),
                    keyword=keyword,
                    chain=chain,
                    browser=browser,
                    cloak=cloak,
                    domain_repo=domain_repo,
                    progress=progress,
                    candidate_concurrency=per_keyword_candidate_concurrency,
                    open_search_candidate_limit=open_search_candidate_limit,
                    open_search_target_results=open_search_target_results,
                    candidate_extraction_timeout_s=candidate_extraction_timeout_s,
                    open_search_http_timeout_s=open_search_http_timeout_s,
                    outlier_low_ratio=outlier_low_ratio,
                    outlier_high_ratio=outlier_high_ratio,
                    crawl_mode=crawl_mode,
                    verify_ratio=verify_ratio,
                    result_filter_mode=result_filter_mode,
                )
                await finish_keyword(index, result)
            finally:
                queue.task_done()

    workers = [
        asyncio.create_task(worker(worker_id)) for worker_id in range(1, keyword_concurrency + 1)
    ]
    await asyncio.gather(*workers)
    return [results_by_index[index] for index in sorted(results_by_index)]


async def _crawl_one_open_search_keyword(
    *,
    index: int,
    total: int,
    keyword: str,
    chain: ProviderChain,
    browser: BrowserManager,
    cloak: CloakExtractor,
    domain_repo: DomainKnowledgeRepository | None,
    progress: ProgressCallback | None,
    candidate_concurrency: int,
    open_search_candidate_limit: int,
    open_search_target_results: int,
    candidate_extraction_timeout_s: float,
    open_search_http_timeout_s: float,
    outlier_low_ratio: float,
    outlier_high_ratio: float,
    crawl_mode: str = "balanced",
    verify_ratio: float = 0.1,
    result_filter_mode: str = RESULT_FILTER_TOP_PAGES,
) -> KeywordResult:
    _emit(progress, f"Processing {index}/{total}: {keyword}")
    started_at = time.perf_counter()
    kw_results = await _search_with_quality_gate(
        chain=chain,
        keyword=keyword,
        domain=None,
        session=None,
        browser=browser,
        cloak=cloak,
        progress=progress,
        min_valid=open_search_target_results,
        candidate_concurrency=max(1, candidate_concurrency),
        allow_browser_fallback=True,
        http_timeout_s=open_search_http_timeout_s,
        candidate_limit=open_search_candidate_limit,
        candidate_timeout_s=candidate_extraction_timeout_s,
        crawl_mode=crawl_mode,
        verify_ratio=verify_ratio,
        domain_repo=domain_repo,
        result_filter_mode=result_filter_mode,
    )

    kw_results = await _replace_open_search_outliers(
        keyword=keyword,
        kw_results=kw_results,
        chain=chain,
        browser=browser,
        cloak=cloak,
        domain_repo=domain_repo,
        progress=progress,
        candidate_concurrency=max(1, candidate_concurrency),
        open_search_candidate_limit=open_search_candidate_limit,
        candidate_extraction_timeout_s=candidate_extraction_timeout_s,
        open_search_http_timeout_s=open_search_http_timeout_s,
        outlier_low_ratio=outlier_low_ratio,
        outlier_high_ratio=outlier_high_ratio,
        crawl_mode=crawl_mode,
        verify_ratio=verify_ratio,
        result_filter_mode=result_filter_mode,
    )
    elapsed = time.perf_counter() - started_at
    kw_results = annotate_price_outliers(
        keyword,
        kw_results,
        outlier_low_ratio=outlier_low_ratio,
        outlier_high_ratio=outlier_high_ratio,
    )
    result = KeywordResult(
        keyword=keyword,
        results=kw_results,
        elapsed_seconds=elapsed,
        completed_at=_completed_at(),
    )
    _emit(progress, f"Wrote Excel row for: {keyword} ({elapsed:.1f}s)")
    return result


def _emit(progress: ProgressCallback | None, message: str) -> None:
    if progress:
        progress(message)


def _add_run_event(
    result_store: object,
    run_id: int,
    event_type: str,
    message: str,
    *,
    level: str = "info",
) -> None:
    add_event = getattr(result_store, "add_run_event", None)
    if add_event is None:
        return
    add_event(run_id, event_type, message, level=level)


def _completed_at() -> str:
    return datetime.now().strftime("%d/%m/%Y %H:%M:%S")

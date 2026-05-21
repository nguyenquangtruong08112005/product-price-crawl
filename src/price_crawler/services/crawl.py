from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata
from collections.abc import Callable
from datetime import datetime
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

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

    return [r for r in results if _is_displayable_result(r)]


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
    
    # Check SerpPriceRegistry first
    serp_data = SerpPriceRegistry.get(url)
    if serp_data:
        price, evidence = serp_data
        logger.info("EXTRACT_SERP_CACHE_HIT url=%s price=%s", url, price)
        return CrawlResult(
            url=url,
            price=price,
            status=STATUS_OK,
            evidence=evidence,
            confidence=0.85,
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
            return set_price_evidence(
                CrawlResult(
                    url=url, price=price, status=STATUS_OK, warning=metadata.get("warning", "")
                ),
                evidence="http_product_page",
                confidence=0.9,
            )

        if not allow_browser_fallback:
            logger.info(
                "EXTRACT_STAGE_STOP stage=http url=%s "
                "reason=no_price_browser_fallback_disabled elapsed_s=%.2f",
                url,
                time.perf_counter() - started_at,
            )
            return CrawlResult(
                url=url,
                price=PRICE_NOT_FOUND,
                status=STATUS_NOT_FOUND,
                warning=metadata.get("warning", ""),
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
                return set_price_evidence(
                    CrawlResult(
                        url=url, price=price, status=STATUS_OK, warning=metadata.get("warning", "")
                    ),
                    evidence="browser_session_product_page",
                    confidence=0.85,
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
                return set_price_evidence(
                    CrawlResult(
                        url=url, price=price, status=STATUS_OK, warning=metadata.get("warning", "")
                    ),
                    evidence="cloak_product_page",
                    confidence=0.8,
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
        return set_price_evidence(
            CrawlResult(url=url, price=price, status=status, warning=metadata.get("warning", "")),
            evidence="playwright_product_page",
            confidence=0.75 if status == STATUS_OK else 0.0,
        )

    except Exception as exc:
        logger.exception(
            "EXTRACT_ERROR url=%s elapsed_s=%.2f",
            url,
            time.perf_counter() - started_at,
        )
        return CrawlResult(
            url=url,
            price=PRICE_ERROR,
            status=STATUS_ERROR,
            error=str(exc),
        )


# ------------------------------------------------------------------
# Quality gate — validate CrawlResult before accepting it
# ------------------------------------------------------------------


def _is_displayable_result(result: CrawlResult) -> bool:
    """Return True if the CrawlResult is valid/displayable (includes contact info).

    A result is rejected when:
    - Status is blocked or error.
    - Price is missing or indicates a block/error.
    - Price is a number below the credible threshold.
    """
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


_TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "dclid",
    "gbraid",
    "wbraid",
    "mc_cid",
    "mc_eid",
    "msclkid",
    "srsltid",
}


def _url_identity_key(url: str | None) -> str:
    """Return a stable key for product URL de-duplication.

    Search engines often return the same product URL twice, with one result
    carrying tracking query parameters such as ``srsltid`` or ``utm_*``.
    Keep meaningful query parameters, but ignore known tracking noise.
    """
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return url.strip()

    query_pairs = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        key_lower = key.lower()
        if key_lower.startswith("utm_") or key_lower in _TRACKING_QUERY_KEYS:
            continue
        query_pairs.append((key, value))

    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or parsed.path
    query = urlencode(sorted(query_pairs), doseq=True)
    return urlunparse((scheme, netloc, path, "", query, ""))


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

        if _is_displayable_result(result):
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
            if _is_displayable_result(result):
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

    async for provider_name, urls in chain.iter_search(
        keyword,
        domain=domain,
        limit=candidate_limit,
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
            )
            provider_valid = [r for r in provider_results if _is_displayable_result(r)]
            provider_invalid = [r for r in provider_results if not _is_displayable_result(r)]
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
) -> list[CrawlResult]:
    """Search providers sequentially and stop only after validated prices."""
    valid: list[CrawlResult] = []
    invalid_fillers: list[CrawlResult] = []
    seen_urls: set[str] = {_url_identity_key(url) for url in exclude_urls or set()}

    async for provider_name, urls in chain.iter_search(
        keyword,
        domain=domain,
        limit=candidate_limit,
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
        ranked_candidates = [url for url in ranked if _url_identity_key(url) not in seen_urls][
            :candidate_limit
        ]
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
                min(candidate_limit, len(ranked)),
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
            )

            provider_valid = [r for r in provider_results if _is_displayable_result(r)]
            provider_invalid = [r for r in provider_results if not _is_displayable_result(r)]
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
    if needed:
        _emit(
            progress,
            f"    Chỉ lấy được {len(valid)} ({numeric_count} số) /{min_valid} giá hợp lệ; "
            f"điền thêm {min(needed, len(invalid_fillers))} URL liên quan bị thiếu giá.",
        )
    return [*valid, *invalid_fillers[:needed]]


def _rejection_reason(result: CrawlResult) -> str:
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
        )

        # ── Outlier replacement (max 2 rounds) ──────────────────
        _MAX_OUTLIER_ROUNDS = 2
        for _round in range(1, _MAX_OUTLIER_ROUNDS + 1):
            outliers = _detect_outlier_results(
                kw_results,
                outlier_low_ratio=outlier_low_ratio,
                outlier_high_ratio=outlier_high_ratio,
            )
            if not outliers:
                break

            outlier_urls = {r.url for r in outliers}
            already_seen = {_url_identity_key(r.url) for r in kw_results if r.url}
            kept = [r for r in kw_results if r.url not in outlier_urls]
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

            replacements = await _search_with_quality_gate(
                chain=chain,
                keyword=keyword,
                domain=None,
                session=None,
                browser=browser,
                cloak=cloak,
                progress=progress,
                min_valid=need,
                candidate_concurrency=max(1, candidate_concurrency),
                allow_browser_fallback=True,
                http_timeout_s=open_search_http_timeout_s,
                candidate_limit=open_search_candidate_limit,
                candidate_timeout_s=candidate_extraction_timeout_s,
                exclude_urls=already_seen,
            )

            new_valid = [
                r
                for r in replacements
                if _is_displayable_result(r) and _url_identity_key(r.url) not in already_seen
            ]
            logger.info(
                "OUTLIER_REPLACE_DONE keyword=%s round=%d replacements_found=%d",
                keyword,
                _round,
                len(new_valid),
            )

            kw_results = kept + new_valid
            if not new_valid:
                _emit(
                    progress,
                    f"    Không tìm được giá thay thế; loại {need} giá bất thường khỏi Summary.",
                )
                logger.info(
                    "OUTLIER_REPLACE_MISSING keyword=%s round=%d dropped=%d",
                    keyword,
                    _round,
                    need,
                )
                break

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
                    progress=progress,
                    candidate_concurrency=per_keyword_candidate_concurrency,
                    open_search_candidate_limit=open_search_candidate_limit,
                    open_search_target_results=open_search_target_results,
                    candidate_extraction_timeout_s=candidate_extraction_timeout_s,
                    open_search_http_timeout_s=open_search_http_timeout_s,
                    outlier_low_ratio=outlier_low_ratio,
                    outlier_high_ratio=outlier_high_ratio,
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
    progress: ProgressCallback | None,
    candidate_concurrency: int,
    open_search_candidate_limit: int,
    open_search_target_results: int,
    candidate_extraction_timeout_s: float,
    open_search_http_timeout_s: float,
    outlier_low_ratio: float,
    outlier_high_ratio: float,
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
    )

    _MAX_OUTLIER_ROUNDS = 2
    for _round in range(1, _MAX_OUTLIER_ROUNDS + 1):
        outliers = _detect_outlier_results(
            kw_results,
            outlier_low_ratio=outlier_low_ratio,
            outlier_high_ratio=outlier_high_ratio,
        )
        if not outliers:
            break

        outlier_urls = {r.url for r in outliers}
        already_seen = {_url_identity_key(r.url) for r in kw_results if r.url}
        kept = [r for r in kw_results if r.url not in outlier_urls]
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

        replacements = await _search_with_quality_gate(
            chain=chain,
            keyword=keyword,
            domain=None,
            session=None,
            browser=browser,
            cloak=cloak,
            progress=progress,
            min_valid=need,
            candidate_concurrency=max(1, candidate_concurrency),
            allow_browser_fallback=True,
            http_timeout_s=open_search_http_timeout_s,
            candidate_limit=open_search_candidate_limit,
            candidate_timeout_s=candidate_extraction_timeout_s,
            exclude_urls=already_seen,
        )

        new_valid = [
            r
            for r in replacements
            if _is_displayable_result(r) and _url_identity_key(r.url) not in already_seen
        ]
        logger.info(
            "OUTLIER_REPLACE_DONE keyword=%s round=%d replacements_found=%d",
            keyword,
            _round,
            len(new_valid),
        )

        kw_results = kept + new_valid
        if not new_valid:
            _emit(
                progress,
                f"    Không tìm được giá thay thế; loại {need} giá bất thường khỏi Summary.",
            )
            logger.info(
                "OUTLIER_REPLACE_MISSING keyword=%s round=%d dropped=%d",
                keyword,
                _round,
                need,
            )
            break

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


# ------------------------------------------------------------------
# URL scoring / filtering helpers
# ------------------------------------------------------------------


def remove_accents(text: str) -> str:
    """Remove Vietnamese accents and convert to lowercase."""
    decomposed = unicodedata.normalize("NFD", text)
    ascii_text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    ascii_text = ascii_text.replace("\u0111", "d").replace("\u0110", "D")
    return ascii_text.lower()


def _rank_candidate_urls(keyword: str, urls: list[str]) -> list[str]:
    """Rank candidate URLs by product-likelihood, best first.

    Filters out junk/accessory URLs and scores the rest by keyword
    presence in the path slug.  Returns a *sorted* list (best → worst).
    """
    clean_urls = _filter_google_urls(keyword, urls)
    if not clean_urls:
        return []

    keyword_norm = remove_accents(keyword)
    kw_tokens = [t for t in keyword_norm.split() if t]
    scored: list[tuple[int, str]] = []

    for url in clean_urls:
        try:
            path = unquote(urlparse(url).path).lower()
            path_norm = remove_accents(path)
        except Exception:
            scored.append((0, url))
            continue

        score = 0
        # If all keyword tokens are in the path, give a base score
        if all(token in path_norm for token in kw_tokens):
            score += 50
            slug = path.rstrip("/").rsplit("/", 1)[-1] if "/" in path else path
            # Prefer shorter, more specific slugs
            score += max(0, 30 - len(slug))

        scored.append((score, url))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [url for _, url in scored]


def _rank_listing_candidate_urls(keyword: str, urls: list[str], domain: str) -> list[str]:
    """Return provider URLs worth parsing as category/listing pages."""
    from price_crawler.extractors.listing import _ACCESSORY_PATHS

    norm_domain = domain.lower().removeprefix("www.")
    kw_lower = keyword.lower().strip()
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()

    for url in urls:
        if url in seen:
            continue
        seen.add(url)
        try:
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower().removeprefix("www.")
            path = unquote(parsed.path).lower()
            searchable_url = unquote(f"{host}{parsed.path}?{parsed.query}").lower()
        except Exception:
            logger.info("LISTING_FILTER_SKIP url=%s reason=parse_error keyword=%s", url, keyword)
            continue

        if host != norm_domain and not host.endswith(f".{norm_domain}"):
            logger.info(
                "LISTING_FILTER_SKIP url=%s reason=domain_mismatch keyword=%s",
                url,
                keyword,
            )
            continue
        if _ACCESSORY_PATHS.search(path):
            logger.info("LISTING_FILTER_SKIP url=%s reason=accessory keyword=%s", url, keyword)
            continue
        if _JUNK_PATH_PATTERNS.search(path):
            logger.info("LISTING_FILTER_SKIP url=%s reason=junk_path keyword=%s", url, keyword)
            continue

        score = 0
        if kw_lower and kw_lower in searchable_url:
            score += 40
        if any(token in path for token in ("may-in", "printer", "laser", "brother", "canon")):
            score += 20
        if parsed.query:
            score += 5
        scored.append((score, url))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [url for _, url in scored]


_JUNK_PATH_PATTERNS = re.compile(
    r"/(blog|cong-nghe|tin-tuc|news|review|danh-gia|tu-van|huong-dan"
    r"|c/|category|danh-muc|tags?|tu-khoa"
    r"|tim-kiem|search|may-in\?page="
    r"|gioi-thieu|about|lien-he|contact"
    r"|chinh-sach|policy|dieu-khoan"
    r"|faq|ho-tro|support|tuyen-dung|recruitment)",
    re.IGNORECASE,
)


def _filter_google_urls(keyword: str, urls: list[str]) -> list[str]:
    """Filter out junk URLs from Google results."""
    from price_crawler.extractors.listing import _ACCESSORY_PATHS

    filtered: list[str] = []

    keyword_norm = remove_accents(keyword)
    kw_tokens = [t for t in keyword_norm.split() if t]

    for url in urls:
        try:
            parsed = urlparse(url)
            path = unquote(parsed.path).lower()
            searchable_url = unquote(f"{parsed.hostname or ''}{parsed.path}?{parsed.query}").lower()
            searchable_url_norm = remove_accents(searchable_url)
        except Exception:
            logger.info("SEARCH_FILTER_SKIP url=%s reason=parse_error keyword=%s", url, keyword)
            continue

        if _JUNK_PATH_PATTERNS.search(path):
            logger.info("SEARCH_FILTER_SKIP url=%s reason=junk_path keyword=%s", url, keyword)
            continue

        # Skip accessories (ink, toner, drum, etc.)
        if _ACCESSORY_PATHS.search(path):
            logger.info("SEARCH_FILTER_SKIP url=%s reason=accessory keyword=%s", url, keyword)
            continue

        # Check keyword presence and prevent model mismatch (e.g., m211d vs m211dw)
        if kw_tokens:
            has_all_tokens = True
            is_mismatch = False

            for token in kw_tokens:
                if token not in searchable_url_norm:
                    has_all_tokens = False
                    break

                # Strict model variant check: If a token contains numbers (like m211d),
                # it should NOT be immediately followed by another letter/digit in the URL
                # otherwise it's a different variant (like m211dw).
                if any(c.isdigit() for c in token):
                    # Find all occurrences of token in searchable_url_norm
                    start = 0
                    token_mismatched_everywhere = True
                    while True:
                        idx = searchable_url_norm.find(token, start)
                        if idx == -1:
                            break

                        next_char_idx = idx + len(token)
                        if next_char_idx < len(searchable_url_norm):
                            next_char = searchable_url_norm[next_char_idx]
                            # If followed by a-z or 0-9, it's a variant mismatch (e.g. m211d + w)
                            if next_char.isalnum():
                                start = next_char_idx
                                continue  # this occurrence is a mismatch, try to find another

                        # If we reach here, we found at least one occurrence that is NOT a mismatch
                        token_mismatched_everywhere = False
                        break

                    if token_mismatched_everywhere:
                        is_mismatch = True
                        break

            if not has_all_tokens:
                logger.info(
                    "SEARCH_FILTER_SKIP url=%s reason=keyword_not_in_url keyword=%s",
                    url,
                    keyword,
                )
                continue

            if is_mismatch:
                logger.info(
                    "SEARCH_FILTER_SKIP url=%s reason=model_variant_mismatch keyword=%s",
                    url,
                    keyword,
                )
                continue

        logger.info("SEARCH_FILTER_KEEP url=%s keyword=%s", url, keyword)
        filtered.append(url)

    logger.info(
        "Google URL filter: %d/%d passed for '%s'",
        len(filtered),
        len(urls),
        keyword,
    )
    return filtered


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

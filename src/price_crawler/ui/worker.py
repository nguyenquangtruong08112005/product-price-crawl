from __future__ import annotations

import asyncio
import logging
import multiprocessing as mp
import queue

from price_crawler.core.config import (
    DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
    DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
    DEFAULT_OPEN_SEARCH_TARGET_RESULTS,
    DEFAULT_OUTLIER_HIGH_RATIO,
    DEFAULT_OUTLIER_LOW_RATIO,
    load_config,
)
from price_crawler.core.input_parser import parse_keywords
from price_crawler.core.license import load_license_state
from price_crawler.core.logging_config import setup_logging
from price_crawler.core.models import KeywordResult
from price_crawler.core.paths import configure_playwright_browser_path
from price_crawler.output.results_store import CrawlResultStore
from price_crawler.services.crawl import run_crawl_job
from price_crawler.ui.helpers import (
    DEFAULT_CRAWL_SPEED,
    MAX_TABLE_RESULT_COUNT,
    WORKER_EVENT_DONE,
    WORKER_EVENT_ERROR,
    WORKER_EVENT_LOG,
    WORKER_EVENT_RESULT,
    _crawl_mode_setting_from_label,
    _result_filter_mode_setting_from_label,
    _settings_float,
    _settings_int,
    _speed_preset,
)

logger = logging.getLogger(__name__)


def _safe_put_worker_event(
    event_queue: mp.Queue,
    event_type: str,
    payload: object,
    *,
    timeout: float = 0.1,
) -> None:
    try:
        event_queue.put((event_type, payload), timeout=timeout)
    except queue.Full:
        if event_type != WORKER_EVENT_LOG:
            event_queue.put((event_type, payload))


def _crawl_worker_process(
    keywords: str,
    domains: str,
    output_path: str,
    event_queue: mp.Queue,
    stop_event: mp.Event,
) -> None:
    """Run the crawler outside Tk's process so heavy work cannot freeze UI."""
    try:
        setup_logging()
        configure_playwright_browser_path()
        logger.info("Starting crawl worker process. output_path=%s", output_path)
        license_state = load_license_state()
        keyword_count = len(parse_keywords(keywords))
        if not license_state.can_run_keywords(keyword_count):
            _safe_put_worker_event(
                event_queue,
                WORKER_EVENT_ERROR,
                license_state.keyword_limit_message(keyword_count),
                timeout=1.0,
            )
            _safe_put_worker_event(event_queue, WORKER_EVENT_DONE, None, timeout=1.0)
            return

        # Load user settings from DB before building config
        saved_settings: dict[str, str] = {}
        try:
            store_tmp = CrawlResultStore()
            saved_settings = store_tmp.load_all_settings()
            store_tmp.close()
        except Exception:
            logger.debug("Could not load saved settings from DB")

        speed = _speed_preset(saved_settings)
        config = load_config(
            concurrency=int(speed["concurrency"]),
            open_search_candidate_limit=_settings_int(
                saved_settings,
                "open_search_candidate_limit",
                DEFAULT_OPEN_SEARCH_CANDIDATE_LIMIT,
                minimum=1,
                maximum=50,
            ),
            open_search_target_results=_settings_int(
                saved_settings,
                "open_search_target_results",
                DEFAULT_OPEN_SEARCH_TARGET_RESULTS,
                minimum=1,
                maximum=MAX_TABLE_RESULT_COUNT,
            ),
            candidate_extraction_timeout_s=float(speed["candidate_extraction_timeout_s"]),
            open_search_http_timeout_s=float(speed["open_search_http_timeout_s"]),
            outlier_low_ratio=_settings_float(
                saved_settings,
                "outlier_low_ratio",
                DEFAULT_OUTLIER_LOW_RATIO,
                minimum=0.1,
            ),
            outlier_high_ratio=_settings_float(
                saved_settings,
                "outlier_high_ratio",
                DEFAULT_OUTLIER_HIGH_RATIO,
                minimum=1.01,
            ),
            open_search_keyword_concurrency=saved_settings.get(
                "open_search_keyword_concurrency",
                DEFAULT_OPEN_SEARCH_KEYWORD_CONCURRENCY,
            ),
            crawl_mode=_crawl_mode_setting_from_label(
                saved_settings.get("crawl_mode", "balanced")
            ),
            result_filter_mode=_result_filter_mode_setting_from_label(
                saved_settings.get("result_filter_mode", "top_pages")
            ),
        )

        def progress(message: str) -> None:
            _safe_put_worker_event(event_queue, WORKER_EVENT_LOG, message)

        def on_keyword_result(index: int, result: KeywordResult) -> None:
            _safe_put_worker_event(
                event_queue,
                WORKER_EVENT_RESULT,
                (index, result),
                timeout=1.0,
            )

        progress(
            f"Cấu hình: concurrency={config.concurrency}, "
            f"speed={saved_settings.get('crawl_speed', DEFAULT_CRAWL_SPEED)}, "
            f"headless={config.headless}, "
            f"browser_channel={config.browser_channel or 'default'}, "
            f"target_results={config.open_search_target_results}, "
            f"candidate_limit={config.open_search_candidate_limit}, "
            f"candidate_timeout={config.candidate_extraction_timeout_s}s, "
            f"http_timeout={config.open_search_http_timeout_s}s, "
            f"outlier_low={config.outlier_low_ratio}, "
            f"outlier_high={config.outlier_high_ratio}, "
            f"crawl_mode={config.crawl_mode}, "
            f"result_filter_mode={config.result_filter_mode}, "
            f"keyword_concurrency={config.open_search_keyword_concurrency}"
        )
        asyncio.run(
            run_crawl_job(
                raw_keywords=keywords,
                raw_domains=domains,
                output_path=output_path,
                config=config,
                progress=progress,
                should_stop=stop_event.is_set,
                on_keyword_result=on_keyword_result,
            )
        )
        progress("Hoàn tất. Kết quả đã lưu vào DB nội bộ; bấm Xuất ra Excel khi cần file.")
        _safe_put_worker_event(event_queue, WORKER_EVENT_DONE, None, timeout=1.0)
    except Exception as exc:
        logger.exception("Crawl worker process failed")
        _safe_put_worker_event(event_queue, WORKER_EVENT_ERROR, str(exc), timeout=1.0)
        _safe_put_worker_event(event_queue, WORKER_EVENT_DONE, None, timeout=1.0)

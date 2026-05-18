from price_crawler.core.models import CrawlResult, KeywordResult
from price_crawler.output.results_store import CrawlResultStore


def test_results_store_loads_latest_run(tmp_path):
    store = CrawlResultStore(tmp_path / "results.sqlite3")
    try:
        old_run = store.create_run(total_keywords=1)
        store.save_keyword_result(
            run_id=old_run,
            row_index=1,
            result=KeywordResult(
                keyword="old",
                completed_at="16/05/2026 10:00:00",
                results=[CrawlResult(url="https://old.test/p", price="1000000", status="ok")],
            ),
        )
        store.finish_run(old_run)

        latest_run = store.create_run(total_keywords=1)
        store.save_keyword_result(
            run_id=latest_run,
            row_index=1,
            result=KeywordResult(
                keyword="246dw",
                completed_at="17/05/2026 10:00:00",
                results=[
                    CrawlResult(
                        url="https://shop.test/246dw",
                        price="7899000",
                        status="ok",
                        evidence="http_product_page",
                        confidence=0.9,
                        warning="",
                    )
                ],
            ),
        )
        store.finish_run(latest_run)

        rows = store.load_latest_run()
    finally:
        store.close()

    assert len(rows) == 1
    index, result = rows[0]
    assert index == 1
    assert result.keyword == "246dw"
    assert result.completed_at == "17/05/2026 10:00:00"
    assert result.results[0].url == "https://shop.test/246dw"
    assert result.results[0].price == "7899000"
    assert result.results[0].evidence == "http_product_page"
    assert result.results[0].confidence == 0.9

from price_crawler.core.models import CrawlResult, KeywordResult
from price_crawler.output.results_store import CrawlResultStore, ResultQuery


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


def test_results_store_lists_loads_and_soft_deletes_runs(tmp_path):
    store = CrawlResultStore(tmp_path / "results.sqlite3")
    try:
        old_run = store.create_run(total_keywords=1, name="old")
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

        new_run = store.create_run(
            total_keywords=2,
            name="morning batch",
            mode="open_search",
            domain_count=0,
            config_json='{"target": 5}',
        )
        store.save_keyword_result(
            run_id=new_run,
            row_index=1,
            result=KeywordResult(
                keyword="246dw",
                completed_at="17/05/2026 10:00:00",
                results=[CrawlResult(url="https://shop.test/246dw", price="7899000", status="ok")],
            ),
        )
        store.finish_run(new_run)

        runs = store.list_runs()
        assert [run.id for run in runs] == [new_run, old_run]
        assert runs[0].name == "morning batch"
        assert runs[0].completed_keywords == 1
        assert runs[0].total_keywords == 2
        assert runs[0].mode == "open_search"

        loaded = store.load_run(old_run)
        assert loaded[0][1].keyword == "old"

        store.rename_run(old_run, "renamed")
        assert store.get_run_summary(old_run).name == "renamed"

        store.set_run_export_path(new_run, "C:/Exports/prices.xlsx")
        assert store.get_run_summary(new_run).export_path == "C:/Exports/prices.xlsx"

        store.soft_delete_run(new_run)
        assert [run.id for run in store.list_runs()] == [old_run]
        assert [run.id for run in store.list_runs(include_deleted=True)] == [new_run, old_run]
        assert store.load_latest_run()[0][1].keyword == "old"
    finally:
        store.close()


def test_results_store_migrates_existing_v1_database(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    import sqlite3

    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE crawl_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            completed_at TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'running',
            total_keywords INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE keyword_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            row_index INTEGER NOT NULL,
            keyword TEXT NOT NULL,
            completed_at TEXT NOT NULL DEFAULT '',
            elapsed_seconds REAL,
            results_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL,
            UNIQUE(run_id, row_index)
        );
        CREATE TABLE app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        INSERT INTO crawl_runs(started_at, completed_at, status, total_keywords)
        VALUES ('2026-05-17 10:00:00', '2026-05-17 10:01:00', 'completed', 1);
        INSERT INTO keyword_results(run_id, row_index, keyword, results_json, updated_at)
        VALUES (1, 1, 'legacy', '[]', '2026-05-17 10:01:00');
        """
    )
    conn.commit()
    conn.close()

    store = CrawlResultStore(path)
    try:
        run = store.list_runs()[0]
        assert run.id == 1
        assert run.completed_keywords == 1
        assert run.name == ""
        assert store.load_run(1)[0][1].keyword == "legacy"
    finally:
        store.close()


def test_results_store_queries_filter_sort_and_paginate(tmp_path):
    store = CrawlResultStore(tmp_path / "results.sqlite3")
    try:
        run_id = store.create_run(total_keywords=4)
        rows = [
            (
                1,
                KeywordResult(
                    keyword="canon 246dw",
                    results=[
                        CrawlResult(
                            url="https://hacom.vn/may-in-canon-lbp-246dw",
                            price="7899000",
                            status="ok",
                        )
                    ],
                ),
            ),
            (
                2,
                KeywordResult(
                    keyword="brother 7640dw",
                    results=[
                        CrawlResult(
                            url="https://shop.test/brother-7640dw",
                            price="250000",
                            status="ok",
                            warning="outlier_low",
                        )
                    ],
                ),
            ),
            (
                3,
                KeywordResult(
                    keyword="manual row",
                    results=[
                        CrawlResult(
                            url="https://manual.local/item",
                            price="6200000",
                            status="ok",
                            evidence="manual_ui_edit",
                            warning="manual_edit",
                        )
                    ],
                ),
            ),
            (
                4,
                KeywordResult(
                    keyword="missing",
                    results=[
                        CrawlResult(
                            url="https://blocked.test/item",
                            price="Không có sản phẩm",
                            status="not_found",
                        )
                    ],
                ),
            ),
        ]
        for index, result in rows:
            store.save_keyword_result(run_id=run_id, row_index=index, result=result)

        assert store.query_run_results(run_id, ResultQuery(search="hacom")).total == 1
        assert store.query_run_results(run_id, ResultQuery(domain="shop.test")).rows[0][0] == 2
        assert store.query_run_results(run_id, ResultQuery(warning_only=True)).total == 2
        assert store.query_run_results(run_id, ResultQuery(manual_only=True)).rows[0][0] == 3
        assert store.query_run_results(run_id, ResultQuery(status="not_found")).rows[0][0] == 4

        by_keyword = store.query_run_results(
            run_id,
            ResultQuery(sort_key="keyword", sort_desc=True),
        )
        assert [result.keyword for _index, result in by_keyword.rows][:2] == [
            "missing",
            "manual row",
        ]

        by_price = store.query_run_results(run_id, ResultQuery(sort_key="price1"))
        assert [index for index, _result in by_price.rows[:3]] == [2, 3, 1]

        page = store.query_run_results(
            run_id,
            ResultQuery(sort_key="row_index", limit=2, offset=2),
        )
        assert page.total == 4
        assert [index for index, _result in page.rows] == [3, 4]
    finally:
        store.close()


def test_results_store_persists_manual_edit_primary_and_soft_delete(tmp_path):
    path = tmp_path / "results.sqlite3"
    store = CrawlResultStore(path)
    try:
        run_id = store.create_run(total_keywords=1)
        result = KeywordResult(
            keyword="7640dw",
            results=[
                CrawlResult(
                    url="https://shop.test/old-primary",
                    price="6200000",
                    status="ok",
                ),
                CrawlResult(
                    url="https://shop.test/user-choice",
                    price="5750000",
                    status="ok",
                    evidence="text",
                    confidence=0.8,
                ),
                CrawlResult(
                    url="https://shop.test/delete-me",
                    price="250000",
                    status="ok",
                    warning="outlier_low",
                ),
            ],
        )
        store.save_keyword_result(run_id=run_id, row_index=1, result=result)

        result.keyword = "brother 7640dw"
        result.results[0].price = "6100000"
        result.results.append(
            CrawlResult(
                url="https://shop.test/manual",
                price="5900000",
                status="ok",
                evidence="manual_ui_edit",
                confidence=1.0,
                warning="manual_edit",
            )
        )
        store.update_keyword_result(run_id=run_id, row_index=1, result=result)
        store.set_primary_result(run_id=run_id, row_index=1, url="https://shop.test/user-choice")
        store.soft_delete_result(run_id=run_id, row_index=1, url="https://shop.test/delete-me")
    finally:
        store.close()

    reopened = CrawlResultStore(path)
    try:
        loaded = reopened.load_run(run_id)
    finally:
        reopened.close()

    assert len(loaded) == 1
    _index, loaded_result = loaded[0]
    assert loaded_result.keyword == "brother 7640dw"
    assert loaded_result.results[0].url == "https://shop.test/user-choice"
    assert loaded_result.results[0].warning == "manual_selected"
    assert loaded_result.results[0].confidence == 1.0
    assert any(item.url == "https://shop.test/manual" for item in loaded_result.results)
    assert all(item.url != "https://shop.test/delete-me" for item in loaded_result.results)


def test_results_store_persists_run_events(tmp_path):
    store = CrawlResultStore(tmp_path / "results.sqlite3")
    try:
        run_id = store.create_run(total_keywords=1)
        store.add_run_event(run_id, "RUN_STARTED", "Bắt đầu crawl 1 keyword.")
        store.add_run_event(
            run_id,
            "KEYWORD_COMPLETED",
            "Hoàn tất 246dw: tìm được 5 kết quả có giá.",
        )
        events = store.list_run_events(run_id)
    finally:
        store.close()

    assert [event.event_type for event in events] == ["RUN_STARTED", "KEYWORD_COMPLETED"]
    assert events[0].message == "Bắt đầu crawl 1 keyword."
    assert events[1].level == "info"


def test_results_store_run_visualization_queries(tmp_path):
    store = CrawlResultStore(tmp_path / "results.sqlite3")
    try:
        run_id = store.create_run(total_keywords=3, mode="open_search")
        store.save_keyword_result(
            run_id=run_id,
            row_index=1,
            result=KeywordResult(
                keyword="246dw",
                results=[
                    CrawlResult(
                        url="https://hacom.vn/p1",
                        price="7.000.000",
                        status="ok",
                        confidence=0.9,
                    ),
                    CrawlResult(
                        url="https://shop.test/p2",
                        price="20.000.000",
                        status="ok",
                        confidence=0.5,
                        warning="outlier_high",
                    ),
                ],
            ),
        )
        store.save_keyword_result(
            run_id=run_id,
            row_index=2,
            result=KeywordResult(
                keyword="missing",
                results=[
                    CrawlResult(
                        url="https://hacom.vn/missing",
                        price="Không có sản phẩm",
                        status="not_found",
                    ),
                    CrawlResult(
                        url="https://blocked.test/p",
                        price="Bị chặn",
                        status="blocked",
                    ),
                ],
            ),
        )
        store.finish_run(run_id)

        overview = store.get_run_overview(run_id)
        coverage = store.list_domain_coverage(run_id)
        spread = store.list_keyword_price_spread(run_id, 1)
    finally:
        store.close()

    assert overview.total_keywords == 3
    assert overview.completed_keywords == 2
    assert overview.priced_results == 2
    assert overview.not_found_results == 1
    assert overview.blocked_error_results == 1
    assert overview.outlier_results == 1
    assert overview.domain_count == 3

    assert coverage[0].domain == "hacom.vn"
    assert coverage[0].priced_count == 1
    assert coverage[1].domain == "shop.test"
    assert coverage[1].warning_count == 1

    assert [item.domain for item in spread] == ["hacom.vn", "shop.test"]
    assert spread[0].numeric_price == 7_000_000

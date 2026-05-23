from price_crawler.ui import app
from price_crawler.ui import helpers as ui_helpers


def test_default_export_path_is_deterministic(tmp_path):
    stamp = app.datetime(2026, 5, 18, 12, 40)
    path = app._default_export_path(
        run_id=12,
        export_folder=tmp_path,
        now=stamp,
    )
    assert path == tmp_path / "prices_12_20260518_1240.xlsx"


def test_default_export_folder_prefers_saved_setting(tmp_path):
    assert app._default_export_folder({}) == app.Path.cwd() / "output"
    assert app._default_export_folder({"export_folder": str(tmp_path)}) == tmp_path


def test_activity_formatter_keeps_user_facing_messages():
    assert app._activity_from_worker_message("Processing 2/5: 7640dw") == ("Đang xử lý 2/5: 7640dw")
    assert app._activity_from_worker_message("Wrote Excel row for: 7640dw (10.1s)") == (
        "Hoàn tất keyword: 7640dw"
    )
    assert app._activity_from_worker_message("Site search thất bại → thử Google") == (
        "Site search chưa có kết quả, đang thử nguồn tìm kiếm dự phòng."
    )


def test_activity_formatter_filters_technical_noise():
    assert app._activity_from_worker_message("Candidate 1/12: https://example.test/p") is None
    assert app._activity_from_worker_message("Search providers: CloakGoogle") is None
    assert app._activity_from_worker_message("Cấu hình: concurrency=3") is None


def test_crawl_worker_process_is_top_level_callable():
    assert callable(app._crawl_worker_process)
    assert app.WORKER_EVENT_DONE == "done"


def test_domain_slot_index_from_tree_column():
    assert app._domain_slot_index_from_column("#1") is None
    assert app._domain_slot_index_from_column("#3") is None
    assert app._domain_slot_index_from_column("#4") == 0
    assert app._domain_slot_index_from_column("#5") == 0
    assert app._domain_slot_index_from_column("#6") == 1
    assert app._domain_slot_index_from_column("#13") == 4
    assert app._domain_slot_index_from_column("#14") is None
    assert app._domain_slot_index_from_column("bad") is None


def test_domain_slot_index_accepts_dynamic_result_count():
    assert app._domain_slot_index_from_column("#14", result_count=6) == 5
    assert app._domain_slot_index_from_column("#16", result_count=6) is None


def test_settings_helpers_clamp_table_result_count():
    settings = {"open_search_target_results": "99"}
    assert (
        app._settings_int(
            settings,
            "open_search_target_results",
            5,
            minimum=1,
            maximum=10,
        )
        == 10
    )


def test_keyword_concurrency_label_mapping():
    assert (
        ui_helpers._keyword_concurrency_label("auto") == ui_helpers.KEYWORD_CONCURRENCY_AUTO_LABEL
    )
    assert ui_helpers._keyword_concurrency_label("3") == "3"
    assert (
        ui_helpers._keyword_concurrency_label("invalid")
        == ui_helpers.KEYWORD_CONCURRENCY_AUTO_LABEL
    )
    assert (
        ui_helpers._keyword_concurrency_setting_from_label(
            ui_helpers.KEYWORD_CONCURRENCY_AUTO_LABEL
        )
        == "auto"
    )
    assert ui_helpers._keyword_concurrency_setting_from_label("4") == "4"


def test_crawl_mode_label_mapping():
    assert ui_helpers._crawl_mode_label("accuracy") == "Ưu tiên chính xác"
    assert ui_helpers._crawl_mode_label("fast") == "Tốc độ cao, ít truy cập website"
    assert ui_helpers._crawl_mode_label("invalid") == ui_helpers.DEFAULT_CRAWL_MODE
    assert ui_helpers._crawl_mode_setting_from_label("Ưu tiên chính xác") == "accuracy"
    assert ui_helpers._crawl_mode_setting_from_label("fast") == "fast"


def test_result_filter_mode_label_mapping():
    assert (
        ui_helpers._result_filter_mode_label("top_pages")
        == ui_helpers.DEFAULT_RESULT_FILTER_MODE
    )
    assert ui_helpers._result_filter_mode_label("priced_only") == "Chỉ lấy trang có giá"
    assert ui_helpers._result_filter_mode_label("invalid") == ui_helpers.DEFAULT_RESULT_FILTER_MODE
    assert (
        ui_helpers._result_filter_mode_setting_from_label("Chỉ lấy trang có giá")
        == "priced_only"
    )
    assert ui_helpers._result_filter_mode_setting_from_label("top_pages") == "top_pages"


def test_large_batch_concurrency_confirmation_only_for_manual_open_search():
    assert app._needs_large_batch_concurrency_confirmation(
        keyword_count=31,
        raw_domains="",
        keyword_concurrency_setting="2",
    )
    assert not app._needs_large_batch_concurrency_confirmation(
        keyword_count=31,
        raw_domains="hacom.vn",
        keyword_concurrency_setting="2",
    )
    assert not app._needs_large_batch_concurrency_confirmation(
        keyword_count=30,
        raw_domains="",
        keyword_concurrency_setting="2",
    )
    assert not app._needs_large_batch_concurrency_confirmation(
        keyword_count=31,
        raw_domains="",
        keyword_concurrency_setting="auto",
    )
    assert not app._needs_large_batch_concurrency_confirmation(
        keyword_count=31,
        raw_domains="",
        keyword_concurrency_setting="1",
    )


def test_large_input_preflight_thresholds():
    assert app._needs_large_input_preflight(keyword_count=100, domain_count=0)
    assert app._needs_large_input_preflight(keyword_count=50, domain_count=10)
    assert not app._needs_large_input_preflight(keyword_count=99, domain_count=0)
    assert not app._needs_large_input_preflight(keyword_count=40, domain_count=5)


def test_large_input_preflight_message_for_open_search():
    message = app._large_input_preflight_message(
        keyword_count=2_000,
        domain_count=0,
        target_results=5,
        candidate_limit=15,
        keyword_concurrency=1,
    )

    assert "2.000 keyword" in message
    assert "Tự tìm website" in message
    assert "Mục tiêu 5 website/từ khóa" in message
    assert "Tối đa 15 trang thử cho mỗi từ khóa" in message
    assert "Số từ khóa chạy cùng lúc: 1" in message
    assert "30.000+ trang" in message


def test_large_input_preflight_message_for_domain_mode():
    message = app._large_input_preflight_message(
        keyword_count=2_000,
        domain_count=5,
        target_results=5,
        candidate_limit=15,
        keyword_concurrency=1,
    )

    assert "2.000 keyword" in message
    assert "Dò trong 5 website đã nhập" in message
    assert "10.000 lượt tìm" in message

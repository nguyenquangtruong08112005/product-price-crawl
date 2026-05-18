from price_crawler.ui import app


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
    assert app._settings_int(
        settings,
        "open_search_target_results",
        5,
        minimum=1,
        maximum=10,
    ) == 10

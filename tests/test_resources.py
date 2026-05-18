from price_crawler.ui.resources import (
    ResourceSnapshot,
    resource_detail_text,
    resource_user_status,
)


def test_resource_status_reports_stable_for_normal_load():
    snapshot = ResourceSnapshot(
        process_cpu_percent=20,
        process_memory_mb=512,
        system_cpu_percent=35,
        system_memory_percent=55,
        process_count=3,
    )

    assert resource_user_status(snapshot) == "Tốc độ ổn định"


def test_resource_status_warns_for_high_cpu():
    snapshot = ResourceSnapshot(
        process_cpu_percent=20,
        process_memory_mb=512,
        system_cpu_percent=91,
        system_memory_percent=55,
        process_count=3,
    )

    assert resource_user_status(snapshot) == "Máy đang tải cao, nên giảm tốc độ cào"


def test_resource_status_warns_for_high_browser_memory():
    snapshot = ResourceSnapshot(
        process_cpu_percent=20,
        process_memory_mb=2300,
        system_cpu_percent=40,
        system_memory_percent=70,
        process_count=6,
    )

    assert resource_user_status(snapshot) == (
        "Trình duyệt dùng nhiều RAM, cân nhắc dừng và chạy batch nhỏ hơn"
    )


def test_missing_resource_snapshot_is_not_scary():
    assert resource_user_status(None) == "Hiệu năng: chưa có dữ liệu chi tiết"
    assert "Chưa có dữ liệu hiệu năng" in resource_detail_text(None)


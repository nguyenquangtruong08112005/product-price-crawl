from price_crawler.core.models import STATUS_OK, CrawlResult
from price_crawler.core.price_quality import (
    annotate_price_outliers,
    parse_price_value,
    set_price_evidence,
)
from price_crawler.services.crawl import _detect_outlier_results


def test_parse_price_value_accepts_dotted_vnd_text():
    assert parse_price_value("7.490.000 đ") == 7_490_000


def test_set_price_evidence_clamps_confidence():
    result = CrawlResult(url="https://shop.test/p", price="7490000", status=STATUS_OK)

    set_price_evidence(result, evidence="http_product_page", confidence=1.5)

    assert result.evidence == "http_product_page"
    assert result.confidence == 1.0


def test_annotate_price_outliers_flags_far_high_price():
    results = [
        CrawlResult(url="https://a.test/p1", price="7.000.000", status=STATUS_OK, confidence=0.8),
        CrawlResult(url="https://a.test/p2", price="7.200.000", status=STATUS_OK, confidence=0.8),
        CrawlResult(url="https://a.test/p3", price="22.000.000", status=STATUS_OK, confidence=0.8),
    ]

    annotate_price_outliers("246dw", results)

    assert "outlier_high" in results[2].warning
    assert results[2].confidence == 0.45


def test_detect_outlier_returns_high_outlier():
    results = [
        CrawlResult(url="https://a.test/p1", price="7000000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p2", price="7200000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p3", price="7100000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p4", price="22000000", status=STATUS_OK),
    ]
    outliers = _detect_outlier_results(results)
    assert len(outliers) == 1
    assert outliers[0].url == "https://a.test/p4"


def test_detect_outlier_returns_low_outlier():
    results = [
        CrawlResult(url="https://a.test/p1", price="7000000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p2", price="7200000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p3", price="7100000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p4", price="1500000", status=STATUS_OK),
    ]
    outliers = _detect_outlier_results(results)
    assert len(outliers) == 1
    assert outliers[0].url == "https://a.test/p4"


def test_detect_outlier_empty_when_prices_close():
    results = [
        CrawlResult(url="https://a.test/p1", price="7000000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p2", price="7200000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p3", price="7400000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p4", price="6800000", status=STATUS_OK),
    ]
    outliers = _detect_outlier_results(results)
    assert len(outliers) == 0


def test_detect_outlier_needs_at_least_3_prices():
    results = [
        CrawlResult(url="https://a.test/p1", price="7000000", status=STATUS_OK),
        CrawlResult(url="https://a.test/p2", price="22000000", status=STATUS_OK),
    ]
    outliers = _detect_outlier_results(results)
    assert len(outliers) == 0


def test_category_mismatch_detection():
    from price_crawler.extractors.pipeline import check_category_mismatch

    # Same category / exact matches
    assert (
        check_category_mismatch("Máy in Canon LBP 2900", "Máy in LBP 2900 chính hãng", "Canon 2900")
        == ""
    )
    assert (
        check_category_mismatch(
            "CPU Intel Pentium G2020", "Chip intel G2020 socket 1155", "Intel G2020"
        )
        == ""
    )

    # Category crossovers
    # Keyword: printer/may in, page: CPU/chip
    assert (
        check_category_mismatch("CPU Intel Pentium G2020", "Chip Pentium G2020", "may in g2020")
        == "⚠ Có thể sai sản phẩm"
    )
    assert (
        check_category_mismatch(
            "Máy in phun màu Canon Pixma G2020", "Máy in Canon G2020", "intel g2020"
        )
        == "⚠ Có thể sai sản phẩm"
    )

    # Missing model/keyword code
    assert (
        check_category_mismatch("Máy in Canon LBP 6030", "Máy in laser Canon", "Canon LBP 2900")
        == "⚠ Có thể sai sản phẩm"
    )

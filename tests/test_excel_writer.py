from openpyxl import load_workbook

from price_crawler.core.constants import PRICE_NOT_FOUND
from price_crawler.core.models import CrawlResult, KeywordResult
from price_crawler.output.excel import ExcelWriter, _build_summary_headers


def test_excel_writer_schema_and_values(tmp_path):
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(path)
    writer.append_keyword_result(
        1,
        KeywordResult(
            keyword="Canon G3020",
            elapsed_seconds=12.4,
            completed_at="17/05/2026 09:30:00",
            results=[CrawlResult(url="https://example.com/p", price="3500000", status="ok")],
        ),
    )

    wb = load_workbook(path)
    ws = wb.active

    expected_headers = _build_summary_headers([f"Domain {i}" for i in range(1, 6)])
    row1 = [cell.value for cell in ws[1]]
    assert row1[: len(expected_headers)] == expected_headers
    assert ws["A2"].value == 1
    assert ws["B2"].value == "Canon G3020"
    assert ws["C2"].value == "17/05/2026 09:30:00"
    assert ws["D2"].value == "https://example.com/p"
    assert ws["E2"].value == "3.500.000"
    assert ws["F2"].value is None


def test_excel_writer_multiple_results_per_keyword(tmp_path):
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(path)
    writer.append_keyword_result(
        1,
        KeywordResult(
            keyword="246dw",
            results=[
                CrawlResult(url="https://hacom.vn/lbp-246dw-nk", price="7899000", status="ok"),
                CrawlResult(url="https://hacom.vn/lbp-246dw", price="9199000", status="ok"),
                CrawlResult(url="https://phongvu.vn/lbp-246dw", price="8650000", status="ok"),
            ],
        ),
    )

    wb = load_workbook(path)
    ws = wb.active

    assert ws["D2"].value == "https://hacom.vn/lbp-246dw-nk"
    assert ws["E2"].value == "7.899.000 (+1)"
    assert ws["F2"].value == "https://phongvu.vn/lbp-246dw"
    assert ws["G2"].value == "8.650.000"

    details = wb["Details"]
    assert details["C2"].value == "hacom.vn"
    assert details["D2"].value == 1
    assert details["C3"].value == "hacom.vn"
    assert details["D3"].value == 2
    assert details["C4"].value == "phongvu.vn"


def test_excel_writer_uses_fixed_domain_headers_when_supplied(tmp_path):
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(
        path,
        summary_domains=["hacom.vn", "phongvu.vn", "anphatpc.com.vn"],
    )
    writer.append_keyword_result(
        1,
        KeywordResult(
            keyword="7810dw",
            results=[
                CrawlResult(url="https://anphatpc.com.vn/7810dw", price="7490000", status="ok"),
                CrawlResult(url="https://hacom.vn/7810dw", price="7849000", status="ok"),
            ],
        ),
    )

    wb = load_workbook(path)
    ws = wb.active

    assert ws["D1"].value == "hacom.vn"
    assert ws["F1"].value == "phongvu.vn"
    assert ws["H1"].value == "anphatpc.com.vn"
    assert ws["D2"].value == "https://hacom.vn/7810dw"
    assert ws["F2"].value is None
    assert ws["H2"].value == "https://anphatpc.com.vn/7810dw"


def test_excel_writer_not_found_label(tmp_path):
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(path)
    writer.append_keyword_result(
        1,
        KeywordResult(
            keyword="xyz123",
            results=[CrawlResult()],
        ),
    )

    wb = load_workbook(path)
    ws = wb.active

    assert ws["E2"].value == PRICE_NOT_FOUND


def test_write_all_domain_first_batch(tmp_path):
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(path)
    keywords = ["246dw", "243dw"]

    matrix = {
        "246dw": [CrawlResult(url="https://hacom.vn/246dw", price="7899000", status="ok")],
        "243dw": [CrawlResult(url="https://hacom.vn/243dw", price="7090000", status="ok")],
    }
    writer.write_all(keywords, matrix)

    wb = load_workbook(path)
    ws = wb.active
    assert ws["A2"].value == 1
    assert ws["B2"].value == "246dw"
    assert ws["D2"].value == "https://hacom.vn/246dw"
    assert ws["E2"].value == "7.899.000"
    assert ws["F2"].value is None

    matrix["246dw"].append(
        CrawlResult(url="https://phongvu.vn/246dw", price="8650000", status="ok"),
    )
    matrix["243dw"].append(
        CrawlResult(url="https://phongvu.vn/243dw", price="6590000", status="ok"),
    )
    writer.write_all(keywords, matrix)

    wb2 = load_workbook(path)
    ws2 = wb2.active
    assert ws2["D2"].value == "https://hacom.vn/246dw"
    assert ws2["E2"].value == "7.899.000"
    assert ws2["F2"].value == "https://phongvu.vn/246dw"
    assert ws2["G2"].value == "8.650.000"
    assert ws2["D3"].value == "https://hacom.vn/243dw"
    assert ws2["F3"].value == "https://phongvu.vn/243dw"


def test_excel_writer_caps_results_per_keyword(tmp_path):
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(path, max_results_per_keyword=2)
    results = [
        CrawlResult(url=f"https://shop.test/p{i}", price=str(1_000_000 + i), status="ok")
        for i in range(4)
    ]

    writer.append_keyword_result(
        1,
        KeywordResult(keyword="246dw", results=results),
    )

    wb = load_workbook(path)
    ws = wb.active

    assert ws["D2"].value == "https://shop.test/p0"
    assert ws["E2"].value == "1.000.000 (+3)"
    assert ws["F2"].value is None
    assert ws["H2"].value is None
    assert ws["H1"].value is None


def test_write_all_caps_dynamic_domain_results(tmp_path):
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(path, max_results_per_keyword=3)
    keywords = ["246dw"]
    matrix = {
        "246dw": [
            CrawlResult(url=f"https://shop.test/p{i}", price=str(1_000_000 + i), status="ok")
            for i in range(5)
        ]
    }

    writer.write_all(keywords, matrix)

    wb = load_workbook(path)
    ws = wb.active

    assert ws["D2"].value == "https://shop.test/p0"
    assert ws["E2"].value == "1.000.000 (+4)"
    assert ws["F2"].value is None
    assert ws["H2"].value is None
    assert ws["J2"].value is None
    assert ws["J1"].value is None

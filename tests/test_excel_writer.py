from openpyxl import load_workbook

from price_crawler.core.models import CrawlResult, KeywordResult
from price_crawler.output.excel import ExcelWriter, _build_headers


def test_excel_writer_schema_and_values(tmp_path):
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(path)
    writer.append_keyword_result(
        1,
        KeywordResult(
            keyword="Máy in Canon G3020",
            results=[CrawlResult(url="https://example.com/p", price="3500000", status="ok")],
        ),
    )

    wb = load_workbook(path)
    ws = wb.active

    # Headers should have at least 5 web columns initially
    expected_headers = _build_headers(5)
    row1 = [cell.value for cell in ws[1]]
    assert row1[:len(expected_headers)] == expected_headers
    assert ws["A2"].value == 1
    assert ws["B2"].value == "Máy in Canon G3020"
    assert ws["C2"].value == "https://example.com/p"
    assert ws["D2"].value == "3.500.000"
    # Only 1 result → no more padded N/A columns
    assert ws["E2"].value is None


def test_excel_writer_multiple_results_per_keyword(tmp_path):
    """When a domain returns 2 products, both should be written."""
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

    assert ws["C2"].value == "https://hacom.vn/lbp-246dw-nk"
    assert ws["D2"].value == "7.899.000"
    assert ws["E2"].value == "https://hacom.vn/lbp-246dw"
    assert ws["F2"].value == "9.199.000"
    assert ws["G2"].value == "https://phongvu.vn/lbp-246dw"
    assert ws["H2"].value == "8.650.000"


def test_excel_writer_not_found_label(tmp_path):
    """When product not found, show 'Không có sản phẩm' instead of N/A."""
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(path)
    writer.append_keyword_result(
        1,
        KeywordResult(
            keyword="xyz123",
            results=[CrawlResult()],  # default: not found
        ),
    )

    wb = load_workbook(path)
    ws = wb.active

    assert ws["D2"].value == "Không có sản phẩm"


def test_write_all_domain_first_batch(tmp_path):
    """write_all rebuilds the full sheet — used by domain-first mode."""
    path = tmp_path / "prices.xlsx"
    writer = ExcelWriter(path)
    keywords = ["246dw", "243dw"]

    # After domain 1
    matrix = {
        "246dw": [CrawlResult(url="https://hacom.vn/246dw", price="7899000", status="ok")],
        "243dw": [CrawlResult(url="https://hacom.vn/243dw", price="7090000", status="ok")],
    }
    writer.write_all(keywords, matrix)

    wb = load_workbook(path)
    ws = wb.active
    assert ws["A2"].value == 1
    assert ws["B2"].value == "246dw"
    assert ws["C2"].value == "https://hacom.vn/246dw"
    assert ws["D2"].value == "7.899.000"
    assert ws["E2"].value is None  # only 1 result so far

    # After domain 2 — accumulated
    matrix["246dw"].append(
        CrawlResult(url="https://phongvu.vn/246dw", price="8650000", status="ok"),
    )
    matrix["243dw"].append(
        CrawlResult(url="https://phongvu.vn/243dw", price="6590000", status="ok"),
    )
    writer.write_all(keywords, matrix)

    wb2 = load_workbook(path)
    ws2 = wb2.active
    # Row 2 = 246dw with 2 results
    assert ws2["C2"].value == "https://hacom.vn/246dw"
    assert ws2["D2"].value == "7.899.000"
    assert ws2["E2"].value == "https://phongvu.vn/246dw"
    assert ws2["F2"].value == "8.650.000"
    # Row 3 = 243dw with 2 results
    assert ws2["C3"].value == "https://hacom.vn/243dw"
    assert ws2["E3"].value == "https://phongvu.vn/243dw"

from openpyxl import load_workbook

from price_crawler.excel_writer import HEADERS, ExcelWriter
from price_crawler.models import CrawlResult, KeywordResult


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

    assert [cell.value for cell in ws[1]] == HEADERS
    assert ws["A2"].value == 1
    assert ws["B2"].value == "Máy in Canon G3020"
    assert ws["C2"].value == "https://example.com/p"
    assert ws["D2"].value == "3.500.000"
    assert ws["E2"].value == "N/A"

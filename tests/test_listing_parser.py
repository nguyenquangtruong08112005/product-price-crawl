"""Tests for listing page parser — product link extraction."""

from price_crawler.extractors.listing import extract_product_links


def _make_html(links: list[tuple[str, str]]) -> str:
    """Build minimal HTML with <a> tags."""
    anchors = "\n".join(f'<a href="{href}">{text}</a>' for href, text in links)
    return f"<html><body>{anchors}</body></html>"


def test_filters_out_accessory_urls():
    """Ink cartridges, toner, drums should be excluded from results."""
    html = _make_html(
        [
            ("/may-in/may-in-laser-brother-dcp-b7640dw/", "Máy in Brother DCP-B7640DW"),
            ("/may-in/hop-muc-brother-tnb027/", "Hộp mực Brother TNB027"),
            ("/may-in/trong-tu-brother-drb027/", "Trống từ Brother DRB027"),
            ("/may-in/muc-in-canon-067-5102c001/", "Mực in Canon 067"),
        ]
    )
    results = extract_product_links(
        html,
        base_url="https://www.dinhvangcomputer.vn/search?q=7640dw",
        keyword="7640dw",
        limit=5,
    )
    # Only the printer should be returned, not accessories
    assert len(results) == 1
    assert "b7640dw" in results[0].lower()


def test_keeps_product_urls():
    """Actual product pages should pass the filter."""
    html = _make_html(
        [
            ("/may-in-canon-lbp-246dw-nk", "Máy in Canon LBP 246DW NK"),
            ("/may-in-canon-lbp-246dw", "Máy in Canon LBP 246DW"),
        ]
    )
    results = extract_product_links(
        html,
        base_url="https://hacom.vn/search?q=246dw",
        keyword="246dw",
        limit=5,
    )
    assert len(results) == 2
    assert all("246dw" in r.lower() for r in results)


def test_skips_non_product_paths():
    """Blog, category, search, and tag pages should be excluded."""
    html = _make_html(
        [
            ("/blog/tu-van-11/may-in-7640dw-499", "Tư vấn máy in 7640DW"),
            ("/may-in-brother-dcp-b7640dw", "Máy in Brother DCP-B7640DW"),
            ("/tim-kiem?q=7640dw", "Tìm kiếm 7640DW"),
            ("/tu-khoa/canon-mf-7640dw-gia-re", "Tag 7640DW"),
            ("/tu-khoa-san-pham/7640dw", "Product Tag 7640DW"),
            ("/tags/7640dw", "Tags 7640DW"),
        ]
    )
    results = extract_product_links(
        html,
        base_url="https://toannhan.com/search?q=7640dw",
        keyword="7640dw",
        limit=5,
    )
    assert len(results) == 1
    assert "b7640dw" in results[0].lower()

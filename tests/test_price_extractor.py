from price_crawler.price_extractor import (
    clean_price_value,
    extract_price_from_json_ld,
    extract_price_from_text,
    format_vnd,
)


def test_extract_price_from_json_ld_product_offer():
    scripts = [
        """
        {
          "@context": "https://schema.org",
          "@type": "Product",
          "name": "Printer",
          "offers": {"@type": "Offer", "price": "3500000"}
        }
        """
    ]

    assert extract_price_from_json_ld(scripts) == "3500000"


def test_extract_price_from_json_ld_aggregate_offer():
    scripts = [
        """
        {
          "@type": "AggregateOffer",
          "lowPrice": "3.490.000"
        }
        """
    ]

    assert extract_price_from_json_ld(scripts) == "3490000"


def test_clean_price_value_handles_million_text():
    assert clean_price_value("3.5 triệu") == "3500000"


def test_extract_price_from_text_formats():
    assert extract_price_from_text("Giá bán: 3.500.000đ") == "3500000"
    assert extract_price_from_text("Price 3,500,000 VND") == "3500000"
    assert extract_price_from_text("Chỉ từ 3.5 triệu") == "3500000"


def test_extract_price_from_text_contact_and_na():
    assert extract_price_from_text("Vui lòng liên hệ để biết giá") == "Liên hệ"
    assert extract_price_from_text("Bài review máy in không có giá") == "N/A"


def test_clean_price_value_handles_price_range():
    """Shopee-style price ranges should extract the first (lower) price."""
    assert clean_price_value("2,990,000 - 3,500,000") == "2990000"
    assert clean_price_value("2.990.000 – 3.500.000₫") == "2990000"
    assert clean_price_value("1.200.000 ~ 1.500.000") == "1200000"


def test_clean_price_value_filters_phone_numbers():
    """Phone numbers (10-11 digits starting with 0) should not be treated as prices."""
    assert clean_price_value("0987654321") is None
    assert clean_price_value("02412345678") is None
    # But a real 7-digit price is fine
    assert clean_price_value("3500000") == "3500000"


def test_format_vnd():
    assert format_vnd("3500000") == "3.500.000"
    assert format_vnd("Liên hệ") == "Liên hệ"

import pytest

from price_crawler.core.input_parser import normalize_domain, parse_domains, parse_keywords


def test_parse_keywords_keeps_distinct_variants_and_removes_exact_duplicates():
    raw = """
    Máy in Canon G3020
    máy in Canon G3020
    Máy in màu Canon G3020

    """

    assert parse_keywords(raw) == ["Máy in Canon G3020", "Máy in màu Canon G3020"]


def test_normalize_domain_accepts_urls_and_plain_domains():
    assert normalize_domain("https://www.DienMayXanh.com/path?q=1") == "dienmayxanh.com"
    assert normalize_domain("phongvu.vn") == "phongvu.vn"


def test_parse_domains_accepts_up_to_ten_and_dedupes():
    raw = """
    a.com
    a.com
    b.com
    c.com
    d.com
    e.com
    f.com
    g.com
    h.com
    i.com
    j.com
    k.com
    """

    assert parse_domains(raw) == [
        "a.com",
        "b.com",
        "c.com",
        "d.com",
        "e.com",
        "f.com",
        "g.com",
        "h.com",
        "i.com",
        "j.com",
    ]


@pytest.mark.parametrize("domain", ["localhost", "http://127.0.0.1", "bad domain.vn"])
def test_normalize_domain_rejects_invalid_domains(domain):
    with pytest.raises(ValueError):
        normalize_domain(domain)

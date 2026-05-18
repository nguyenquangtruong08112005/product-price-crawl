import asyncio

from price_crawler.domain.discovery import SearchPatternDiscoverer, pattern_from_url
from price_crawler.domain.modal import ModalDismissalService


def test_pattern_from_url_extracts_query_param_and_static_params():
    pattern = pattern_from_url(
        "phongvu.vn",
        "https://phongvu.vn/search?router=productListing&query=abc",
        "abc",
    )

    assert pattern is not None
    assert pattern.domain == "phongvu.vn"
    assert pattern.path == "/search"
    assert pattern.query_param == "query"
    assert pattern.static_params == {"router": "productListing"}
    assert pattern.url_template == "https://phongvu.vn/search?router=productListing&query={q}"
    assert pattern.build_url("canon 246dw").endswith("query=canon+246dw")


def test_pattern_from_url_rejects_cross_domain_and_missing_keyword():
    assert pattern_from_url("phongvu.vn", "https://example.com/search?q=abc", "abc") is None
    assert pattern_from_url("phongvu.vn", "https://phongvu.vn/search?page=1", "abc") is None
    assert pattern_from_url("phongvu.vn", "https://phongvu.vn/search?q=other", "abc") is None


def test_search_pattern_discoverer_returns_observed_pattern():
    page = _FakeSearchPage()
    result = asyncio.run(
        SearchPatternDiscoverer(ModalDismissalService()).discover(
            page,
            "shop.test",
            "246dw",
        )
    )

    assert result.ok
    assert result.status == "ok"
    assert result.listing_url == "https://shop.test/tim-kiem?keyword=246dw"
    assert result.html == "<html><body>listing</body></html>"
    assert result.pattern is not None
    assert result.pattern.query_param == "keyword"
    assert page.goto_urls == ["https://shop.test"]
    assert page.keyboard.pressed == ["Escape"]


class _FakeKeyboard:
    def __init__(self):
        self.pressed = []

    async def press(self, key):
        self.pressed.append(key)


class _FakeSearchPage:
    def __init__(self):
        self.url = "about:blank"
        self.keyboard = _FakeKeyboard()
        self.goto_urls = []

    async def goto(self, url, **_kwargs):
        self.goto_urls.append(url)
        self.url = url

    async def wait_for_timeout(self, _timeout):
        return None

    async def wait_for_load_state(self, *_args, **_kwargs):
        return None

    async def evaluate(self, _script, *args):
        if args:
            keyword = args[0]
            self.url = f"https://shop.test/tim-kiem?keyword={keyword}"
            return {"submitted": True, "reason": "form_submit"}
        if "scrollTo" in _script:
            return None
        return {
            "attempted": True,
            "dismissed": False,
            "reason": "no_safe_control",
            "matchedText": "",
        }

    async def content(self):
        return "<html><body>listing</body></html>"

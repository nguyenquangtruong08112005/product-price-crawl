import asyncio

from price_crawler.search.site_search import SiteSearchProvider


def test_phongvu_direct_site_search_uses_product_listing_route():
    urls = asyncio.run(SiteSearchProvider().search("7810dw", domain="phongvu.vn"))

    assert urls == ["https://phongvu.vn/search?router=productListing&query=7810dw"]


def test_direct_site_search_encodes_keyword():
    urls = asyncio.run(SiteSearchProvider().search("canon 246dw", domain="phongvu.vn"))

    assert urls == ["https://phongvu.vn/search?router=productListing&query=canon+246dw"]


def test_direct_site_search_respects_limit_for_generic_domain():
    urls = asyncio.run(SiteSearchProvider().search("7810dw", domain="example.com", limit=1))

    assert urls == ["https://example.com/search?q=7810dw"]

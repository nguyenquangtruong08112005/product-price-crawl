from price_crawler.search.tavily_provider import _parse_usage_payload


def test_parse_usage_payload_current_schema():
    data = {
        "key": {"usage": 89, "limit": None},
        "account": {"plan_usage": 89, "plan_limit": 1000},
    }

    assert _parse_usage_payload(data) == (89, 1000)


def test_parse_usage_payload_legacy_schema():
    data = {"total_credits_used": 12, "total_credits_limit": 1000}

    assert _parse_usage_payload(data) == (12, 1000)



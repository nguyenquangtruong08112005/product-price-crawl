from __future__ import annotations

import json
from datetime import UTC, datetime

from price_crawler.core.license import (
    build_license_payload,
    load_license_state,
    sign_payload,
)


def test_missing_license_file_returns_limited_trial(tmp_path, monkeypatch):
    monkeypatch.delenv("PRICE_CRAWLER_LICENSE_SECRET", raising=False)
    monkeypatch.setenv("PRICE_CRAWLER_TRIAL_MAX_KEYWORDS", "3")

    state = load_license_state(tmp_path / "missing.json")

    assert state.valid
    assert state.trial
    assert state.max_keywords_per_run == 3
    assert state.can_run_keywords(3)
    assert not state.can_run_keywords(4)


def test_signed_license_unlocks_full_mode(tmp_path):
    secret = "private-test-secret"
    payload = build_license_payload(
        customer="Demo Customer",
        license_id="LIC-001",
        edition="full",
        expires_at="2099-01-01T00:00:00+00:00",
    )
    license_path = tmp_path / "license.json"
    license_path.write_text(
        json.dumps({"payload": payload, "signature": sign_payload(payload, secret)}),
        encoding="utf-8",
    )

    state = load_license_state(
        license_path,
        secret=secret,
        now=datetime(2026, 5, 23, tzinfo=UTC),
    )

    assert state.valid
    assert not state.trial
    assert state.customer == "Demo Customer"
    assert state.max_keywords_per_run is None
    assert state.can_run_keywords(10_000)


def test_invalid_signed_license_falls_back_to_trial(tmp_path, monkeypatch):
    monkeypatch.setenv("PRICE_CRAWLER_TRIAL_MAX_KEYWORDS", "5")
    payload = build_license_payload(customer="Demo Customer", license_id="LIC-001")
    license_path = tmp_path / "license.json"
    license_path.write_text(
        json.dumps({"payload": payload, "signature": "bad"}),
        encoding="utf-8",
    )

    state = load_license_state(license_path, secret="private-test-secret")

    assert state.trial
    assert state.reason == "invalid_signature"
    assert state.max_keywords_per_run == 5

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import platform
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from price_crawler.core.app_identity import APP_COPYRIGHT, APP_OWNER, APP_VERSION

DEFAULT_TRIAL_MAX_KEYWORDS_PER_RUN = 10
LICENSE_FILE_ENV = "PRICE_CRAWLER_LICENSE_FILE"
LICENSE_SECRET_ENV = "PRICE_CRAWLER_LICENSE_SECRET"  # nosec B105 - env var name only.
TRIAL_KEYWORD_LIMIT_ENV = "PRICE_CRAWLER_TRIAL_MAX_KEYWORDS"


@dataclass(frozen=True, slots=True)
class LicenseState:
    edition: str
    customer: str
    license_id: str
    valid: bool
    trial: bool
    reason: str = ""
    expires_at: datetime | None = None
    max_keywords_per_run: int | None = None
    export_watermark: bool = True

    @property
    def display_name(self) -> str:
        if self.valid and not self.trial:
            return f"Ban quyen: {self.customer or self.license_id or 'Full'}"
        return "Ban dung thu"

    def can_run_keywords(self, keyword_count: int) -> bool:
        if self.max_keywords_per_run is None:
            return True
        return keyword_count <= self.max_keywords_per_run

    def keyword_limit_message(self, keyword_count: int) -> str:
        limit = self.max_keywords_per_run or DEFAULT_TRIAL_MAX_KEYWORDS_PER_RUN
        return (
            f"Ban dung thu chi cho chay toi da {limit} keyword moi lan. "
            f"Danh sach hien tai co {keyword_count} keyword. "
            "Hay giam so keyword hoac dung file license ban quyen."
        )

    def export_notice(self) -> str:
        if not self.export_watermark:
            return ""
        if self.valid and not self.trial:
            return f"{APP_COPYRIGHT} | License: {self.license_id or self.customer}"
        return (
            f"{APP_COPYRIGHT} | BAN DUNG THU - Ket qua chi dung de demo, "
            "khong phai ban ban giao thuong mai."
        )


def trial_keyword_limit() -> int:
    raw = os.getenv(TRIAL_KEYWORD_LIMIT_ENV, "").strip()
    if not raw:
        return DEFAULT_TRIAL_MAX_KEYWORDS_PER_RUN
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_TRIAL_MAX_KEYWORDS_PER_RUN


def default_license_path() -> Path:
    configured = os.getenv(LICENSE_FILE_ENV, "").strip()
    if configured:
        return Path(configured)
    return Path.cwd() / "license.json"


def machine_fingerprint() -> str:
    raw = "|".join(
        [
            platform.system(),
            platform.machine(),
            platform.node(),
            str(uuid.getnode()),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def canonical_payload(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def sign_payload(payload: dict[str, Any], secret: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        canonical_payload(payload),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def verify_signature(payload: dict[str, Any], signature: str, secret: str) -> bool:
    if not signature or not secret:
        return False
    expected = sign_payload(payload, secret)
    return hmac.compare_digest(expected, signature)


def load_license_state(
    path: str | Path | None = None,
    *,
    secret: str | None = None,
    now: datetime | None = None,
) -> LicenseState:
    now = now or datetime.now(UTC)
    secret = secret if secret is not None else os.getenv(LICENSE_SECRET_ENV, "")
    license_path = Path(path) if path else default_license_path()
    trial_state = LicenseState(
        edition="trial",
        customer="",
        license_id="",
        valid=True,
        trial=True,
        reason="trial",
        max_keywords_per_run=trial_keyword_limit(),
        export_watermark=True,
    )

    if not license_path.exists():
        return trial_state
    if not secret:
        return replace(trial_state, reason="missing_license_secret")

    try:
        raw = json.loads(license_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return replace(trial_state, reason="invalid_license_file")

    payload = raw.get("payload")
    signature = str(raw.get("signature", ""))
    if not isinstance(payload, dict) or not verify_signature(payload, signature, secret):
        return replace(trial_state, reason="invalid_signature")

    expires_at = _parse_datetime(payload.get("expires_at"))
    if expires_at and expires_at < now:
        return replace(trial_state, reason="license_expired", expires_at=expires_at)

    licensed_machine = str(payload.get("machine_fingerprint", "")).strip()
    if licensed_machine and licensed_machine != machine_fingerprint():
        return replace(trial_state, reason="wrong_machine")

    edition = str(payload.get("edition") or "full")
    is_trial = edition.lower() == "trial"
    return LicenseState(
        edition=edition,
        customer=str(payload.get("customer") or ""),
        license_id=str(payload.get("license_id") or ""),
        valid=True,
        trial=is_trial,
        reason="licensed" if not is_trial else "trial_license",
        expires_at=expires_at,
        max_keywords_per_run=_optional_positive_int(payload.get("max_keywords_per_run")),
        export_watermark=bool(payload.get("export_watermark", is_trial)),
    )


def build_license_payload(
    *,
    customer: str,
    license_id: str,
    edition: str = "full",
    expires_at: str | None = None,
    machine_fingerprint_value: str | None = None,
    max_keywords_per_run: int | None = None,
    export_watermark: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "app": "product-price-crawler",
        "app_version": APP_VERSION,
        "owner": APP_OWNER,
        "customer": customer,
        "license_id": license_id,
        "edition": edition,
        "issued_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "export_watermark": export_watermark,
    }
    if expires_at:
        payload["expires_at"] = expires_at
    if machine_fingerprint_value:
        payload["machine_fingerprint"] = machine_fingerprint_value
    if max_keywords_per_run is not None:
        payload["max_keywords_per_run"] = max(1, int(max_keywords_per_run))
    return payload


def _parse_datetime(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _optional_positive_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return None

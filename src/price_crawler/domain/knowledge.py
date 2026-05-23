"""Domain knowledge repository — SQLite persistence for learned site behavior.

This module implements the Repository pattern over a local SQLite database
that stores runtime-learned domain knowledge:

- **DomainProfile**: reliability scores, success/fail counts per domain.
- **SearchPattern**: discovered search URL templates with confidence scores.
- **CrawlObservation**: per-keyword crawl history for analytics/debugging.

The separation between this (runtime knowledge) and ``core/constants.py``
(stable application constants) is intentional — see the redesign plan.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# Default database location (next to app data).
_DEFAULT_DB_DIR = Path("data")
_DEFAULT_DB_NAME = "domain_knowledge.sqlite3"


# ── Value Objects ─────────────────────────────────────────────────


@dataclass(slots=True)
class DomainProfile:
    """Aggregate reliability info for a single domain."""

    id: int | None = None
    domain: str = ""
    last_seen_at: str = ""
    confidence: float = 0.5
    total_success_count: int = 0
    total_fail_count: int = 0
    notes: str = ""
    serp_verified_count: int = 0
    serp_match_count: int = 0
    serp_fail_count: int = 0


@dataclass(slots=True)
class SearchPattern:
    """A discovered or seeded search URL pattern for a domain."""

    id: int | None = None
    domain: str = ""
    method: str = "url_template"  # url_template | ui_form_submit
    path: str = ""
    query_param: str = "q"
    static_params_json: str = "{}"
    form_selector: str = ""
    input_selector: str = ""
    submit_selector: str = ""
    url_template: str = ""
    confidence: float = 0.5
    success_count: int = 0
    fail_count: int = 0
    last_success_at: str = ""
    last_failure_at: str = ""
    source: str = "seed"  # seed | discovered | manual

    # ── Helpers ──

    @property
    def static_params(self) -> dict:
        try:
            return json.loads(self.static_params_json)
        except (json.JSONDecodeError, TypeError):
            return {}

    def build_url(self, keyword: str) -> str | None:
        """Build a search URL from this pattern for *keyword*.

        Returns None if the pattern doesn't have enough info.
        """
        from urllib.parse import quote_plus

        if self.url_template:
            return self.url_template.replace("{q}", quote_plus(keyword))
        return None


@dataclass(slots=True)
class CrawlObservation:
    """A single crawl attempt record for analytics."""

    id: int | None = None
    domain: str = ""
    keyword: str = ""
    listing_url: str = ""
    product_count: int = 0
    extracted_count: int = 0
    status: str = ""
    observed_at: str = ""


@dataclass(slots=True)
class ProductUrlPattern:
    """Positive/negative URL path hints for identifying product pages."""

    id: int | None = None
    domain: str = ""
    positive_path_hint: str = ""
    negative_path_hint: str = ""
    confidence: float = 0.5
    source: str = "seed"
    observed_at: str = ""


# ── Schema ────────────────────────────────────────────────────────

_SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS domain_profiles (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    domain              TEXT NOT NULL UNIQUE,
    last_seen_at        TEXT NOT NULL DEFAULT '',
    confidence          REAL NOT NULL DEFAULT 0.5,
    total_success_count INTEGER NOT NULL DEFAULT 0,
    total_fail_count    INTEGER NOT NULL DEFAULT 0,
    notes               TEXT NOT NULL DEFAULT '',
    serp_verified_count INTEGER NOT NULL DEFAULT 0,
    serp_match_count    INTEGER NOT NULL DEFAULT 0,
    serp_fail_count     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS search_patterns (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    domain              TEXT NOT NULL,
    method              TEXT NOT NULL DEFAULT 'url_template',
    path                TEXT NOT NULL DEFAULT '',
    query_param         TEXT NOT NULL DEFAULT 'q',
    static_params_json  TEXT NOT NULL DEFAULT '{}',
    form_selector       TEXT NOT NULL DEFAULT '',
    input_selector      TEXT NOT NULL DEFAULT '',
    submit_selector     TEXT NOT NULL DEFAULT '',
    url_template        TEXT NOT NULL DEFAULT '',
    confidence          REAL NOT NULL DEFAULT 0.5,
    success_count       INTEGER NOT NULL DEFAULT 0,
    fail_count          INTEGER NOT NULL DEFAULT 0,
    last_success_at     TEXT NOT NULL DEFAULT '',
    last_failure_at     TEXT NOT NULL DEFAULT '',
    source              TEXT NOT NULL DEFAULT 'seed',
    FOREIGN KEY (domain) REFERENCES domain_profiles(domain)
);

CREATE TABLE IF NOT EXISTS crawl_observations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    domain          TEXT NOT NULL,
    keyword         TEXT NOT NULL,
    listing_url     TEXT NOT NULL DEFAULT '',
    product_count   INTEGER NOT NULL DEFAULT 0,
    extracted_count INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT '',
    observed_at     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS product_url_patterns (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    domain              TEXT NOT NULL,
    positive_path_hint  TEXT NOT NULL DEFAULT '',
    negative_path_hint  TEXT NOT NULL DEFAULT '',
    confidence          REAL NOT NULL DEFAULT 0.5,
    source              TEXT NOT NULL DEFAULT 'seed',
    observed_at         TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (domain) REFERENCES domain_profiles(domain)
);

CREATE TABLE IF NOT EXISTS blocked_domains (
    domain              TEXT PRIMARY KEY,
    reason              TEXT NOT NULL DEFAULT '',
    blocked_at          TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_search_patterns_domain
    ON search_patterns(domain);
CREATE INDEX IF NOT EXISTS idx_crawl_observations_domain_keyword
    ON crawl_observations(domain, keyword);
CREATE INDEX IF NOT EXISTS idx_product_url_patterns_domain
    ON product_url_patterns(domain);
"""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ── Repository ────────────────────────────────────────────────────


class DomainKnowledgeRepository:
    """CRUD interface for domain knowledge stored in SQLite.

    Usage::

        repo = DomainKnowledgeRepository()  # uses default data/ path
        repo.upsert_profile(DomainProfile(domain="phongvu.vn"))
        patterns = repo.get_search_patterns("phongvu.vn")
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            db_path = _DEFAULT_DB_DIR / _DEFAULT_DB_NAME
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._ensure_schema()

    # ── Connection lifecycle ──

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(
                str(self._db_path),
                check_same_thread=False,
            )
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
        return self._conn

    def _ensure_schema(self) -> None:
        conn = self._get_conn()
        conn.executescript(_SCHEMA_SQL)
        # Migrate existing schema if needed
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(domain_profiles)")
        columns = {row["name"] for row in cursor.fetchall()}

        if "serp_verified_count" not in columns:
            cursor.execute(
                "ALTER TABLE domain_profiles "
                "ADD COLUMN serp_verified_count INTEGER NOT NULL DEFAULT 0"
            )
        if "serp_match_count" not in columns:
            cursor.execute(
                "ALTER TABLE domain_profiles "
                "ADD COLUMN serp_match_count INTEGER NOT NULL DEFAULT 0"
            )
        if "serp_fail_count" not in columns:
            cursor.execute(
                "ALTER TABLE domain_profiles "
                "ADD COLUMN serp_fail_count INTEGER NOT NULL DEFAULT 0"
            )

        conn.commit()
        logger.debug("Domain knowledge DB ready: %s", self._db_path)

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    # ── DomainProfile CRUD ──

    def upsert_profile(self, profile: DomainProfile) -> DomainProfile:
        """Insert or update a domain profile.  Returns the profile with id."""
        conn = self._get_conn()
        now = _now_iso()
        conn.execute(
            """
            INSERT INTO domain_profiles (domain, last_seen_at, confidence,
                                         total_success_count, total_fail_count, notes,
                                         serp_verified_count, serp_match_count, serp_fail_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(domain) DO UPDATE SET
                last_seen_at = excluded.last_seen_at,
                confidence = excluded.confidence,
                total_success_count = excluded.total_success_count,
                total_fail_count = excluded.total_fail_count,
                notes = excluded.notes,
                serp_verified_count = excluded.serp_verified_count,
                serp_match_count = excluded.serp_match_count,
                serp_fail_count = excluded.serp_fail_count
            """,
            (
                profile.domain,
                now,
                profile.confidence,
                profile.total_success_count,
                profile.total_fail_count,
                profile.notes,
                profile.serp_verified_count,
                profile.serp_match_count,
                profile.serp_fail_count,
            ),
        )
        conn.commit()
        # Fetch back with id
        row = conn.execute(
            "SELECT * FROM domain_profiles WHERE domain = ?",
            (profile.domain,),
        ).fetchone()
        return self._row_to_profile(row) if row else profile

    def get_profile(self, domain: str) -> DomainProfile | None:
        conn = self._get_conn()
        row = conn.execute(
            "SELECT * FROM domain_profiles WHERE domain = ?",
            (domain,),
        ).fetchone()
        return self._row_to_profile(row) if row else None

    def delete_domain(self, domain: str) -> dict[str, int]:
        """Delete all learned knowledge for *domain* and return row counts."""
        conn = self._get_conn()
        counts: dict[str, int] = {}
        for table in (
            "search_patterns",
            "product_url_patterns",
            "crawl_observations",
            "domain_profiles",
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE domain = ?", (domain,))
            counts[table] = cur.rowcount
        conn.commit()
        return counts

    def list_profiles(self) -> list[DomainProfile]:
        conn = self._get_conn()
        rows = conn.execute("SELECT * FROM domain_profiles ORDER BY domain").fetchall()
        return [self._row_to_profile(r) for r in rows]

    def record_success(self, domain: str) -> None:
        """Increment success count and update confidence for a domain."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT INTO domain_profiles
                (domain, last_seen_at, confidence, total_success_count, total_fail_count)
            VALUES (?, ?, 0.55, 1, 0)
            ON CONFLICT(domain) DO UPDATE SET
                total_success_count = total_success_count + 1,
                last_seen_at = excluded.last_seen_at,
                confidence = MIN(1.0, confidence + 0.05)
            """,
            (domain, _now_iso()),
        )
        conn.commit()

    def record_failure(self, domain: str) -> None:
        """Increment fail count and lower confidence for a domain."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT INTO domain_profiles
                (domain, last_seen_at, confidence, total_success_count, total_fail_count)
            VALUES (?, ?, 0.40, 0, 1)
            ON CONFLICT(domain) DO UPDATE SET
                total_fail_count = total_fail_count + 1,
                last_seen_at = excluded.last_seen_at,
                confidence = MAX(0.0, confidence - 0.10)
            """,
            (domain, _now_iso()),
        )
        conn.commit()

    def record_serp_match(self, domain: str) -> None:
        """Increment serp_verified_count and serp_match_count for a domain."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT INTO domain_profiles
                (domain, last_seen_at, confidence, total_success_count, total_fail_count,
                 serp_verified_count, serp_match_count, serp_fail_count)
            VALUES (?, ?, 0.55, 0, 0, 1, 1, 0)
            ON CONFLICT(domain) DO UPDATE SET
                serp_verified_count = serp_verified_count + 1,
                serp_match_count = serp_match_count + 1,
                last_seen_at = excluded.last_seen_at,
                confidence = MIN(1.0, confidence + 0.02)
            """,
            (domain, _now_iso()),
        )
        conn.commit()

    def record_serp_fail(self, domain: str) -> None:
        """Increment serp_verified_count and serp_fail_count for a domain."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT INTO domain_profiles
                (domain, last_seen_at, confidence, total_success_count, total_fail_count,
                 serp_verified_count, serp_match_count, serp_fail_count)
            VALUES (?, ?, 0.45, 0, 0, 1, 0, 1)
            ON CONFLICT(domain) DO UPDATE SET
                serp_verified_count = serp_verified_count + 1,
                serp_fail_count = serp_fail_count + 1,
                last_seen_at = excluded.last_seen_at,
                confidence = MAX(0.0, confidence - 0.05)
            """,
            (domain, _now_iso()),
        )
        conn.commit()

    # ── SearchPattern CRUD ──

    def add_search_pattern(self, pattern: SearchPattern) -> SearchPattern:
        """Insert a new search pattern.  Returns it with the assigned id."""
        self._ensure_profile(pattern.domain)
        conn = self._get_conn()
        cur = conn.execute(
            """
            INSERT INTO search_patterns
                (domain, method, path, query_param, static_params_json,
                 form_selector, input_selector, submit_selector,
                 url_template, confidence, success_count, fail_count,
                 last_success_at, last_failure_at, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pattern.domain,
                pattern.method,
                pattern.path,
                pattern.query_param,
                pattern.static_params_json,
                pattern.form_selector,
                pattern.input_selector,
                pattern.submit_selector,
                pattern.url_template,
                pattern.confidence,
                pattern.success_count,
                pattern.fail_count,
                pattern.last_success_at,
                pattern.last_failure_at,
                pattern.source,
            ),
        )
        conn.commit()
        pattern.id = cur.lastrowid
        return pattern

    def upsert_search_pattern(self, pattern: SearchPattern) -> SearchPattern:
        """Insert a pattern or refresh an existing domain+template row."""
        self._ensure_profile(pattern.domain)
        conn = self._get_conn()
        row = conn.execute(
            """
            SELECT * FROM search_patterns
            WHERE domain = ? AND url_template = ?
            LIMIT 1
            """,
            (pattern.domain, pattern.url_template),
        ).fetchone()
        if row is None:
            return self.add_search_pattern(pattern)

        current = self._row_to_search_pattern(row)
        conn.execute(
            """
            UPDATE search_patterns
            SET method = ?,
                path = ?,
                query_param = ?,
                static_params_json = ?,
                form_selector = ?,
                input_selector = ?,
                submit_selector = ?,
                confidence = MAX(confidence, ?),
                source = ?
            WHERE id = ?
            """,
            (
                pattern.method,
                pattern.path,
                pattern.query_param,
                pattern.static_params_json,
                pattern.form_selector,
                pattern.input_selector,
                pattern.submit_selector,
                pattern.confidence,
                pattern.source,
                current.id,
            ),
        )
        conn.commit()
        refreshed = conn.execute(
            "SELECT * FROM search_patterns WHERE id = ?",
            (current.id,),
        ).fetchone()
        return self._row_to_search_pattern(refreshed)

    def get_search_patterns(
        self, domain: str, *, min_confidence: float = 0.0
    ) -> list[SearchPattern]:
        """Get all search patterns for a domain, ordered by confidence desc."""
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT * FROM search_patterns
            WHERE domain = ? AND confidence >= ?
            ORDER BY confidence DESC, success_count DESC
            """,
            (domain, min_confidence),
        ).fetchall()
        return [self._row_to_search_pattern(r) for r in rows]

    def get_best_search_pattern(
        self, domain: str, *, min_confidence: float = 0.3
    ) -> SearchPattern | None:
        """Get the highest-confidence pattern for a domain, if any."""
        patterns = self.get_search_patterns(domain, min_confidence=min_confidence)
        return patterns[0] if patterns else None

    def record_pattern_success(self, pattern_id: int) -> None:
        conn = self._get_conn()
        conn.execute(
            """
            UPDATE search_patterns
            SET success_count = success_count + 1,
                last_success_at = ?,
                confidence = MIN(1.0, confidence + 0.05)
            WHERE id = ?
            """,
            (_now_iso(), pattern_id),
        )
        conn.commit()

    def record_pattern_failure(self, pattern_id: int) -> None:
        conn = self._get_conn()
        conn.execute(
            """
            UPDATE search_patterns
            SET fail_count = fail_count + 1,
                last_failure_at = ?,
                confidence = MAX(0.0, confidence - 0.15)
            WHERE id = ?
            """,
            (_now_iso(), pattern_id),
        )
        conn.commit()

    # ── CrawlObservation ──

    def add_observation(self, obs: CrawlObservation) -> CrawlObservation:
        conn = self._get_conn()
        cur = conn.execute(
            """
            INSERT INTO crawl_observations
                (domain, keyword, listing_url, product_count,
                 extracted_count, status, observed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                obs.domain,
                obs.keyword,
                obs.listing_url,
                obs.product_count,
                obs.extracted_count,
                obs.status,
                obs.observed_at or _now_iso(),
            ),
        )
        conn.commit()
        obs.id = cur.lastrowid
        return obs

    def get_observations(
        self, domain: str, *, keyword: str | None = None, limit: int = 50
    ) -> list[CrawlObservation]:
        conn = self._get_conn()
        if keyword:
            rows = conn.execute(
                """
                SELECT * FROM crawl_observations
                WHERE domain = ? AND keyword = ?
                ORDER BY observed_at DESC LIMIT ?
                """,
                (domain, keyword, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM crawl_observations
                WHERE domain = ?
                ORDER BY observed_at DESC LIMIT ?
                """,
                (domain, limit),
            ).fetchall()
        return [self._row_to_observation(r) for r in rows]

    # ── ProductUrlPattern ──

    def add_product_url_pattern(self, pattern: ProductUrlPattern) -> ProductUrlPattern:
        self._ensure_profile(pattern.domain)
        conn = self._get_conn()
        cur = conn.execute(
            """
            INSERT INTO product_url_patterns
                (domain, positive_path_hint, negative_path_hint,
                 confidence, source, observed_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                pattern.domain,
                pattern.positive_path_hint,
                pattern.negative_path_hint,
                pattern.confidence,
                pattern.source,
                pattern.observed_at or _now_iso(),
            ),
        )
        conn.commit()
        pattern.id = cur.lastrowid
        return pattern

    def get_product_url_patterns(self, domain: str) -> list[ProductUrlPattern]:
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT * FROM product_url_patterns
            WHERE domain = ?
            ORDER BY confidence DESC
            """,
            (domain,),
        ).fetchall()
        return [self._row_to_product_url_pattern(r) for r in rows]

    # ── Blocked Domains ──

    def add_blocked_domain(self, domain: str, reason: str = "") -> None:
        """Add a domain to the blacklist. Stored as normalized domain."""
        from price_crawler.core.input_parser import normalize_domain

        norm = normalize_domain(domain)
        conn = self._get_conn()
        conn.execute(
            """
            INSERT INTO blocked_domains (domain, reason, blocked_at)
            VALUES (?, ?, ?)
            ON CONFLICT(domain) DO UPDATE SET
                reason = excluded.reason,
                blocked_at = excluded.blocked_at
            """,
            (norm, reason, _now_iso()),
        )
        conn.commit()

    def remove_blocked_domain(self, domain: str) -> None:
        """Remove a domain from the blacklist."""
        from price_crawler.core.input_parser import normalize_domain

        try:
            norm = normalize_domain(domain)
        except ValueError:
            norm = domain.strip().lower()
        conn = self._get_conn()
        conn.execute(
            "DELETE FROM blocked_domains WHERE domain = ?",
            (norm,),
        )
        conn.commit()

    def get_blocked_domains(self) -> list[str]:
        """Get all blocked domains, ordered alphabetically."""
        conn = self._get_conn()
        rows = conn.execute("SELECT domain FROM blocked_domains ORDER BY domain").fetchall()
        return [r["domain"] for r in rows]

    def is_domain_blocked(self, domain: str) -> bool:
        """Check if a domain or its parent domains are blocked."""
        from price_crawler.core.input_parser import normalize_domain

        try:
            norm = normalize_domain(domain)
        except ValueError:
            norm = domain.strip().lower()

        # Check exact match
        conn = self._get_conn()
        row = conn.execute(
            "SELECT 1 FROM blocked_domains WHERE domain = ? LIMIT 1",
            (norm,),
        ).fetchone()
        if row is not None:
            return True

        # Check parents
        parts = norm.split(".")
        for i in range(1, len(parts)):
            parent = ".".join(parts[i:])
            row = conn.execute(
                "SELECT 1 FROM blocked_domains WHERE domain = ? LIMIT 1",
                (parent,),
            ).fetchone()
            if row is not None:
                return True
        return False

    # ── Bulk / Utility ──

    def seed_from_site_search_patterns(self, patterns: dict[str, str]) -> int:
        """Seed the DB from the legacy ``_PATTERNS`` dict in site_search.py.

        Only inserts if the domain+url_template combo doesn't already exist.
        Returns the number of newly inserted patterns.
        """
        count = 0
        for domain, url_template in patterns.items():
            # Ensure domain profile exists
            if not self.get_profile(domain):
                self.upsert_profile(DomainProfile(domain=domain, confidence=0.7, notes="seeded"))

            # Check if this exact template already exists
            existing = self.get_search_patterns(domain)
            if any(p.url_template == url_template for p in existing):
                continue

            self.add_search_pattern(
                SearchPattern(
                    domain=domain,
                    method="url_template",
                    url_template=url_template,
                    confidence=0.7,
                    source="seed",
                )
            )
            count += 1
        return count

    def stats(self) -> dict:
        """Return summary statistics about the knowledge base."""
        conn = self._get_conn()
        profiles = conn.execute("SELECT COUNT(*) FROM domain_profiles").fetchone()[0]
        patterns = conn.execute("SELECT COUNT(*) FROM search_patterns").fetchone()[0]
        observations = conn.execute("SELECT COUNT(*) FROM crawl_observations").fetchone()[0]
        url_patterns = conn.execute("SELECT COUNT(*) FROM product_url_patterns").fetchone()[0]
        return {
            "domain_profiles": profiles,
            "search_patterns": patterns,
            "crawl_observations": observations,
            "product_url_patterns": url_patterns,
            "db_path": str(self._db_path),
        }

    # ── Row mappers ──

    def _ensure_profile(self, domain: str) -> None:
        if not self.get_profile(domain):
            self.upsert_profile(DomainProfile(domain=domain))

    @staticmethod
    def _row_to_profile(row: sqlite3.Row) -> DomainProfile:
        keys = row.keys()
        return DomainProfile(
            id=row["id"],
            domain=row["domain"],
            last_seen_at=row["last_seen_at"],
            confidence=row["confidence"],
            total_success_count=row["total_success_count"],
            total_fail_count=row["total_fail_count"],
            notes=row["notes"],
            serp_verified_count=row["serp_verified_count"] if "serp_verified_count" in keys else 0,
            serp_match_count=row["serp_match_count"] if "serp_match_count" in keys else 0,
            serp_fail_count=row["serp_fail_count"] if "serp_fail_count" in keys else 0,
        )

    @staticmethod
    def _row_to_search_pattern(row: sqlite3.Row) -> SearchPattern:
        return SearchPattern(
            id=row["id"],
            domain=row["domain"],
            method=row["method"],
            path=row["path"],
            query_param=row["query_param"],
            static_params_json=row["static_params_json"],
            form_selector=row["form_selector"],
            input_selector=row["input_selector"],
            submit_selector=row["submit_selector"],
            url_template=row["url_template"],
            confidence=row["confidence"],
            success_count=row["success_count"],
            fail_count=row["fail_count"],
            last_success_at=row["last_success_at"],
            last_failure_at=row["last_failure_at"],
            source=row["source"],
        )

    @staticmethod
    def _row_to_observation(row: sqlite3.Row) -> CrawlObservation:
        return CrawlObservation(
            id=row["id"],
            domain=row["domain"],
            keyword=row["keyword"],
            listing_url=row["listing_url"],
            product_count=row["product_count"],
            extracted_count=row["extracted_count"],
            status=row["status"],
            observed_at=row["observed_at"],
        )

    @staticmethod
    def _row_to_product_url_pattern(
        row: sqlite3.Row,
    ) -> ProductUrlPattern:
        return ProductUrlPattern(
            id=row["id"],
            domain=row["domain"],
            positive_path_hint=row["positive_path_hint"],
            negative_path_hint=row["negative_path_hint"],
            confidence=row["confidence"],
            source=row["source"],
            observed_at=row["observed_at"],
        )

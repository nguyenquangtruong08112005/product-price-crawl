"""Inspect the local domain knowledge SQLite database."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from price_crawler.domain import DomainKnowledgeRepository


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect domain profiles, search patterns, and observations.",
    )
    parser.add_argument(
        "--db",
        default="data/domain_knowledge.sqlite3",
        help="Path to the SQLite knowledge database.",
    )
    parser.add_argument(
        "--domain",
        help="Optional domain to inspect in detail.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum observations to print for --domain.",
    )
    parser.add_argument(
        "--reset-domain",
        help="Delete learned knowledge for one domain so the crawler relearns it.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm --reset-domain without an interactive prompt.",
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    repo = DomainKnowledgeRepository(Path(args.db))
    try:
        if args.reset_domain:
            if not args.yes:
                raise SystemExit("Refusing reset without --yes.")
            counts = repo.delete_domain(args.reset_domain)
            print(
                json.dumps(
                    {"reset_domain": args.reset_domain, "deleted": counts},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        payload: dict[str, object] = {"stats": repo.stats()}
        if args.domain:
            payload.update(
                {
                    "profile": (
                        asdict(profile) if (profile := repo.get_profile(args.domain)) else None
                    ),
                    "search_patterns": [
                        asdict(pattern) for pattern in repo.get_search_patterns(args.domain)
                    ],
                    "product_url_patterns": [
                        asdict(pattern) for pattern in repo.get_product_url_patterns(args.domain)
                    ],
                    "observations": [
                        asdict(obs) for obs in repo.get_observations(args.domain, limit=args.limit)
                    ],
                }
            )
        else:
            payload["profiles"] = [asdict(profile) for profile in repo.list_profiles()]

        print(json.dumps(payload, ensure_ascii=False, indent=2))
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

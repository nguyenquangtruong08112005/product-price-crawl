from __future__ import annotations

import re
from urllib.parse import urlparse

DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$",
    re.IGNORECASE,
)


def parse_keywords(raw_text: str, *, dedupe_exact: bool = True) -> list[str]:
    keywords: list[str] = []
    seen: set[str] = set()

    for line in raw_text.splitlines():
        keyword = " ".join(line.strip().split())
        if not keyword:
            continue
        key = keyword.casefold()
        if dedupe_exact and key in seen:
            continue
        seen.add(key)
        keywords.append(keyword)

    return keywords


def normalize_domain(value: str) -> str:
    raw = value.strip().lower()
    if not raw:
        raise ValueError("Domain is empty")

    if "://" not in raw:
        raw = f"https://{raw}"

    parsed = urlparse(raw)
    domain = parsed.netloc.split("@")[-1].split(":")[0].strip(".")
    if domain.startswith("www."):
        domain = domain[4:]

    if not DOMAIN_RE.match(domain):
        raise ValueError(f"Invalid domain: {value}")

    return domain


def parse_domains(raw_text: str, *, max_domains: int = 10) -> list[str]:
    domains: list[str] = []
    seen: set[str] = set()

    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        domain = normalize_domain(line)
        if domain in seen:
            continue
        seen.add(domain)
        domains.append(domain)
        if len(domains) >= max_domains:
            break

    return domains

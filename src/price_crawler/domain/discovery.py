"""Discover a site's own search behavior from its homepage UI."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote_plus, urlparse, urlunparse

from price_crawler.core.constants import TIMEOUTS
from price_crawler.core.input_parser import normalize_domain
from price_crawler.domain.knowledge import SearchPattern
from price_crawler.domain.modal import ModalDismissalService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SearchDiscoveryResult:
    """The observed result of a live homepage search attempt."""

    domain: str
    keyword: str
    listing_url: str = ""
    html: str | None = None
    pattern: SearchPattern | None = None
    status: str = "not_found"
    error: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.listing_url and self.html)


_SUBMIT_SEARCH_SCRIPT = """
(keyword) => {
  const searchTokens = [
    "search", "tim", "tim kiem", "keyword", "san pham", "product"
  ];
  const badTokens = [
    "newsletter", "email", "login", "register", "warranty",
    "bao hanh", "order", "don hang", "phone", "tel"
  ];

  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style &&
      style.visibility !== "hidden" &&
      style.display !== "none" &&
      rect.width > 0 &&
      rect.height > 0;
  };

  const norm = (value) => (value || "")
    .normalize("NFD")
    .replace(/[\\u0300-\\u036f]/g, "")
    .toLowerCase();

  const scoreInput = (input) => {
    if (!visible(input)) return -1000;
    const type = norm(input.getAttribute("type"));
    if (["hidden", "password", "email", "tel", "number"].includes(type)) {
      return -1000;
    }

    const attrs = norm([
      input.getAttribute("type"),
      input.getAttribute("name"),
      input.getAttribute("id"),
      input.getAttribute("placeholder"),
      input.getAttribute("aria-label"),
      input.getAttribute("class")
    ].join(" "));
    if (badTokens.some((token) => attrs.includes(token))) return -1000;

    let score = 0;
    if (type === "search") score += 80;
    for (const token of searchTokens) {
      if (attrs.includes(token)) score += 30;
    }
    const form = input.closest("form");
    if (form) {
      const formAttrs = norm([
        form.getAttribute("action"),
        form.getAttribute("role"),
        form.getAttribute("class"),
        form.getAttribute("id")
      ].join(" "));
      for (const token of searchTokens) {
        if (formAttrs.includes(token)) score += 15;
      }
      if (badTokens.some((token) => formAttrs.includes(token))) score -= 100;
    }
    return score;
  };

  const inputs = Array.from(document.querySelectorAll(
    "input[type='search'], input[type='text'], input:not([type]), input[name], input[placeholder]"
  ));
  const ranked = inputs
    .map((input) => ({ input, score: scoreInput(input) }))
    .filter((item) => item.score > 0)
    .sort((a, b) => b.score - a.score);

  if (!ranked.length) {
    return { submitted: false, reason: "no_search_input" };
  }

  const input = ranked[0].input;
  input.focus();
  input.value = "";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.value = keyword;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));

  const form = input.closest("form");
  if (form) {
    if (typeof form.requestSubmit === "function") {
      form.requestSubmit();
    } else {
      form.submit();
    }
    return { submitted: true, reason: "form_submit" };
  }

  input.dispatchEvent(new KeyboardEvent("keydown", {
    key: "Enter",
    code: "Enter",
    keyCode: 13,
    which: 13,
    bubbles: true
  }));
  return { submitted: true, reason: "enter_key" };
}
"""


class SearchPatternDiscoverer:
    """Find and submit a site's search UI, then learn its URL pattern."""

    def __init__(
        self,
        modal_service: ModalDismissalService | None = None,
    ) -> None:
        self._modal_service = modal_service or ModalDismissalService()

    async def discover(self, page, domain: str, keyword: str) -> SearchDiscoveryResult:
        """Open the homepage, submit *keyword*, and return observed listing data."""
        try:
            norm_domain = normalize_domain(domain)
        except ValueError as exc:
            return SearchDiscoveryResult(domain=domain, keyword=keyword, error=str(exc))

        homepage = f"https://{norm_domain}"
        try:
            await page.goto(
                homepage,
                wait_until="domcontentloaded",
                timeout=TIMEOUTS.navigation_ms,
            )
            await page.wait_for_timeout(TIMEOUTS.post_nav_wait_ms)
            await self._modal_service.dismiss(page)

            raw = await page.evaluate(_SUBMIT_SEARCH_SCRIPT, keyword)
            if not isinstance(raw, dict) or not raw.get("submitted"):
                reason = raw.get("reason") if isinstance(raw, dict) else "invalid_result"
                return SearchDiscoveryResult(
                    domain=norm_domain,
                    keyword=keyword,
                    status=str(reason or "not_found"),
                )

            await page.wait_for_load_state("domcontentloaded", timeout=TIMEOUTS.navigation_ms)
            await page.wait_for_timeout(TIMEOUTS.spa_render_wait_ms)
            try:
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
                await page.wait_for_timeout(TIMEOUTS.scroll_wait_ms)
            except Exception:
                logger.debug("Search discovery: scroll wait failed", exc_info=True)

            listing_url = getattr(page, "url", "")
            html = await page.content()
            pattern = pattern_from_url(norm_domain, listing_url, keyword)
            return SearchDiscoveryResult(
                domain=norm_domain,
                keyword=keyword,
                listing_url=listing_url,
                html=html,
                pattern=pattern,
                status="ok",
            )
        except Exception as exc:
            logger.exception("Search UI discovery failed. domain=%s keyword=%s", domain, keyword)
            return SearchDiscoveryResult(
                domain=norm_domain,
                keyword=keyword,
                status="error",
                error=str(exc),
            )


def pattern_from_url(domain: str, url: str, keyword: str) -> SearchPattern | None:
    """Infer a reusable search URL pattern from an observed result URL."""
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return None

    observed_domain = parsed.netloc.lower().removeprefix("www.")
    expected_domain = normalize_domain(domain)
    if observed_domain != expected_domain:
        return None

    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    if not pairs:
        return None

    query_param = _find_keyword_param(pairs, keyword)
    if not query_param:
        return None

    static_params = {key: value for key, value in pairs if key != query_param}
    query_parts = []
    for key, value in pairs:
        if key == query_param:
            query_parts.append(f"{quote_plus(key)}={{q}}")
        else:
            query_parts.append(f"{quote_plus(key)}={quote_plus(value)}")

    template_query = "&".join(query_parts)
    template = urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path or "/",
            "",
            template_query,
            "",
        )
    )

    return SearchPattern(
        domain=expected_domain,
        method="ui_form_submit",
        path=parsed.path or "/",
        query_param=query_param,
        static_params_json=json.dumps(static_params, ensure_ascii=True, sort_keys=True),
        url_template=template,
        confidence=0.65,
        source="discovered",
    )


def _find_keyword_param(pairs: list[tuple[str, str]], keyword: str) -> str | None:
    target = _normalize_query_value(keyword)
    for key, value in pairs:
        value_norm = _normalize_query_value(value)
        if value_norm == target:
            return key
        if target and target in value_norm:
            return key
    return None


def _normalize_query_value(value: str) -> str:
    return " ".join(value.replace("+", " ").strip().lower().split())

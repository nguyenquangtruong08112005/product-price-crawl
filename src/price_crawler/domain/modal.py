"""Safe modal and overlay dismissal helpers for domain search discovery."""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ModalDismissalResult:
    """Result returned after a best-effort modal dismissal attempt."""

    attempted: bool = False
    dismissed: bool = False
    reason: str = ""
    matched_text: str = ""


_DISMISS_SCRIPT = """
() => {
  const textTokens = [
    "close", "dismiss", "skip", "later", "no thanks", "accept",
    "dong", "bo qua", "de sau", "khong", "toi da hieu"
  ];
  const attrTokens = ["close", "dismiss", "modal-close", "popup-close"];
  const selector = [
    "button",
    "a",
    "[role='button']",
    "[aria-label]",
    ".close",
    ".btn-close",
    ".modal-close",
    ".popup-close",
    ".fancybox-close-small"
  ].join(",");

  const isVisible = (el) => {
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
    .toLowerCase()
    .trim();

  const nodes = Array.from(document.querySelectorAll(selector));
  for (const node of nodes) {
    if (!isVisible(node)) continue;
    const text = norm(node.innerText || node.textContent || node.value);
    const attrs = norm([
      node.getAttribute("aria-label"),
      node.getAttribute("title"),
      node.getAttribute("class")
    ].join(" "));
    const textMatch = textTokens.some((token) => text.includes(token));
    const attrMatch = attrTokens.some((token) => attrs.includes(token));
    if (!textMatch && !attrMatch) continue;
    node.click();
    return {
      attempted: true,
      dismissed: true,
      reason: attrMatch ? "attribute_match" : "text_match",
      matchedText: text || attrs
    };
  }

  return {
    attempted: true,
    dismissed: false,
    reason: "no_safe_control",
    matchedText: ""
  };
}
"""


class ModalDismissalService:
    """Best-effort strategy for closing overlays without submitting forms."""

    async def dismiss(self, page) -> ModalDismissalResult:
        """Try safe dismissal actions on a Playwright-like page."""
        attempted = False
        try:
            keyboard = getattr(page, "keyboard", None)
            if keyboard is not None:
                attempted = True
                await keyboard.press("Escape")
        except Exception:
            logger.debug("Modal dismiss: Escape press failed", exc_info=True)

        try:
            raw = await page.evaluate(_DISMISS_SCRIPT)
        except Exception:
            logger.debug("Modal dismiss: DOM script failed", exc_info=True)
            return ModalDismissalResult(
                attempted=attempted,
                dismissed=False,
                reason="script_failed" if attempted else "not_attempted",
            )

        if not isinstance(raw, dict):
            return ModalDismissalResult(
                attempted=True,
                dismissed=False,
                reason="invalid_script_result",
            )

        return ModalDismissalResult(
            attempted=bool(raw.get("attempted", True)),
            dismissed=bool(raw.get("dismissed", False)),
            reason=str(raw.get("reason") or ""),
            matched_text=str(raw.get("matchedText") or ""),
        )

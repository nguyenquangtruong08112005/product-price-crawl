"""Centralized application constants.

Stable values that rarely change between releases.  Runtime-learned
domain knowledge (site search patterns, excluded domains, crawl
observations) belongs in SQLite — see Phase 2 of the redesign plan.
"""

from __future__ import annotations

from dataclasses import dataclass

# ── Browser Defaults ──────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class BrowserDefaults:
    locale: str = "vi-VN"
    timezone: str = "Asia/Ho_Chi_Minh"
    viewport_width: int = 1366
    viewport_height: int = 768
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/136.0.0.0 Safari/537.36"
    )


BROWSER = BrowserDefaults()


# ── Timeouts ──────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Timeouts:
    """All timeout values used across the application."""

    navigation_ms: int = 30_000
    http_client_s: int = 20
    spa_render_wait_ms: int = 2_000
    post_nav_wait_ms: int = 800
    scroll_wait_ms: int = 1_500
    js_settle_ms: int = 1_500
    body_text_ms: int = 10_000


TIMEOUTS = Timeouts()


# ── Concurrency ───────────────────────────────────────────────────

DEFAULT_CONCURRENCY = 3
MAX_CONCURRENCY = 5


# ── Price Validation ──────────────────────────────────────────────

MIN_CREDIBLE_PRICE = 50_000
PRICE_RANGE_MIN = 1_000
PRICE_RANGE_MAX = 500_000_000


# ── Anti-Bot / Browser Recycling ──────────────────────────────────

MAX_PAGES_PER_BROWSER = 50
MAX_SEARCHES_PER_BROWSER = 15
CAPTCHA_COOLDOWN_S = 90.0
MAX_CAPTCHA_STRIKES = 3
MIN_SEARCH_DELAY_S = 3.0
MAX_SEARCH_DELAY_S = 7.0


# ── Crawler Status Strings ────────────────────────────────────────

PRICE_NOT_FOUND = "Không có sản phẩm"
PRICE_CONTACT = "Liên hệ"
PRICE_DISCONTINUED = "Ngừng KD"
PRICE_BLOCKED = "Bị chặn"
PRICE_ERROR = "Lỗi"


# ── Detection Phrases ────────────────────────────────────────────

# Contact/call-for-price phrases — used in price value cleaning.
CONTACT_KEYWORDS: tuple[str, ...] = (
    "liên hệ",
    "lien he",
    "call",
    "gọi ngay",
    "gọi để biết giá",
    "hết hàng",
    "tạm hết hàng",
    "tam het hang",
    "ngừng kinh doanh",
)

# Contact phrases — used to detect "Liên hệ" in price zones on pages.
CONTACT_PHRASES: tuple[str, ...] = (
    "liên hệ",
    "lien he",
    "hàng sắp về",
    "hang sap ve",
    "liên hệ để có giá",
    "gọi để biết giá",
    "goi de biet gia",
    "vui lòng liên hệ",
    "call for price",
    "contact for price",
    "giá: liên hệ",
    "giá liên hệ",
)

# Discontinued product phrases.
DISCONTINUED_PHRASES: tuple[str, ...] = (
    "ngừng kinh doanh",
    "ngung kinh doanh",
    "sản phẩm đã ngừng",
    "san pham da ngung",
    "đã ngừng bán",
    "ngừng sản xuất",
    "ngung san xuat",
    "discontinued",
    "no longer available",
    "không còn kinh doanh",
)

# Soft-404 phrases — page returns HTTP 200 but shows error content.
SOFT_404_PHRASES: tuple[str, ...] = (
    "không tìm thấy trang",
    "trang không tồn tại",
    "page not found",
    "404 not found",
    "không tồn tại",
    "this page could not be found",
    "the page you requested was not found",
    "sản phẩm không tồn tại",
    "sản phẩm đã bị xóa",
    "sản phẩm ngừng kinh doanh",
    "ngừng kinh doanh",
    "hết hàng",
)

# Bot challenge / blocked page signatures.
CHALLENGE_SIGNATURES: tuple[str, ...] = (
    "just a moment",
    "cf_chl_opt",
    "cf-browser-verification",
    "challenges.cloudflare.com",
    "please verify you are a human",
    "access denied",
    "managed challenge",
    "ray id",
    "captcha",
    "unusual traffic",
    "our systems have detected unusual traffic",
    "please wait while we verify",
)

# Subset used for Google search page block detection.
GOOGLE_BLOCKED_PATTERNS: tuple[str, ...] = (
    "captcha",
    "unusual traffic",
    "our systems have detected unusual traffic",
    "detected unusual traffic",
)

# Blocked resource types to abort in browser routing.
BLOCKED_RESOURCE_TYPES: frozenset[str] = frozenset({"image", "media", "font"})


# ── HTTP Headers ──────────────────────────────────────────────────

HTTP_HEADERS: dict[str, str] = {
    "User-Agent": BROWSER.user_agent,
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
    # Avoid requesting Brotli here. Some Python/httpx installs do not decode
    # it, which leaves compressed bytes in resp.text and makes valid pages look
    # like unreadable garbage.
    "Accept-Encoding": "gzip, deflate",
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Cache-Control": "max-age=0",
}


# ── Logging ───────────────────────────────────────────────────────

LOG_MAX_BYTES = 2_000_000
LOG_BACKUP_COUNT = 5
LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


# ── Excel Output ──────────────────────────────────────────────────

MAX_EXCEL_RESULTS = 50
MAX_PRODUCTS_PER_DOMAIN_KEYWORD = 50

"""First-Party Privacy-Preserving Server-Side Analytics & Admin Dashboard Service (`M6a`, `M6b`).

Guarantees:
- Zero external tracking scripts and zero analytics cookies (no cookie banner required).
- Zero raw IP address storage: raw client IP is used strictly in memory during
  HMAC-SHA256 computation against a daily rotating 32-byte CSPRNG salt stored in
  `daily_visitor_salts` (auto-purged after 48 hours).
- `X-Forwarded-For` is trusted ONLY when `remote_addr` is local loopback (`127.0.0.1` / `::1`),
  preventing header spoofing on direct connections.
- Strict client beacon allowlist + PII key rejection + per-visitor rolling rate limit.
- Owner-only admin analytics queries (daily searches, popular holidays & destinations,
  airline mode split, zero-result searches, 5-step chronological & raw conversion funnel,
  and CSV export with formula-injection neutralization).
"""

from __future__ import annotations

from collections import deque
import csv
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import hashlib
import hmac
import io
import ipaddress
import json
import math
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Optional
import urllib.parse
from zoneinfo import ZoneInfo

from backend.app.auth_service import GoogleOAuthService, sha256_hex
from backend.app.providers.elal_rbd_client import METRO_IATA_EXPANSION
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import DESTINATION_CATALOG


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _now_iso() -> str:
    return _utc_now().isoformat().replace("+00:00", "Z")


def _today_utc() -> str:
    return _utc_now().date().isoformat()


_ALLOWED_BEACON_EVENTS: frozenset[str] = frozenset(
    {"open_proposal", "outbound_booking_click", "page_visit", "alert_opened"}
)

_ALL_VALID_EVENTS: frozenset[str] = frozenset(
    {
        "page_visit",
        "search_executed",
        "open_proposal",
        "gmail_signin",
        "outbound_booking_click",
        "proposal_saved",
        "proposal_shared",
        "proposal_emailed",
        "alert_created",
        "alert_triggered",
        "alert_opened",
    }
)

_VALID_OUTBOUND_TARGETS: frozenset[str] = frozenset(
    {"ELAL_BOOKING", "ELAL_RBD_VERIFY", "GOOGLE_FLIGHTS"}
)

_VALID_VIEWPORTS: frozenset[str] = frozenset({"mobile", "tablet", "desktop"})

_VALID_UA_FAMILIES: frozenset[str] = frozenset(
    {"chrome", "safari", "firefox", "edge", "mobile_app", "other"}
)

_VALID_DISPLAY_MODES: frozenset[str] = frozenset({"pwa", "browser"})

_UTM_KEYS: tuple[str, ...] = (
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_content",
    "utm_term",
)
_UTM_DISALLOWED_CHARS_RE = re.compile(r"[\x00-\x1f\x7f<>\"'`]+")


def normalize_utm_value(raw: Any, *, strict_reject_pii: bool = False) -> Optional[str]:
    """Normalize a single UTM parameter value without ever accepting PII."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        if strict_reject_pii:
            raise AnalyticsError(400, "UTM parameters must be strings.", error_code="invalid_utm")
        return None
    cleaned = _UTM_DISALLOWED_CHARS_RE.sub("", raw).strip().lower()
    if not cleaned:
        return None
    if "@" in cleaned and "." in cleaned:
        if strict_reject_pii:
            raise AnalyticsError(
                400,
                "Email-like values are not allowed in UTM parameters.",
                error_code="pii_forbidden",
            )
        return None
    cleaned = re.sub(r"\s+", "_", cleaned)
    return cleaned[:80]

_REFERRER_SELF_HOSTS: frozenset[str] = frozenset(
    {"bonusflights.co.il", "www.bonusflights.co.il", "localhost", "testserver"}
)

# OAuth identity providers that appear as `document.referrer` when returning from sign-in
_REFERRER_OAUTH_BOUNCE_HOSTS: frozenset[str] = frozenset(
    {"accounts.google.com"}
)

_REFERRER_CANONICAL_MAP: dict[str, str] = {
    "l.facebook.com": "facebook.com",
    "lm.facebook.com": "facebook.com",
    "m.facebook.com": "facebook.com",
    "mbasic.facebook.com": "facebook.com",
    "mobile.facebook.com": "facebook.com",
    "touch.facebook.com": "facebook.com",
    "web.facebook.com": "facebook.com",
    "fb.com": "facebook.com",
    "t.co": "x.com",
    "twitter.com": "x.com",
    "mobile.twitter.com": "x.com",
    "m.twitter.com": "x.com",
    "l.instagram.com": "instagram.com",
    "lm.instagram.com": "instagram.com",
    "m.instagram.com": "instagram.com",
    "l.messenger.com": "messenger.com",
    "m.me": "messenger.com",
    "web.whatsapp.com": "whatsapp.com",
    "wa.me": "whatsapp.com",
    "l.wl.co": "whatsapp.com",
    "telegram.me": "t.me",
    "web.telegram.org": "t.me",
    "t.me": "t.me",
    "m.youtube.com": "youtube.com",
    "youtu.be": "youtube.com",
    "out.reddit.com": "reddit.com",
    "old.reddit.com": "reddit.com",
    "np.reddit.com": "reddit.com",
    "lnkd.in": "linkedin.com",
    "google.co.il": "google.com",
    "google.co.uk": "google.com",
    "google.de": "google.com",
    "google.fr": "google.com",
    "google.ca": "google.com",
    "google.com.au": "google.com",
    "m.google.com": "google.com",
    "encrypted.google.com": "google.com",
    "com.google.android.googlequicksearchbox": "google.com",
    "com.google.android.gm": "mail.google.com",
    "com.whatsapp": "whatsapp.com",
    "org.telegram.messenger": "t.me",
    "com.facebook.katana": "facebook.com",
    "com.facebook.orca": "messenger.com",
    "com.instagram.android": "instagram.com",
}

_REFERRER_HOST_RE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$")

_SECONDARY_AIRPORT_TO_METRO: dict[str, str] = {
    "CIA": "ROM",
    "LGW": "LON",
    "ORY": "PAR",
    "HND": "TYO",
    "LIN": "MIL",
    "BGY": "MIL",
}

_AIRPORT_TO_METRO_MAP: dict[str, str] = dict(_SECONDARY_AIRPORT_TO_METRO)
for _metro_code, _airports in METRO_IATA_EXPANSION.items():
    _m_up = str(_metro_code).strip().upper()
    for _ap in _airports:
        _AIRPORT_TO_METRO_MAP[str(_ap).strip().upper()] = _m_up

_ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")
_ISRAEL_WEEKDAYS: tuple[tuple[int, str, str, bool], ...] = (
    (0, "א׳", "Sun", False),
    (1, "ב׳", "Mon", False),
    (2, "ג׳", "Tue", True),
    (3, "ד׳", "Wed", False),
    (4, "ה׳", "Thu", False),
    (5, "ו׳", "Fri", False),
    (6, "ש׳", "Sat", False),
)
_ALL_TIME_ANCHOR_DATE: str = "2025-01-01"

_PII_FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {
        "email",
        "mail",
        "user_email",
        "notification_email",
        "name",
        "display_name",
        "full_name",
        "phone",
        "tel",
        "ip",
        "ip_address",
        "client_ip",
        "remote_addr",
        "x_forwarded_for",
        "x-forwarded-for",
        "cookie",
        "cookies",
        "token",
        "csrf",
        "csrf_token",
        "session",
        "authorization",
        "password",
        "secret",
    }
)

_BOT_UA_TOKENS: tuple[str, ...] = (
    "bot",
    "crawler",
    "spider",
    "headless",
    "curl/",
    "python-urllib",
    "python-requests",
    "uptime",
    "healthcheck",
    "googlebot",
    "bingbot",
    "duckduckbot",
    "slurp",
    "yandexbot",
    "baiduspider",
    "pingdom",
    "monitoring",
    # R2 hardened bot, HTTP client, scanner, preview & headless browser tokens
    "go-http-client",
    "wget",
    "httpx",
    "aiohttp",
    "axios",
    "zgrab",
    "censys",
    "shodan",
    "nuclei",
    "nmap",
    "whatsapp",
    "telegram",
    "facebookexternalhit",
    "applebot",
    "gptbot",
    "claudebot",
    "bytespider",
    "semrush",
    "ahrefs",
    "lighthouse",
    "playwright",
    "puppeteer",
    "selenium",
    # Meta/Facebook, link-preview & headless/AI crawler tokens
    "meta-externalagent",
    "meta-externalfetcher",
    "facebot",
    "facebookcatalog",
    "instagrambot",
    "twitterbot",
    "bingpreview",
    "embedly",
    "skypeuripreview",
    "pinterest",
    "redditbot",
    "amazonbot",
    "oai-searchbot",
    "chatgpt-user",
    "perplexitybot",
    "ccbot",
    "scrapy",
    "cypress",
    "phantomjs",
    "electron/",
)

_PAGE_VISIT_DEDUPE_MINUTES: int = 30
_NON_AUTOLOAD_SQL: str = (
    "COALESCE(CASE WHEN json_valid(metadata_json) "
    "THEN json_extract(metadata_json, '$.trigger') ELSE '' END, '') != 'autoload'"
)
_NON_AUTOLOAD_UE_SQL: str = (
    "COALESCE(CASE WHEN json_valid(ue.metadata_json) "
    "THEN json_extract(ue.metadata_json, '$.trigger') ELSE '' END, '') != 'autoload'"
)
_NON_AUTOLOAD_UE2_SQL: str = (
    "COALESCE(CASE WHEN json_valid(ue2.metadata_json) "
    "THEN json_extract(ue2.metadata_json, '$.trigger') ELSE '' END, '') != 'autoload'"
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_LOOPBACK_ADDRS: frozenset[str] = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"})


@dataclass(frozen=True)
class DateRangeSpec:
    """Resolved analytics query date range metadata."""

    start_date: str
    end_date: str
    days: int
    key: str          # "1d" | "7d" | "14d" | "30d" | "90d" | "all" | "custom"
    is_all_time: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_date": self.start_date,
            "end_date": self.end_date,
            "days": self.days,
            "key": self.key,
            "is_all_time": self.is_all_time,
        }


def _parse_utc_datetime(raw: Any) -> Optional[datetime]:
    """Parse an ISO-8601 or SQLite `YYYY-MM-DD HH:MM:SS` timestamp into a UTC-aware datetime."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith(("Z", "z")):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class AnalyticsError(Exception):
    """Structured HTTP-mapped error raised by `AnalyticsService`."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        error_code: str = "analytics_error",
    ) -> None:
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = str(detail)
        self.error_code = str(error_code)


def _normalize_headers(headers: Optional[dict[str, str]]) -> dict[str, str]:
    if not headers:
        return {}
    return {str(k).lower(): str(v) for k, v in headers.items()}


def _parse_host_only(host_or_url: str) -> str:
    raw = str(host_or_url or "").strip()
    if not raw or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in raw):
        return ""
    if "://" in raw:
        try:
            parsed = urllib.parse.urlsplit(raw)
            _ = parsed.port
            if (
                parsed.username is not None
                or parsed.password is not None
                or "@" in parsed.netloc
            ):
                return ""
            return (parsed.hostname or "").strip().lower()
        except ValueError:
            return ""
    if "@" in raw or "/" in raw or "?" in raw or "#" in raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(f"http://{raw}")
        _ = parsed.port
        if (
            parsed.username is not None
            or parsed.password is not None
            or "@" in parsed.netloc
        ):
            return ""
        return (parsed.hostname or "").strip().lower()
    except ValueError:
        return ""


def normalize_referrer_host(
    raw_value: Optional[str],
    *,
    self_hosts: Optional[set[str]] = None,
) -> Optional[str]:
    """Normalize a raw referrer URL/host into a privacy-safe external canonical domain or `None`.

    Strips path/query/port/userinfo, rejects IP literals and self-domains, removes `www.`,
    and folds known social/search redirectors to their canonical domains (while preserving
    `mail.google.com` as distinct from `google.com`).
    """
    if not isinstance(raw_value, str):
        return None
    cleaned = raw_value.strip()
    if not cleaned or cleaned.lower() in ("direct", "none", "null"):
        return None
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned):
        return None
    if "://" in cleaned:
        try:
            parsed_scheme = urllib.parse.urlsplit(cleaned).scheme.lower()
        except ValueError:
            return None
        if parsed_scheme not in ("http", "https", "android-app"):
            return None
    host = _parse_host_only(cleaned)
    if not host:
        return None
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    host = host.lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return None

    effective_self_hosts: set[str] = set(_REFERRER_SELF_HOSTS)
    if self_hosts:
        for sh in self_hosts:
            sh_norm = str(sh or "").strip().lower().rstrip(".")
            if sh_norm.startswith("www."):
                sh_norm = sh_norm[4:]
            if sh_norm:
                effective_self_hosts.add(sh_norm)
    if host in effective_self_hosts or host in _REFERRER_OAUTH_BOUNCE_HOSTS or any(
        "." in sh and host.endswith("." + sh) for sh in effective_self_hosts
    ):
        return None

    if host == "script.googleusercontent.com" or host.endswith("-script.googleusercontent.com"):
        host = "script.google.com"
    else:
        host = _REFERRER_CANONICAL_MAP.get(host, host)
    if len(host) > 120 or ".." in host or not _REFERRER_HOST_RE.match(host):
        return None
    if any(not lbl or lbl.startswith("-") or lbl.endswith("-") for lbl in host.split(".")):
        return None
    return host


def _csv_safe_cell(val: Any) -> Any:
    """Neutralize Excel/Sheets CSV formula injection (`=`, `+`, `-`, `@`, tab, CR)."""
    if val is None:
        return ""
    if isinstance(val, (int, float)):
        return val
    s = str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


class AnalyticsService:
    """First-party SQLite analytics recorder and owner-only query service."""

    def __init__(
        self,
        repository: SQLiteRepository,
        *,
        beacon_rate_limit_per_min: int = 60,
    ) -> None:
        self.repository = repository
        self.beacon_rate_limit_per_min = int(beacon_rate_limit_per_min)
        self._lock = threading.Lock()
        self._salt_cache: dict[str, str] = {}
        self._last_prune_date: Optional[str] = None
        self._beacon_buckets: dict[str, deque[float]] = {}

    # ------------------------------------------------------------------
    # Privacy & Visitor Daily Hash
    # ------------------------------------------------------------------
    def get_or_create_daily_salt(self, salt_date: Optional[str] = None) -> str:
        """Return the 64-hex-char CSPRNG salt for `salt_date` (UTC YYYY-MM-DD), pruning salts >48h old."""
        target_date = salt_date or _today_utc()
        with self._lock:
            cached = self._salt_cache.get(target_date)
            if cached:
                return cached

        with self.repository.connection() as conn:
            row = conn.execute(
                "SELECT salt_hex FROM daily_visitor_salts WHERE salt_date = ?",
                (target_date,),
            ).fetchone()
            if row is not None and row["salt_hex"]:
                salt_hex = str(row["salt_hex"])
            else:
                salt_hex = secrets.token_hex(32)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO daily_visitor_salts (salt_date, salt_hex, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (target_date, salt_hex, _now_iso()),
                )
                row2 = conn.execute(
                    "SELECT salt_hex FROM daily_visitor_salts WHERE salt_date = ?",
                    (target_date,),
                ).fetchone()
                if row2 is not None and row2["salt_hex"]:
                    salt_hex = str(row2["salt_hex"])

            if self._last_prune_date != target_date:
                cutoff = (date.fromisoformat(target_date) - timedelta(days=2)).isoformat()
                conn.execute(
                    "DELETE FROM daily_visitor_salts WHERE salt_date < ?",
                    (cutoff,),
                )
                self._last_prune_date = target_date

        with self._lock:
            if len(self._salt_cache) > 8:
                self._salt_cache.clear()
            self._salt_cache[target_date] = salt_hex
        return salt_hex

    def prune_old_salts(self, keep_days: int = 2) -> int:
        """Explicitly purge `daily_visitor_salts` older than `keep_days` UTC days."""
        cutoff = (_utc_now().date() - timedelta(days=max(1, int(keep_days)))).isoformat()
        with self.repository.connection() as conn:
            cur = conn.execute(
                "DELETE FROM daily_visitor_salts WHERE salt_date < ?",
                (cutoff,),
            )
            deleted = int(cur.rowcount or 0)
        with self._lock:
            for k in list(self._salt_cache.keys()):
                if k < cutoff:
                    self._salt_cache.pop(k, None)
        return deleted

    @staticmethod
    def extract_client_ip(
        remote_addr: Optional[str],
        request_headers: Optional[dict[str, str]] = None,
    ) -> str:
        """Extract client IP in memory only; trust X-Forwarded-For strictly from loopback proxy."""
        norm_hdrs = _normalize_headers(request_headers)
        r_addr = str(remote_addr or "").strip()
        if r_addr in _LOOPBACK_ADDRS or not r_addr:
            xff = norm_hdrs.get("x-forwarded-for", "").strip()
            if xff:
                leftmost = xff.split(",", 1)[0].strip()
                if leftmost:
                    return leftmost[:64]
            xri = norm_hdrs.get("x-real-ip", "").strip()
            if xri:
                return xri[:64]
        return (r_addr or "127.0.0.1")[:64]

    @staticmethod
    def classify_ua_family(user_agent: str) -> str:
        ua = str(user_agent or "").lower()
        if not ua:
            return "other"
        if "edg/" in ua or "edge/" in ua:
            return "edge"
        if "firefox/" in ua or "fxios/" in ua:
            return "firefox"
        if "chrome/" in ua or "crios/" in ua or "chromium/" in ua:
            return "chrome"
        if "safari/" in ua:
            return "safari"
        if "cfnetwork" in ua or "okhttp" in ua or "wv)" in ua:
            return "mobile_app"
        return "other"

    @staticmethod
    def is_bot_user_agent(user_agent: str) -> bool:
        ua = str(user_agent or "").strip().lower()
        if len(ua) < 12:
            return True
        return any(tok in ua for tok in _BOT_UA_TOKENS)

    @staticmethod
    def is_analytics_ignored_request(
        request_headers: Optional[dict[str, str]] = None,
    ) -> bool:
        norm_hdrs = _normalize_headers(request_headers)
        return norm_hdrs.get("x-analytics-ignore", "").strip().lower() in ("1", "true", "yes")

    @staticmethod
    def is_bot_or_prefetch_request(
        request_headers: Optional[dict[str, str]] = None,
        *,
        http_method: Optional[str] = None,
    ) -> bool:
        if str(http_method or "").strip().upper() == "HEAD":
            return True
        norm_hdrs = _normalize_headers(request_headers)
        sec_purpose = norm_hdrs.get("sec-purpose", "").strip().lower()
        if "prefetch" in sec_purpose or "prerender" in sec_purpose:
            return True
        for purpose_hdr in ("purpose", "x-purpose"):
            p_val = norm_hdrs.get(purpose_hdr, "").strip().lower()
            if "preview" in p_val or "prefetch" in p_val:
                return True
        return AnalyticsService.is_bot_user_agent(norm_hdrs.get("user-agent", ""))

    @staticmethod
    def extract_primary_lang(accept_language: str) -> str:
        raw = str(accept_language or "").strip().lower()
        if not raw:
            return "he"
        primary = raw.split(",", 1)[0].split(";", 1)[0].strip()
        if primary.startswith("he") or primary.startswith("iw"):
            return "he"
        if primary.startswith("en"):
            return "en"
        return "other"

    def compute_visitor_day_hash(
        self,
        *,
        remote_addr: Optional[str] = None,
        request_headers: Optional[dict[str, str]] = None,
        salt_date: Optional[str] = None,
    ) -> str:
        """Compute daily anonymous 32-hex-char visitor hash without storing raw IP."""
        norm_hdrs = _normalize_headers(request_headers)
        target_date = salt_date or _today_utc()
        salt_hex = self.get_or_create_daily_salt(target_date)
        client_ip = self.extract_client_ip(remote_addr, norm_hdrs)
        ua_family = self.classify_ua_family(norm_hdrs.get("user-agent", ""))
        lang = self.extract_primary_lang(norm_hdrs.get("accept-language", ""))
        msg = f"{client_ip}|{ua_family}|{lang}".encode("utf-8")
        digest = hmac.new(bytes.fromhex(salt_hex), msg, hashlib.sha256).hexdigest()
        return digest[:32]

    # ------------------------------------------------------------------
    # Event Recording & Beacon Ingestion
    # ------------------------------------------------------------------
    def _check_beacon_rate_limit(self, visitor_hash: str) -> None:
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            bucket = self._beacon_buckets.setdefault(visitor_hash, deque())
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.beacon_rate_limit_per_min:
                raise AnalyticsError(
                    429,
                    "Analytics beacon rate limit exceeded.",
                    error_code="rate_limit_exceeded",
                )
            bucket.append(now)

    @staticmethod
    def _sanitize_metadata(raw_meta: Any, *, strict_reject_pii: bool = False) -> str:
        if raw_meta is None:
            return "{}"
        if not isinstance(raw_meta, dict):
            if strict_reject_pii:
                raise AnalyticsError(400, "metadata must be a JSON object.", error_code="invalid_metadata")
            return "{}"
        clean: dict[str, Any] = {}
        for k, v in raw_meta.items():
            k_str = str(k).strip()
            k_low = k_str.lower()
            if k_low in _PII_FORBIDDEN_KEYS or any(
                tok in k_low for tok in ("email", "cookie", "token", "password", "secret", "phone")
            ):
                if strict_reject_pii:
                    raise AnalyticsError(
                        400,
                        f"Forbidden PII metadata key: {k_str}",
                        error_code="pii_forbidden",
                    )
                continue
            if isinstance(v, (str, int, float, bool)) or v is None:
                if isinstance(v, str) and "@" in v and "." in v:
                    if strict_reject_pii:
                        raise AnalyticsError(
                            400,
                            "Email-like values are not allowed in analytics metadata.",
                            error_code="pii_forbidden",
                        )
                    continue
                clean[k_str[:48]] = v[:160] if isinstance(v, str) else v
            elif isinstance(v, list):
                clean_items: list[Any] = []
                for item in v[:16]:
                    if isinstance(item, (str, int, float, bool)):
                        if isinstance(item, str) and "@" in item and "." in item:
                            if strict_reject_pii:
                                raise AnalyticsError(
                                    400,
                                    "Email-like values are not allowed in analytics metadata.",
                                    error_code="pii_forbidden",
                                )
                            continue
                        clean_items.append(item[:64] if isinstance(item, str) else item)
                clean[k_str[:48]] = clean_items
        encoded = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 1024:
            if strict_reject_pii:
                raise AnalyticsError(400, "metadata exceeds 1 KB limit.", error_code="metadata_too_large")
            return "{}"
        return encoded

    normalize_referrer_host = staticmethod(normalize_referrer_host)

    def record_event(
        self,
        *,
        event_type: str,
        remote_addr: Optional[str] = None,
        request_headers: Optional[dict[str, str]] = None,
        user_id: Optional[str] = None,
        is_authenticated: Optional[bool] = None,
        calendar_mode: Optional[str] = None,
        date_selection_mode: Optional[str] = None,
        airline_selection_mode: Optional[str] = None,
        holiday_code: Optional[str] = None,
        target_year: Optional[int] = None,
        travel_month: Optional[str] = None,
        destination_iata: Optional[str] = None,
        destinations_list: Optional[list[str]] = None,
        seated_passengers_count: Optional[int] = None,
        results_count: Optional[int] = None,
        bonus_results_count: Optional[int] = None,
        is_zero_result: bool = False,
        is_zero_bonus_seats: bool = False,
        proposal_id: Optional[str] = None,
        outbound_target: Optional[str] = None,
        locale: Optional[str] = None,
        viewport_bucket: Optional[str] = None,
        referrer_host: Optional[str] = None,
        ua_family: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
        skip_bots: bool = True,
        http_method: Optional[str] = None,
        event_date_override: Optional[str] = None,
        created_at_override: Optional[str] = None,
        visitor_day_hash_override: Optional[str] = None,
        raise_on_error: bool = False,
    ) -> Optional[int]:
        """Record a single non-PII telemetry event in `usage_events`."""
        try:
            if event_type not in _ALL_VALID_EVENTS:
                raise AnalyticsError(400, f"Invalid event_type: {event_type!r}")
            norm_hdrs = _normalize_headers(request_headers)
            if self.is_analytics_ignored_request(norm_hdrs):
                return None
            if skip_bots and self.is_bot_or_prefetch_request(norm_hdrs, http_method=http_method):
                return None

            ev_date = (
                event_date_override
                if (event_date_override and _ISO_DATE_RE.match(event_date_override))
                else _today_utc()
            )
            created_at = created_at_override or _now_iso()
            v_hash = visitor_day_hash_override or self.compute_visitor_day_hash(
                remote_addr=remote_addr,
                request_headers=norm_hdrs,
                salt_date=ev_date,
            )

            auth_flag = 1 if (is_authenticated if is_authenticated is not None else bool(user_id)) else 0
            cal_mode = calendar_mode if calendar_mode in ("MOE", "WORKPLACE") else None
            d_mode = (
                date_selection_mode
                if date_selection_mode in ("SPECIFIC_DATES", "HOLIDAY_DIRECT_INTENT")
                else None
            )
            a_mode = (
                airline_selection_mode
                if airline_selection_mode in ("EL_AL_ONLY", "ALL_AIRLINES")
                else None
            )
            h_code = str(holiday_code).strip().upper()[:64] if holiday_code else None
            t_year = (
                int(target_year)
                if (target_year is not None and 2025 <= int(target_year) <= 2035)
                else None
            )
            t_month = (
                str(travel_month).strip()[:7]
                if (travel_month and _ISO_MONTH_RE.match(str(travel_month).strip()[:7]))
                else None
            )
            dest_norm = str(destination_iata).strip().upper()[:16] if destination_iata else None
            dests_json: Optional[str] = None
            if destinations_list is not None:
                norm_list = [
                    str(d).strip().upper()[:16]
                    for d in destinations_list
                    if str(d).strip()
                ][:20]
                dests_json = json.dumps(norm_list, ensure_ascii=False)
                if not dest_norm and norm_list:
                    dest_norm = norm_list[0]

            pax_cnt = (
                max(1, min(12, int(seated_passengers_count)))
                if seated_passengers_count is not None
                else None
            )
            res_cnt = max(0, int(results_count)) if results_count is not None else None
            bon_cnt = max(0, int(bonus_results_count)) if bonus_results_count is not None else None
            out_tgt = outbound_target if outbound_target in _VALID_OUTBOUND_TARGETS else None
            loc = "en" if str(locale or "").strip().lower() == "en" else "he"
            vp = viewport_bucket if viewport_bucket in _VALID_VIEWPORTS else None

            ua_fam: Optional[str] = None
            if ua_family is not None:
                ua_cand = str(ua_family).strip().lower()
                if ua_cand in _VALID_UA_FAMILIES:
                    ua_fam = ua_cand
            if ua_fam is None:
                raw_ua = norm_hdrs.get("user-agent", "").strip()
                if raw_ua:
                    ua_fam = self.classify_ua_family(raw_ua)

            ref_host: Optional[str] = None
            if referrer_host is not None:
                raw_ref_str = str(referrer_host).strip()
                if raw_ref_str.lower() == "direct":
                    ref_host = "direct"
                elif not raw_ref_str:
                    ref_host = "direct" if event_type == "page_visit" else None
                else:
                    self_hosts: set[str] = set()
                    pub_url = GoogleOAuthService.get_public_base_url()
                    if pub_url:
                        pub_h = _parse_host_only(pub_url)
                        if pub_h:
                            self_hosts.add(pub_h)
                    req_h = _parse_host_only(norm_hdrs.get("host", "").split(",", 1)[0].strip())
                    if req_h:
                        self_hosts.add(req_h)
                    norm_ref = normalize_referrer_host(raw_ref_str, self_hosts=self_hosts)
                    ref_host = norm_ref if norm_ref is not None else ("direct" if event_type == "page_visit" else None)

            meta_json = self._sanitize_metadata(metadata, strict_reject_pii=False)

            with self.repository.connection() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO usage_events (
                        event_type, event_date, visitor_day_hash, funnel_session_key,
                        user_id, is_authenticated, calendar_mode, date_selection_mode,
                        airline_selection_mode, holiday_code, target_year, travel_month,
                        destination_iata, destinations_json, seated_passengers_count,
                        results_count, bonus_results_count, is_zero_result, is_zero_bonus_seats,
                        proposal_id, outbound_target, locale, viewport_bucket,
                        referrer_host, ua_family, metadata_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_type,
                        ev_date,
                        v_hash,
                        v_hash,
                        user_id,
                        auth_flag,
                        cal_mode,
                        d_mode,
                        a_mode,
                        h_code,
                        t_year,
                        t_month,
                        dest_norm,
                        dests_json,
                        pax_cnt,
                        res_cnt,
                        bon_cnt,
                        1 if is_zero_result else 0,
                        1 if is_zero_bonus_seats else 0,
                        str(proposal_id)[:128] if proposal_id else None,
                        out_tgt,
                        loc,
                        vp,
                        ref_host,
                        ua_fam,
                        meta_json,
                        created_at,
                    ),
                )
                return int(cur.lastrowid or 0)
        except Exception:
            if raise_on_error:
                raise
            return None

    def ingest_client_beacon(
        self,
        *,
        body: Any,
        request_headers: Optional[dict[str, str]] = None,
        remote_addr: Optional[str] = None,
        session: Optional[dict[str, Any]] = None,
        http_method: Optional[str] = None,
    ) -> Optional[int]:
        """Validate and persist a strict allowlisted first-party client beacon."""
        if not isinstance(body, dict):
            raise AnalyticsError(400, "Beacon body must be a JSON object.", error_code="invalid_body")

        # 1. Payload structure, PII keys, allowlist, metadata & enum checks (400) FIRST
        for k in body.keys():
            if str(k).strip().lower() in _PII_FORBIDDEN_KEYS:
                raise AnalyticsError(400, f"Forbidden PII field: {k}", error_code="pii_forbidden")

        ev_type = str(body.get("event_type") or "").strip()
        if ev_type not in _ALLOWED_BEACON_EVENTS:
            raise AnalyticsError(
                400,
                f"Client beacon event_type not allowed: {ev_type!r}",
                error_code="event_type_not_allowed",
            )

        raw_meta = body.get("metadata") if "metadata" in body else {}
        self._sanitize_metadata(raw_meta, strict_reject_pii=True)

        outbound_target = body.get("outbound_target")
        if outbound_target is not None:
            outbound_target = str(outbound_target).strip().upper()
            if outbound_target not in _VALID_OUTBOUND_TARGETS:
                raise AnalyticsError(
                    400,
                    f"Invalid outbound_target: {outbound_target!r}",
                    error_code="invalid_outbound_target",
                )
        elif ev_type == "outbound_booking_click":
            outbound_target = "ELAL_BOOKING"

        vp = body.get("viewport_bucket")
        if vp is not None:
            vp = str(vp).strip().lower()
            if vp not in _VALID_VIEWPORTS:
                raise AnalyticsError(400, f"Invalid viewport_bucket: {vp!r}", error_code="invalid_viewport")

        has_referrer_host_field = "referrer_host" in body and body.get("referrer_host") is not None
        raw_referrer_host = body.get("referrer_host")
        if has_referrer_host_field and not isinstance(raw_referrer_host, str):
            raise AnalyticsError(
                400,
                "Invalid referrer_host.",
                error_code="invalid_referrer_host",
            )

        meta_to_store: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        validated_display_mode: Optional[str] = None
        for dm_candidate in (
            body.get("display_mode") if "display_mode" in body else None,
            meta_to_store.get("display_mode") if "display_mode" in meta_to_store else None,
        ):
            if dm_candidate is None:
                continue
            if not isinstance(dm_candidate, str):
                raise AnalyticsError(
                    400,
                    f"Invalid display_mode: {dm_candidate!r}",
                    error_code="invalid_display_mode",
                )
            dm_norm = dm_candidate.strip().lower()
            if dm_norm not in _VALID_DISPLAY_MODES:
                raise AnalyticsError(
                    400,
                    f"Invalid display_mode: {dm_candidate!r}",
                    error_code="invalid_display_mode",
                )
            if validated_display_mode is None:
                validated_display_mode = dm_norm
        if validated_display_mode is not None:
            meta_to_store["display_mode"] = validated_display_mode
            self._sanitize_metadata(meta_to_store, strict_reject_pii=True)

        validated_utms: dict[str, str] = {}
        for utm_key in _UTM_KEYS:
            utm_candidate = (
                body.get(utm_key)
                if (utm_key in body and body.get(utm_key) is not None)
                else (
                    meta_to_store.get(utm_key)
                    if (utm_key in meta_to_store and meta_to_store.get(utm_key) is not None)
                    else None
                )
            )
            if utm_candidate is None:
                meta_to_store.pop(utm_key, None)
                continue
            norm_utm = normalize_utm_value(utm_candidate, strict_reject_pii=True)
            if norm_utm:
                validated_utms[utm_key] = norm_utm
                meta_to_store[utm_key] = norm_utm
            else:
                meta_to_store.pop(utm_key, None)
        if validated_utms:
            self._sanitize_metadata(meta_to_store, strict_reject_pii=True)

        # 2. Server-side browser header verification (403): Sec-Fetch-Site + matching Origin/Referer
        norm_hdrs = _normalize_headers(request_headers)
        sec_fetch_site = norm_hdrs.get("sec-fetch-site", "").strip().lower()
        if sec_fetch_site != "same-origin":
            raise AnalyticsError(
                403,
                "Analytics beacon requires Sec-Fetch-Site: same-origin.",
                error_code="invalid_sec_fetch_site",
            )

        public_base_url = GoogleOAuthService.get_public_base_url()
        public_base_host = _parse_host_only(public_base_url) if public_base_url else ""
        r_addr = str(remote_addr or "").strip()
        is_trusted_proxy = r_addr in _LOOPBACK_ADDRS
        raw_xf_host = norm_hdrs.get("x-forwarded-host", "").split(",", 1)[0].strip()
        raw_host = norm_hdrs.get("host", "").split(",", 1)[0].strip()
        has_host_authority = bool(
            public_base_url or raw_host or (is_trusted_proxy and raw_xf_host)
        )
        if public_base_host:
            expected_host = public_base_host
        elif is_trusted_proxy and raw_xf_host:
            expected_host = _parse_host_only(raw_xf_host) or _parse_host_only(raw_host)
        elif raw_host:
            expected_host = _parse_host_only(raw_host)
        else:
            expected_host = ""
        allowed_loopback = _LOOPBACK_ADDRS | {"testserver"}

        checked_origin_or_ref = False
        for hdr_name in ("origin", "referer"):
            hdr_val = norm_hdrs.get(hdr_name, "").strip()
            if not hdr_val:
                continue
            if hdr_val.lower() == "null" or any(
                ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in hdr_val
            ):
                raise AnalyticsError(
                    403,
                    f"Null {hdr_name} header rejected.",
                    error_code="cross_origin_forbidden",
                )
            try:
                parsed_u = urllib.parse.urlsplit(hdr_val)
                parsed_username = parsed_u.username
                parsed_password = parsed_u.password
            except ValueError as exc:
                raise AnalyticsError(
                    403,
                    f"Malformed {hdr_name} header rejected.",
                    error_code="cross_origin_forbidden",
                ) from exc
            if (
                parsed_u.scheme.lower() not in ("http", "https")
                or not parsed_u.netloc
                or parsed_username is not None
                or parsed_password is not None
                or "@" in parsed_u.netloc
            ):
                raise AnalyticsError(
                    403,
                    f"Malformed {hdr_name} header rejected.",
                    error_code="cross_origin_forbidden",
                )
            src_host = _parse_host_only(hdr_val)
            if not src_host:
                raise AnalyticsError(
                    403,
                    f"Invalid {hdr_name} host.",
                    error_code="cross_origin_forbidden",
                )
            if expected_host:
                if src_host != expected_host:
                    raise AnalyticsError(
                        403,
                        "Cross-origin analytics beacon rejected.",
                        error_code="cross_origin_forbidden",
                    )
            elif has_host_authority:
                raise AnalyticsError(
                    403,
                    "Cross-origin analytics beacon rejected.",
                    error_code="cross_origin_forbidden",
                )
            else:
                if src_host not in allowed_loopback:
                    raise AnalyticsError(
                        403,
                        "Cross-origin analytics beacon rejected.",
                        error_code="cross_origin_forbidden",
                    )
            checked_origin_or_ref = True

        if not checked_origin_or_ref:
            raise AnalyticsError(
                403,
                "Analytics beacon requires a matching same-origin Origin or Referer header.",
                error_code="missing_origin_or_referer",
            )

        # 3. Ignore-device & bot/prefetch filtering across ALL beacon event types -> silent 204, zero DB writes
        if self.is_analytics_ignored_request(norm_hdrs):
            return None
        if self.is_bot_or_prefetch_request(norm_hdrs, http_method=http_method):
            return None

        ev_date = _today_utc()
        v_hash = self.compute_visitor_day_hash(
            remote_addr=remote_addr,
            request_headers=norm_hdrs,
            salt_date=ev_date,
        )
        self._check_beacon_rate_limit(v_hash)

        # Deduplicate bursty headless/scanner page_visit floods from the same visitor within 30 minutes
        # per UTM signature so a visitor clicking a tagged campaign link after an earlier organic visit
        # is still attributed cleanly while identical repeat floods remain deduplicated.
        if ev_type == "page_visit":
            cutoff_iso = (_utc_now() - timedelta(minutes=_PAGE_VISIT_DEDUPE_MINUTES)).isoformat().replace(
                "+00:00", "Z"
            )
            incoming_utm_sig = "|".join(
                validated_utms.get(k, "")
                for k in ("utm_source", "utm_medium", "utm_campaign", "utm_content")
            )
            with self.repository.connection() as conn:
                dup_row = conn.execute(
                    """
                    SELECT 1 FROM usage_events
                    WHERE event_type = 'page_visit'
                      AND event_date = ?
                      AND visitor_day_hash = ?
                      AND datetime(created_at) >= datetime(?)
                      AND (
                          CASE WHEN json_valid(metadata_json) THEN
                              LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_source'), ''))) || '|' ||
                              LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_medium'), ''))) || '|' ||
                              LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_campaign'), ''))) || '|' ||
                              LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_content'), '')))
                          ELSE '|||'
                          END
                      ) = ?
                    LIMIT 1
                    """,
                    (ev_date, v_hash, cutoff_iso, incoming_utm_sig),
                ).fetchone()
            if dup_row is not None:
                return None

        # Deduplicate alert_opened beacons per (event_date, visitor_day_hash, alert_id) within 30 minutes
        if ev_type == "alert_opened":
            cutoff_iso = (_utc_now() - timedelta(minutes=_PAGE_VISIT_DEDUPE_MINUTES)).isoformat().replace(
                "+00:00", "Z"
            )
            sanitized_meta_json = self._sanitize_metadata(meta_to_store, strict_reject_pii=True)
            with self.repository.connection() as conn:
                dup_row = conn.execute(
                    """
                    SELECT 1 FROM usage_events
                    WHERE event_type = 'alert_opened'
                      AND event_date = ?
                      AND visitor_day_hash = ?
                      AND COALESCE(
                          CASE WHEN json_valid(metadata_json)
                               THEN CAST(json_extract(metadata_json, '$.alert_id') AS TEXT)
                               ELSE ''
                          END,
                          ''
                      ) = COALESCE(
                          CASE WHEN json_valid(?)
                               THEN CAST(json_extract(?, '$.alert_id') AS TEXT)
                               ELSE ''
                          END,
                          ''
                      )
                      AND datetime(created_at) >= datetime(?)
                    LIMIT 1
                    """,
                    (ev_date, v_hash, sanitized_meta_json, sanitized_meta_json, cutoff_iso),
                ).fetchone()
            if dup_row is not None:
                return None

        ref_host_to_store: Optional[str] = None
        if ev_type == "page_visit" and has_referrer_host_field:
            beacon_self_hosts: set[str] = set()
            for candidate_h in (
                public_base_host,
                expected_host,
                _parse_host_only(raw_host) if raw_host else "",
                _parse_host_only(raw_xf_host) if (is_trusted_proxy and raw_xf_host) else "",
            ):
                if candidate_h:
                    beacon_self_hosts.add(candidate_h)
            norm_ref = normalize_referrer_host(
                str(raw_referrer_host),
                self_hosts=beacon_self_hosts,
            )
            ref_host_to_store = norm_ref if norm_ref is not None else "direct"

        return self.record_event(
            event_type=ev_type,
            remote_addr=remote_addr,
            request_headers=norm_hdrs,
            http_method=http_method,
            user_id=session["user_id"] if session else None,
            is_authenticated=bool(session),
            holiday_code=body.get("holiday_code"),
            travel_month=body.get("travel_month"),
            destination_iata=body.get("destination_iata"),
            proposal_id=body.get("proposal_id"),
            outbound_target=outbound_target,
            locale=body.get("locale"),
            viewport_bucket=vp,
            referrer_host=ref_host_to_store,
            metadata=meta_to_store,
            skip_bots=True,
            visitor_day_hash_override=v_hash,
            raise_on_error=True,
        )

    # ------------------------------------------------------------------
    # Admin Analytics Date Range & Queries
    # ------------------------------------------------------------------
    @staticmethod
    def parse_date_range(query_params: Optional[dict[str, str]] = None) -> tuple[str, str, int]:
        params = query_params or {}
        today = _utc_now().date()
        start_raw = str(params.get("start_date") or "").strip()
        end_raw = str(params.get("end_date") or "").strip()
        if start_raw and end_raw:
            if not _ISO_DATE_RE.match(start_raw) or not _ISO_DATE_RE.match(end_raw):
                raise AnalyticsError(422, "start_date and end_date must be YYYY-MM-DD.")
            try:
                s_d = date.fromisoformat(start_raw)
                e_d = date.fromisoformat(end_raw)
            except ValueError as exc:
                raise AnalyticsError(
                    422,
                    "start_date and end_date must be valid calendar dates (YYYY-MM-DD).",
                ) from exc
            if e_d < s_d:
                raise AnalyticsError(422, "end_date must be >= start_date.")
            days = (e_d - s_d).days + 1
            if days > 366:
                raise AnalyticsError(422, "Date range cannot exceed 366 days.")
            return s_d.isoformat(), e_d.isoformat(), days

        range_key = str(params.get("range") or "30d").strip().lower()
        if range_key == "all":
            anchor_d = date.fromisoformat(_ALL_TIME_ANCHOR_DATE)
            days = max(1, (today - anchor_d).days + 1)
            return _ALL_TIME_ANCHOR_DATE, today.isoformat(), days

        days_map = {"1d": 1, "7d": 7, "14d": 14, "30d": 30, "90d": 90}
        if range_key not in days_map:
            raise AnalyticsError(
                422,
                f"Invalid range {range_key!r}. Allowed: 1d, 7d, 14d, 30d, 90d, all.",
            )
        days = days_map[range_key]
        s_d = today - timedelta(days=days - 1)
        return s_d.isoformat(), today.isoformat(), days

    def _resolve_date_range(
        self, conn: Any, query_params: Optional[dict[str, str]] = None
    ) -> DateRangeSpec:
        """Resolve query parameters into a `DateRangeSpec`, computing true earliest DB date for `range=all`."""
        params = query_params or {}
        start_raw = str(params.get("start_date") or "").strip()
        end_raw = str(params.get("end_date") or "").strip()
        if start_raw and end_raw:
            s_iso, e_iso, days = self.parse_date_range(params)
            return DateRangeSpec(
                start_date=s_iso,
                end_date=e_iso,
                days=days,
                key="custom",
                is_all_time=False,
            )

        range_key = str(params.get("range") or "30d").strip().lower()
        if range_key != "all":
            s_iso, e_iso, days = self.parse_date_range(params)
            return DateRangeSpec(
                start_date=s_iso,
                end_date=e_iso,
                days=days,
                key=range_key,
                is_all_time=False,
            )

        today = _utc_now().date()
        today_iso = today.isoformat()
        candidate_sources = (
            ("usage_events", "event_date"),
            ("alert_deliveries", "sent_at"),
            ("users", "created_at"),
            ("saved_alerts", "created_at"),
            ("feedback_submissions", "created_at"),
        )
        valid_dates: list[str] = []
        for tbl, col in candidate_sources:
            r = conn.execute(
                f"""
                SELECT MIN(substr({col}, 1, 10)) AS min_d
                FROM {tbl}
                WHERE {col} IS NOT NULL
                  AND length({col}) >= 10
                  AND substr({col}, 1, 10) GLOB '[12][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9]'
                  AND substr({col}, 6, 2) BETWEEN '01' AND '12'
                  AND substr({col}, 9, 2) BETWEEN '01' AND '31'
                  AND date(substr({col}, 1, 10)) = substr({col}, 1, 10)
                  AND substr({col}, 1, 10) <= ?
                """,
                (today_iso,),
            ).fetchone()
            raw_d = str(r["min_d"] or "").strip()[:10] if r is not None else ""
            if raw_d and _ISO_DATE_RE.match(raw_d):
                try:
                    parsed_d = date.fromisoformat(raw_d)
                except ValueError:
                    continue
                if parsed_d <= today:
                    valid_dates.append(parsed_d.isoformat())

        if not valid_dates:
            return DateRangeSpec(
                start_date=today_iso,
                end_date=today_iso,
                days=1,
                key="all",
                is_all_time=True,
            )
        earliest = min(valid_dates)
        days = max(1, (today - date.fromisoformat(earliest)).days + 1)
        return DateRangeSpec(
            start_date=earliest,
            end_date=today_iso,
            days=days,
            key="all",
            is_all_time=True,
        )

    @staticmethod
    def _date_filter_sql(spec: DateRangeSpec, col_expr: str) -> str:
        """Return an optional `AND <col_expr> BETWEEN :start_date AND :end_date` clause (empty for `all`)."""
        if spec.is_all_time:
            return ""
        return f" AND {col_expr} BETWEEN :start_date AND :end_date"

    @staticmethod
    def parse_exclude_admin(
        query_params: Optional[dict[str, str]] = None,
        *,
        default: bool = True,
    ) -> bool:
        """Parse `exclude_admin` (or alias `exclude_admins`) query flag; defaults to `default`."""
        params = query_params or {}
        raw: Optional[str] = None
        if "exclude_admin" in params and str(params.get("exclude_admin") or "").strip() != "":
            raw = str(params["exclude_admin"]).strip().lower()
        elif "exclude_admins" in params and str(params.get("exclude_admins") or "").strip() != "":
            raw = str(params["exclude_admins"]).strip().lower()
        if raw is None:
            return bool(default)
        if raw in ("1", "true", "yes", "on"):
            return True
        if raw in ("0", "false", "no", "off"):
            return False
        raise AnalyticsError(
            422,
            f"Invalid exclude_admin value {raw!r}. Allowed: 1, 0, true, false.",
            error_code="invalid_exclude_admin",
        )

    def _resolve_exclude_admin(
        self, query_params: Optional[dict[str, str]] = None
    ) -> bool:
        """Resolve `exclude_admin`, defaulting to persisted `app_admin_settings['analytics_default_exclude_admin']`."""
        default_flag = True
        try:
            raw_default = self.repository.get_admin_setting(
                "analytics_default_exclude_admin", True
            )
            if isinstance(raw_default, bool):
                default_flag = raw_default
        except Exception:
            default_flag = True
        return self.parse_exclude_admin(query_params, default=default_flag)

    @staticmethod
    def _resolve_admin_user_ids(conn: Any) -> list[str]:
        """Resolve `users.id` values belonging to configured admin accounts plus extra excluded emails."""
        admin_hashes: set[str] = set(GoogleOAuthService.get_admin_email_hashes())
        try:
            extra_row = conn.execute(
                "SELECT value_json FROM app_admin_settings WHERE key = 'analytics_extra_excluded_emails'"
            ).fetchone()
            if extra_row is not None and extra_row["value_json"]:
                extra_emails = json.loads(str(extra_row["value_json"]))
                if isinstance(extra_emails, list):
                    for raw_email in extra_emails:
                        if isinstance(raw_email, str):
                            norm_extra = raw_email.strip().lower()
                            if norm_extra and "@" in norm_extra:
                                admin_hashes.add(sha256_hex(norm_extra))
        except (sqlite3.OperationalError, ValueError, TypeError):
            pass
        if not admin_hashes:
            return []
        rows = conn.execute(
            "SELECT id, email FROM users WHERE email IS NOT NULL AND TRIM(email) != ''"
        ).fetchall()
        matched: list[str] = []
        for r in rows:
            email_norm = str(r["email"] or "").strip().lower()
            if email_norm and sha256_hex(email_norm) in admin_hashes:
                matched.append(str(r["id"]))
        return matched

    @staticmethod
    def _build_admin_exclusion_sql(
        admin_ids: list[str],
        *,
        table_alias: str = "",
        column_name: str = "user_id",
    ) -> tuple[str, dict[str, str]]:
        """Build a SQL predicate excluding admin accounts while preserving anonymous (`NULL`) rows."""
        if not admin_ids:
            return "", {}
        col = f"{table_alias}.{column_name}" if table_alias else column_name
        params: dict[str, str] = {}
        placeholders: list[str] = []
        for idx, uid in enumerate(admin_ids):
            key = f"adm_uid_{idx}"
            params[key] = uid
            placeholders.append(f":{key}")
        clause = f" AND ({col} IS NULL OR {col} NOT IN ({', '.join(placeholders)}))"
        return clause, params

    @staticmethod
    def _parse_utc_iso_cutoff(raw_before: Any) -> str:
        """Validate an ISO-8601 date or datetime cutoff and normalize to UTC `YYYY-MM-DDTHH:MM:SSZ`."""
        if not isinstance(raw_before, str):
            raise AnalyticsError(
                422,
                "'before' must be a valid ISO-8601 date or timestamp string.",
                error_code="invalid_before_timestamp",
            )
        cleaned = raw_before.strip()
        if not cleaned:
            raise AnalyticsError(
                422,
                "'before' timestamp is required when mode is 'before'.",
                error_code="invalid_before_timestamp",
            )
        if _ISO_DATE_RE.match(cleaned):
            try:
                d_val = date.fromisoformat(cleaned)
            except ValueError as exc:
                raise AnalyticsError(
                    422,
                    "Invalid ISO-8601 date for 'before'.",
                    error_code="invalid_before_timestamp",
                ) from exc
            return f"{d_val.isoformat()}T00:00:00Z"

        iso_candidate = cleaned
        if iso_candidate.endswith(("Z", "z")):
            iso_candidate = iso_candidate[:-1] + "+00:00"
        try:
            dt_val = datetime.fromisoformat(iso_candidate)
        except ValueError as exc:
            raise AnalyticsError(
                422,
                "Invalid ISO-8601 timestamp for 'before'.",
                error_code="invalid_before_timestamp",
            ) from exc
        if dt_val.tzinfo is None:
            dt_utc = dt_val.replace(tzinfo=UTC)
        else:
            dt_utc = dt_val.astimezone(UTC)
        return dt_utc.replace(microsecond=0).isoformat().replace("+00:00", "Z")

    def reset_events(self, body: Any) -> dict[str, Any]:
        """Permanently delete `usage_events` either before a UTC ISO cutoff (`mode='before'`) or all (`mode='all'`)."""
        if not isinstance(body, dict):
            raise AnalyticsError(
                422,
                "Reset request body must be a JSON object.",
                error_code="invalid_reset_body",
            )
        mode = str(body.get("mode") or "").strip().lower()
        if mode not in ("before", "all"):
            raise AnalyticsError(
                422,
                "Reset mode must be 'before' or 'all'.",
                error_code="invalid_reset_mode",
            )

        before_iso: Optional[str] = None
        if mode == "before":
            raw_before = body.get("before") if body.get("before") is not None else body.get("before_utc")
            before_iso = self._parse_utc_iso_cutoff(raw_before)

        with self.repository.connection() as conn:
            if mode == "before":
                cur = conn.execute(
                    "DELETE FROM usage_events WHERE datetime(created_at) < datetime(?)",
                    (before_iso,),
                )
            else:
                cur = conn.execute("DELETE FROM usage_events")
            deleted_count = int(cur.rowcount or 0)
            rem_row = conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()
            remaining_count = int((rem_row["c"] if rem_row else 0) or 0)

        return {
            "status": "ok",
            "mode": mode,
            "before": before_iso,
            "deleted_count": deleted_count,
            "remaining_count": remaining_count,
        }

    def get_summary(self, query_params: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """Run verified Metrics 1, 2a, 2b, 3 and aggregate KPIs for the private admin dashboard."""
        exclude_admin = self._resolve_exclude_admin(query_params)

        with self.repository.connection() as conn:
            spec = self._resolve_date_range(conn, query_params)
            admin_ids = self._resolve_admin_user_ids(conn) if exclude_admin else []
            adm_sql, adm_params = self._build_admin_exclusion_sql(admin_ids)
            adm_sql_ue, _ = self._build_admin_exclusion_sql(admin_ids, table_alias="ue")
            ev_date_sql = self._date_filter_sql(spec, "event_date")
            ue_date_sql = self._date_filter_sql(spec, "ue.event_date")
            deliv_date_sql = self._date_filter_sql(spec, "substr(sent_at, 1, 10)")
            q_args: dict[str, Any] = {
                "start_date": spec.start_date,
                "end_date": spec.end_date,
                **adm_params,
            }

            # KPIs
            kpi_row = conn.execute(
                f"""
                SELECT
                    COUNT(DISTINCT event_date || ':' || visitor_day_hash) AS unique_visitor_days,
                    SUM(CASE WHEN event_type = 'page_visit' THEN 1 ELSE 0 END) AS organic_visits,
                    COUNT(DISTINCT CASE WHEN event_type = 'page_visit'
                        THEN event_date || ':' || visitor_day_hash END) AS unique_organic_visitors,
                    COUNT(DISTINCT CASE
                        WHEN event_type IN ('open_proposal', 'proposal_saved', 'alert_created')
                          OR (event_type = 'search_executed' AND {_NON_AUTOLOAD_SQL})
                        THEN event_date || ':' || visitor_day_hash
                    END) AS engaged_users,
                    SUM(CASE WHEN event_type = 'search_executed' AND {_NON_AUTOLOAD_SQL} THEN 1 ELSE 0 END) AS total_searches,
                    COUNT(DISTINCT CASE WHEN event_type = 'search_executed' AND {_NON_AUTOLOAD_SQL}
                        THEN event_date || ':' || visitor_day_hash END) AS unique_searchers,
                    SUM(CASE WHEN event_type = 'search_executed' AND {_NON_AUTOLOAD_SQL} AND is_authenticated = 0 THEN 1 ELSE 0 END) AS guest_searches,
                    SUM(CASE WHEN event_type = 'search_executed' AND {_NON_AUTOLOAD_SQL} AND is_authenticated = 1 THEN 1 ELSE 0 END) AS signed_in_searches,
                    SUM(CASE WHEN event_type = 'search_executed' AND {_NON_AUTOLOAD_SQL} AND is_zero_result = 1 THEN 1 ELSE 0 END) AS zero_result_searches,
                    SUM(CASE WHEN event_type = 'search_executed' AND {_NON_AUTOLOAD_SQL} AND is_zero_bonus_seats = 1 THEN 1 ELSE 0 END) AS zero_bonus_searches,
                    SUM(CASE WHEN event_type = 'proposal_saved' THEN 1 ELSE 0 END) AS proposals_saved,
                    SUM(CASE WHEN event_type = 'proposal_shared' THEN 1 ELSE 0 END) AS proposals_shared,
                    SUM(CASE WHEN event_type = 'proposal_emailed' THEN 1 ELSE 0 END) AS proposals_emailed,
                    SUM(CASE WHEN event_type = 'alert_created' THEN 1 ELSE 0 END) AS alerts_created,
                    SUM(CASE WHEN event_type = 'alert_triggered' THEN 1 ELSE 0 END) AS alerts_triggered,
                    SUM(CASE WHEN event_type = 'outbound_booking_click' THEN 1 ELSE 0 END) AS outbound_clicks_total,
                    SUM(CASE WHEN event_type = 'outbound_booking_click' THEN 1 ELSE 0 END) AS elal_clicks_total,
                    SUM(CASE
                        WHEN event_type = 'outbound_booking_click'
                         AND (
                             (CASE WHEN json_valid(metadata_json)
                                   THEN json_extract(metadata_json, '$.source')
                                   ELSE NULL END) = 'hunter_alert'
                             OR COALESCE(proposal_id, '') LIKE 'hunter-%'
                         )
                        THEN 1 ELSE 0
                    END) AS elal_clicks_from_alerts
                FROM usage_events
                WHERE 1=1
                  {ev_date_sql}
                  {adm_sql}
                """,
                q_args,
            ).fetchone()

            # Sent alert emails (in range + all-time), respecting exclude_admin
            alerts_sent_range_row = conn.execute(
                f"""
                SELECT COUNT(*) AS c
                FROM alert_deliveries
                WHERE delivery_status = 'SENT'
                  {deliv_date_sql}
                  {adm_sql}
                """,
                q_args,
            ).fetchone()
            alerts_sent_all_row = conn.execute(
                f"""
                SELECT COUNT(*) AS c
                FROM alert_deliveries
                WHERE delivery_status = 'SENT'
                  {adm_sql}
                """,
                q_args,
            ).fetchone()

            # Metric 1 — Daily searches (user-initiated only; excludes passive autoload)
            daily_rows = conn.execute(
                f"""
                SELECT
                    event_date,
                    COUNT(*) AS total_searches,
                    SUM(CASE WHEN is_authenticated = 0 THEN 1 ELSE 0 END) AS guest_searches,
                    SUM(CASE WHEN is_authenticated = 1 THEN 1 ELSE 0 END) AS signed_in_searches,
                    COUNT(DISTINCT visitor_day_hash) AS unique_searchers,
                    SUM(is_zero_result) AS zero_result_searches,
                    SUM(is_zero_bonus_seats) AS zero_bonus_searches
                FROM usage_events
                WHERE event_type = 'search_executed'
                  AND {_NON_AUTOLOAD_SQL}
                  {ev_date_sql}
                  {adm_sql}
                GROUP BY event_date
                ORDER BY event_date ASC
                """,
                q_args,
            ).fetchall()

            # Metric 2a — Popular holidays (user-initiated only)
            holiday_rows = conn.execute(
                f"""
                WITH normalized AS (
                    SELECT
                        COALESCE(NULLIF(UPPER(TRIM(holiday_code)), ''), 'SPECIFIC_DATES') AS holiday_bucket,
                        COALESCE(NULLIF(TRIM(date_selection_mode), ''), 'SPECIFIC_DATES') AS date_selection_mode,
                        visitor_day_hash,
                        is_zero_bonus_seats
                    FROM usage_events
                    WHERE event_type = 'search_executed'
                      AND {_NON_AUTOLOAD_SQL}
                      {ev_date_sql}
                      {adm_sql}
                )
                SELECT
                    holiday_bucket,
                    date_selection_mode,
                    COUNT(*) AS search_count,
                    COUNT(DISTINCT visitor_day_hash) AS unique_visitors,
                    ROUND(100.0 * SUM(is_zero_bonus_seats) / NULLIF(COUNT(*), 0), 1) AS zero_bonus_rate_pct
                FROM normalized
                GROUP BY 1, 2
                ORDER BY search_count DESC
                LIMIT 12
                """,
                q_args,
            ).fetchall()

            # Metric 2b — Popular destinations (user-initiated only)
            dest_rows = conn.execute(
                f"""
                WITH expanded_dests AS (
                    SELECT DISTINCT
                        ue.id AS event_id,
                        ue.visitor_day_hash,
                        ue.is_zero_bonus_seats,
                        COALESCE(NULLIF(UPPER(TRIM(CAST(je.value AS TEXT))), ''), 'ANYWHERE') AS dest_code
                    FROM usage_events ue,
                         json_each(
                             CASE
                                 WHEN ue.destinations_json IS NOT NULL
                                  AND json_valid(ue.destinations_json)
                                  AND json_type(ue.destinations_json) = 'array'
                                  AND json_array_length(ue.destinations_json) > 0
                                 THEN ue.destinations_json
                                 WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
                                 THEN json_array(UPPER(TRIM(ue.destination_iata)))
                                 ELSE '["ANYWHERE"]'
                             END
                         ) je
                    WHERE ue.event_type = 'search_executed'
                      AND {_NON_AUTOLOAD_UE_SQL}
                      {ue_date_sql}
                      {adm_sql_ue}
                ),
                totals AS (
                    SELECT COUNT(*) AS total_searches
                    FROM usage_events
                    WHERE event_type = 'search_executed'
                      AND {_NON_AUTOLOAD_SQL}
                      {ev_date_sql}
                      {adm_sql}
                ),
                aggregated AS (
                    SELECT
                        ed.dest_code AS destination_iata,
                        CASE WHEN ed.dest_code = 'ANYWHERE' THEN 1 ELSE 0 END AS is_anywhere_bucket,
                        COUNT(DISTINCT ed.event_id) AS search_count,
                        COUNT(DISTINCT ed.visitor_day_hash) AS unique_visitors,
                        ROUND(100.0 * COUNT(DISTINCT ed.event_id) / NULLIF((SELECT total_searches FROM totals), 0), 1) AS share_of_searches_pct,
                        ROUND(100.0 * SUM(ed.is_zero_bonus_seats) / NULLIF(COUNT(*), 0), 1) AS zero_bonus_rate_pct
                    FROM expanded_dests ed
                    GROUP BY ed.dest_code
                ),
                top_specific AS (
                    SELECT *
                    FROM aggregated
                    WHERE is_anywhere_bucket = 0
                    ORDER BY search_count DESC, destination_iata ASC
                    LIMIT 15
                ),
                anywhere_row AS (
                    SELECT *
                    FROM aggregated
                    WHERE is_anywhere_bucket = 1
                )
                SELECT *
                FROM (
                    SELECT * FROM top_specific
                    UNION ALL
                    SELECT * FROM anywhere_row
                )
                ORDER BY is_anywhere_bucket ASC, search_count DESC, destination_iata ASC
                """,
                q_args,
            ).fetchall()

            # Outbound clicks per destination (rolled up into both exact airport and metro parent)
            outbound_dest_rows = conn.execute(
                f"""
                SELECT
                    UPPER(TRIM(destination_iata)) AS dest_code,
                    COUNT(*) AS click_count
                FROM usage_events
                WHERE event_type = 'outbound_booking_click'
                  AND destination_iata IS NOT NULL
                  AND TRIM(destination_iata) != ''
                  {ev_date_sql}
                  {adm_sql}
                GROUP BY UPPER(TRIM(destination_iata))
                """,
                q_args,
            ).fetchall()

            # Metric 3 — Airline mode split (user-initiated only)
            mode_rows = conn.execute(
                f"""
                WITH mode_counts AS (
                    SELECT
                        COALESCE(airline_selection_mode, 'EL_AL_ONLY') AS airline_selection_mode,
                        COUNT(*) AS search_count,
                        SUM(CASE WHEN is_authenticated = 1 THEN 1 ELSE 0 END) AS signed_in_count,
                        SUM(CASE WHEN is_authenticated = 0 THEN 1 ELSE 0 END) AS guest_count
                    FROM usage_events
                    WHERE event_type = 'search_executed'
                      AND {_NON_AUTOLOAD_SQL}
                      {ev_date_sql}
                      {adm_sql}
                    GROUP BY COALESCE(airline_selection_mode, 'EL_AL_ONLY')
                ),
                grand_total AS (
                    SELECT COALESCE(SUM(search_count), 0) AS total_searches FROM mode_counts
                )
                SELECT
                    mc.airline_selection_mode,
                    mc.search_count,
                    mc.guest_count,
                    mc.signed_in_count,
                    ROUND(100.0 * mc.search_count / NULLIF(gt.total_searches, 0), 1) AS share_pct
                FROM mode_counts mc
                CROSS JOIN grand_total gt
                ORDER BY mc.search_count DESC
                """,
                q_args,
            ).fetchall()

            # Metric 3b — Device viewport split (organic page visits)
            device_rows = conn.execute(
                f"""
                SELECT
                    COALESCE(NULLIF(LOWER(TRIM(viewport_bucket)), ''), 'unknown') AS viewport_bucket,
                    COUNT(DISTINCT event_date || ':' || visitor_day_hash) AS unique_visitors
                FROM usage_events
                WHERE event_type = 'page_visit'
                  {ev_date_sql}
                  {adm_sql}
                GROUP BY COALESCE(NULLIF(LOWER(TRIM(viewport_bucket)), ''), 'unknown')
                """,
                q_args,
            ).fetchall()

            # Metric 3c — Interface locale split (organic page visits)
            locale_rows = conn.execute(
                f"""
                SELECT
                    CASE WHEN LOWER(TRIM(COALESCE(locale, 'he'))) = 'en' THEN 'en' ELSE 'he' END AS locale,
                    COUNT(DISTINCT event_date || ':' || visitor_day_hash) AS unique_visitors
                FROM usage_events
                WHERE event_type = 'page_visit'
                  {ev_date_sql}
                  {adm_sql}
                GROUP BY CASE WHEN LOWER(TRIM(COALESCE(locale, 'he'))) = 'en' THEN 'en' ELSE 'he' END
                """,
                q_args,
            ).fetchall()

        outbound_clicks_by_dest: dict[str, int] = {}
        for oc_r in outbound_dest_rows:
            d_code = str(oc_r["dest_code"] or "").strip().upper()
            cnt = int(oc_r["click_count"] or 0)
            if not d_code or d_code == "ANYWHERE" or cnt <= 0:
                continue
            outbound_clicks_by_dest[d_code] = outbound_clicks_by_dest.get(d_code, 0) + cnt
            metro_parent = _AIRPORT_TO_METRO_MAP.get(d_code)
            if metro_parent and metro_parent != d_code:
                outbound_clicks_by_dest[metro_parent] = (
                    outbound_clicks_by_dest.get(metro_parent, 0) + cnt
                )

        organic_visits = int((kpi_row["organic_visits"] if kpi_row else 0) or 0)
        unique_organic_visitors = int((kpi_row["unique_organic_visitors"] if kpi_row else 0) or 0)
        engaged_users = int((kpi_row["engaged_users"] if kpi_row else 0) or 0)
        engaged_rate_pct = (
            min(100.0, round(100.0 * engaged_users / unique_organic_visitors, 1))
            if unique_organic_visitors > 0
            else 0.0
        )
        total_searches = int((kpi_row["total_searches"] if kpi_row else 0) or 0)
        unique_searchers = int((kpi_row["unique_searchers"] if kpi_row else 0) or 0)
        avg_searches_per_searcher = (
            round(total_searches / unique_searchers, 1) if unique_searchers > 0 else 0.0
        )
        guest_searches = int((kpi_row["guest_searches"] if kpi_row else 0) or 0)
        signed_in_searches = int((kpi_row["signed_in_searches"] if kpi_row else 0) or 0)
        zero_res = int((kpi_row["zero_result_searches"] if kpi_row else 0) or 0)
        zero_bon = int((kpi_row["zero_bonus_searches"] if kpi_row else 0) or 0)
        alerts_emails_sent = int((alerts_sent_range_row["c"] if alerts_sent_range_row else 0) or 0)
        alerts_emails_sent_all_time = int((alerts_sent_all_row["c"] if alerts_sent_all_row else 0) or 0)

        device_counts = {str(r["viewport_bucket"]): int(r["unique_visitors"] or 0) for r in device_rows}
        known_device_total = sum(device_counts.get(k, 0) for k in ("mobile", "desktop", "tablet"))
        device_total = known_device_total if known_device_total > 0 else sum(device_counts.values())
        device_split = [
            {
                "viewport_bucket": vp_key,
                "unique_visitors": device_counts.get(vp_key, 0),
                "share_pct": round(100.0 * device_counts.get(vp_key, 0) / device_total, 1)
                if device_total > 0
                else 0.0,
            }
            for vp_key in ("mobile", "desktop", "tablet")
        ]
        if known_device_total == 0 and device_counts.get("unknown", 0) > 0:
            device_split.append(
                {
                    "viewport_bucket": "unknown",
                    "unique_visitors": device_counts["unknown"],
                    "share_pct": 100.0,
                }
            )

        locale_counts = {str(r["locale"]): int(r["unique_visitors"] or 0) for r in locale_rows}
        locale_total = sum(locale_counts.values())
        locale_split = [
            {
                "locale": loc_key,
                "unique_visitors": locale_counts.get(loc_key, 0),
                "share_pct": round(100.0 * locale_counts.get(loc_key, 0) / locale_total, 1)
                if locale_total > 0
                else 0.0,
            }
            for loc_key in ("he", "en")
        ]

        modes_by_key = {
            str(r["airline_selection_mode"]): {
                "airline_selection_mode": str(r["airline_selection_mode"]),
                "search_count": int(r["search_count"] or 0),
                "guest_count": int(r["guest_count"] or 0),
                "signed_in_count": int(r["signed_in_count"] or 0),
                "share_pct": float(r["share_pct"] or 0.0),
            }
            for r in mode_rows
        }
        modes_out = [
            modes_by_key.get(
                m_name,
                {
                    "airline_selection_mode": m_name,
                    "search_count": 0,
                    "guest_count": 0,
                    "signed_in_count": 0,
                    "share_pct": 0.0,
                },
            )
            for m_name in ("EL_AL_ONLY", "ALL_AIRLINES")
        ]

        popular_destinations_out: list[dict[str, Any]] = []
        for r in dest_rows:
            dest_code = str(r["destination_iata"])
            s_cnt = int(r["search_count"] or 0)
            if dest_code == "ANYWHERE":
                oc_cnt = 0
                conv_pct = 0.0
            else:
                oc_cnt = int(outbound_clicks_by_dest.get(dest_code, 0))
                conv_pct = round(100.0 * oc_cnt / s_cnt, 1) if s_cnt > 0 else 0.0
            popular_destinations_out.append(
                {
                    "destination_iata": dest_code,
                    "is_anywhere_bucket": int(r["is_anywhere_bucket"] or 0),
                    "search_count": s_cnt,
                    "unique_visitors": int(r["unique_visitors"] or 0),
                    "share_of_searches_pct": float(r["share_of_searches_pct"] or 0.0),
                    "zero_bonus_rate_pct": float(r["zero_bonus_rate_pct"] or 0.0),
                    "outbound_clicks": oc_cnt,
                    "booking_conversion_pct": conv_pct,
                }
            )

        return {
            "range": spec.to_dict(),
            "filters": {"exclude_admin": exclude_admin},
            "privacy_guarantees": {
                "raw_ip_stored": False,
                "external_scripts": False,
                "analytics_cookies": False,
                "daily_salt_rotation_hours": 24,
            },
            "kpis": {
                "unique_visitor_days": int((kpi_row["unique_visitor_days"] if kpi_row else 0) or 0),
                "organic_visits": organic_visits,
                "unique_organic_visitors": unique_organic_visitors,
                "engaged_users": engaged_users,
                "engaged_rate_pct": engaged_rate_pct,
                "total_searches": total_searches,
                "unique_searchers": unique_searchers,
                "avg_searches_per_searcher": avg_searches_per_searcher,
                "guest_searches": guest_searches,
                "signed_in_searches": signed_in_searches,
                "guest_share_pct": round(100.0 * guest_searches / total_searches, 1) if total_searches else 0.0,
                "signed_in_share_pct": round(100.0 * signed_in_searches / total_searches, 1) if total_searches else 0.0,
                "zero_result_searches": zero_res,
                "zero_bonus_searches": zero_bon,
                "zero_result_rate_pct": round(100.0 * zero_res / total_searches, 1) if total_searches else 0.0,
                "zero_bonus_rate_pct": round(100.0 * zero_bon / total_searches, 1) if total_searches else 0.0,
                "proposals_saved": int((kpi_row["proposals_saved"] if kpi_row else 0) or 0),
                "proposals_shared": int((kpi_row["proposals_shared"] if kpi_row else 0) or 0),
                "proposals_emailed": int((kpi_row["proposals_emailed"] if kpi_row else 0) or 0),
                "alerts_created": int((kpi_row["alerts_created"] if kpi_row else 0) or 0),
                "alerts_triggered": int((kpi_row["alerts_triggered"] if kpi_row else 0) or 0),
                "outbound_clicks_total": int((kpi_row["outbound_clicks_total"] if kpi_row else 0) or 0),
                "elal_clicks_total": int((kpi_row["elal_clicks_total"] if kpi_row else 0) or 0),
                "elal_clicks_from_alerts": int((kpi_row["elal_clicks_from_alerts"] if kpi_row else 0) or 0),
                "alerts_emails_sent": alerts_emails_sent,
                "alerts_emails_sent_all_time": alerts_emails_sent_all_time,
            },
            "daily_searches": [
                {
                    "event_date": str(r["event_date"]),
                    "total_searches": int(r["total_searches"] or 0),
                    "guest_searches": int(r["guest_searches"] or 0),
                    "signed_in_searches": int(r["signed_in_searches"] or 0),
                    "unique_searchers": int(r["unique_searchers"] or 0),
                    "zero_result_searches": int(r["zero_result_searches"] or 0),
                    "zero_bonus_searches": int(r["zero_bonus_searches"] or 0),
                }
                for r in daily_rows
            ],
            "airline_mode_split": {
                "frontend_default_mode": "EL_AL_ONLY",
                "frontend_all_airlines_toggle_enabled": False,
                "modes": modes_out,
            },
            "device_split": device_split,
            "locale_split": locale_split,
            "popular_holidays": [
                {
                    "holiday_bucket": str(r["holiday_bucket"]),
                    "date_selection_mode": str(r["date_selection_mode"]),
                    "search_count": int(r["search_count"] or 0),
                    "unique_visitors": int(r["unique_visitors"] or 0),
                    "zero_bonus_rate_pct": float(r["zero_bonus_rate_pct"] or 0.0),
                }
                for r in holiday_rows
            ],
            "popular_destinations": popular_destinations_out,
        }

    def get_funnel(self, query_params: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """Run verified Metric 5 (ordered chronological + raw 5-step funnel, diagnostics, intent/handoff & outbound breakdown)."""
        exclude_admin = self._resolve_exclude_admin(query_params)

        with self.repository.connection() as conn:
            spec = self._resolve_date_range(conn, query_params)
            admin_ids = self._resolve_admin_user_ids(conn) if exclude_admin else []
            adm_sql, adm_params = self._build_admin_exclusion_sql(admin_ids)
            ev_date_sql = self._date_filter_sql(spec, "event_date")
            q_args: dict[str, Any] = {
                "start_date": spec.start_date,
                "end_date": spec.end_date,
                **adm_params,
            }

            row = conn.execute(
                f"""
                WITH funnel_events AS MATERIALIZED (
                    SELECT
                        event_date,
                        visitor_day_hash,
                        event_type,
                        COALESCE(datetime(created_at), created_at) AS created_dt,
                        COALESCE(is_zero_result, 0) AS is_zero_result,
                        COALESCE(is_zero_bonus_seats, 0) AS is_zero_bonus_seats,
                        CASE
                            WHEN json_valid(metadata_json)
                            THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.trigger'), '')))
                            ELSE ''
                        END AS trigger_val
                    FROM usage_events
                    WHERE 1=1
                      {ev_date_sql}
                      {adm_sql}
                      AND event_type IN (
                          'page_visit',
                          'search_executed',
                          'open_proposal',
                          'gmail_signin',
                          'outbound_booking_click',
                          'proposal_saved',
                          'proposal_shared',
                          'proposal_emailed',
                          'alert_created'
                      )
                      AND (
                          event_type != 'search_executed'
                          OR {_NON_AUTOLOAD_SQL}
                      )
                ),
                raw_steps AS (
                    SELECT
                        event_date,
                        visitor_day_hash,
                        MAX(CASE WHEN event_type = 'page_visit' THEN 1 ELSE 0 END) AS s1_raw,
                        MAX(CASE WHEN event_type = 'search_executed' THEN 1 ELSE 0 END) AS s2_raw,
                        MAX(CASE WHEN event_type = 'open_proposal' THEN 1 ELSE 0 END) AS s3_raw,
                        MAX(CASE WHEN event_type = 'gmail_signin' THEN 1 ELSE 0 END) AS s4_raw,
                        MAX(CASE WHEN event_type = 'outbound_booking_click' THEN 1 ELSE 0 END) AS s5_raw,
                        MAX(CASE WHEN event_type = 'open_proposal' AND trigger_val IN ('booking_modal', 'booking_guide', 'direct_book') THEN 1 ELSE 0 END) AS intent_booking,
                        MAX(CASE WHEN event_type = 'proposal_saved' OR (event_type = 'open_proposal' AND trigger_val = 'favorite') THEN 1 ELSE 0 END) AS intent_favorites,
                        MAX(CASE WHEN event_type = 'alert_created' OR (event_type = 'open_proposal' AND trigger_val = 'oneway_alert') THEN 1 ELSE 0 END) AS intent_alerts,
                        MAX(CASE WHEN event_type IN ('proposal_shared', 'proposal_emailed') OR (event_type = 'open_proposal' AND trigger_val = 'share_modal') THEN 1 ELSE 0 END) AS intent_share
                    FROM funnel_events
                    GROUP BY event_date, visitor_day_hash
                ),
                s1 AS (
                    SELECT event_date, visitor_day_hash, MIN(created_dt) AS t_visit
                    FROM funnel_events
                    WHERE event_type = 'page_visit'
                    GROUP BY event_date, visitor_day_hash
                ),
                s2 AS (
                    SELECT
                        s1.event_date,
                        s1.visitor_day_hash,
                        MIN(e.created_dt) AS t_search,
                        MAX(CASE WHEN e.is_zero_bonus_seats = 0 AND e.is_zero_result = 0 THEN 1 ELSE 0 END) AS saw_bonus
                    FROM s1
                    JOIN funnel_events e
                      ON e.event_date = s1.event_date
                     AND e.visitor_day_hash = s1.visitor_day_hash
                     AND e.event_type = 'search_executed'
                     AND e.created_dt >= s1.t_visit
                    GROUP BY s1.event_date, s1.visitor_day_hash
                ),
                s3 AS (
                    SELECT
                        s2.event_date,
                        s2.visitor_day_hash,
                        MIN(e.created_dt) AS t_open,
                        MAX(s2.saw_bonus) AS saw_bonus
                    FROM s2
                    JOIN funnel_events e
                      ON e.event_date = s2.event_date
                     AND e.visitor_day_hash = s2.visitor_day_hash
                     AND e.event_type = 'open_proposal'
                     AND e.created_dt >= s2.t_search
                    GROUP BY s2.event_date, s2.visitor_day_hash
                ),
                s4 AS (
                    SELECT s1.event_date, s1.visitor_day_hash, MIN(e.created_dt) AS t_signin
                    FROM s1
                    JOIN funnel_events e
                      ON e.event_date = s1.event_date
                     AND e.visitor_day_hash = s1.visitor_day_hash
                     AND e.event_type = 'gmail_signin'
                     AND e.created_dt >= s1.t_visit
                    GROUP BY s1.event_date, s1.visitor_day_hash
                ),
                s5 AS (
                    SELECT s3.event_date, s3.visitor_day_hash, MIN(e.created_dt) AS t_outbound
                    FROM s3
                    JOIN funnel_events e
                      ON e.event_date = s3.event_date
                     AND e.visitor_day_hash = s3.visitor_day_hash
                     AND e.event_type = 'outbound_booking_click'
                     AND e.created_dt >= COALESCE(datetime(s3.t_open, '-5 seconds'), s3.t_open)
                    GROUP BY s3.event_date, s3.visitor_day_hash
                ),
                zb_rescued AS (
                    SELECT s2.event_date, s2.visitor_day_hash
                    FROM s2
                    JOIN funnel_events e
                      ON e.event_date = s2.event_date
                     AND e.visitor_day_hash = s2.visitor_day_hash
                     AND e.event_type = 'alert_created'
                     AND e.created_dt >= s2.t_search
                    WHERE s2.saw_bonus = 0
                    GROUP BY s2.event_date, s2.visitor_day_hash
                ),
                booking_handoff AS (
                    SELECT event_date, visitor_day_hash, MIN(created_dt) AS t_handoff
                    FROM funnel_events
                    WHERE event_type = 'open_proposal'
                      AND trigger_val IN ('booking_modal', 'booking_guide', 'direct_book')
                    GROUP BY event_date, visitor_day_hash
                ),
                booking_handoff_elal AS (
                    SELECT bh.event_date, bh.visitor_day_hash
                    FROM booking_handoff bh
                    JOIN funnel_events e
                      ON e.event_date = bh.event_date
                     AND e.visitor_day_hash = bh.visitor_day_hash
                     AND e.event_type = 'outbound_booking_click'
                     AND e.created_dt >= COALESCE(datetime(bh.t_handoff, '-5 seconds'), bh.t_handoff)
                    GROUP BY bh.event_date, bh.visitor_day_hash
                )
                SELECT
                    (SELECT COUNT(*) FROM s1) AS step1_visit_ordered,
                    (SELECT COUNT(*) FROM s2) AS step2_search_ordered,
                    (SELECT COUNT(*) FROM s3) AS step3_open_proposal_ordered,
                    (SELECT COUNT(*) FROM s4) AS step4_gmail_signin_ordered,
                    (SELECT COUNT(*) FROM s5) AS step5_outbound_click_ordered,
                    COALESCE(SUM(s1_raw), 0) AS step1_visit_raw,
                    COALESCE(SUM(s2_raw), 0) AS step2_search_raw,
                    COALESCE(SUM(s3_raw), 0) AS step3_open_proposal_raw,
                    COALESCE(SUM(s4_raw), 0) AS step4_gmail_signin_raw,
                    COALESCE(SUM(s5_raw), 0) AS step5_outbound_click_raw,
                    (SELECT COALESCE(SUM(CASE WHEN saw_bonus = 1 THEN 1 ELSE 0 END), 0) FROM s2) AS searchers_with_bonus_results,
                    (SELECT COALESCE(SUM(CASE WHEN saw_bonus = 0 THEN 1 ELSE 0 END), 0) FROM s2) AS searchers_only_zero_bonus,
                    (SELECT COUNT(*) FROM zb_rescued) AS zero_bonus_rescued_to_alert,
                    COALESCE(SUM(intent_booking), 0) AS booking_handoff_visitors,
                    COALESCE(SUM(intent_favorites), 0) AS favorites_visitors,
                    COALESCE(SUM(intent_alerts), 0) AS alerts_visitors,
                    COALESCE(SUM(intent_share), 0) AS share_visitors,
                    (SELECT COALESCE(SUM(CASE WHEN saw_bonus = 1 THEN 1 ELSE 0 END), 0) FROM s3) AS search_with_bonus_action_visitors,
                    (SELECT COUNT(*) FROM booking_handoff_elal) AS booking_handoff_elal_visitors,
                    COALESCE(SUM(CASE WHEN s5_raw = 1 AND s2_raw = 0 THEN 1 ELSE 0 END), 0) AS direct_elal_without_search_visitors
                FROM raw_steps
                """,
                q_args,
            ).fetchone()

            outbound_rows = conn.execute(
                f"""
                SELECT
                    COALESCE(outbound_target, 'ELAL_BOOKING') AS outbound_target,
                    COUNT(*) AS click_count,
                    COUNT(DISTINCT visitor_day_hash) AS unique_visitors
                FROM usage_events
                WHERE event_type = 'outbound_booking_click'
                  {ev_date_sql}
                  {adm_sql}
                GROUP BY COALESCE(outbound_target, 'ELAL_BOOKING')
                ORDER BY click_count DESC
                """,
                q_args,
            ).fetchall()

            outbound_src_rows = conn.execute(
                f"""
                WITH src_tagged AS (
                    SELECT
                        CASE
                            WHEN (CASE WHEN json_valid(metadata_json)
                                       THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.source'), '')))
                                       ELSE '' END) = 'hunter_alert'
                              OR (
                                  (CASE WHEN json_valid(metadata_json)
                                        THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.source'), '')))
                                        ELSE '' END) = ''
                                  AND COALESCE(proposal_id, '') LIKE 'hunter-%'
                              )
                            THEN 'hunter_alert'
                            WHEN (CASE WHEN json_valid(metadata_json)
                                       THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.source'), '')))
                                       ELSE '' END) = 'search'
                            THEN 'search'
                            WHEN (CASE WHEN json_valid(metadata_json)
                                       THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.source'), '')))
                                       ELSE '' END) = 'favorites'
                            THEN 'favorites'
                            ELSE 'other'
                        END AS src_bucket,
                        event_date,
                        visitor_day_hash
                    FROM usage_events
                    WHERE event_type = 'outbound_booking_click'
                      {ev_date_sql}
                      {adm_sql}
                )
                SELECT
                    src_bucket,
                    COUNT(*) AS click_count,
                    COUNT(DISTINCT event_date || ':' || visitor_day_hash) AS unique_visitors
                FROM src_tagged
                GROUP BY src_bucket
                """,
                q_args,
            ).fetchall()

        step_defs = [
            ("page_visit", "ביקור", "Visit", "step1_visit_ordered", "step1_visit_raw"),
            ("search_executed", "חיפוש", "Search", "step2_search_ordered", "step2_search_raw"),
            ("open_proposal", "פעולה על הצעה", "Proposal Action", "step3_open_proposal_ordered", "step3_open_proposal_raw"),
            ("gmail_signin", "כניסת Gmail", "Gmail Sign-In", "step4_gmail_signin_ordered", "step4_gmail_signin_raw"),
            ("outbound_booking_click", "מעבר לאל על", "Booking Click", "step5_outbound_click_ordered", "step5_outbound_click_raw"),
        ]

        ordered_steps: list[dict[str, Any]] = []
        raw_steps: list[dict[str, Any]] = []
        first_ord = int((row["step1_visit_ordered"] if row else 0) or 0)
        step2_ord = int((row["step2_search_ordered"] if row else 0) or 0)
        step3_ord = int((row["step3_open_proposal_ordered"] if row else 0) or 0)
        prev_ord = first_ord
        for idx, (key, label_he, label_en, ord_col, raw_col) in enumerate(step_defs, start=1):
            ord_cnt = int((row[ord_col] if row else 0) or 0)
            raw_cnt = int((row[raw_col] if row else 0) or 0)
            # Step 4 (Gmail sign-in) is an optional branch from Step 1 (Visit);
            # Step 5 (Booking Click) branches directly from Step 3 (Proposal Action).
            if key == "gmail_signin":
                parent_ord = first_ord
            elif key == "outbound_booking_click":
                parent_ord = step3_ord
            else:
                parent_ord = prev_ord
            if idx == 1:
                step_conv = 100.0 if ord_cnt > 0 else 0.0
                drop_off = 0.0
            else:
                step_conv = round(100.0 * ord_cnt / parent_ord, 1) if parent_ord > 0 else 0.0
                drop_off = round(100.0 - step_conv, 1) if parent_ord > 0 else 0.0
            of_top = round(100.0 * ord_cnt / first_ord, 1) if first_ord > 0 else 0.0
            ordered_steps.append(
                {
                    "step": idx,
                    "event_type": key,
                    "label_he": label_he,
                    "label_en": label_en,
                    "count": ord_cnt,
                    "raw_count": raw_cnt,
                    "step_conversion_pct": step_conv,
                    "drop_off_pct": drop_off,
                    "pct_of_visits": of_top,
                }
            )
            raw_steps.append(
                {
                    "step": idx,
                    "event_type": key,
                    "label_he": label_he,
                    "label_en": label_en,
                    "count": raw_cnt,
                }
            )
            prev_ord = ord_cnt

        last_ord = ordered_steps[-1]["count"] if ordered_steps else 0
        overall_conv = round(100.0 * last_ord / first_ord, 1) if first_ord > 0 else 0.0

        searchers_with_bonus_results = int((row["searchers_with_bonus_results"] if row else 0) or 0)
        searchers_only_zero_bonus = int((row["searchers_only_zero_bonus"] if row else 0) or 0)
        zero_bonus_rescued_to_alert = int((row["zero_bonus_rescued_to_alert"] if row else 0) or 0)
        bonus_result_searcher_pct = (
            round(100.0 * searchers_with_bonus_results / step2_ord, 1)
            if step2_ord > 0
            else 0.0
        )
        zero_bonus_rescue_pct = (
            round(100.0 * zero_bonus_rescued_to_alert / searchers_only_zero_bonus, 1)
            if searchers_only_zero_bonus > 0
            else 0.0
        )

        booking_handoff_visitors = int((row["booking_handoff_visitors"] if row else 0) or 0)
        favorites_visitors = int((row["favorites_visitors"] if row else 0) or 0)
        alerts_visitors = int((row["alerts_visitors"] if row else 0) or 0)
        share_visitors = int((row["share_visitors"] if row else 0) or 0)

        search_with_bonus_action_visitors = int(
            (row["search_with_bonus_action_visitors"] if row else 0) or 0
        )
        search_with_bonus_to_action_pct = (
            round(100.0 * search_with_bonus_action_visitors / searchers_with_bonus_results, 1)
            if searchers_with_bonus_results > 0
            else 0.0
        )
        booking_handoff_elal_visitors = int(
            (row["booking_handoff_elal_visitors"] if row else 0) or 0
        )
        booking_handoff_to_elal_pct = (
            round(100.0 * booking_handoff_elal_visitors / booking_handoff_visitors, 1)
            if booking_handoff_visitors > 0
            else 0.0
        )
        direct_elal_without_search_visitors = int(
            (row["direct_elal_without_search_visitors"] if row else 0) or 0
        )

        src_map = {
            str(r["src_bucket"]): (int(r["click_count"] or 0), int(r["unique_visitors"] or 0))
            for r in outbound_src_rows
        }
        src_total = sum(v[0] for v in src_map.values())
        outbound_by_source = [
            {
                "source": src_key,
                "click_count": src_map.get(src_key, (0, 0))[0],
                "unique_visitors": src_map.get(src_key, (0, 0))[1],
                "share_pct": round(100.0 * src_map.get(src_key, (0, 0))[0] / src_total, 1)
                if src_total > 0
                else 0.0,
            }
            for src_key in ("search", "hunter_alert", "favorites", "other")
        ]

        return {
            "range": spec.to_dict(),
            "filters": {"exclude_admin": exclude_admin},
            "overall_conversion_pct": overall_conv,
            "ordered_steps": ordered_steps,
            "raw_steps": raw_steps,
            "search_quality": {
                "searchers_with_bonus_results": searchers_with_bonus_results,
                "searchers_only_zero_bonus": searchers_only_zero_bonus,
                "bonus_result_searcher_pct": bonus_result_searcher_pct,
                "zero_bonus_rescued_to_alert": zero_bonus_rescued_to_alert,
                "zero_bonus_rescue_pct": zero_bonus_rescue_pct,
            },
            "intent_breakdown": {
                "booking_handoff_visitors": booking_handoff_visitors,
                "favorites_visitors": favorites_visitors,
                "alerts_visitors": alerts_visitors,
                "share_visitors": share_visitors,
            },
            "handoff_conversion": {
                "search_with_bonus_action_visitors": search_with_bonus_action_visitors,
                "search_with_bonus_to_action_pct": search_with_bonus_to_action_pct,
                "booking_handoff_elal_visitors": booking_handoff_elal_visitors,
                "booking_handoff_to_elal_pct": booking_handoff_to_elal_pct,
                "direct_elal_without_search_visitors": direct_elal_without_search_visitors,
            },
            "outbound_targets": [
                {
                    "outbound_target": str(r["outbound_target"]),
                    "click_count": int(r["click_count"] or 0),
                    "unique_visitors": int(r["unique_visitors"] or 0),
                }
                for r in outbound_rows
            ],
            "outbound_by_source": outbound_by_source,
        }

    def get_zero_results(self, query_params: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """Run verified Metric 4 (zero-result and zero-bonus-seat searches ranked for sync prioritization)."""
        exclude_admin = self._resolve_exclude_admin(query_params)
        raw_limit = str((query_params or {}).get("limit") or "25").strip()
        try:
            limit = max(1, min(100, int(raw_limit)))
        except ValueError as exc:
            raise AnalyticsError(422, "limit must be an integer between 1 and 100.") from exc

        with self.repository.connection() as conn:
            spec = self._resolve_date_range(conn, query_params)
            admin_ids = self._resolve_admin_user_ids(conn) if exclude_admin else []
            adm_sql_ue, adm_params = self._build_admin_exclusion_sql(admin_ids, table_alias="ue")
            ue_date_sql = self._date_filter_sql(spec, "ue.event_date")
            q_args: dict[str, Any] = {
                "start_date": spec.start_date,
                "end_date": spec.end_date,
                "limit": limit,
                **adm_params,
            }

            rows = conn.execute(
                f"""
                WITH normalized_zero AS (
                    SELECT DISTINCT
                        ue.id AS event_id,
                        COALESCE(NULLIF(UPPER(TRIM(CAST(je.value AS TEXT))), ''), 'ANYWHERE') AS destination_iata,
                        COALESCE(NULLIF(UPPER(TRIM(ue.holiday_code)), ''), 'SPECIFIC_DATES') AS holiday_code,
                        COALESCE(NULLIF(TRIM(ue.travel_month), ''), 'UNSPECIFIED') AS travel_month,
                        COALESCE(NULLIF(UPPER(TRIM(ue.calendar_mode)), ''), 'WORKPLACE') AS calendar_mode,
                        COALESCE(ue.seated_passengers_count, 2) AS seated_passengers_count,
                        ue.is_zero_result,
                        ue.is_zero_bonus_seats,
                        ue.visitor_day_hash,
                        ue.created_at
                    FROM usage_events ue,
                         json_each(
                             CASE
                                 WHEN ue.destinations_json IS NOT NULL
                                  AND json_valid(ue.destinations_json)
                                  AND json_type(ue.destinations_json) = 'array'
                                  AND json_array_length(ue.destinations_json) > 0
                                 THEN ue.destinations_json
                                 WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
                                 THEN json_array(UPPER(TRIM(ue.destination_iata)))
                                 ELSE '["ANYWHERE"]'
                             END
                         ) je
                    WHERE ue.event_type = 'search_executed'
                      AND {_NON_AUTOLOAD_UE_SQL}
                      {ue_date_sql}
                      AND (ue.is_zero_result = 1 OR ue.is_zero_bonus_seats = 1)
                      {adm_sql_ue}
                )
                SELECT
                    destination_iata,
                    holiday_code,
                    travel_month,
                    calendar_mode,
                    ROUND(AVG(seated_passengers_count), 1) AS avg_seated_pax,
                    COUNT(DISTINCT event_id) AS zero_searches_count,
                    SUM(is_zero_result) AS strict_zero_results_count,
                    SUM(is_zero_bonus_seats) AS zero_bonus_seats_count,
                    COUNT(DISTINCT visitor_day_hash) AS affected_visitors,
                    MAX(created_at) AS last_seen_at
                FROM normalized_zero
                GROUP BY 1, 2, 3, 4
                ORDER BY zero_searches_count DESC, last_seen_at DESC
                LIMIT :limit
                """,
                q_args,
            ).fetchall()

        items = [
            {
                "destination_iata": str(r["destination_iata"]),
                "holiday_code": str(r["holiday_code"]),
                "travel_month": str(r["travel_month"]),
                "calendar_mode": str(r["calendar_mode"]),
                "avg_seated_pax": float(r["avg_seated_pax"] or 2.0),
                "zero_searches_count": int(r["zero_searches_count"] or 0),
                "strict_zero_results_count": int(r["strict_zero_results_count"] or 0),
                "zero_bonus_seats_count": int(r["zero_bonus_seats_count"] or 0),
                "affected_visitors": int(r["affected_visitors"] or 0),
                "last_seen_at": str(r["last_seen_at"] or ""),
            }
            for r in rows
        ]
        return {
            "range": spec.to_dict(),
            "filters": {"exclude_admin": exclude_admin},
            "count": len(items),
            "items": items,
        }

    def get_alerts_analytics(self, query_params: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """Return Bonus-Seat Hunter delivery health, alert inventory, EL AL attribution funnel, and top tracked targets."""
        exclude_admin = self._resolve_exclude_admin(query_params)

        def _delivery_summary(d_row: Any) -> dict[str, Any]:
            total = int((d_row["total"] if d_row else 0) or 0)
            sent = int((d_row["sent"] if d_row else 0) or 0)
            failed = int((d_row["failed_smtp"] if d_row else 0) or 0)
            cd = int((d_row["skipped_cooldown"] if d_row else 0) or 0)
            opt_out = int((d_row["skipped_opt_out"] if d_row else 0) or 0)
            test_ob = int((d_row["test_outbox"] if d_row else 0) or 0)
            attempted = sent + failed
            rate = round(100.0 * sent / attempted, 1) if attempted > 0 else None
            return {
                "total": total,
                "sent": sent,
                "failed_smtp": failed,
                "skipped_cooldown": cd,
                "skipped_opt_out": opt_out,
                "test_outbox": test_ob,
                "smtp_attempted": attempted,
                "smtp_success_rate_pct": rate,
            }

        with self.repository.connection() as conn:
            spec = self._resolve_date_range(conn, query_params)
            admin_ids = self._resolve_admin_user_ids(conn) if exclude_admin else []
            adm_sql, adm_params = self._build_admin_exclusion_sql(admin_ids)
            adm_sql_sa, _ = self._build_admin_exclusion_sql(admin_ids, table_alias="sa")
            ev_date_sql = self._date_filter_sql(spec, "event_date")
            deliv_date_sql = self._date_filter_sql(spec, "substr(sent_at, 1, 10)")
            alert_created_date_sql = self._date_filter_sql(spec, "substr(created_at, 1, 10)")
            sa_created_date_sql = self._date_filter_sql(spec, "substr(sa.created_at, 1, 10)")
            q_args: dict[str, Any] = {
                "start_date": spec.start_date,
                "end_date": spec.end_date,
                **adm_params,
            }

            deliv_select = """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN delivery_status = 'SENT' THEN 1 ELSE 0 END) AS sent,
                    SUM(CASE WHEN delivery_status = 'FAILED_SMTP' THEN 1 ELSE 0 END) AS failed_smtp,
                    SUM(CASE WHEN delivery_status = 'SKIPPED_COOLDOWN' THEN 1 ELSE 0 END) AS skipped_cooldown,
                    SUM(CASE WHEN delivery_status = 'SKIPPED_OPT_OUT' THEN 1 ELSE 0 END) AS skipped_opt_out,
                    SUM(CASE WHEN delivery_status = 'TEST_OUTBOX' THEN 1 ELSE 0 END) AS test_outbox
                FROM alert_deliveries
            """
            deliv_range_row = conn.execute(
                f"{deliv_select} WHERE 1=1 {deliv_date_sql} {adm_sql}",
                q_args,
            ).fetchone()
            deliv_all_row = conn.execute(
                f"{deliv_select} WHERE 1=1 {adm_sql}",
                q_args,
            ).fetchone()

            if spec.is_all_time:
                created_in_range_expr = "COUNT(*)"
                zero_bonus_in_range_expr = "SUM(CASE WHEN created_from_zero_bonus = 1 THEN 1 ELSE 0 END)"
            else:
                created_in_range_expr = (
                    "SUM(CASE WHEN substr(created_at, 1, 10) BETWEEN :start_date AND :end_date THEN 1 ELSE 0 END)"
                )
                zero_bonus_in_range_expr = (
                    "SUM(CASE WHEN created_from_zero_bonus = 1 "
                    "AND substr(created_at, 1, 10) BETWEEN :start_date AND :end_date THEN 1 ELSE 0 END)"
                )

            inv_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'ACTIVE' THEN 1 ELSE 0 END) AS active,
                    SUM(CASE WHEN status = 'TRIGGERED' THEN 1 ELSE 0 END) AS triggered,
                    SUM(CASE WHEN status = 'PAUSED' THEN 1 ELSE 0 END) AS paused,
                    SUM(CASE WHEN status = 'EXPIRED' THEN 1 ELSE 0 END) AS expired,
                    SUM(CASE WHEN status IN ('ACTIVE', 'TRIGGERED') AND notify_email = 1 THEN 1 ELSE 0 END) AS email_enabled_count,
                    SUM(CASE WHEN status IN ('ACTIVE', 'TRIGGERED') AND notify_email = 0 THEN 1 ELSE 0 END) AS in_app_only_count,
                    {created_in_range_expr} AS created_in_range,
                    SUM(CASE WHEN created_from_zero_bonus = 1 THEN 1 ELSE 0 END) AS created_from_zero_bonus_total,
                    {zero_bonus_in_range_expr} AS created_from_zero_bonus_in_range
                FROM saved_alerts
                WHERE 1=1
                  {adm_sql}
                """,
                q_args,
            ).fetchone()

            zb_search_row = conn.execute(
                f"""
                SELECT COUNT(*) AS c
                FROM usage_events
                WHERE event_type = 'search_executed'
                  AND {_NON_AUTOLOAD_SQL}
                  AND is_zero_bonus_seats = 1
                  {ev_date_sql}
                  {adm_sql}
                """,
                q_args,
            ).fetchone()

            attr_row = conn.execute(
                f"""
                WITH ev_parsed AS (
                    SELECT
                        event_type,
                        event_date,
                        visitor_day_hash,
                        proposal_id,
                        outbound_target,
                        CASE WHEN json_valid(metadata_json)
                             THEN json_extract(metadata_json, '$.source')
                             ELSE NULL
                        END AS meta_source,
                        CASE WHEN json_valid(metadata_json)
                             THEN json_extract(metadata_json, '$.alert_entry_source')
                             ELSE NULL
                        END AS meta_entry
                    FROM usage_events
                    WHERE event_type IN ('alert_triggered', 'alert_opened', 'outbound_booking_click')
                      {ev_date_sql}
                      {adm_sql}
                )
                SELECT
                    SUM(CASE WHEN event_type = 'alert_triggered' THEN 1 ELSE 0 END) AS alerts_triggered_events,
                    SUM(CASE WHEN event_type = 'alert_opened' THEN 1 ELSE 0 END) AS email_opens,
                    COUNT(DISTINCT CASE WHEN event_type = 'alert_opened'
                        THEN event_date || ':' || visitor_day_hash END) AS email_opens_unique_visitors,
                    SUM(CASE
                        WHEN event_type = 'outbound_booking_click'
                         AND meta_source = 'hunter_alert'
                         AND meta_entry IN ('email', 'email_footer')
                        THEN 1 ELSE 0
                    END) AS clicks_from_email,
                    SUM(CASE
                        WHEN event_type = 'outbound_booking_click'
                         AND meta_source = 'hunter_alert'
                         AND COALESCE(meta_entry, '') NOT IN ('email', 'email_footer')
                        THEN 1 ELSE 0
                    END) AS clicks_from_in_app,
                    SUM(CASE
                        WHEN event_type = 'outbound_booking_click'
                         AND COALESCE(meta_source, '') != 'hunter_alert'
                         AND COALESCE(proposal_id, '') LIKE 'hunter-%'
                        THEN 1 ELSE 0
                    END) AS clicks_legacy_hunter
                FROM ev_parsed
                """,
                q_args,
            ).fetchone()

            top_dest_rows = conn.execute(
                f"""
                WITH expanded AS (
                    SELECT DISTINCT
                        sa.id AS alert_id,
                        sa.status,
                        sa.created_from_zero_bonus,
                        UPPER(TRIM(CAST(je.value AS TEXT))) AS dest_code
                    FROM saved_alerts sa,
                         json_each(sa.destination_iatas_json) je
                    WHERE sa.destination_iatas_json IS NOT NULL
                      AND json_valid(sa.destination_iatas_json)
                      AND json_type(sa.destination_iatas_json) = 'array'
                      AND TRIM(CAST(je.value AS TEXT)) != ''
                      {sa_created_date_sql}
                      {adm_sql_sa}
                )
                SELECT
                    dest_code AS destination_iata,
                    COUNT(*) AS alerts_count,
                    SUM(CASE WHEN status = 'ACTIVE' THEN 1 ELSE 0 END) AS active_alerts_count,
                    SUM(CASE WHEN status = 'TRIGGERED' THEN 1 ELSE 0 END) AS triggered_alerts_count,
                    SUM(CASE WHEN created_from_zero_bonus = 1 THEN 1 ELSE 0 END) AS zero_bonus_alerts_count
                FROM expanded
                GROUP BY dest_code
                ORDER BY alerts_count DESC, destination_iata ASC
                LIMIT 12
                """,
                q_args,
            ).fetchall()

            top_hol_rows = conn.execute(
                f"""
                SELECT
                    COALESCE(NULLIF(UPPER(TRIM(holiday_code)), ''), 'SPECIFIC_DATES') AS holiday_bucket,
                    COUNT(*) AS alerts_count,
                    SUM(CASE WHEN status = 'ACTIVE' THEN 1 ELSE 0 END) AS active_alerts_count,
                    SUM(CASE WHEN status = 'TRIGGERED' THEN 1 ELSE 0 END) AS triggered_alerts_count
                FROM saved_alerts
                WHERE 1=1
                  {alert_created_date_sql}
                  {adm_sql}
                GROUP BY COALESCE(NULLIF(UPPER(TRIM(holiday_code)), ''), 'SPECIFIC_DATES')
                ORDER BY alerts_count DESC, holiday_bucket ASC
                LIMIT 10
                """,
                q_args,
            ).fetchall()

            v3_start_row = conn.execute(
                """
                SELECT MIN(event_date) AS tracking_start_date
                FROM usage_events
                WHERE event_date IS NOT NULL
                  AND length(event_date) >= 10
                  AND (
                      event_type = 'alert_opened'
                      OR referrer_host IS NOT NULL
                      OR ua_family IS NOT NULL
                      OR (
                          json_valid(metadata_json)
                          AND json_extract(metadata_json, '$.alert_entry_source') IS NOT NULL
                      )
                  )
                """
            ).fetchone()
            raw_tracking_start = (
                str(v3_start_row["tracking_start_date"] or "").strip()[:10]
                if v3_start_row is not None
                else ""
            )
            tracking_start_date: Optional[str] = (
                raw_tracking_start if _ISO_DATE_RE.match(raw_tracking_start) else None
            )
            if tracking_start_date is not None:
                measured_row = conn.execute(
                    f"""
                    SELECT COUNT(*) AS c
                    FROM alert_deliveries
                    WHERE delivery_status = 'SENT'
                      AND substr(sent_at, 1, 10) >= :tracking_start_date
                      {deliv_date_sql}
                      {adm_sql}
                    """,
                    {**q_args, "tracking_start_date": tracking_start_date},
                ).fetchone()
                emails_sent_measured = int((measured_row["c"] if measured_row else 0) or 0)
            else:
                emails_sent_measured = 0

        deliveries_in_range = _delivery_summary(deliv_range_row)
        deliveries_all_time = _delivery_summary(deliv_all_row)

        created_from_zb_in_range = int((inv_row["created_from_zero_bonus_in_range"] if inv_row else 0) or 0)
        zb_searches_in_range = int((zb_search_row["c"] if zb_search_row else 0) or 0)
        zb_rescue_rate = (
            round(100.0 * created_from_zb_in_range / zb_searches_in_range, 1)
            if zb_searches_in_range > 0
            else 0.0
        )

        emails_sent = deliveries_in_range["sent"]
        email_opens = int((attr_row["email_opens"] if attr_row else 0) or 0)
        email_opens_unique = int((attr_row["email_opens_unique_visitors"] if attr_row else 0) or 0)
        clicks_from_email = int((attr_row["clicks_from_email"] if attr_row else 0) or 0)
        clicks_from_in_app = int((attr_row["clicks_from_in_app"] if attr_row else 0) or 0)
        clicks_legacy_hunter = int((attr_row["clicks_legacy_hunter"] if attr_row else 0) or 0)
        elal_clicks_total = clicks_from_email + clicks_from_in_app + clicks_legacy_hunter

        email_open_rate_pct = (
            round(100.0 * email_opens / emails_sent, 1) if emails_sent > 0 else None
        )
        measured_open_rate_pct = (
            round(100.0 * email_opens / emails_sent_measured, 1)
            if emails_sent_measured > 0
            else None
        )
        click_through_from_opens_pct = (
            round(100.0 * clicks_from_email / email_opens, 1) if email_opens > 0 else None
        )
        alert_to_elal_rate_pct = (
            round(100.0 * elal_clicks_total / emails_sent, 1) if emails_sent > 0 else None
        )
        has_legacy_unattributed_data = bool(
            clicks_legacy_hunter > 0 or (emails_sent > emails_sent_measured)
        )

        return {
            "range": spec.to_dict(),
            "filters": {"exclude_admin": exclude_admin},
            "deliveries_in_range": deliveries_in_range,
            "deliveries_all_time": deliveries_all_time,
            "alerts_inventory": {
                "total": int((inv_row["total"] if inv_row else 0) or 0),
                "active": int((inv_row["active"] if inv_row else 0) or 0),
                "triggered": int((inv_row["triggered"] if inv_row else 0) or 0),
                "paused": int((inv_row["paused"] if inv_row else 0) or 0),
                "expired": int((inv_row["expired"] if inv_row else 0) or 0),
                "email_enabled_count": int((inv_row["email_enabled_count"] if inv_row else 0) or 0),
                "in_app_only_count": int((inv_row["in_app_only_count"] if inv_row else 0) or 0),
                "created_in_range": int((inv_row["created_in_range"] if inv_row else 0) or 0),
                "created_from_zero_bonus_total": int(
                    (inv_row["created_from_zero_bonus_total"] if inv_row else 0) or 0
                ),
                "created_from_zero_bonus_in_range": created_from_zb_in_range,
                "zero_bonus_searches_in_range": zb_searches_in_range,
                "zero_bonus_rescue_rate_pct": zb_rescue_rate,
            },
            "attribution_funnel": {
                "alerts_triggered_events": int(
                    (attr_row["alerts_triggered_events"] if attr_row else 0) or 0
                ),
                "emails_sent": emails_sent,
                "emails_sent_measured": emails_sent_measured,
                "email_opens": email_opens,
                "email_opens_unique_visitors": email_opens_unique,
                "elal_clicks_from_alerts_total": elal_clicks_total,
                "elal_clicks_breakdown": {
                    "from_email": clicks_from_email,
                    "from_in_app": clicks_from_in_app,
                    "legacy_hunter": clicks_legacy_hunter,
                },
                "email_open_rate_pct": email_open_rate_pct,
                "measured_open_rate_pct": measured_open_rate_pct,
                "click_through_from_opens_pct": click_through_from_opens_pct,
                "alert_to_elal_rate_pct": alert_to_elal_rate_pct,
                "has_legacy_unattributed_data": has_legacy_unattributed_data,
            },
            "top_tracked_destinations": [
                {
                    "destination_iata": str(r["destination_iata"]),
                    "alerts_count": int(r["alerts_count"] or 0),
                    "active_alerts_count": int(r["active_alerts_count"] or 0),
                    "triggered_alerts_count": int(r["triggered_alerts_count"] or 0),
                    "zero_bonus_alerts_count": int(r["zero_bonus_alerts_count"] or 0),
                }
                for r in top_dest_rows
            ],
            "top_tracked_holidays": [
                {
                    "holiday_bucket": str(r["holiday_bucket"]),
                    "alerts_count": int(r["alerts_count"] or 0),
                    "active_alerts_count": int(r["active_alerts_count"] or 0),
                    "triggered_alerts_count": int(r["triggered_alerts_count"] or 0),
                }
                for r in top_hol_rows
            ],
        }

    def get_audience_analytics(self, query_params: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """Return privacy-first audience, acquisition, search profile, Israel-time activity, and system health."""
        exclude_admin = self._resolve_exclude_admin(query_params)
        freshness = self.repository.get_public_inventory_freshness()
        live_mode = self.repository.is_live_fetch_mode()

        with self.repository.connection() as conn:
            spec = self._resolve_date_range(conn, query_params)
            admin_ids = self._resolve_admin_user_ids(conn) if exclude_admin else []
            adm_sql, adm_params = self._build_admin_exclusion_sql(admin_ids)
            adm_sql_u, _ = self._build_admin_exclusion_sql(
                admin_ids, table_alias="u", column_name="id"
            )
            ev_date_sql = self._date_filter_sql(spec, "event_date")
            ue_date_sql = self._date_filter_sql(spec, "ue.event_date")
            fb_date_sql = self._date_filter_sql(spec, "substr(created_at, 1, 10)")
            q_args: dict[str, Any] = {
                "start_date": spec.start_date,
                "end_date": spec.end_date,
                **adm_params,
            }

            # 1. Users growth & retention
            if spec.is_all_time:
                new_user_expr = "COUNT(*)"
                login_active_cond = "(u.last_login_at IS NOT NULL AND TRIM(u.last_login_at) != '')"
                prior_cohort_cond = "0"
            else:
                new_user_expr = (
                    "SUM(CASE WHEN substr(u.created_at, 1, 10) BETWEEN :start_date AND :end_date THEN 1 ELSE 0 END)"
                )
                login_active_cond = "(substr(COALESCE(u.last_login_at, ''), 1, 10) BETWEEN :start_date AND :end_date)"
                prior_cohort_cond = (
                    "(length(COALESCE(u.created_at, '')) >= 10 AND substr(u.created_at, 1, 10) < :start_date)"
                )

            active_cond = f"""(
                {login_active_cond}
                OR EXISTS (
                    SELECT 1 FROM usage_events ue
                    WHERE ue.user_id = u.id
                      {ue_date_sql}
                      AND (ue.event_type != 'search_executed' OR {_NON_AUTOLOAD_UE_SQL})
                )
            )"""
            returning_cond = f"""(
                (
                    length(COALESCE(u.last_login_at, '')) >= 10
                    AND length(COALESCE(u.created_at, '')) >= 10
                    AND substr(u.last_login_at, 1, 10) > substr(u.created_at, 1, 10)
                )
                OR (
                    SELECT COUNT(DISTINCT ue2.event_date)
                    FROM usage_events ue2
                    WHERE ue2.user_id = u.id
                      AND (ue2.event_type != 'search_executed' OR {_NON_AUTOLOAD_UE2_SQL})
                ) >= 2
                OR {prior_cohort_cond}
            )"""

            users_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_registered,
                    {new_user_expr} AS new_in_range,
                    SUM(CASE WHEN {active_cond} THEN 1 ELSE 0 END) AS active_in_range,
                    SUM(CASE WHEN {active_cond} AND {returning_cond} THEN 1 ELSE 0 END) AS returning_in_range,
                    SUM(CASE WHEN u.notifications_enabled = 1 THEN 1 ELSE 0 END) AS notifications_enabled_count
                FROM users u
                WHERE 1=1
                  {adm_sql_u}
                """,
                q_args,
            ).fetchone()

            # 2. Referrer split (page_visit only)
            ref_counts_row = conn.execute(
                f"""
                SELECT
                    SUM(CASE WHEN referrer_host IS NOT NULL AND TRIM(referrer_host) != '' THEN 1 ELSE 0 END) AS tracked_visits,
                    SUM(CASE WHEN referrer_host IS NULL OR TRIM(referrer_host) = '' THEN 1 ELSE 0 END) AS untracked_visits
                FROM usage_events
                WHERE event_type = 'page_visit'
                  {ev_date_sql}
                  {adm_sql}
                """,
                q_args,
            ).fetchone()
            ref_item_rows = conn.execute(
                f"""
                SELECT
                    LOWER(TRIM(referrer_host)) AS referrer_host,
                    COUNT(*) AS visits,
                    COUNT(DISTINCT event_date || ':' || visitor_day_hash) AS unique_visitors
                FROM usage_events
                WHERE event_type = 'page_visit'
                  AND referrer_host IS NOT NULL
                  AND TRIM(referrer_host) != ''
                  {ev_date_sql}
                  {adm_sql}
                GROUP BY LOWER(TRIM(referrer_host))
                ORDER BY visits DESC, referrer_host ASC
                LIMIT 200
                """,
                q_args,
            ).fetchall()

            # 2b. First-party cookie-free UTM campaign & ad attribution (page_visit -> full funnel)
            utm_totals_row = conn.execute(
                f"""
                WITH parsed AS (
                    SELECT
                        event_date,
                        visitor_day_hash,
                        CASE WHEN json_valid(metadata_json)
                             THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_source'), '')))
                             ELSE ''
                        END AS utm_source,
                        CASE WHEN json_valid(metadata_json)
                             THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_campaign'), '')))
                             ELSE ''
                        END AS utm_campaign
                    FROM usage_events
                    WHERE event_type = 'page_visit'
                      {ev_date_sql}
                      {adm_sql}
                )
                SELECT
                    COUNT(*) AS total_page_visits,
                    SUM(CASE WHEN utm_source != '' OR utm_campaign != '' THEN 1 ELSE 0 END) AS tracked_utm_visits,
                    COUNT(DISTINCT CASE WHEN utm_source != '' OR utm_campaign != ''
                        THEN event_date || ':' || visitor_day_hash END) AS unique_utm_visitors
                FROM parsed
                """,
                q_args,
            ).fetchone()
            utm_item_rows = conn.execute(
                f"""
                WITH utm_visits AS (
                    SELECT
                        id,
                        event_date,
                        visitor_day_hash,
                        created_at,
                        CASE WHEN json_valid(metadata_json)
                             THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_source'), '')))
                             ELSE ''
                        END AS utm_source,
                        CASE WHEN json_valid(metadata_json)
                             THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_medium'), '')))
                             ELSE ''
                        END AS utm_medium,
                        CASE WHEN json_valid(metadata_json)
                             THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_campaign'), '')))
                             ELSE ''
                        END AS utm_campaign,
                        CASE WHEN json_valid(metadata_json)
                             THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.utm_content'), '')))
                             ELSE ''
                        END AS utm_content
                    FROM usage_events
                    WHERE event_type = 'page_visit'
                      {ev_date_sql}
                      {adm_sql}
                ),
                tagged_visits AS (
                    SELECT *
                    FROM utm_visits
                    WHERE utm_source != '' OR utm_campaign != ''
                ),
                visit_counts AS (
                    SELECT
                        utm_source,
                        utm_medium,
                        utm_campaign,
                        utm_content,
                        COUNT(*) AS visits,
                        COUNT(DISTINCT event_date || ':' || visitor_day_hash) AS raw_unique_visitors
                    FROM tagged_visits
                    GROUP BY utm_source, utm_medium, utm_campaign, utm_content
                ),
                candidate_actions AS (
                    SELECT
                        id,
                        event_date,
                        visitor_day_hash,
                        event_type,
                        outbound_target,
                        created_at
                    FROM usage_events
                    WHERE event_type IN ('search_executed', 'gmail_signin', 'alert_created', 'outbound_booking_click')
                      AND (event_type != 'search_executed' OR {_NON_AUTOLOAD_SQL})
                      {ev_date_sql}
                      {adm_sql}
                ),
                matched_action_utm AS (
                    SELECT
                        ca.id AS action_id,
                        ca.event_date,
                        ca.visitor_day_hash,
                        ca.event_type,
                        (
                            SELECT tv.id
                            FROM tagged_visits tv
                            WHERE tv.event_date = ca.event_date
                              AND tv.visitor_day_hash = ca.visitor_day_hash
                              AND datetime(tv.created_at) <= datetime(ca.created_at, '+10 seconds')
                            ORDER BY datetime(tv.created_at) DESC, tv.id DESC
                            LIMIT 1
                        ) AS matched_visit_id
                    FROM candidate_actions ca
                ),
                attributed_funnel AS (
                    SELECT
                        tv.utm_source,
                        tv.utm_medium,
                        tv.utm_campaign,
                        tv.utm_content,
                        COUNT(DISTINCT CASE WHEN mau.event_type = 'search_executed'
                            THEN mau.event_date || ':' || mau.visitor_day_hash END) AS search_visitors,
                        SUM(CASE WHEN mau.event_type = 'search_executed' THEN 1 ELSE 0 END) AS searches_count,
                        COUNT(DISTINCT CASE WHEN mau.event_type = 'gmail_signin'
                            THEN mau.event_date || ':' || mau.visitor_day_hash END) AS signin_visitors,
                        COUNT(DISTINCT CASE WHEN mau.event_type = 'alert_created'
                            THEN mau.event_date || ':' || mau.visitor_day_hash END) AS alert_visitors,
                        SUM(CASE WHEN mau.event_type = 'alert_created' THEN 1 ELSE 0 END) AS alerts_created,
                        COUNT(DISTINCT CASE WHEN mau.event_type = 'outbound_booking_click'
                            THEN mau.event_date || ':' || mau.visitor_day_hash END) AS outbound_visitors,
                        SUM(CASE WHEN mau.event_type = 'outbound_booking_click' THEN 1 ELSE 0 END) AS outbound_clicks
                    FROM matched_action_utm mau
                    INNER JOIN tagged_visits tv ON tv.id = mau.matched_visit_id
                    GROUP BY tv.utm_source, tv.utm_medium, tv.utm_campaign, tv.utm_content
                )
                SELECT
                    vc.utm_source,
                    vc.utm_medium,
                    vc.utm_campaign,
                    vc.utm_content,
                    vc.visits,
                    vc.raw_unique_visitors AS unique_visitors,
                    COALESCE(af.search_visitors, 0) AS search_visitors,
                    COALESCE(af.searches_count, 0) AS searches_count,
                    COALESCE(af.signin_visitors, 0) AS signin_visitors,
                    COALESCE(af.alert_visitors, 0) AS alert_visitors,
                    COALESCE(af.alerts_created, 0) AS alerts_created,
                    COALESCE(af.outbound_visitors, 0) AS outbound_visitors,
                    COALESCE(af.outbound_clicks, 0) AS outbound_clicks
                FROM visit_counts vc
                LEFT JOIN attributed_funnel af
                  ON af.utm_source = vc.utm_source
                 AND af.utm_medium = vc.utm_medium
                 AND af.utm_campaign = vc.utm_campaign
                 AND af.utm_content = vc.utm_content
                ORDER BY vc.raw_unique_visitors DESC, vc.visits DESC, vc.utm_campaign ASC, vc.utm_content ASC
                LIMIT 25
                """,
                q_args,
            ).fetchall()

            # 3. Browser / UA family split (page_visit only)
            ua_counts_row = conn.execute(
                f"""
                SELECT
                    SUM(CASE WHEN ua_family IS NOT NULL THEN 1 ELSE 0 END) AS tracked_visits,
                    SUM(CASE WHEN ua_family IS NULL THEN 1 ELSE 0 END) AS untracked_visits
                FROM usage_events
                WHERE event_type = 'page_visit'
                  {ev_date_sql}
                  {adm_sql}
                """,
                q_args,
            ).fetchone()
            ua_item_rows = conn.execute(
                f"""
                SELECT
                    LOWER(TRIM(ua_family)) AS ua_family,
                    COUNT(*) AS visits,
                    COUNT(DISTINCT event_date || ':' || visitor_day_hash) AS unique_visitors
                FROM usage_events
                WHERE event_type = 'page_visit'
                  AND ua_family IS NOT NULL
                  {ev_date_sql}
                  {adm_sql}
                GROUP BY LOWER(TRIM(ua_family))
                ORDER BY visits DESC, ua_family ASC
                """,
                q_args,
            ).fetchall()

            # 4. PWA standalone vs browser split (page_visit only, json_valid guarded)
            pwa_row = conn.execute(
                f"""
                WITH dm_parsed AS (
                    SELECT
                        event_date,
                        visitor_day_hash,
                        CASE WHEN json_valid(metadata_json)
                             THEN LOWER(TRIM(COALESCE(json_extract(metadata_json, '$.display_mode'), '')))
                             ELSE ''
                        END AS dm
                    FROM usage_events
                    WHERE event_type = 'page_visit'
                      {ev_date_sql}
                      {adm_sql}
                )
                SELECT
                    SUM(CASE WHEN dm IN ('pwa', 'browser') THEN 1 ELSE 0 END) AS tracked_visits,
                    SUM(CASE WHEN dm NOT IN ('pwa', 'browser') THEN 1 ELSE 0 END) AS untracked_visits,
                    SUM(CASE WHEN dm = 'pwa' THEN 1 ELSE 0 END) AS pwa_visits,
                    SUM(CASE WHEN dm = 'browser' THEN 1 ELSE 0 END) AS browser_visits,
                    COUNT(DISTINCT CASE WHEN dm = 'pwa'
                        THEN event_date || ':' || visitor_day_hash END) AS pwa_visitors,
                    COUNT(DISTINCT CASE WHEN dm = 'browser'
                        THEN event_date || ':' || visitor_day_hash END) AS browser_visitors
                FROM dm_parsed
                """,
                q_args,
            ).fetchone()

            # 5. Search profile (calendar_mode + party size; user-initiated searches only)
            cal_rows = conn.execute(
                f"""
                SELECT
                    COALESCE(NULLIF(UPPER(TRIM(calendar_mode)), ''), 'WORKPLACE') AS cal_mode,
                    COUNT(*) AS search_count
                FROM usage_events
                WHERE event_type = 'search_executed'
                  AND {_NON_AUTOLOAD_SQL}
                  {ev_date_sql}
                  {adm_sql}
                GROUP BY COALESCE(NULLIF(UPPER(TRIM(calendar_mode)), ''), 'WORKPLACE')
                """,
                q_args,
            ).fetchall()

            pax_rows = conn.execute(
                f"""
                SELECT
                    CASE
                        WHEN COALESCE(seated_passengers_count, 2) <= 1 THEN '1'
                        WHEN COALESCE(seated_passengers_count, 2) = 2 THEN '2'
                        WHEN COALESCE(seated_passengers_count, 2) = 3 THEN '3'
                        ELSE '4+'
                    END AS bucket,
                    COUNT(*) AS search_count,
                    SUM(CASE WHEN is_zero_bonus_seats = 1 THEN 1 ELSE 0 END) AS zero_bonus_count
                FROM usage_events
                WHERE event_type = 'search_executed'
                  AND {_NON_AUTOLOAD_SQL}
                  {ev_date_sql}
                  {adm_sql}
                GROUP BY 1
                """,
                q_args,
            ).fetchall()

            # 6. Israel-time activity (searches + outbound clicks)
            activity_rows = conn.execute(
                f"""
                SELECT event_type, created_at
                FROM usage_events
                WHERE event_type IN ('search_executed', 'outbound_booking_click')
                  AND (event_type != 'search_executed' OR {_NON_AUTOLOAD_SQL})
                  {ev_date_sql}
                  {adm_sql}
                """,
                q_args,
            ).fetchall()

            # 7. System health: live_flights_count + feedback_submissions summary
            now_iso_str = _now_iso()
            today_iso_str = _today_utc()
            live_cnt_row = conn.execute(
                """
                SELECT COUNT(*) AS c
                FROM elal_bonus_availability
                WHERE source_url LIKE '%#live%'
                  AND expires_at > ?
                  AND flight_date >= ?
                """,
                (now_iso_str, today_iso_str),
            ).fetchone()
            live_flights_count = int((live_cnt_row["c"] if live_cnt_row else 0) or 0)
            if live_flights_count == 0 and not live_mode:
                fallback_cnt_row = conn.execute(
                    """
                    SELECT COUNT(*) AS c
                    FROM elal_bonus_availability
                    WHERE expires_at > ?
                      AND flight_date >= ?
                    """,
                    (now_iso_str, today_iso_str),
                ).fetchone()
                live_flights_count = int((fallback_cnt_row["c"] if fallback_cnt_row else 0) or 0)

            fb_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_in_range,
                    SUM(CASE WHEN category = 'bug' THEN 1 ELSE 0 END) AS bug_cnt,
                    SUM(CASE WHEN category = 'idea' THEN 1 ELSE 0 END) AS idea_cnt,
                    SUM(CASE WHEN category = 'general' THEN 1 ELSE 0 END) AS general_cnt,
                    SUM(CASE WHEN delivery_status = 'FAILED_SMTP' THEN 1 ELSE 0 END) AS failed_deliveries
                FROM feedback_submissions
                WHERE 1=1
                  {fb_date_sql}
                  {adm_sql}
                """,
                q_args,
            ).fetchone()

        # Users post-processing
        total_registered = int((users_row["total_registered"] if users_row else 0) or 0)
        notif_enabled = int((users_row["notifications_enabled_count"] if users_row else 0) or 0)
        notif_opt_in_pct = (
            round(100.0 * notif_enabled / total_registered, 1) if total_registered > 0 else 0.0
        )

        # Referrer post-processing (canonicalize & merge historical aliases at read time)
        ref_tracked = int((ref_counts_row["tracked_visits"] if ref_counts_row else 0) or 0)
        ref_untracked = int((ref_counts_row["untracked_visits"] if ref_counts_row else 0) or 0)
        merged_refs: dict[str, list[int]] = {}
        for r in ref_item_rows:
            raw_h = str(r["referrer_host"] or "").strip().lower()
            if not raw_h:
                continue
            canon_h = "direct" if raw_h == "direct" else (normalize_referrer_host(raw_h) or "direct")
            cnt_v = int(r["visits"] or 0)
            cnt_u = int(r["unique_visitors"] or 0)
            slot = merged_refs.get(canon_h)
            if slot is None:
                merged_refs[canon_h] = [cnt_v, cnt_u]
            else:
                slot[0] += cnt_v
                slot[1] = min(slot[0], slot[1] + cnt_u)
        sorted_refs = sorted(merged_refs.items(), key=lambda kv: (-kv[1][0], kv[0]))[:12]
        ref_items = [
            {
                "referrer_host": canon_h,
                "visits": vals[0],
                "unique_visitors": vals[1],
                "share_pct": round(100.0 * vals[0] / ref_tracked, 1)
                if ref_tracked > 0
                else 0.0,
            }
            for canon_h, vals in sorted_refs
        ]

        # UTM campaign attribution post-processing
        utm_total_page_visits = int((utm_totals_row["total_page_visits"] if utm_totals_row else 0) or 0)
        utm_tracked_visits = int((utm_totals_row["tracked_utm_visits"] if utm_totals_row else 0) or 0)
        utm_unique_visitors = int((utm_totals_row["unique_utm_visitors"] if utm_totals_row else 0) or 0)
        utm_share_pct = (
            round(100.0 * utm_tracked_visits / utm_total_page_visits, 1)
            if utm_total_page_visits > 0
            else 0.0
        )
        utm_items = []
        for r in utm_item_rows:
            u_visits = int(r["visits"] or 0)
            u_uniq = int(r["unique_visitors"] or 0)
            u_search_vis = int(r["search_visitors"] or 0)
            u_alert_vis = int(r["alert_visitors"] or 0)
            u_out_vis = int(r["outbound_visitors"] or 0)
            utm_items.append(
                {
                    "utm_source": str(r["utm_source"] or ""),
                    "utm_medium": str(r["utm_medium"] or ""),
                    "utm_campaign": str(r["utm_campaign"] or ""),
                    "utm_content": str(r["utm_content"] or ""),
                    "visits": u_visits,
                    "unique_visitors": u_uniq,
                    "share_pct": round(100.0 * u_visits / utm_tracked_visits, 1)
                    if utm_tracked_visits > 0
                    else 0.0,
                    "search_visitors": u_search_vis,
                    "searches_count": int(r["searches_count"] or 0),
                    "search_rate_pct": round(100.0 * u_search_vis / u_uniq, 1) if u_uniq > 0 else 0.0,
                    "signin_visitors": int(r["signin_visitors"] or 0),
                    "alert_visitors": u_alert_vis,
                    "alerts_created": int(r["alerts_created"] or 0),
                    "alert_rate_pct": round(100.0 * u_alert_vis / u_uniq, 1) if u_uniq > 0 else 0.0,
                    "outbound_visitors": u_out_vis,
                    "outbound_clicks": int(r["outbound_clicks"] or 0),
                    "outbound_rate_pct": round(100.0 * u_out_vis / u_uniq, 1) if u_uniq > 0 else 0.0,
                }
            )

        # Browser post-processing
        ua_tracked = int((ua_counts_row["tracked_visits"] if ua_counts_row else 0) or 0)
        ua_untracked = int((ua_counts_row["untracked_visits"] if ua_counts_row else 0) or 0)
        ua_items = [
            {
                "ua_family": str(r["ua_family"]),
                "visits": int(r["visits"] or 0),
                "unique_visitors": int(r["unique_visitors"] or 0),
                "share_pct": round(100.0 * int(r["visits"] or 0) / ua_tracked, 1)
                if ua_tracked > 0
                else 0.0,
            }
            for r in ua_item_rows
        ]

        # PWA post-processing
        pwa_tracked = int((pwa_row["tracked_visits"] if pwa_row else 0) or 0)
        pwa_untracked = int((pwa_row["untracked_visits"] if pwa_row else 0) or 0)
        pwa_visits = int((pwa_row["pwa_visits"] if pwa_row else 0) or 0)
        browser_visits = int((pwa_row["browser_visits"] if pwa_row else 0) or 0)
        pwa_share_pct = round(100.0 * pwa_visits / pwa_tracked, 1) if pwa_tracked > 0 else 0.0
        browser_share_pct = (
            round(100.0 * browser_visits / pwa_tracked, 1) if pwa_tracked > 0 else 0.0
        )

        # Search profile post-processing
        cal_counts = {str(r["cal_mode"]): int(r["search_count"] or 0) for r in cal_rows}
        total_profile_searches = sum(cal_counts.values())
        calendar_mode_split = [
            {
                "calendar_mode": cm_key,
                "search_count": cal_counts.get(cm_key, 0),
                "share_pct": round(100.0 * cal_counts.get(cm_key, 0) / total_profile_searches, 1)
                if total_profile_searches > 0
                else 0.0,
            }
            for cm_key in ("WORKPLACE", "MOE")
        ]

        pax_map = {
            str(r["bucket"]): (int(r["search_count"] or 0), int(r["zero_bonus_count"] or 0))
            for r in pax_rows
        }
        party_size_split = []
        for b_key in ("1", "2", "3", "4+"):
            s_cnt, zb_cnt = pax_map.get(b_key, (0, 0))
            party_size_split.append(
                {
                    "bucket": b_key,
                    "search_count": s_cnt,
                    "share_pct": round(100.0 * s_cnt / total_profile_searches, 1)
                    if total_profile_searches > 0
                    else 0.0,
                    "zero_bonus_rate_pct": round(100.0 * zb_cnt / s_cnt, 1) if s_cnt > 0 else 0.0,
                }
            )

        # Israel-time activity post-processing
        weekday_searches = [0] * 7
        weekday_clicks = [0] * 7
        hour_searches = [0] * 24
        hour_clicks = [0] * 24
        for act_r in activity_rows:
            utc_dt = _parse_utc_datetime(act_r["created_at"])
            if utc_dt is None:
                continue
            local_dt = utc_dt.astimezone(_ISRAEL_TZ)
            wd_idx = (local_dt.weekday() + 1) % 7  # Sun=0 .. Tue=2 .. Sat=6
            hr = local_dt.hour
            if act_r["event_type"] == "search_executed":
                weekday_searches[wd_idx] += 1
                hour_searches[hr] += 1
            elif act_r["event_type"] == "outbound_booking_click":
                weekday_clicks[wd_idx] += 1
                hour_clicks[hr] += 1

        by_weekday = [
            {
                "weekday_idx": wd_idx,
                "label_he": lbl_he,
                "label_en": lbl_en,
                "is_tuesday": is_tue,
                "searches": weekday_searches[wd_idx],
                "outbound_clicks": weekday_clicks[wd_idx],
            }
            for wd_idx, lbl_he, lbl_en, is_tue in _ISRAEL_WEEKDAYS
        ]
        by_hour = [
            {
                "hour": hr,
                "searches": hour_searches[hr],
                "outbound_clicks": hour_clicks[hr],
            }
            for hr in range(24)
        ]

        tuesday_searches = weekday_searches[2]
        tuesday_clicks = weekday_clicks[2]
        non_tuesday_sum = sum(weekday_searches[i] for i in range(7) if i != 2)
        non_tuesday_avg = round(non_tuesday_sum / 6.0, 1)
        has_full_week_span = spec.days >= 7
        tuesday_lift_pct = (
            round(100.0 * (tuesday_searches - non_tuesday_avg) / non_tuesday_avg, 1)
            if (has_full_week_span and non_tuesday_avg > 0)
            else None
        )

        # System health post-processing
        inv_last_synced = freshness.get("inventory_last_synced_at")
        parsed_sync_dt = _parse_utc_datetime(inv_last_synced) if inv_last_synced else None
        last_sync_age_hours = (
            round(max(0.0, (_utc_now() - parsed_sync_dt).total_seconds() / 3600.0), 1)
            if parsed_sync_dt is not None
            else None
        )

        return {
            "range": spec.to_dict(),
            "filters": {"exclude_admin": exclude_admin},
            "users": {
                "total_registered": total_registered,
                "new_in_range": int((users_row["new_in_range"] if users_row else 0) or 0),
                "active_in_range": int((users_row["active_in_range"] if users_row else 0) or 0),
                "returning_in_range": int((users_row["returning_in_range"] if users_row else 0) or 0),
                "notifications_enabled_count": notif_enabled,
                "notifications_opt_in_pct": notif_opt_in_pct,
            },
            "referrer_split": {
                "tracked_visits": ref_tracked,
                "untracked_historical_visits": ref_untracked,
                "items": ref_items,
            },
            "utm_campaigns": {
                "tracked_utm_visits": utm_tracked_visits,
                "unique_utm_visitors": utm_unique_visitors,
                "total_page_visits": utm_total_page_visits,
                "utm_share_pct": utm_share_pct,
                "items": utm_items,
            },
            "browser_split": {
                "tracked_visits": ua_tracked,
                "untracked_historical_visits": ua_untracked,
                "items": ua_items,
            },
            "pwa_split": {
                "tracked_visits": pwa_tracked,
                "untracked_historical_visits": pwa_untracked,
                "pwa_visits": pwa_visits,
                "browser_visits": browser_visits,
                "pwa_visitors": int((pwa_row["pwa_visitors"] if pwa_row else 0) or 0),
                "browser_visitors": int((pwa_row["browser_visitors"] if pwa_row else 0) or 0),
                "pwa_share_pct": pwa_share_pct,
                "browser_share_pct": browser_share_pct,
            },
            "search_profile": {
                "total_searches": total_profile_searches,
                "calendar_mode_split": calendar_mode_split,
                "party_size_split": party_size_split,
            },
            "activity_israel_time": {
                "timezone": "Asia/Jerusalem",
                "by_weekday": by_weekday,
                "by_hour": by_hour,
                "tuesday_comparison": {
                    "tuesday_searches": tuesday_searches,
                    "non_tuesday_avg_searches": non_tuesday_avg,
                    "tuesday_lift_pct": tuesday_lift_pct,
                    "tuesday_clicks": tuesday_clicks,
                },
            },
            "system_health": {
                "inventory_last_synced_at": inv_last_synced,
                "is_inventory_stale": bool(freshness.get("is_inventory_stale", True)),
                "last_sync_age_hours": last_sync_age_hours,
                "live_flights_count": live_flights_count,
                "feedback": {
                    "total_in_range": int((fb_row["total_in_range"] if fb_row else 0) or 0),
                    "by_category": {
                        "bug": int((fb_row["bug_cnt"] if fb_row else 0) or 0),
                        "idea": int((fb_row["idea_cnt"] if fb_row else 0) or 0),
                        "general": int((fb_row["general_cnt"] if fb_row else 0) or 0),
                    },
                    "failed_deliveries": int((fb_row["failed_deliveries"] if fb_row else 0) or 0),
                },
            },
        }

    def export_csv(self, query_params: Optional[dict[str, str]] = None) -> tuple[str, str]:
        """Return `(filename, utf8_bom_csv_string)` with zero PII and formula-injection protection."""
        params = query_params or {}
        dataset = str(params.get("dataset") or "daily").strip().lower()
        if dataset not in ("daily", "zero_results", "funnel", "alerts", "utm"):
            raise AnalyticsError(
                422,
                f"Invalid dataset {dataset!r}. Allowed: daily, zero_results, funnel, alerts, utm.",
            )
        self._resolve_exclude_admin(params)
        self.parse_date_range(params)
        buf = io.StringIO()
        writer = csv.writer(buf)

        if dataset == "daily":
            summary = self.get_summary(params)
            range_info = summary["range"]
            writer.writerow(
                [
                    "event_date",
                    "total_searches",
                    "guest_searches",
                    "signed_in_searches",
                    "unique_searchers",
                    "zero_result_searches",
                    "zero_bonus_searches",
                ]
            )
            for row in summary["daily_searches"]:
                writer.writerow(
                    [
                        _csv_safe_cell(row["event_date"]),
                        row["total_searches"],
                        row["guest_searches"],
                        row["signed_in_searches"],
                        row["unique_searchers"],
                        row["zero_result_searches"],
                        row["zero_bonus_searches"],
                    ]
                )
        elif dataset == "zero_results":
            zr = self.get_zero_results({**params, "limit": "100"})
            range_info = zr["range"]
            writer.writerow(
                [
                    "destination_iata",
                    "holiday_code",
                    "travel_month",
                    "calendar_mode",
                    "avg_seated_pax",
                    "zero_searches_count",
                    "strict_zero_results_count",
                    "zero_bonus_seats_count",
                    "affected_visitors",
                    "last_seen_at",
                ]
            )
            for row in zr["items"]:
                writer.writerow(
                    [
                        _csv_safe_cell(row["destination_iata"]),
                        _csv_safe_cell(row["holiday_code"]),
                        _csv_safe_cell(row["travel_month"]),
                        _csv_safe_cell(row["calendar_mode"]),
                        row["avg_seated_pax"],
                        row["zero_searches_count"],
                        row["strict_zero_results_count"],
                        row["zero_bonus_seats_count"],
                        row["affected_visitors"],
                        _csv_safe_cell(row["last_seen_at"]),
                    ]
                )
        elif dataset == "alerts":
            alerts_data = self.get_alerts_analytics(params)
            range_info = alerts_data["range"]
            writer.writerow(
                [
                    "section",
                    "metric_or_item",
                    "count",
                    "active_or_secondary",
                    "rate_or_extra",
                ]
            )
            d_in = alerts_data["deliveries_in_range"]
            d_all = alerts_data["deliveries_all_time"]
            for sec_name, d_obj in (
                ("deliveries_in_range", d_in),
                ("deliveries_all_time", d_all),
            ):
                writer.writerow(
                    [
                        _csv_safe_cell(sec_name),
                        _csv_safe_cell("sent"),
                        d_obj["sent"],
                        d_obj["smtp_attempted"],
                        d_obj["smtp_success_rate_pct"]
                        if d_obj["smtp_success_rate_pct"] is not None
                        else "",
                    ]
                )
                for k_name in ("failed_smtp", "skipped_cooldown", "skipped_opt_out", "test_outbox"):
                    writer.writerow(
                        [
                            _csv_safe_cell(sec_name),
                            _csv_safe_cell(k_name),
                            d_obj[k_name],
                            d_obj["total"],
                            "",
                        ]
                    )
            af = alerts_data["attribution_funnel"]
            bd = af["elal_clicks_breakdown"]
            writer.writerow(
                [
                    _csv_safe_cell("attribution_funnel"),
                    _csv_safe_cell("alerts_triggered_events"),
                    af["alerts_triggered_events"],
                    "",
                    "",
                ]
            )
            writer.writerow(
                [
                    _csv_safe_cell("attribution_funnel"),
                    _csv_safe_cell("emails_sent"),
                    af["emails_sent"],
                    "",
                    "",
                ]
            )
            writer.writerow(
                [
                    _csv_safe_cell("attribution_funnel"),
                    _csv_safe_cell("email_opens"),
                    af["email_opens"],
                    af["email_opens_unique_visitors"],
                    af["email_open_rate_pct"] if af["email_open_rate_pct"] is not None else "",
                ]
            )
            writer.writerow(
                [
                    _csv_safe_cell("attribution_funnel"),
                    _csv_safe_cell("elal_clicks_from_alerts_total"),
                    af["elal_clicks_from_alerts_total"],
                    bd["from_email"],
                    af["alert_to_elal_rate_pct"] if af["alert_to_elal_rate_pct"] is not None else "",
                ]
            )
            for bd_key in ("from_email", "from_in_app", "legacy_hunter"):
                writer.writerow(
                    [
                        _csv_safe_cell("attribution_funnel"),
                        _csv_safe_cell(f"elal_clicks_{bd_key}"),
                        bd[bd_key],
                        af["elal_clicks_from_alerts_total"],
                        af["click_through_from_opens_pct"]
                        if (bd_key == "from_email" and af["click_through_from_opens_pct"] is not None)
                        else "",
                    ]
                )
            for dest_row in alerts_data["top_tracked_destinations"]:
                writer.writerow(
                    [
                        _csv_safe_cell("top_tracked_destinations"),
                        _csv_safe_cell(dest_row["destination_iata"]),
                        dest_row["alerts_count"],
                        dest_row["active_alerts_count"],
                        dest_row["triggered_alerts_count"],
                    ]
                )
            for hol_row in alerts_data["top_tracked_holidays"]:
                writer.writerow(
                    [
                        _csv_safe_cell("top_tracked_holidays"),
                        _csv_safe_cell(hol_row["holiday_bucket"]),
                        hol_row["alerts_count"],
                        hol_row["active_alerts_count"],
                        hol_row["triggered_alerts_count"],
                    ]
                )
        elif dataset == "utm":
            aud = self.get_audience_analytics(params)
            range_info = aud["range"]
            writer.writerow(
                [
                    "utm_source",
                    "utm_medium",
                    "utm_campaign",
                    "utm_content",
                    "visits",
                    "unique_visitors",
                    "share_pct",
                    "search_visitors",
                    "searches_count",
                    "search_rate_pct",
                    "signin_visitors",
                    "alert_visitors",
                    "alerts_created",
                    "alert_rate_pct",
                    "outbound_visitors",
                    "outbound_clicks",
                    "outbound_rate_pct",
                ]
            )
            for row in aud["utm_campaigns"]["items"]:
                writer.writerow(
                    [
                        _csv_safe_cell(row["utm_source"]),
                        _csv_safe_cell(row["utm_medium"]),
                        _csv_safe_cell(row["utm_campaign"]),
                        _csv_safe_cell(row["utm_content"]),
                        row["visits"],
                        row["unique_visitors"],
                        row["share_pct"],
                        row["search_visitors"],
                        row["searches_count"],
                        row["search_rate_pct"],
                        row["signin_visitors"],
                        row["alert_visitors"],
                        row["alerts_created"],
                        row["alert_rate_pct"],
                        row["outbound_visitors"],
                        row["outbound_clicks"],
                        row["outbound_rate_pct"],
                    ]
                )
        else:
            funnel = self.get_funnel(params)
            range_info = funnel["range"]
            writer.writerow(
                [
                    "step",
                    "event_type",
                    "label_he",
                    "label_en",
                    "ordered_count",
                    "raw_count",
                    "step_conversion_pct",
                    "drop_off_pct",
                    "pct_of_visits",
                ]
            )
            for row in funnel["ordered_steps"]:
                writer.writerow(
                    [
                        row["step"],
                        _csv_safe_cell(row["event_type"]),
                        _csv_safe_cell(row["label_he"]),
                        _csv_safe_cell(row["label_en"]),
                        row["count"],
                        row["raw_count"],
                        row["step_conversion_pct"],
                        row["drop_off_pct"],
                        row["pct_of_visits"],
                    ]
                )

        if range_info.get("is_all_time"):
            filename = f"bonusflights-analytics-{dataset}-all.csv"
        else:
            filename = f"bonusflights-analytics-{dataset}-{range_info['days']}d.csv"
        return filename, "\ufeff" + buf.getvalue()

    def get_briefing(self, query_params: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """Compute deterministic bilingual diagnostic briefing signals from the 5 analytics datasets."""
        params = dict(query_params or {})
        # Validate date-range & admin-filter parameters upfront (raises AnalyticsError 422 on invalid input).
        self._resolve_exclude_admin(params)
        self.parse_date_range(params)

        summary = self.get_summary(params)
        funnel = self.get_funnel(params)
        zero_results = self.get_zero_results({**params, "limit": "25"})
        alerts = self.get_alerts_analytics(params)
        audience = self.get_audience_analytics(params)
        return build_analytics_briefing(summary, funnel, zero_results, alerts, audience)


# ---------------------------------------------------------------------------
# Deterministic Bilingual Analytics Briefing Engine (12 Diagnostic Rules)
# ---------------------------------------------------------------------------

_BRIEFING_SEVERITY_RANK: dict[str, int] = {
    "critical": 0,
    "warning": 1,
    "positive": 2,
    "opportunity": 3,
}

_METRO_DISPLAY_LABELS: dict[str, tuple[str, str]] = {
    "ROM": ("רומא", "Rome"),
    "LON": ("לונדון", "London"),
    "PAR": ("פריז", "Paris"),
    "NYC": ("ניו יורק", "New York"),
    "MIL": ("מילאנו", "Milan"),
    "TYO": ("טוקיו", "Tokyo"),
    "MIA_AREA": ("מיאמי והסביבה", "Miami Area"),
    "KIV": ("קישינב", "Chisinau"),
    "ANYWHERE": ("כל יעד", "Anywhere"),
}

_HOLIDAY_DISPLAY_LABELS: dict[str, tuple[str, str]] = {
    "BEST_YEAR_MAXIMIZER": ("החופשה הכי משתלמת בשנה הקרובה", "Best value vacation this year"),
    "WEEKEND_GETAWAY": ("סופ״שים (ה׳–ש׳)", "Weekends (Thu–Sat)"),
    "PESACH": ("פסח", "Passover"),
    "SUKKOT": ("סוכות", "Sukkot"),
    "HANUKKAH": ("חנוכה", "Hanukkah"),
    "ROSH_HASHANAH": ("ראש השנה", "Rosh Hashanah"),
    "SHAVUOT": ("שבועות", "Shavuot"),
    "PURIM": ("פורים", "Purim"),
    "YOM_HAATZMAUT": ("יום העצמאות", "Independence Day"),
    "LAG_BAOMER": ("ל״ג בעומר", "Lag BaOmer"),
    "SUMMER_JUNE_20_30": ("תחילת החופש הגדול (20–30 יונ׳)", "Early summer break (Jun 20–30)"),
    "SUMMER_JULY": ("יולי (חופש גדול)", "Summer break — July"),
    "SUMMER_AUGUST": ("אוגוסט (חופש גדול)", "Summer break — August"),
    "YOM_KIPPUR_SUKKOT": ("יום כיפור וסוכות", "Yom Kippur & Sukkot"),
    "YOM_KIPPUR_SUKKOT_BRIDGE": ("גשר כיפור–סוכות", "Yom Kippur–Sukkot bridge"),
    "ROSH_HASHANAH_KIPPUR_BRIDGE": ("גשר ראש השנה–כיפור", "Rosh Hashanah–Yom Kippur bridge"),
    "FULL_TISHREI": ("חגי תשרי", "All Tishrei holidays"),
    "SPECIFIC_DATES": ("תאריכים ספציפיים", "Specific dates"),
}


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _as_list(val: Any) -> list[Any]:
    return val if isinstance(val, list) else []


def _as_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val) if math.isfinite(val) else default
    try:
        return int(val)
    except (TypeError, ValueError, OverflowError):
        try:
            f = float(val)
            return int(f) if math.isfinite(f) else default
        except (TypeError, ValueError, OverflowError):
            return default


def _as_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return default
    try:
        out = float(val)
        return out if math.isfinite(out) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _fmt_num(val: float | int) -> str:
    """Format a numeric metric to at most 1 decimal place (integer when whole)."""
    try:
        f = float(val)
    except (TypeError, ValueError, OverflowError):
        return "0"
    if not math.isfinite(f):
        return "0"
    rounded = round(f, 1)
    if abs(rounded - round(rounded)) < 1e-9:
        return str(int(round(rounded)))
    return f"{rounded:.1f}"


def _format_destination_labels(code: Any) -> tuple[str, str]:
    """Resolve an airport or metro IATA code into bilingual `(he, en)` display strings."""
    norm = str(code or "").strip().upper()
    if not norm:
        return ("יעד לא מוגדר", "Unspecified destination")
    if norm == "ANYWHERE":
        return _METRO_DISPLAY_LABELS["ANYWHERE"]
    if norm in _METRO_DISPLAY_LABELS:
        he_name, en_name = _METRO_DISPLAY_LABELS[norm]
        return (f"{he_name} ({norm})", f"{en_name} ({norm})")
    cat_entry = DESTINATION_CATALOG.get(norm)
    if isinstance(cat_entry, dict):
        he_name = str(cat_entry.get("city_he") or norm).strip()
        en_name = str(cat_entry.get("city_en") or norm).strip()
        return (f"{he_name} ({norm})", f"{en_name} ({norm})")
    return (norm, norm)


def _format_holiday_labels(
    holiday_code: Any,
    travel_month: Optional[str] = None,
) -> tuple[str, str]:
    """Resolve a holiday enum code (plus optional `YYYY-MM` month) into bilingual `(he, en)` labels."""
    norm = str(holiday_code or "").strip().upper()
    month_raw = str(travel_month or "").strip()
    has_month = bool(_ISO_MONTH_RE.match(month_raw))

    if not norm or norm == "SPECIFIC_DATES":
        if has_month:
            return (f"חודש {month_raw}", f"month {month_raw}")
        return _HOLIDAY_DISPLAY_LABELS["SPECIFIC_DATES"]

    mapped = _HOLIDAY_DISPLAY_LABELS.get(norm)
    if mapped is not None:
        return mapped

    # Graceful fallback so raw UPPER_SNAKE enum tokens never leak into copy.
    human = norm.replace("_", " ").strip().capitalize()
    return (human, human)


def build_analytics_briefing(
    summary: Optional[dict[str, Any]],
    funnel: Optional[dict[str, Any]],
    zero_results: Optional[dict[str, Any]],
    alerts: Optional[dict[str, Any]],
    audience: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """Pure, deterministic diagnostic briefing engine across all 5 admin analytics payloads.

    Produces prioritized bilingual (HE + EN) briefing items across 12 rules:
    - Problems (`stale_inventory`, `smtp_failures`, `funnel_bottleneck`, `high_zero_bonus`,
      `large_party_friction`, `low_alert_engagement`, `bug_reports_received`)
    - Strengths (`top_converting_dest`, `hunter_driving_bookings`, `tuesday_deal_lift`,
      `strong_engagement_or_loyalty`)
    - Opportunities (`growth_opportunities` — up to 2 prioritized sub-opportunities)
    """
    summary_d = _as_dict(summary)
    funnel_d = _as_dict(funnel)
    zero_d = _as_dict(zero_results)
    alerts_d = _as_dict(alerts)
    audience_d = _as_dict(audience)

    kpis = _as_dict(summary_d.get("kpis"))
    deliv_in_range = _as_dict(alerts_d.get("deliveries_in_range"))
    alerts_inv = _as_dict(alerts_d.get("alerts_inventory"))
    attr_funnel = _as_dict(alerts_d.get("attribution_funnel"))
    users_d = _as_dict(audience_d.get("users"))
    pwa_d = _as_dict(audience_d.get("pwa_split"))
    search_prof = _as_dict(audience_d.get("search_profile"))
    israel_time = _as_dict(audience_d.get("activity_israel_time"))
    sys_health = _as_dict(audience_d.get("system_health"))
    feedback_d = _as_dict(sys_health.get("feedback"))

    visitors = max(
        0,
        _as_int(kpis.get("unique_organic_visitors"), 0),
        _as_int(kpis.get("unique_visitor_days"), 0),
    )
    searches = max(0, _as_int(kpis.get("total_searches"), 0))
    has_sufficient_data = not (visitors < 5 and searches < 5)

    items: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Operational / Critical Rules (ALWAYS run, even on low volume)
    # ------------------------------------------------------------------

    # Rule 1: stale_inventory (critical, priority 100)
    if sys_health.get("is_inventory_stale") is True:
        age_hours = _as_float(sys_health.get("last_sync_age_hours"))
        if age_hours is not None:
            age_str = _fmt_num(age_hours)
            metric_badge = f"{age_str}h stale"
            body_he = (
                f"מלאי מושבי הבונוס של אל על לא עודכן כבר {age_str} שעות, "
                "ולכן תוצאות החיפוש עלולות להיות חלקיות או מיושנות."
            )
            body_en = (
                f"Live El Al bonus-seat inventory has not synced for {age_str} hours, "
                "so search results may be stale or incomplete."
            )
        else:
            metric_badge = "No sync"
            body_he = (
                "טרם הושלם סנכרון מלאי חי מול אל על, ולכן המשתמשים רואים זמינות שאינה מעודכנת."
            )
            body_en = (
                "No live El Al inventory sync has completed yet, so travelers are not seeing fresh bonus availability."
            )
        items.append(
            {
                "id": "stale_inventory",
                "rule": "stale_inventory",
                "category": "problem",
                "severity": "critical",
                "priority": 100,
                "title_he": "מלאי מושבי הבונוס מיושן",
                "title_en": "Bonus-seat inventory is stale",
                "body_he": body_he,
                "body_en": body_en,
                "action_he": "הריצו סנכרון מלאי חי ובדקו את תקינות מתזמן הסנכרון בשרת.",
                "action_en": "Run a live inventory sync and check the background sync scheduler.",
                "metric_badge": metric_badge,
                "target_tab": "audience",
                "target_element_id": "atc-system-health-panel",
            }
        )

    # Rule 2: smtp_failures (critical or warning, priority 110 / 205)
    failed_smtp = _as_int(deliv_in_range.get("failed_smtp"), 0)
    smtp_attempted = _as_int(deliv_in_range.get("smtp_attempted"), 0)
    smtp_rate = _as_float(deliv_in_range.get("smtp_success_rate_pct"))
    if failed_smtp > 0 or (smtp_attempted > 0 and smtp_rate is not None and smtp_rate < 95.0):
        is_crit = failed_smtp >= 3 or (smtp_rate is not None and smtp_rate < 85.0)
        sev = "critical" if is_crit else "warning"
        prio = 110 if is_crit else 205
        rate_str = _fmt_num(smtp_rate) if smtp_rate is not None else "0"
        if failed_smtp > 0:
            badge = f"{failed_smtp} failed"
            body_he = (
                f"נרשמו {failed_smtp} כשלי שליחת מייל ב-SMTP בטווח הנבחר "
                f"(שיעור הצלחה {rate_str}% מתוך {smtp_attempted} ניסיונות)."
                if smtp_attempted > 0 and smtp_rate is not None
                else f"נרשמו {failed_smtp} כשלי שליחת מייל ב-SMTP בטווח הנבחר."
            )
            body_en = (
                f"{failed_smtp} SMTP alert emails failed to deliver in this range "
                f"({rate_str}% success across {smtp_attempted} attempts)."
                if smtp_attempted > 0 and smtp_rate is not None
                else f"{failed_smtp} SMTP alert emails failed to deliver in this range."
            )
        else:
            badge = f"{rate_str}% SMTP"
            body_he = (
                f"שיעור ההצלחה של שליחות ה-SMTP ירד ל-{rate_str}% מתוך {smtp_attempted} ניסיונות (מתחת ליעד של 95%)."
            )
            body_en = (
                f"SMTP delivery success dropped to {rate_str}% across {smtp_attempted} attempts (below the 95% target)."
            )
        items.append(
            {
                "id": "smtp_failures",
                "rule": "smtp_failures",
                "category": "problem",
                "severity": sev,
                "priority": prio,
                "title_he": "כשלי מסירה במיילי התראות SMTP",
                "title_en": "SMTP email delivery failures",
                "body_he": body_he,
                "body_en": body_en,
                "action_he": "בדקו פרטי התחברות לשרת ה-SMTP, מכסות שליחה ולוגי שגיאות כדי שהתראות צייד הבונוסים יגיעו בזמן.",
                "action_en": "Check SMTP credentials, sender quotas, and mail logs so Bonus Hunter alerts reach users on time.",
                "metric_badge": badge,
                "target_tab": "alerts",
                "target_element_id": "atc-alerts-smtp-panel",
            }
        )

    # Rule 7: bug_reports_received (warning, priority 250 — runs even on low volume)
    fb_by_cat = _as_dict(feedback_d.get("by_category"))
    bug_count = _as_int(fb_by_cat.get("bug"), 0)
    fb_failed = _as_int(feedback_d.get("failed_deliveries"), 0)
    if bug_count > 0 or fb_failed > 0:
        if bug_count > 0 and fb_failed > 0:
            badge = f"{bug_count} bugs"
            body_he = (
                f"התקבלו {bug_count} דיווחי תקלות ממשתמשים ונרשמו {fb_failed} כשלי שליחת מייל פידבק "
                "לתיבת support@bonusflights.co.il."
            )
            body_en = (
                f"{bug_count} user bug reports were submitted and {fb_failed} feedback emails failed delivery "
                "to support@bonusflights.co.il."
            )
        elif bug_count > 0:
            badge = f"{bug_count} bugs"
            body_he = (
                f"התקבלו {bug_count} דיווחי תקלות ממשתמשים בטווח הנבחר ונשלחו אל support@bonusflights.co.il."
            )
            body_en = (
                f"{bug_count} user bug reports were received in this range and routed to support@bonusflights.co.il."
            )
        else:
            badge = f"{fb_failed} mail err"
            body_he = (
                f"נרשמו {fb_failed} כשלי מסירה של פניות פידבק לתיבת support@bonusflights.co.il."
            )
            body_en = (
                f"{fb_failed} feedback submissions failed email delivery to support@bonusflights.co.il."
            )
        items.append(
            {
                "id": "bug_reports_received",
                "rule": "bug_reports_received",
                "category": "problem",
                "severity": "warning",
                "priority": 250,
                "title_he": "דיווחי תקלות או כשלי פידבק",
                "title_en": "Bug reports or feedback mail errors",
                "body_he": body_he,
                "body_en": body_en,
                "action_he": "עברו על הפניות בתיבת support@bonusflights.co.il וטפלו בתקלות חוזרות לפני שמשתמשים נוספים נפגעים.",
                "action_en": "Review support@bonusflights.co.il and fix recurring issues before more travelers hit them.",
                "metric_badge": badge,
                "target_tab": "audience",
                "target_element_id": "atc-system-health-panel",
            }
        )

    # ------------------------------------------------------------------
    # Trend / Statistical Rules (guarded by Low-Volume Guard)
    # ------------------------------------------------------------------
    if has_sufficient_data:
        # Rule 3: funnel_bottleneck (warning, priority 210)
        steps_by_event: dict[str, dict[str, Any]] = {}
        for st in _as_list(funnel_d.get("ordered_steps")):
            st_d = _as_dict(st)
            ev_key = str(st_d.get("event_type") or "").strip()
            if ev_key:
                steps_by_event[ev_key] = st_d

        s1 = steps_by_event.get("page_visit", {})
        s2 = steps_by_event.get("search_executed", {})
        s3 = steps_by_event.get("open_proposal", {})
        s5 = steps_by_event.get("outbound_booking_click", {})
        sq = _as_dict(funnel_d.get("search_quality"))
        ib = _as_dict(funnel_d.get("intent_breakdown"))
        hc = _as_dict(funnel_d.get("handoff_conversion"))

        # (drop_pct, stage_idx, stage_key, conv_pct, base_cnt, used_specialized_metric)
        bottleneck_candidates: list[tuple[float, int, str, float, int, bool]] = []
        # (a) page_visit -> search_executed
        s1_cnt = _as_int(s1.get("count"), 0)
        s2_conv = _as_float(s2.get("step_conversion_pct"))
        if s2_conv is not None:
            s2_conv = max(0.0, min(100.0, s2_conv))
        if s1_cnt >= 15 and s2_conv is not None and s2_conv < 35.0:
            s2_drop = _as_float(s2.get("drop_off_pct"))
            if s2_drop is None:
                s2_drop = round(100.0 - s2_conv, 1)
            else:
                s2_drop = max(0.0, min(100.0, s2_drop))
            bottleneck_candidates.append((s2_drop, 0, "visit_to_search", s2_conv, s1_cnt, False))
        # (b) search_executed -> open_proposal (prefer bonus-result searchers denominator)
        sq_bonus_cnt = _as_int(sq.get("searchers_with_bonus_results"), 0)
        sq_zero_cnt = _as_int(sq.get("searchers_only_zero_bonus"), 0)
        sq_has_data = ("searchers_with_bonus_results" in sq) and ((sq_bonus_cnt + sq_zero_cnt) > 0)
        if sq_has_data:
            hc_bonus_conv = _as_float(hc.get("search_with_bonus_to_action_pct"))
            if hc_bonus_conv is not None:
                hc_bonus_conv = max(0.0, min(100.0, hc_bonus_conv))
            if sq_bonus_cnt >= 15 and hc_bonus_conv is not None and hc_bonus_conv < 12.0:
                s3_drop = round(100.0 - hc_bonus_conv, 1)
                bottleneck_candidates.append(
                    (s3_drop, 1, "search_to_open", hc_bonus_conv, sq_bonus_cnt, True)
                )
        else:
            s2_cnt = _as_int(s2.get("count"), 0)
            s3_conv = _as_float(s3.get("step_conversion_pct"))
            if s3_conv is not None:
                s3_conv = max(0.0, min(100.0, s3_conv))
            if s2_cnt >= 15 and s3_conv is not None and s3_conv < 12.0:
                s3_drop = _as_float(s3.get("drop_off_pct"))
                if s3_drop is None:
                    s3_drop = round(100.0 - s3_conv, 1)
                else:
                    s3_drop = max(0.0, min(100.0, s3_drop))
                bottleneck_candidates.append((s3_drop, 1, "search_to_open", s3_conv, s2_cnt, False))
        # (c) open_proposal -> outbound_booking_click (prefer booking handoff modal conversion)
        bh_cnt = _as_int(ib.get("booking_handoff_visitors"), 0)
        bh_conv = _as_float(hc.get("booking_handoff_to_elal_pct"))
        ib_total = (
            bh_cnt
            + _as_int(ib.get("favorites_visitors"), 0)
            + _as_int(ib.get("alerts_visitors"), 0)
            + _as_int(ib.get("share_visitors"), 0)
        )
        if (
            "booking_handoff_visitors" in ib
            and "booking_handoff_to_elal_pct" in hc
            and ib_total > 0
        ):
            if bh_conv is not None:
                bh_conv = max(0.0, min(100.0, bh_conv))
            if bh_cnt >= 10 and bh_conv is not None and bh_conv < 35.0:
                bh_drop = round(100.0 - bh_conv, 1)
                bottleneck_candidates.append((bh_drop, 2, "open_to_elal", bh_conv, bh_cnt, True))
        else:
            s3_cnt = _as_int(s3.get("count"), 0)
            s5_conv = _as_float(s5.get("step_conversion_pct"))
            if s5_conv is not None:
                s5_conv = max(0.0, min(100.0, s5_conv))
            if s3_cnt >= 10 and s5_conv is not None and s5_conv < 20.0:
                s5_drop = _as_float(s5.get("drop_off_pct"))
                if s5_drop is None:
                    s5_drop = round(100.0 - s5_conv, 1)
                else:
                    s5_drop = max(0.0, min(100.0, s5_drop))
                bottleneck_candidates.append((s5_drop, 2, "open_to_elal", s5_conv, s3_cnt, False))

        if bottleneck_candidates:
            # Highest drop-off wins; tie-break by earlier stage.
            bottleneck_candidates.sort(key=lambda c: (-c[0], c[1]))
            top_drop, _stage_idx, stage_key, stage_conv, base_cnt, used_specialized = (
                bottleneck_candidates[0]
            )
            drop_str = _fmt_num(top_drop)
            conv_str = _fmt_num(stage_conv)
            if stage_key == "visit_to_search":
                title_he = "צוואר בקבוק בין ביקור לחיפוש"
                title_en = "Drop-off from visit to search"
                body_he = (
                    f"רק {conv_str}% מתוך {base_cnt:,} המבקרים המשיכו לחיפוש יזום (נשירה של {drop_str}% כבר במסך הפתיחה)."
                )
                body_en = (
                    f"Only {conv_str}% of {base_cnt:,} visitors started a search ({drop_str}% dropped off on the landing view)."
                )
                action_he = "חדדו את כפתור החיפוש ואת קיצורי החגים הפופולריים בחלק העליון של הדף."
                action_en = "Make the primary search bar and popular holiday presets clearer above the fold."
            elif stage_key == "search_to_open":
                title_he = "צוואר בקבוק בין חיפוש לפעולה על הצעה"
                title_en = "Drop-off from search to proposal action"
                if used_specialized:
                    body_he = (
                        f"רק {conv_str}% מתוך {base_cnt:,} המחפשים שראו מושבי בונוס ביצעו פעולה על הצעה (הזמנה, שמירה, שיתוף או ציד — נשירה של {drop_str}% במסך התוצאות)."
                    )
                    body_en = (
                        f"Only {conv_str}% of {base_cnt:,} searchers who saw bonus seats took a proposal action (booking, save, share, or alert — {drop_str}% drop-off on results)."
                    )
                else:
                    body_he = (
                        f"רק {conv_str}% מתוך {base_cnt:,} המחפשים ביצעו פעולה על הצעה (הזמנה, שמירה, שיתוף או ציד — נשירה של {drop_str}% במסך התוצאות)."
                    )
                    body_en = (
                        f"Only {conv_str}% of {base_cnt:,} searchers took a proposal action (booking, save, share, or alert — {drop_str}% drop-off on results)."
                    )
                action_he = "בדקו שכפתור ההזמנה באל על ופירוט הנקודות, המיסים וימי החופש בולטים וברורים כבר בתוך הכרטיסים הראשונים."
                action_en = "Verify the EL AL booking CTA and points, taxes, and leave-day breakdown stand out clearly on the top result cards."
            else:
                title_he = "צוואר בקבוק במודאל המעבר להזמנה באל על"
                title_en = "Drop-off in the EL AL booking handoff modal"
                if used_specialized:
                    body_he = (
                        f"רק {conv_str}% מתוך {base_cnt:,} הגולשים שפתחו את מודאל ההזמנה המשיכו בפועל לאתר אל על (נשירה של {drop_str}% בתוך המודאל)."
                    )
                    body_en = (
                        f"Only {conv_str}% of {base_cnt:,} users who opened the booking handoff modal clicked through to EL AL ({drop_str}% drop-off inside the modal)."
                    )
                else:
                    body_he = (
                        f"רק {conv_str}% מתוך {base_cnt:,} המבקרים שביצעו פעולה על הצעה המשיכו בפועל להזמנה באל על (נשירה של {drop_str}% במעבר להזמנה)."
                    )
                    body_en = (
                        f"Only {conv_str}% of {base_cnt:,} users who took a proposal action clicked through to EL AL ({drop_str}% booking handoff drop-off)."
                    )
                action_he = "בדקו שמודאל המעבר להזמנה קצר וברור, שכפתור 'המשך לאל על' בולט מעל הקיפול ושאין חיכוך מיותר בהעתקת התאריכים."
                action_en = "Ensure the booking handoff modal is concise, the 'Continue to EL AL' CTA stands out above the fold, and date-copy steps have zero friction."
            items.append(
                {
                    "id": "funnel_bottleneck",
                    "rule": "funnel_bottleneck",
                    "category": "problem",
                    "severity": "warning",
                    "priority": 210,
                    "title_he": title_he,
                    "title_en": title_en,
                    "body_he": body_he,
                    "body_en": body_en,
                    "action_he": action_he,
                    "action_en": action_en,
                    "metric_badge": f"-{drop_str}% drop",
                    "target_tab": "overview",
                    "target_element_id": "atc-funnel-panel",
                }
            )

        # Rule 4: high_zero_bonus (warning, priority 220)
        zb_rate = _as_float(kpis.get("zero_bonus_rate_pct"))
        if searches >= 10 and zb_rate is not None and zb_rate >= 45.0:
            zb_str = _fmt_num(zb_rate)
            zr_items = [_as_dict(x) for x in _as_list(zero_d.get("items")) if isinstance(x, dict)]
            hotspot: Optional[dict[str, Any]] = None
            for cand in zr_items:
                if str(cand.get("destination_iata") or "").strip().upper() != "ANYWHERE":
                    hotspot = cand
                    break
            if hotspot is None and zr_items:
                hotspot = zr_items[0]

            if hotspot is not None:
                dest_he, dest_en = _format_destination_labels(hotspot.get("destination_iata"))
                hol_he, hol_en = _format_holiday_labels(
                    hotspot.get("holiday_code"),
                    hotspot.get("travel_month"),
                )
                hs_cnt = _as_int(
                    hotspot.get("zero_searches_count"),
                    _as_int(hotspot.get("zero_bonus_seats_count"), 0),
                )
                hol_phrase_he = f"בחלון {hol_he}" if hol_he.startswith("ה") else f"ב{hol_he}"
                body_he = (
                    f"{zb_str}% מהחיפושים חזרו ללא מושבי בונוס. "
                    f"המוקד הבולט ביותר: {dest_he} {hol_phrase_he} ({hs_cnt} חיפושים ללא תוצאות)."
                    if hs_cnt > 0
                    else f"{zb_str}% מהחיפושים חזרו ללא מושבי בונוס. המוקד הבולט ביותר: {dest_he} {hol_phrase_he}."
                )
                body_en = (
                    f"{zb_str}% of searches returned zero bonus seats. "
                    f"Top hotspot: {dest_en} during {hol_en} ({hs_cnt} zero-bonus searches)."
                    if hs_cnt > 0
                    else f"{zb_str}% of searches returned zero bonus seats. Top hotspot: {dest_en} during {hol_en}."
                )
            else:
                body_he = (
                    f"{zb_str}% מהחיפושים בטווח הנבחר חזרו ללא מושבי בונוס זמינים. "
                    "בדקו את טבלת החיפושים ללא תוצאות לזיהוי הביקוש שלא נענה."
                )
                body_en = (
                    f"{zb_str}% of searches in this range returned zero bonus seats. "
                    "Review the zero-results table to inspect unmet route demand."
                )
            items.append(
                {
                    "id": "high_zero_bonus",
                    "rule": "high_zero_bonus",
                    "category": "problem",
                    "severity": "warning",
                    "priority": 220,
                    "title_he": "שיעור גבוה של חיפושים ללא מושבי בונוס",
                    "title_en": "High zero-bonus search rate",
                    "body_he": body_he,
                    "body_en": body_en,
                    "action_he": "תעדפו סנכרון מלאי למוקדים אלו וודאו שהצעת פתיחת מעקב בצייד הבונוסים בולטת למשתמשים.",
                    "action_en": "Prioritize inventory sync for these routes and make the Bonus Hunter follow-up prompt stand out.",
                    "metric_badge": f"{zb_str}% 0-bonus",
                    "target_tab": "overview",
                    "target_element_id": "atc-zero-results-panel",
                }
            )

        # Rule 5: large_party_friction (warning, priority 230)
        party_rows = [_as_dict(p) for p in _as_list(search_prof.get("party_size_split")) if isinstance(p, dict)]
        total_p = sum(max(0, _as_int(p.get("search_count"), 0)) for p in party_rows)
        large_searches = 0
        large_zb_weighted = 0.0
        small_searches = 0
        small_zb_weighted = 0.0
        for p in party_rows:
            bucket = str(p.get("bucket") or "").strip()
            s_cnt = _as_int(p.get("search_count"), 0)
            p_zb = _as_float(p.get("zero_bonus_rate_pct"), 0.0) or 0.0
            if s_cnt <= 0:
                continue
            if bucket in ("3", "4+"):
                large_searches += s_cnt
                large_zb_weighted += s_cnt * p_zb
            elif bucket in ("1", "2"):
                small_searches += s_cnt
                small_zb_weighted += s_cnt * p_zb

        if total_p >= 10 and large_searches >= 2 and small_searches >= 1:
            large_share_pct = round(100.0 * large_searches / total_p, 1)
            large_zb_pct = round(large_zb_weighted / large_searches, 1)
            small_zb_pct = round(small_zb_weighted / small_searches, 1)
            if (large_searches * 100.0 >= 20.0 * total_p) and (large_zb_pct - small_zb_pct >= 15.0 - 1e-9):
                large_zb_str = _fmt_num(large_zb_pct)
                small_zb_str = _fmt_num(small_zb_pct)
                share_str = _fmt_num(large_share_pct)
                items.append(
                    {
                        "id": "large_party_friction",
                        "rule": "large_party_friction",
                        "category": "problem",
                        "severity": "warning",
                        "priority": 230,
                        "title_he": "קושי מוגבר למשפחות של 3–4+ נוסעים",
                        "title_en": "Higher zero-bonus friction for 3–4+ travelers",
                        "body_he": (
                            f"משפחות של 3–4+ נוסעים מהוות {share_str}% מהחיפושים וסובלות מ-{large_zb_str}% "
                            f"אפס-בונוס לעומת {small_zb_str}% לזוגות ויחידים — בין היתר בגלל מגבלת 2+ מושבים של אל על."
                        ),
                        "body_en": (
                            f"Parties of 3–4+ represent {share_str}% of searches and hit {large_zb_str}% zero-bonus "
                            f"vs {small_zb_str}% for 1–2 travelers, amplified by El Al's 2+ seat visibility cap."
                        ),
                        "action_he": "הבליטו הסבר על מגבלת ה-2+ ואפשרות פיצול הזמנה או אימות מושבים ישיר באתר אל על.",
                        "action_en": "Highlight El Al's 2+ cap guidance alongside split-booking or direct seat verification options.",
                        "metric_badge": f"{large_zb_str}% vs {small_zb_str}%",
                        "target_tab": "audience",
                        "target_element_id": "atc-search-profile-panel",
                    }
                )

        # Rule 6: low_alert_engagement (warning, priority 240)
        email_opens = _as_int(attr_funnel.get("email_opens"), 0)
        clicks_from_alerts_total = _as_int(attr_funnel.get("elal_clicks_from_alerts_total"), 0)
        clicks_bd = _as_dict(attr_funnel.get("elal_clicks_breakdown"))
        clicks_legacy_hunter = _as_int(clicks_bd.get("legacy_hunter"), 0)

        if "emails_sent_measured" in attr_funnel and attr_funnel.get("emails_sent_measured") is not None:
            measured_sent = _as_int(attr_funnel.get("emails_sent_measured"), 0)
            open_rate = _as_float(attr_funnel.get("measured_open_rate_pct"))
            if open_rate is None and measured_sent > 0:
                open_rate = round(100.0 * email_opens / measured_sent, 1)
        else:
            raw_sent = _as_int(attr_funnel.get("emails_sent"), 0)
            has_legacy = bool(attr_funnel.get("has_legacy_unattributed_data"))
            if clicks_legacy_hunter > 0 or (has_legacy and email_opens == 0):
                measured_sent = 0
                open_rate = None
            else:
                measured_sent = raw_sent
                open_rate = _as_float(attr_funnel.get("email_open_rate_pct"))
                if open_rate is None and measured_sent > 0:
                    open_rate = round(100.0 * email_opens / measured_sent, 1)

        low_open = open_rate is not None and open_rate < 15.0
        zero_clicks = clicks_from_alerts_total == 0
        if measured_sent >= 5 and (low_open or zero_clicks):
            if low_open:
                open_str = _fmt_num(open_rate)
                badge = f"{open_str}% opens"
                body_he = (
                    f"נשלחו {measured_sent} מיילי צייד בונוסים מדודים אך שיעור הכניסה מהמייל עומד על {open_str}% בלבד"
                    + (" וללא מעברים לאל על." if zero_clicks else f" ({clicks_from_alerts_total} מעברים לאל על).")
                )
                body_en = (
                    f"{measured_sent} measured Bonus Hunter emails were sent, with only a {open_str}% email-entry rate"
                    + (" and 0 clicks to El Al." if zero_clicks else f" ({clicks_from_alerts_total} El Al clicks).")
                )
            else:
                open_str = _fmt_num(open_rate) if open_rate is not None else "0"
                badge = "0 clicks"
                body_he = (
                    f"נשלחו {measured_sent} מיילי צייד בונוסים מדודים ({open_str}% כניסות), אך לא נרשמו מעברים להזמנה באל על."
                )
                body_en = (
                    f"{measured_sent} measured Bonus Hunter emails were sent ({open_str}% entries), "
                    "but zero users clicked through to El Al."
                )
            items.append(
                {
                    "id": "low_alert_engagement",
                    "rule": "low_alert_engagement",
                    "category": "problem",
                    "severity": "warning",
                    "priority": 240,
                    "title_he": "מעורבות נמוכה במיילי צייד הבונוסים",
                    "title_en": "Low Bonus Hunter email engagement",
                    "body_he": body_he,
                    "body_en": body_en,
                    "action_he": "חדדו את שורת הנושא של המייל (יעד, חג ונקודות) וודאו שהקישור נוחת ישירות בטיסה התואמת.",
                    "action_en": "Sharpen alert email subjects (destination, holiday, points) and verify links land directly on the matched flight.",
                    "metric_badge": badge,
                    "target_tab": "alerts",
                    "target_element_id": "atc-alerts-attribution-panel",
                }
            )

        # Rule 8: top_converting_dest (positive, priority 310)
        pop_dests = [_as_dict(d) for d in _as_list(summary_d.get("popular_destinations")) if isinstance(d, dict)]
        specific_dests = [
            d
            for d in pop_dests
            if _as_int(d.get("is_anywhere_bucket"), 0) != 1
            and str(d.get("destination_iata") or "").strip().upper() not in ("", "ANYWHERE")
        ]
        spec_searches_sum = sum(max(0, _as_int(d.get("search_count"), 0)) for d in specific_dests)
        spec_clicks_sum = sum(max(0, _as_int(d.get("outbound_clicks"), 0)) for d in specific_dests)
        if spec_searches_sum > 0:
            avg_conv = 100.0 * spec_clicks_sum / spec_searches_sum
        elif searches > 0:
            avg_conv = 100.0 * max(0, _as_int(kpis.get("elal_clicks_total"), 0)) / searches
        else:
            avg_conv = 0.0

        dest_candidates: list[tuple[float, int, int, str]] = []
        for d in specific_dests:
            d_code = str(d.get("destination_iata") or "").strip().upper()
            d_searches = _as_int(d.get("search_count"), 0)
            d_clicks = _as_int(d.get("outbound_clicks"), 0)
            d_conv = _as_float(d.get("booking_conversion_pct"))
            if d_conv is None and d_searches > 0:
                d_conv = round(100.0 * d_clicks / d_searches, 1)
            if (
                d_searches >= 5
                and d_clicks >= 1
                and d_conv is not None
                and (d_conv >= 15.0 or (avg_conv > 0.0 and d_conv >= avg_conv * 1.5))
            ):
                dest_candidates.append((d_conv, d_clicks, d_searches, d_code))

        if dest_candidates:
            dest_candidates.sort(key=lambda t: (-t[0], -t[1], -t[2], t[3]))
            best_conv, best_clicks, best_searches, best_code = dest_candidates[0]
            dest_he, dest_en = _format_destination_labels(best_code)
            conv_str = _fmt_num(best_conv)
            avg_str = _fmt_num(avg_conv)
            items.append(
                {
                    "id": "top_converting_dest",
                    "rule": "top_converting_dest",
                    "category": "strength",
                    "severity": "positive",
                    "priority": 310,
                    "title_he": f"יעד מצטיין בהמרה לאל על: {dest_he}",
                    "title_en": f"Top converting destination: {dest_en}",
                    "body_he": (
                        f"{dest_he} מוביל עם {conv_str}% המרה להזמנה באל על ({best_clicks} מעברים מתוך {best_searches} חיפושים"
                        + (f", לעומת ממוצע של {avg_str}%)." if avg_conv > 0 else ").")
                    ),
                    "body_en": (
                        f"{dest_en} leads with {conv_str}% booking conversion ({best_clicks} El Al clicks from {best_searches} searches"
                        + (f", vs {avg_str}% average)." if avg_conv > 0 else ").")
                    ),
                    "action_he": "שמרו על סנכרון תכוף ביעד זה והבליטו אותו כדוגמה מובילה במציאת טיסות בונוס.",
                    "action_en": "Keep inventory sync fresh on this route and feature it as a high-value bonus example.",
                    "metric_badge": f"{conv_str}% conv",
                    "target_tab": "overview",
                    "target_element_id": "atc-popular-destinations-panel",
                }
            )

        # Rule 9: hunter_driving_bookings (positive, priority 320)
        hunter_clicks = max(
            clicks_from_alerts_total,
            _as_int(kpis.get("elal_clicks_from_alerts"), 0),
        )
        rescue_pct = _as_float(alerts_inv.get("zero_bonus_rescue_rate_pct"))
        created_from_zb = _as_int(alerts_inv.get("created_from_zero_bonus_in_range"), 0)
        rescue_hit = rescue_pct is not None and rescue_pct >= 10.0 and created_from_zb > 0
        if hunter_clicks > 0 or rescue_hit:
            if hunter_clicks > 0:
                badge = f"{hunter_clicks} clicks"
                target_el = "atc-alerts-attribution-panel"
                rescue_he = (
                    f" בנוסף, { _fmt_num(rescue_pct) }% מחיפושי אפס-בונוס הומרו למעקב חדש בצייד."
                    if rescue_hit and rescue_pct is not None
                    else ""
                )
                rescue_en = (
                    f" In addition, {_fmt_num(rescue_pct)}% of zero-bonus searches were rescued into new alerts."
                    if rescue_hit and rescue_pct is not None
                    else ""
                )
                body_he = f"צייד הבונוסים ייצר {hunter_clicks} מעברים ישירים להזמנה באל על בטווח הנבחר.{rescue_he}"
                body_en = f"Bonus Hunter generated {hunter_clicks} direct clicks to El Al in this range.{rescue_en}"
            else:
                rescue_str = _fmt_num(rescue_pct or 0.0)
                badge = f"{rescue_str}% rescue"
                target_el = "atc-alerts-inventory-panel"
                body_he = (
                    f"{rescue_str}% מחיפושי אפס-בונוס הוצלו ע״י פתיחת מעקב חדש בצייד הבונוסים ({created_from_zb} צידים חדשים)."
                )
                body_en = (
                    f"{rescue_str}% of zero-bonus searches were rescued into new Bonus Hunter alerts ({created_from_zb} created)."
                )
            items.append(
                {
                    "id": "hunter_driving_bookings",
                    "rule": "hunter_driving_bookings",
                    "category": "strength",
                    "severity": "positive",
                    "priority": 320,
                    "title_he": "צייד הבונוסים מייצר תוצאות אמיתיות",
                    "title_en": "Bonus Hunter is driving real value",
                    "body_he": body_he,
                    "body_en": body_en,
                    "action_he": "המשיכו לעקוב אחר אחוז הפתיחה והמעברים כדי למקסם המרות מכל התאמת מלאי.",
                    "action_en": "Keep tracking alert open and click-through rates to compound bookings from every match.",
                    "metric_badge": badge,
                    "target_tab": "alerts",
                    "target_element_id": target_el,
                }
            )

        # Rule 10: tuesday_deal_lift (positive, priority 330)
        tue_comp = _as_dict(israel_time.get("tuesday_comparison"))
        tue_searches = _as_int(tue_comp.get("tuesday_searches"), 0)
        tue_lift = _as_float(tue_comp.get("tuesday_lift_pct"))
        if tue_searches >= 10 and tue_lift is not None and tue_lift >= 20.0:
            lift_str = _fmt_num(tue_lift)
            non_tue_avg = _as_float(tue_comp.get("non_tuesday_avg_searches"))
            avg_clause_he = (
                f" (מול ממוצע של {_fmt_num(non_tue_avg)} בשאר ימי השבוע)."
                if non_tue_avg is not None and non_tue_avg > 0
                else "."
            )
            avg_clause_en = (
                f" (vs {_fmt_num(non_tue_avg)} average on other weekdays)."
                if non_tue_avg is not None and non_tue_avg > 0
                else "."
            )
            items.append(
                {
                    "id": "tuesday_deal_lift",
                    "rule": "tuesday_deal_lift",
                    "category": "strength",
                    "severity": "positive",
                    "priority": 330,
                    "title_he": "זינוק ביקוש במבצע יום ג׳ (50%)",
                    "title_en": "Strong Tuesday 50% deal lift",
                    "body_he": (
                        f"ביום שלישי נרשמו {tue_searches} חיפושים — עלייה של {lift_str}% ביחס לשאר השבוע{avg_clause_he}"
                    ),
                    "body_en": (
                        f"Tuesdays logged {tue_searches} searches — a +{lift_str}% lift over the rest of the week{avg_clause_en}"
                    ),
                    "action_he": "וודאו סנכרון מלאי טרי מוקדם בבוקר יום שלישי כדי לתפוס את שיא תנועת המבצע.",
                    "action_en": "Ensure fresh inventory sync early Tuesday morning to capture peak 50% deal traffic.",
                    "metric_badge": f"+{lift_str}% Tue",
                    "target_tab": "audience",
                    "target_element_id": "atc-israel-time-panel",
                }
            )

        # Rule 11: strong_engagement_or_loyalty (positive, priority 340)
        if "unique_organic_visitors" in kpis and kpis.get("unique_organic_visitors") is not None:
            engaged_base = max(0, _as_int(kpis.get("unique_organic_visitors"), 0))
        else:
            engaged_base = visitors
        engaged_rate = _as_float(kpis.get("engaged_rate_pct"))
        sig_engaged = engaged_base >= 10 and engaged_rate is not None and engaged_rate >= 55.0

        total_registered = _as_int(users_d.get("total_registered"), 0)
        opt_in_pct = _as_float(users_d.get("notifications_opt_in_pct"))
        sig_opt_in = total_registered >= 5 and opt_in_pct is not None and opt_in_pct >= 40.0

        pwa_tracked = _as_int(pwa_d.get("tracked_visits"), 0)
        pwa_share = _as_float(pwa_d.get("pwa_share_pct"))
        sig_pwa = pwa_tracked >= 10 and pwa_share is not None and pwa_share >= 15.0

        if sig_engaged or sig_opt_in or sig_pwa:
            parts_he: list[str] = []
            parts_en: list[str] = []
            if sig_engaged and engaged_rate is not None:
                parts_he.append(f"{_fmt_num(engaged_rate)}% מהמבקרים ביצעו פעולה אקטיבית")
                parts_en.append(f"{_fmt_num(engaged_rate)}% of visitors actively engaged")
            if sig_opt_in and opt_in_pct is not None:
                parts_he.append(f"{_fmt_num(opt_in_pct)}% מהרשומים אישרו התראות מייל")
                parts_en.append(f"{_fmt_num(opt_in_pct)}% of registered users opted into alert emails")
            if sig_pwa and pwa_share is not None:
                parts_he.append(f"{_fmt_num(pwa_share)}% מהביקורים המדודים נפתחו מאפליקציית PWA מותקנת")
                parts_en.append(f"{_fmt_num(pwa_share)}% of measured visits opened via installed PWA")

            if sig_engaged and engaged_rate is not None:
                badge = f"{_fmt_num(engaged_rate)}% engaged"
                target_tab = "overview"
                target_el = "atc-kpi-engaged-users"
            elif sig_opt_in and opt_in_pct is not None:
                badge = f"{_fmt_num(opt_in_pct)}% opt-in"
                target_tab = "audience"
                target_el = "atc-kpi-users-optin"
            else:
                badge = f"{_fmt_num(pwa_share or 0.0)}% PWA"
                target_tab = "audience"
                target_el = "atc-browsers-pwa-panel"

            items.append(
                {
                    "id": "strong_engagement_or_loyalty",
                    "rule": "strong_engagement_or_loyalty",
                    "category": "strength",
                    "severity": "positive",
                    "priority": 340,
                    "title_he": "מעורבות ונאמנות קהל חזקות",
                    "title_en": "Strong user engagement and loyalty",
                    "body_he": " · ".join(parts_he) + ".",
                    "body_en": " · ".join(parts_en) + ".",
                    "action_he": "שמרו על חוויית חיפוש מהירה והמשיכו להציע שמירת מועדפים והתקנה למסך הבית למשתמשים חוזרים.",
                    "action_en": "Keep search fast and continue nudging returning travelers toward favorites and PWA install.",
                    "metric_badge": badge,
                    "target_tab": target_tab,
                    "target_element_id": target_el,
                }
            )

        # Rule 12: growth_opportunities (opportunity, up to 2 items, priority 410..430)
        growth_items: list[dict[str, Any]] = []

        # 12(a): growth_guest_conversion (priority 410)
        guest_share = _as_float(kpis.get("guest_share_pct"))
        if searches >= 20 and guest_share is not None and guest_share >= 75.0:
            gs_str = _fmt_num(guest_share)
            growth_items.append(
                {
                    "id": "growth_guest_conversion",
                    "rule": "growth_opportunities",
                    "category": "opportunity",
                    "severity": "opportunity",
                    "priority": 410,
                    "title_he": "פוטנציאל גבוה להמרת אורחים לחשבון רשום",
                    "title_en": "High opportunity to convert guest searchers",
                    "body_he": (
                        f"{gs_str}% מתוך {searches:,} החיפושים בוצעו ע״י אורחים ללא התחברות — "
                        "קהל גדול שעוד לא נהנה משמירת מועדפים או צייד הבונוסים."
                    ),
                    "body_en": (
                        f"{gs_str}% of {searches:,} searches came from signed-out guests — "
                        "a large audience not yet using favorites or Bonus Hunter alerts."
                    ),
                    "action_he": "הציעו התחברות מהירה ב-Google ברגעי ערך (אחרי חיפוש ללא בונוס או פתיחת הצעה מעניינת).",
                    "action_en": "Prompt one-click Google sign-in at high-intent moments such as zero-bonus searches or opened deals.",
                    "metric_badge": f"{gs_str}% guests",
                    "target_tab": "overview",
                    "target_element_id": "atc-kpi-total-searches",
                }
            )

        # 12(b): growth_email_opt_in (priority 420)
        email_enabled_cnt = max(0, _as_int(alerts_inv.get("email_enabled_count"), 0))
        in_app_only_cnt = max(0, _as_int(alerts_inv.get("in_app_only_count"), 0))
        live_alerts_cnt = email_enabled_cnt + in_app_only_cnt
        cond_in_app = live_alerts_cnt >= 3 and in_app_only_cnt > email_enabled_cnt
        cond_low_optin = total_registered >= 5 and opt_in_pct is not None and opt_in_pct < 30.0
        if cond_in_app or cond_low_optin:
            if cond_in_app:
                in_app_pct = round(100.0 * in_app_only_cnt / live_alerts_cnt, 1)
                ia_str = _fmt_num(in_app_pct)
                badge = f"{ia_str}% in-app"
                target_tab = "alerts"
                target_el = "atc-alerts-inventory-panel"
                body_he = (
                    f"{ia_str}% מהצידים החיים ({in_app_only_cnt} מתוך {live_alerts_cnt}) מוגדרים "
                    "כהתראה באתר בלבד ללא מייל — מה שמקטין את הסיכוי לתפוס מושבי בונוס לפני שייחטפו."
                )
                body_en = (
                    f"{ia_str}% of live alerts ({in_app_only_cnt} of {live_alerts_cnt}) are set to in-app only — "
                    "reducing the chance travelers catch scarce bonus seats in time."
                )
            else:
                opt_str = _fmt_num(opt_in_pct or 0.0)
                badge = f"{opt_str}% opt-in"
                target_tab = "audience"
                target_el = "atc-kpi-users-optin"
                body_he = (
                    f"רק {opt_str}% מתוך {total_registered} המשתמשים הרשומים אישרו התראות מייל — "
                    "רוב המשתמשים לא יקבלו עדכון מיידי כשייפתח מושב בונוס."
                )
                body_en = (
                    f"Only {opt_str}% of {total_registered} registered users opted into email alerts — "
                    "most won't get notified immediately when bonus seats open."
                )
            growth_items.append(
                {
                    "id": "growth_email_opt_in",
                    "rule": "growth_opportunities",
                    "category": "opportunity",
                    "severity": "opportunity",
                    "priority": 420,
                    "title_he": "הגדלת אחוז ההצטרפות להתראות מייל",
                    "title_en": "Grow email alert opt-in rate",
                    "body_he": body_he,
                    "body_en": body_en,
                    "action_he": "הסבירו בעת יצירת ציד שמייל מיידי מונע פספוס מושבי בונוס והציעו הפעלה בקליק אחד.",
                    "action_en": "Highlight during alert creation that instant emails prevent missing scarce seats and offer one-click opt-in.",
                    "metric_badge": badge,
                    "target_tab": target_tab,
                    "target_element_id": target_el,
                }
            )

        # 12(c): growth_sync_timing (priority 430)
        hour_candidates: list[tuple[int, int]] = []
        for h_row in _as_list(israel_time.get("by_hour")):
            h_d = _as_dict(h_row)
            hr = _as_int(h_d.get("hour"), -1)
            h_searches = _as_int(h_d.get("searches"), 0)
            if 0 <= hr <= 23 and h_searches >= 5:
                hour_candidates.append((hr, h_searches))

        if hour_candidates:
            # Max searches; tie-break by earlier hour.
            hour_candidates.sort(key=lambda pair: (-pair[1], pair[0]))
            peak_hr, peak_searches = hour_candidates[0]
            sync_hr = (peak_hr - 1) % 24
            top_tracked = [
                _as_dict(t)
                for t in _as_list(alerts_d.get("top_tracked_destinations"))
                if isinstance(t, dict) and str(t.get("destination_iata") or "").strip()
            ]
            if top_tracked:
                top_dest_he, top_dest_en = _format_destination_labels(top_tracked[0].get("destination_iata"))
                top_alerts_cnt = _as_int(top_tracked[0].get("alerts_count"), 0)
                dest_clause_he = (
                    f" היעד המבוקש ביותר בצייד הוא {top_dest_he} ({top_alerts_cnt} מעקבים)."
                    if top_alerts_cnt > 0
                    else f" היעד המבוקש ביותר בצייד הוא {top_dest_he}."
                )
                dest_clause_en = (
                    f" Most tracked Hunter route: {top_dest_en} ({top_alerts_cnt} alerts)."
                    if top_alerts_cnt > 0
                    else f" Most tracked Hunter route: {top_dest_en}."
                )
            else:
                dest_clause_he = ""
                dest_clause_en = ""

            growth_items.append(
                {
                    "id": "growth_sync_timing",
                    "rule": "growth_opportunities",
                    "category": "opportunity",
                    "severity": "opportunity",
                    "priority": 430,
                    "title_he": f"תזמון סנכרון חכם לפני שעת השיא ({peak_hr:02d}:00)",
                    "title_en": f"Time inventory sync ahead of {peak_hr:02d}:00 peak",
                    "body_he": (
                        f"שעת השיא בחיפושים לפי שעון ישראל היא {peak_hr:02d}:00 ({peak_searches:,} חיפושים)."
                        f"{dest_clause_he}"
                    ),
                    "body_en": (
                        f"Peak search hour in Israel time is {peak_hr:02d}:00 ({peak_searches:,} searches)."
                        f"{dest_clause_en}"
                    ),
                    "action_he": f"תזמנו סנכרון מלאי ובדיקת צייד בונוסים סביב {sync_hr:02d}:00 שעון ישראל כדי להקדים את גל הגולשים.",
                    "action_en": f"Schedule an inventory sync and Bonus Hunter run around {sync_hr:02d}:00 Israel time ahead of peak demand.",
                    "metric_badge": f"Peak {peak_hr:02d}:00",
                    "target_tab": "audience",
                    "target_element_id": "atc-israel-time-panel",
                }
            )

        items.extend(growth_items[:2])

    # Deterministic sorting: critical -> warning -> positive -> opportunity, then priority, then id
    items.sort(
        key=lambda it: (
            _BRIEFING_SEVERITY_RANK.get(str(it.get("severity") or ""), 99),
            _as_int(it.get("priority"), 999),
            str(it.get("id") or ""),
        )
    )

    counts = {
        "total": len(items),
        "problem": sum(1 for it in items if it.get("category") == "problem"),
        "strength": sum(1 for it in items if it.get("category") == "strength"),
        "opportunity": sum(1 for it in items if it.get("category") == "opportunity"),
        "critical": sum(1 for it in items if it.get("severity") == "critical"),
    }

    range_out: dict[str, Any] = {}
    filters_out: dict[str, Any] = {"exclude_admin": True}
    found_filters = False
    for src_d in (summary_d, funnel_d, alerts_d, audience_d, zero_d):
        if not range_out and isinstance(src_d.get("range"), dict) and src_d["range"]:
            range_out = dict(src_d["range"])
        if not found_filters and isinstance(src_d.get("filters"), dict) and "exclude_admin" in src_d["filters"]:
            filters_out = dict(src_d["filters"])
            found_filters = True
        if range_out and found_filters:
            break

    return {
        "range": range_out,
        "filters": filters_out,
        "has_sufficient_data": has_sufficient_data,
        "sample_stats": {
            "visitors": visitors,
            "searches": searches,
        },
        "counts": counts,
        "items": items,
    }

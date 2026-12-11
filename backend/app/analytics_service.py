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
import re
import secrets
import threading
import time
from typing import Any, Optional
import urllib.parse
from zoneinfo import ZoneInfo

from backend.app.auth_service import GoogleOAuthService, sha256_hex
from backend.app.providers.elal_rbd_client import METRO_IATA_EXPANSION
from backend.app.storage_cache.repository import SQLiteRepository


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

_REFERRER_SELF_HOSTS: frozenset[str] = frozenset(
    {"breezyflights.com", "localhost", "testserver"}
)

_REFERRER_CANONICAL_MAP: dict[str, str] = {
    "l.facebook.com": "facebook.com",
    "lm.facebook.com": "facebook.com",
    "m.facebook.com": "facebook.com",
    "mbasic.facebook.com": "facebook.com",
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
        if parsed_scheme not in ("http", "https"):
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
    if host in effective_self_hosts or any(
        "." in sh and host.endswith("." + sh) for sh in effective_self_hosts
    ):
        return None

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
        if ev_type == "page_visit":
            cutoff_iso = (_utc_now() - timedelta(minutes=_PAGE_VISIT_DEDUPE_MINUTES)).isoformat().replace(
                "+00:00", "Z"
            )
            with self.repository.connection() as conn:
                dup_row = conn.execute(
                    """
                    SELECT 1 FROM usage_events
                    WHERE event_type = 'page_visit'
                      AND event_date = ?
                      AND visitor_day_hash = ?
                      AND datetime(created_at) >= datetime(?)
                    LIMIT 1
                    """,
                    (ev_date, v_hash, cutoff_iso),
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
    def parse_exclude_admin(query_params: Optional[dict[str, str]] = None) -> bool:
        """Parse `exclude_admin` (or alias `exclude_admins`) query flag; defaults to True."""
        params = query_params or {}
        raw: Optional[str] = None
        if "exclude_admin" in params and str(params.get("exclude_admin") or "").strip() != "":
            raw = str(params["exclude_admin"]).strip().lower()
        elif "exclude_admins" in params and str(params.get("exclude_admins") or "").strip() != "":
            raw = str(params["exclude_admins"]).strip().lower()
        if raw is None:
            return True
        if raw in ("1", "true", "yes", "on"):
            return True
        if raw in ("0", "false", "no", "off"):
            return False
        raise AnalyticsError(
            422,
            f"Invalid exclude_admin value {raw!r}. Allowed: 1, 0, true, false.",
            error_code="invalid_exclude_admin",
        )

    @staticmethod
    def _resolve_admin_user_ids(conn: Any) -> list[str]:
        """Resolve `users.id` values belonging to configured admin accounts via SHA-256 email hashes."""
        admin_hashes = GoogleOAuthService.get_admin_email_hashes()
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
        exclude_admin = self.parse_exclude_admin(query_params)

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
                    SUM(CASE
                        WHEN event_type = 'outbound_booking_click'
                         AND COALESCE(outbound_target, 'ELAL_BOOKING') != 'GOOGLE_FLIGHTS'
                        THEN 1 ELSE 0
                    END) AS elal_clicks_total,
                    SUM(CASE
                        WHEN event_type = 'outbound_booking_click'
                         AND COALESCE(outbound_target, 'ELAL_BOOKING') != 'GOOGLE_FLIGHTS'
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
                )
                SELECT
                    ed.dest_code AS destination_iata,
                    CASE WHEN ed.dest_code = 'ANYWHERE' THEN 1 ELSE 0 END AS is_anywhere_bucket,
                    COUNT(DISTINCT ed.event_id) AS search_count,
                    COUNT(DISTINCT ed.visitor_day_hash) AS unique_visitors,
                    ROUND(100.0 * COUNT(DISTINCT ed.event_id) / NULLIF((SELECT total_searches FROM totals), 0), 1) AS share_of_searches_pct,
                    ROUND(100.0 * SUM(ed.is_zero_bonus_seats) / NULLIF(COUNT(*), 0), 1) AS zero_bonus_rate_pct
                FROM expanded_dests ed
                GROUP BY ed.dest_code
                ORDER BY is_anywhere_bucket ASC, search_count DESC
                LIMIT 15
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
        """Run verified Metric 5 (ordered chronological + raw 5-step funnel & outbound target/source breakdown)."""
        exclude_admin = self.parse_exclude_admin(query_params)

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
                WITH funnel_events AS (
                    SELECT event_date, visitor_day_hash, event_type, created_at
                    FROM usage_events
                    WHERE 1=1
                      {ev_date_sql}
                      {adm_sql}
                      AND event_type IN (
                          'page_visit',
                          'search_executed',
                          'open_proposal',
                          'gmail_signin',
                          'outbound_booking_click'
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
                        MAX(CASE WHEN event_type = 'outbound_booking_click' THEN 1 ELSE 0 END) AS s5_raw
                    FROM funnel_events
                    GROUP BY event_date, visitor_day_hash
                ),
                s1 AS (
                    SELECT event_date, visitor_day_hash, MIN(created_at) AS t_visit
                    FROM funnel_events
                    WHERE event_type = 'page_visit'
                    GROUP BY event_date, visitor_day_hash
                ),
                s2 AS (
                    SELECT s1.event_date, s1.visitor_day_hash, MIN(e.created_at) AS t_search
                    FROM s1
                    JOIN funnel_events e
                      ON e.event_date = s1.event_date
                     AND e.visitor_day_hash = s1.visitor_day_hash
                     AND e.event_type = 'search_executed'
                     AND e.created_at >= s1.t_visit
                    GROUP BY s1.event_date, s1.visitor_day_hash
                ),
                s3 AS (
                    SELECT s2.event_date, s2.visitor_day_hash, MIN(e.created_at) AS t_open
                    FROM s2
                    JOIN funnel_events e
                      ON e.event_date = s2.event_date
                     AND e.visitor_day_hash = s2.visitor_day_hash
                     AND e.event_type = 'open_proposal'
                     AND e.created_at >= s2.t_search
                    GROUP BY s2.event_date, s2.visitor_day_hash
                ),
                s4 AS (
                    SELECT s3.event_date, s3.visitor_day_hash, MIN(e.created_at) AS t_signin
                    FROM s3
                    JOIN funnel_events e
                      ON e.event_date = s3.event_date
                     AND e.visitor_day_hash = s3.visitor_day_hash
                     AND e.event_type = 'gmail_signin'
                     AND e.created_at >= s3.t_open
                    GROUP BY s3.event_date, s3.visitor_day_hash
                ),
                s5 AS (
                    SELECT s3.event_date, s3.visitor_day_hash, MIN(e.created_at) AS t_outbound
                    FROM s3
                    JOIN funnel_events e
                      ON e.event_date = s3.event_date
                     AND e.visitor_day_hash = s3.visitor_day_hash
                     AND e.event_type = 'outbound_booking_click'
                     AND e.created_at >= s3.t_open
                    GROUP BY s3.event_date, s3.visitor_day_hash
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
                    COALESCE(SUM(s5_raw), 0) AS step5_outbound_click_raw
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
            ("open_proposal", "פתיחת הצעה", "Open Proposal", "step3_open_proposal_ordered", "step3_open_proposal_raw"),
            ("gmail_signin", "כניסת Gmail", "Gmail Sign-In", "step4_gmail_signin_ordered", "step4_gmail_signin_raw"),
            ("outbound_booking_click", "מעבר לאל על", "Booking Click", "step5_outbound_click_ordered", "step5_outbound_click_raw"),
        ]

        ordered_steps: list[dict[str, Any]] = []
        raw_steps: list[dict[str, Any]] = []
        first_ord = int((row["step1_visit_ordered"] if row else 0) or 0)
        step3_ord = int((row["step3_open_proposal_ordered"] if row else 0) or 0)
        prev_ord = first_ord
        for idx, (key, label_he, label_en, ord_col, raw_col) in enumerate(step_defs, start=1):
            ord_cnt = int((row[ord_col] if row else 0) or 0)
            raw_cnt = int((row[raw_col] if row else 0) or 0)
            # Step 4 (Gmail sign-in) is optional; Step 5 (Booking Click) branches directly from Step 3 (Open Proposal).
            parent_ord = step3_ord if key == "outbound_booking_click" else prev_ord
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
        exclude_admin = self.parse_exclude_admin(query_params)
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
        exclude_admin = self.parse_exclude_admin(query_params)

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
                         AND COALESCE(outbound_target, 'ELAL_BOOKING') != 'GOOGLE_FLIGHTS'
                         AND meta_source = 'hunter_alert'
                         AND meta_entry IN ('email', 'email_footer')
                        THEN 1 ELSE 0
                    END) AS clicks_from_email,
                    SUM(CASE
                        WHEN event_type = 'outbound_booking_click'
                         AND COALESCE(outbound_target, 'ELAL_BOOKING') != 'GOOGLE_FLIGHTS'
                         AND meta_source = 'hunter_alert'
                         AND COALESCE(meta_entry, '') NOT IN ('email', 'email_footer')
                        THEN 1 ELSE 0
                    END) AS clicks_from_in_app,
                    SUM(CASE
                        WHEN event_type = 'outbound_booking_click'
                         AND COALESCE(outbound_target, 'ELAL_BOOKING') != 'GOOGLE_FLIGHTS'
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
                  {adm_sql}
                GROUP BY COALESCE(NULLIF(UPPER(TRIM(holiday_code)), ''), 'SPECIFIC_DATES')
                ORDER BY alerts_count DESC, holiday_bucket ASC
                LIMIT 10
                """,
                q_args,
            ).fetchall()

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
        click_through_from_opens_pct = (
            round(100.0 * clicks_from_email / email_opens, 1) if email_opens > 0 else None
        )
        alert_to_elal_rate_pct = (
            round(100.0 * elal_clicks_total / emails_sent, 1) if emails_sent > 0 else None
        )
        has_legacy_unattributed_data = bool(
            clicks_legacy_hunter > 0 or (emails_sent > 0 and email_opens == 0)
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
                "email_opens": email_opens,
                "email_opens_unique_visitors": email_opens_unique,
                "elal_clicks_from_alerts_total": elal_clicks_total,
                "elal_clicks_breakdown": {
                    "from_email": clicks_from_email,
                    "from_in_app": clicks_from_in_app,
                    "legacy_hunter": clicks_legacy_hunter,
                },
                "email_open_rate_pct": email_open_rate_pct,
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
        exclude_admin = self.parse_exclude_admin(query_params)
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
                LIMIT 12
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
                WHERE (
                    (event_type = 'search_executed' AND {_NON_AUTOLOAD_SQL})
                    OR event_type = 'outbound_booking_click'
                )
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

        # Referrer post-processing
        ref_tracked = int((ref_counts_row["tracked_visits"] if ref_counts_row else 0) or 0)
        ref_untracked = int((ref_counts_row["untracked_visits"] if ref_counts_row else 0) or 0)
        ref_items = [
            {
                "referrer_host": str(r["referrer_host"]),
                "visits": int(r["visits"] or 0),
                "unique_visitors": int(r["unique_visitors"] or 0),
                "share_pct": round(100.0 * int(r["visits"] or 0) / ref_tracked, 1)
                if ref_tracked > 0
                else 0.0,
            }
            for r in ref_item_rows
        ]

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
        tuesday_lift_pct = (
            round(100.0 * (tuesday_searches - non_tuesday_avg) / non_tuesday_avg, 1)
            if non_tuesday_avg > 0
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
        if dataset not in ("daily", "zero_results", "funnel", "alerts"):
            raise AnalyticsError(
                422,
                f"Invalid dataset {dataset!r}. Allowed: daily, zero_results, funnel, alerts.",
            )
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
            filename = f"breezyflights-analytics-{dataset}-all.csv"
        else:
            filename = f"breezyflights-analytics-{dataset}-{range_info['days']}d.csv"
        return filename, "\ufeff" + buf.getvalue()

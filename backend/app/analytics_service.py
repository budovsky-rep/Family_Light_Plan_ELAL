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
from datetime import UTC, date, datetime, timedelta
import hashlib
import hmac
import io
import json
import re
import secrets
import threading
import time
from typing import Any, Optional
import urllib.parse

from backend.app.auth_service import GoogleOAuthService, sha256_hex
from backend.app.storage_cache.repository import SQLiteRepository


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _now_iso() -> str:
    return _utc_now().isoformat().replace("+00:00", "Z")


def _today_utc() -> str:
    return _utc_now().date().isoformat()


_ALLOWED_BEACON_EVENTS: frozenset[str] = frozenset(
    {"open_proposal", "outbound_booking_click", "page_visit"}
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
    }
)

_VALID_OUTBOUND_TARGETS: frozenset[str] = frozenset(
    {"ELAL_BOOKING", "ELAL_RBD_VERIFY", "GOOGLE_FLIGHTS"}
)

_VALID_VIEWPORTS: frozenset[str] = frozenset({"mobile", "tablet", "desktop"})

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

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_LOOPBACK_ADDRS: frozenset[str] = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"})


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
        if (
            parsed.username is not None
            or parsed.password is not None
            or "@" in parsed.netloc
        ):
            return ""
        return (parsed.hostname or "").strip().lower()
    except ValueError:
        return ""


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
                        proposal_id, outbound_target, locale, viewport_bucket, metadata_json,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            metadata=raw_meta if isinstance(raw_meta, dict) else {},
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
            s_d = date.fromisoformat(start_raw)
            e_d = date.fromisoformat(end_raw)
            if e_d < s_d:
                raise AnalyticsError(422, "end_date must be >= start_date.")
            days = (e_d - s_d).days + 1
            if days > 366:
                raise AnalyticsError(422, "Date range cannot exceed 366 days.")
            return s_d.isoformat(), e_d.isoformat(), days

        range_key = str(params.get("range") or "30d").strip().lower()
        days_map = {"1d": 1, "7d": 7, "14d": 14, "30d": 30, "90d": 90}
        if range_key not in days_map:
            raise AnalyticsError(
                422,
                f"Invalid range {range_key!r}. Allowed: 1d, 7d, 14d, 30d, 90d.",
            )
        days = days_map[range_key]
        s_d = today - timedelta(days=days - 1)
        return s_d.isoformat(), today.isoformat(), days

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
        admin_ids: list[str], *, table_alias: str = ""
    ) -> tuple[str, dict[str, str]]:
        """Build a SQL predicate excluding admin `user_id`s while preserving anonymous (`user_id IS NULL`) rows."""
        if not admin_ids:
            return "", {}
        col = f"{table_alias}.user_id" if table_alias else "user_id"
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
        start_date, end_date, days = self.parse_date_range(query_params)
        exclude_admin = self.parse_exclude_admin(query_params)

        with self.repository.connection() as conn:
            admin_ids = self._resolve_admin_user_ids(conn) if exclude_admin else []
            adm_sql, adm_params = self._build_admin_exclusion_sql(admin_ids)
            adm_sql_ue, _ = self._build_admin_exclusion_sql(admin_ids, table_alias="ue")
            q_args: dict[str, Any] = {
                "start_date": start_date,
                "end_date": end_date,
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
                    SUM(CASE WHEN event_type = 'alert_created' THEN 1 ELSE 0 END) AS alerts_created,
                    SUM(CASE WHEN event_type = 'alert_triggered' THEN 1 ELSE 0 END) AS alerts_triggered
                FROM usage_events
                WHERE event_date BETWEEN :start_date AND :end_date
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
                  AND event_date BETWEEN :start_date AND :end_date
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
                      AND event_date BETWEEN :start_date AND :end_date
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
                      AND ue.event_date BETWEEN :start_date AND :end_date
                      {adm_sql_ue}
                ),
                totals AS (
                    SELECT COUNT(*) AS total_searches
                    FROM usage_events
                    WHERE event_type = 'search_executed'
                      AND {_NON_AUTOLOAD_SQL}
                      AND event_date BETWEEN :start_date AND :end_date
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
                      AND event_date BETWEEN :start_date AND :end_date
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
                  AND event_date BETWEEN :start_date AND :end_date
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
                  AND event_date BETWEEN :start_date AND :end_date
                  {adm_sql}
                GROUP BY CASE WHEN LOWER(TRIM(COALESCE(locale, 'he'))) = 'en' THEN 'en' ELSE 'he' END
                """,
                q_args,
            ).fetchall()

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

        return {
            "range": {"start_date": start_date, "end_date": end_date, "days": days},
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
                "alerts_created": int((kpi_row["alerts_created"] if kpi_row else 0) or 0),
                "alerts_triggered": int((kpi_row["alerts_triggered"] if kpi_row else 0) or 0),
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
            "popular_destinations": [
                {
                    "destination_iata": str(r["destination_iata"]),
                    "is_anywhere_bucket": int(r["is_anywhere_bucket"] or 0),
                    "search_count": int(r["search_count"] or 0),
                    "unique_visitors": int(r["unique_visitors"] or 0),
                    "share_of_searches_pct": float(r["share_of_searches_pct"] or 0.0),
                    "zero_bonus_rate_pct": float(r["zero_bonus_rate_pct"] or 0.0),
                }
                for r in dest_rows
            ],
        }

    def get_funnel(self, query_params: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """Run verified Metric 5 (ordered chronological + raw 5-step funnel & outbound target breakdown)."""
        start_date, end_date, days = self.parse_date_range(query_params)
        exclude_admin = self.parse_exclude_admin(query_params)

        with self.repository.connection() as conn:
            admin_ids = self._resolve_admin_user_ids(conn) if exclude_admin else []
            adm_sql, adm_params = self._build_admin_exclusion_sql(admin_ids)
            q_args: dict[str, Any] = {
                "start_date": start_date,
                "end_date": end_date,
                **adm_params,
            }

            row = conn.execute(
                f"""
                WITH funnel_events AS (
                    SELECT event_date, visitor_day_hash, event_type, created_at
                    FROM usage_events
                    WHERE event_date BETWEEN :start_date AND :end_date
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
                  AND event_date BETWEEN :start_date AND :end_date
                  {adm_sql}
                GROUP BY COALESCE(outbound_target, 'ELAL_BOOKING')
                ORDER BY click_count DESC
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

        return {
            "range": {"start_date": start_date, "end_date": end_date, "days": days},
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
        }

    def get_zero_results(self, query_params: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """Run verified Metric 4 (zero-result and zero-bonus-seat searches ranked for sync prioritization)."""
        start_date, end_date, days = self.parse_date_range(query_params)
        exclude_admin = self.parse_exclude_admin(query_params)
        raw_limit = str((query_params or {}).get("limit") or "25").strip()
        try:
            limit = max(1, min(100, int(raw_limit)))
        except ValueError as exc:
            raise AnalyticsError(422, "limit must be an integer between 1 and 100.") from exc

        with self.repository.connection() as conn:
            admin_ids = self._resolve_admin_user_ids(conn) if exclude_admin else []
            adm_sql_ue, adm_params = self._build_admin_exclusion_sql(admin_ids, table_alias="ue")
            q_args: dict[str, Any] = {
                "start_date": start_date,
                "end_date": end_date,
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
                      AND ue.event_date BETWEEN :start_date AND :end_date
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
            "range": {"start_date": start_date, "end_date": end_date, "days": days},
            "filters": {"exclude_admin": exclude_admin},
            "count": len(items),
            "items": items,
        }

    def export_csv(self, query_params: Optional[dict[str, str]] = None) -> tuple[str, str]:
        """Return `(filename, utf8_bom_csv_string)` with zero PII and formula-injection protection."""
        params = query_params or {}
        dataset = str(params.get("dataset") or "daily").strip().lower()
        if dataset not in ("daily", "zero_results", "funnel"):
            raise AnalyticsError(
                422,
                f"Invalid dataset {dataset!r}. Allowed: daily, zero_results, funnel.",
            )
        start_date, end_date, days = self.parse_date_range(params)
        buf = io.StringIO()
        writer = csv.writer(buf)

        if dataset == "daily":
            summary = self.get_summary(params)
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
        else:
            funnel = self.get_funnel(params)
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

        filename = f"breezyflights-analytics-{dataset}-{days}d.csv"
        return filename, "\ufeff" + buf.getvalue()

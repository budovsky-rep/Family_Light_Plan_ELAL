"""Vertex AI / AI Studio Executive Briefing Service for Admin Analytics Control Tower.

Pure Python standard library implementation (zero external dependencies) supporting:
- Zero Lock-in dual-provider architecture:
  1. Vertex AI (`AI_PROVIDER=vertex`, default on GCE with Metadata Server token &
     automatic `VERTEX_PROJECT_ID` discovery, `VERTEX_LOCATION=global`,
     `GEMINI_MODEL=gemini-3.8-flash`).
  2. Google AI Studio (`AI_PROVIDER=aistudio` with `GEMINI_API_KEY` via
     `x-goog-api-key` header — never in query string).
  3. Explicitly disabled mode (`AI_PROVIDER=disabled`) with transparent
     deterministic fallback.
- PII-free grounded payload assembly across 6 verified first-party datasets
  (`summary`, `funnel`, `zero_results`, `alerts`, `audience`, `deterministic_signals`
  + `demand_heatmap`), with recursive PII stripping and IP/email redaction.
- Strict Vertex AI `v1` OpenAPI 3.0 `responseSchema` structured output, server-side
  DOM jump-target allowlist sanitization, forbidden copy guard, and automatic
  merging of deterministic `critical` guardrails to the top of `items`.
- Per-`cache_key` Single-Flight locking, 10-second cooldown, 6-hour staleness TTL,
  SQLite caching inside existing `app_admin_settings` (`ai_briefing_cache:*`),
  and Graceful Fallback without ever overwriting a valid cached AI briefing.
"""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import ipaddress
import json
import logging
import math
import os
import re
import socket
import ssl
import threading
import time
from typing import Any, Callable, Optional
import urllib.error
import urllib.parse
import urllib.request

from backend.app.analytics_service import (
    AnalyticsError,
    AnalyticsService,
    build_analytics_briefing,
)
from backend.app.auth_service import redact_pii
from backend.app.demand_heatmap_service import DemandHeatmapService
from backend.app.storage_cache.repository import SQLiteRepository


logger = logging.getLogger(__name__)


GCE_METADATA_PROJECT_URL = (
    "http://metadata.google.internal/computeMetadata/v1/project/project-id"
)
GCE_METADATA_TOKEN_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
)

DEFAULT_VERTEX_LOCATION = "global"
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_TIMEOUT_SECONDS = 120.0
DEFAULT_THINKING_LEVEL = "HIGH"
_VALID_THINKING_LEVELS = frozenset({"MINIMAL", "LOW", "MEDIUM", "HIGH"})
DEFAULT_STALE_HOURS = 6.0
DEFAULT_COOLDOWN_SECONDS = 10.0
_MAX_BG_JOBS = 32
_BG_ERROR_TTL_SECONDS = 600.0

_METADATA_PROJECT_CACHE_TTL_SECONDS = 300.0
_METADATA_PROJECT_TIMEOUT_SECONDS = 0.75
_METADATA_TOKEN_TIMEOUT_SECONDS = 2.0
_MAX_KEY_LOCKS = 256
_MAX_AI_ITEMS = 6
_MAX_HOOK_HE_CHARS = 42

# Verified allowlist of Admin Control Tower tabs and DOM element IDs.
TARGET_ALLOWLIST: dict[str, tuple[str, ...]] = {
    "overview": (
        "atc-kpi-organic-visits",
        "atc-kpi-engaged-users",
        "atc-kpi-total-searches",
        "atc-kpi-guest-auth-split",
        "atc-kpi-elal-clicks",
        "atc-kpi-alerts-sent",
        "atc-kpi-zero-bonus",
        "atc-funnel-panel",
        "atc-daily-searches-panel",
        "atc-device-locale-panel",
        "atc-popular-holidays-panel",
        "atc-popular-destinations-panel",
        "atc-zero-results-panel",
    ),
    "alerts": (
        "atc-alerts-attribution-panel",
        "atc-alerts-smtp-panel",
        "atc-alerts-inventory-panel",
        "atc-alerts-tracked-dests-panel",
        "atc-alerts-tracked-holidays-panel",
    ),
    "audience": (
        "atc-kpi-users-total",
        "atc-kpi-users-new",
        "atc-kpi-users-active",
        "atc-kpi-users-optin",
        "atc-utm-campaigns-panel",
        "atc-referrers-panel",
        "atc-search-profile-panel",
        "atc-browsers-pwa-panel",
        "atc-system-health-panel",
        "atc-israel-time-panel",
    ),
    "mailing": (
        "atc-kpi-mail-optin",
        "atc-kpi-mail-unset",
        "atc-kpi-mail-optout",
        "atc-kpi-mail-quota",
        "atc-kpi-mail-onboarding",
        "atc-mailing-studio",
        "atc-mailing-onboarding-card",
        "atc-mailing-history-panel",
    ),
    "settings": (
        "atc-settings-sync-card",
        "atc-settings-features-card",
        "atc-settings-exclusion-card",
        "atc-settings-mailing-card",
        "atc-settings-danger-card",
    ),
}

_TARGET_ALLOWLIST_SETS: dict[str, frozenset[str]] = {
    tab: frozenset(ids) for tab, ids in TARGET_ALLOWLIST.items()
}

VALID_CAMPAIGN_TYPES: frozenset[str] = frozenset(
    {
        "tuesday_deal",
        "heatmap_hot_drop",
        "holiday_radar",
        "weekend_escape",
        "opt_in_invite",
    }
)
DEFAULT_CAMPAIGN_TYPE = "heatmap_hot_drop"

VALID_CATEGORIES: frozenset[str] = frozenset({"problem", "strength", "opportunity"})
VALID_SEVERITIES: frozenset[str] = frozenset(
    {"critical", "warning", "positive", "opportunity"}
)
_SEVERITY_RANK: dict[str, int] = {
    "critical": 0,
    "warning": 1,
    "positive": 2,
    "opportunity": 3,
}

_HEAT_TIER_RANK: dict[str, int] = {
    "HOT": 4,
    "HIGH": 3,
    "MODERATE": 2,
    "QUIET": 1,
    "INSUFFICIENT_DATA": 0,
}

_PII_FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {
        "email",
        "mail",
        "user_email",
        "notification_email",
        "recipient_email",
        "recipient_email_sha256",
        "ip",
        "ip_address",
        "client_ip",
        "remote_addr",
        "x_forwarded_for",
        "x-forwarded-for",
        "user_id",
        "visitor_day_hash",
        "session_id",
        "csrf_token",
        "access_token",
        "refresh_token",
        "id_token",
        "api_key",
        "phone",
        "tel",
        "password",
        "secret",
        "cookie",
        "cookies",
        "authorization",
    }
)

_IPV4_CANDIDATE_RE = re.compile(r"(?<![0-9])(?:\d{1,3}\.){3}\d{1,3}(?![0-9])")
_IPV6_CANDIDATE_RE = re.compile(
    r"(?<![0-9A-Fa-f:])[0-9A-Fa-f:]{2,45}(?![0-9A-Fa-f:])"
)
_PII_ENCODED_EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+\-]+(?:@|%40)[A-Za-z0-9.\-]+\.[A-Za-z]{2,63}",
    re.IGNORECASE,
)
_FREE_FOREVER_HE_RE = re.compile(r"חינם\s+לתמיד")
_FREE_FOREVER_EN_RE = re.compile(r"\bfree\s+forever\b", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)

# OpenAPI 3.0 subset strictly compatible with Vertex AI v1 (and AI Studio v1beta).
# Intentionally excludes additionalProperties, minLength, maxLength, and $schema.
BRIEFING_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "executive_headline_he": {"type": "STRING"},
        "executive_headline_en": {"type": "STRING"},
        "top_priority_action": {
            "type": "OBJECT",
            "nullable": True,
            "properties": {
                "title_he": {"type": "STRING"},
                "title_en": {"type": "STRING"},
                "action_he": {"type": "STRING"},
                "action_en": {"type": "STRING"},
                "target_tab": {"type": "STRING"},
                "target_element_id": {"type": "STRING"},
            },
            "required": [
                "title_he",
                "title_en",
                "action_he",
                "action_en",
                "target_tab",
                "target_element_id",
            ],
        },
        "items": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "id": {"type": "STRING"},
                    "category": {
                        "type": "STRING",
                        "enum": ["problem", "strength", "opportunity"],
                    },
                    "severity": {
                        "type": "STRING",
                        "enum": ["critical", "warning", "positive", "opportunity"],
                    },
                    "title_he": {"type": "STRING"},
                    "title_en": {"type": "STRING"},
                    "body_he": {"type": "STRING"},
                    "body_en": {"type": "STRING"},
                    "action_he": {"type": "STRING"},
                    "action_en": {"type": "STRING"},
                    "metric_badge": {"type": "STRING"},
                    "target_tab": {"type": "STRING"},
                    "target_element_id": {"type": "STRING"},
                },
                "required": [
                    "id",
                    "category",
                    "severity",
                    "title_he",
                    "title_en",
                    "body_he",
                    "body_en",
                    "action_he",
                    "action_en",
                    "metric_badge",
                    "target_tab",
                    "target_element_id",
                ],
            },
        },
        "campaign_idea": {
            "type": "OBJECT",
            "nullable": True,
            "properties": {
                "title_he": {"type": "STRING"},
                "title_en": {"type": "STRING"},
                "rationale_he": {"type": "STRING"},
                "rationale_en": {"type": "STRING"},
                "suggested_hook_he": {"type": "STRING"},
                "suggested_campaign_type": {
                    "type": "STRING",
                    "enum": [
                        "tuesday_deal",
                        "heatmap_hot_drop",
                        "holiday_radar",
                        "weekend_escape",
                        "opt_in_invite",
                    ],
                },
            },
            "required": [
                "title_he",
                "title_en",
                "rationale_he",
                "rationale_en",
                "suggested_hook_he",
                "suggested_campaign_type",
            ],
        },
    },
    "required": ["executive_headline_he", "executive_headline_en", "items"],
}


class _BriefingCallError(Exception):
    """Internal classified LLM failure mapped to a coded `fallback_reason`."""

    def __init__(self, reason_code: str, detail: str = "") -> None:
        self.reason_code = reason_code
        self.safe_detail = redact_pii(detail)
        super().__init__(f"{reason_code}: {self.safe_detail}")


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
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


def _format_iso_utc(dt: datetime) -> str:
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return aware.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_float_env(name: str, default: float, *, min_val: float = 0.1) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(str(raw).strip())
        if not math.isfinite(val) or val < min_val:
            return default
        return val
    except (ValueError, TypeError):
        return default


def _scrub_ip_addresses(text: str) -> str:
    if not text:
        return ""

    def _replace_v4(match: re.Match[str]) -> str:
        cand = match.group(0)
        try:
            ipaddress.IPv4Address(cand)
            return "[REDACTED_IP]"
        except ValueError:
            return cand

    def _is_valid_ipv6_token(token: str) -> bool:
        if token.count(":") < 2:
            return False
        # Skip simple HH:MM:SS timestamps (no :: and fewer than 3 colons)
        if "::" not in token and token.count(":") < 3:
            return False
        try:
            ipaddress.IPv6Address(token)
            return True
        except ValueError:
            return False

    def _replace_v6(match: re.Match[str]) -> str:
        cand = match.group(0)
        if _is_valid_ipv6_token(cand):
            return "[REDACTED_IP]"

        lead_prefix = ""
        trail_suffix = ""
        core = cand
        if core.startswith(":") and (not core.startswith("::") or core.startswith(":::")):
            lead_prefix = ":"
            core = core[1:]
        if core.endswith(":") and (not core.endswith("::") or core.endswith(":::")):
            trail_suffix = ":"
            core = core[:-1]

        if (lead_prefix or trail_suffix) and _is_valid_ipv6_token(core):
            return f"{lead_prefix}[REDACTED_IP]{trail_suffix}"

        # Handle hex-ending label prefixes like "id:2001:db8::1" where the last hex
        # chars of the label merged with the IPv6 token and exceeded 8 groups.
        if ":" in core:
            first_colon = core.find(":")
            prefix_seg = core[: first_colon + 1]
            tail_seg = core[first_colon + 1 :]
            if _is_valid_ipv6_token(tail_seg):
                return f"{lead_prefix}{prefix_seg}[REDACTED_IP]{trail_suffix}"

        return cand

    out = _IPV4_CANDIDATE_RE.sub(_replace_v4, text)
    out = _IPV6_CANDIDATE_RE.sub(_replace_v6, out)
    return out


def _scrub_string_pii(value: str) -> str:
    if not value:
        return ""
    scrubbed = redact_pii(value)
    scrubbed = _PII_ENCODED_EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
    scrubbed = _scrub_ip_addresses(scrubbed)
    return scrubbed


def _strip_pii_recursive(obj: Any) -> Any:
    """Recursively remove forbidden PII keys and scrub emails, tokens, and IP addresses."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            k_str = str(k)
            k_norm = k_str.strip().lower()
            if k_norm in _PII_FORBIDDEN_KEYS:
                continue
            cleaned[k_str] = _strip_pii_recursive(v)
        return cleaned
    if isinstance(obj, list):
        return [_strip_pii_recursive(item) for item in obj]
    if isinstance(obj, tuple):
        return [_strip_pii_recursive(item) for item in obj]
    if isinstance(obj, str):
        return _scrub_string_pii(obj)
    return obj


def _scrub_forbidden_copy(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    cleaned = text.strip()
    if not cleaned:
        return ""
    cleaned = _FREE_FOREVER_HE_RE.sub("ללא עלות בסיסית", cleaned)
    cleaned = _FREE_FOREVER_EN_RE.sub("free to start", cleaned)
    return cleaned


def _truncate_hook_he(text: str, max_len: int = _MAX_HOOK_HE_CHARS) -> str:
    cleaned = " ".join(_scrub_forbidden_copy(text).split())
    if len(cleaned) <= max_len:
        return cleaned
    clipped = cleaned[:max_len].rstrip()
    if " " in clipped:
        word_safe = clipped.rsplit(" ", 1)[0].rstrip(" ,.;:-–—")
        if len(word_safe) >= max(12, max_len // 2):
            return word_safe
    return clipped.rstrip(" ,.;:-–—")


def sanitize_jump_target(target_tab: Any, target_element_id: Any) -> tuple[str, str]:
    """Enforce `TARGET_ALLOWLIST` strictly; clear hallucinated tabs or DOM IDs."""
    tab = str(target_tab or "").strip().lower()
    if tab not in _TARGET_ALLOWLIST_SETS:
        return "", ""
    elem = str(target_element_id or "").strip()
    if elem not in _TARGET_ALLOWLIST_SETS[tab]:
        return tab, ""
    return tab, elem


def _default_metadata_fetch(url: str, timeout: float) -> tuple[int, str]:
    req = urllib.request.Request(
        url,
        headers={"Metadata-Flavor": "Google"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            body = resp.read(65536).decode("utf-8", errors="replace")
            return status, body
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(4096).decode("utf-8", errors="replace")
        except Exception:
            pass
        return int(exc.code), body


def _default_http_post(
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
) -> tuple[int, str]:
    req = urllib.request.Request(
        url,
        data=body,
        headers=headers,
        method="POST",
    )
    ssl_ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            raw = resp.read(524288).decode("utf-8", errors="replace")
            return status, raw
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read(16384).decode("utf-8", errors="replace")
        except Exception:
            pass
        return int(exc.code), err_body


def _is_timeout_exception(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return True
        if isinstance(reason, str) and "timed out" in reason.lower():
            return True
    msg = str(exc).lower()
    return "timed out" in msg or "timeout" in msg


def _build_system_instruction() -> str:
    allowlist_json = json.dumps(
        {tab: list(ids) for tab, ids in TARGET_ALLOWLIST.items()},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return (
        "You are the Product & Growth Executive Analyst for bonusflights.co.il "
        "(an Israeli El Al / Sun d'Or Matmid bonus-seat discovery and alert platform). "
        "Your job is to produce a crisp, executive-grade bilingual briefing (sharp Hebrew + matching English) "
        "strictly grounded in the provided JSON metrics.\n"
        "STRICT RULES:\n"
        "1. NEVER invent, estimate, or extrapolate any number, percentage, destination, or trend not present in the input JSON.\n"
        "2. Write crisp, action-oriented Israeli executive Hebrew (no fluff, no apologies, no filler). Keep titles <= 60 chars.\n"
        "3. Freemium policy: NEVER use the phrase 'חינם לתמיד' or 'free forever'.\n"
        "4. Return 3 to 6 ranked items in `items` (or fewer if `has_sufficient_data` is false). "
        "Prioritize critical operational issues first, then high-impact conversion bottlenecks, strengths, and concrete opportunities.\n"
        "5. `target_tab` and `target_element_id` MUST come strictly from this verified allowlist (or be empty strings if none applies): "
        f"{allowlist_json}\n"
        "6. Set `campaign_idea` to null if there is no clear data-backed campaign/newsletter opportunity. "
        "When present, `suggested_hook_he` MUST be <= 42 characters in Hebrew and `suggested_campaign_type` MUST be one of: "
        "tuesday_deal, heatmap_hot_drop, holiday_radar, weekend_escape, opt_in_invite.\n"
        "7. Set `top_priority_action` to null only if there is zero actionable data.\n"
        "PRODUCT UX REALITY (CRITICAL — DO NOT MISINTERPRET FUNNEL METRICS):\n"
        "- Search result cards render FULLY OPEN upfront (dates, flight times, points, taxes, leave days, and live bonus seats are already visible on the results list). There is NO \"expand/open card\" step.\n"
        "- Funnel step 3 (`open_proposal`, labeled \"Proposal Action\" in English) fires ONLY on explicit advanced intent actions (`booking_modal`, `booking_guide`, `direct_book`, `favorite`, `share_modal`, `oneway_alert`). A 12%+ rate in `funnel.handoff_conversion.search_with_bonus_to_action_pct` is healthy — NEVER flag 12–25% as a severe card-opening drop-off.\n"
        "- To diagnose booking-modal friction, use `funnel.handoff_conversion.booking_handoff_to_elal_pct` (booking intent -> actual EL AL booking click). IMPORTANT: `GOOGLE_FLIGHTS` is the Google Flights -> EL AL booking bridge used for standard EL AL bonus bookings (NOT a separate cash price comparison escape); ALL `outbound_booking_click` events (Google Flights bridge + direct EL AL + RBD verify) count as EL AL booking clicks across KPIs, funnel Step 5, `booking_handoff_to_elal_pct`, and UTM attribution. Note also `funnel.handoff_conversion.direct_elal_without_search_visitors` for users clicking EL AL directly from Bonus Hunter or Favorites without manual search.\n"
        "- For zero-bonus searchers (`funnel.search_quality.searchers_only_zero_bonus`), creating a Bonus Hunter alert (`alert_created` / `zero_bonus_rescued_to_alert` / `zero_bonus_rescue_pct`) is the desired success conversion — NEVER treat zero-bonus searchers without `open_proposal` as results-screen failures.\n"
        "- EL AL has NO per-flight bonus deep-link; Bonus Hunter alert emails intentionally link to `/?view=hunter` (where live matched flights and the booking guide live). NEVER recommend deep-linking Bonus Hunter emails straight to a specific EL AL flight page — instead recommend sharper email subjects, clearer `/?view=hunter` landing CTAs, or lower booking-modal friction."
    )


class AIBriefingService:
    """Grounded, provider-agnostic AI executive briefing engine with SQLite caching."""

    def __init__(
        self,
        repository: SQLiteRepository,
        analytics_service: AnalyticsService,
        demand_heatmap_service: Optional[DemandHeatmapService] = None,
        *,
        http_request_fn: Optional[
            Callable[[str, dict[str, str], bytes, float], tuple[int, str]]
        ] = None,
        metadata_fetch_fn: Optional[Callable[[str, float], tuple[int, str]]] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
        monotonic_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self.repository = repository
        self.analytics_service = analytics_service
        self.demand_heatmap_service = demand_heatmap_service
        self._http_request_fn = http_request_fn or _default_http_post
        self._metadata_fetch_fn = metadata_fetch_fn or _default_metadata_fetch
        self._now_fn = now_fn or (lambda: datetime.now(UTC).replace(microsecond=0))
        self._monotonic_fn = monotonic_fn or time.monotonic

        self._metadata_lock = threading.Lock()
        self._cached_project_id: Optional[str] = None
        self._cached_project_expires_mono: float = 0.0
        self._cached_access_token: Optional[str] = None
        self._cached_token_expires_mono: float = 0.0

        self._key_locks_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        self._bg_jobs_lock = threading.Lock()
        self._bg_jobs: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Time, Locking & Provider Configuration
    # ------------------------------------------------------------------
    def _utc_now(self) -> datetime:
        dt = self._now_fn()
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)

    def _get_cache_key_lock(self, cache_key: str) -> threading.Lock:
        with self._key_locks_guard:
            lock = self._key_locks.get(cache_key)
            if lock is None:
                if len(self._key_locks) >= _MAX_KEY_LOCKS:
                    unlocked = [
                        k for k, lk in self._key_locks.items() if not lk.locked()
                    ]
                    for k in unlocked[: max(1, len(self._key_locks) // 2)]:
                        self._key_locks.pop(k, None)
                lock = threading.Lock()
                self._key_locks[cache_key] = lock
            return lock

    def _discover_gce_project_id(self) -> str:
        now_mono = float(self._monotonic_fn())
        with self._metadata_lock:
            if now_mono < self._cached_project_expires_mono:
                return self._cached_project_id or ""

        discovered = ""
        try:
            status, body = self._metadata_fetch_fn(
                GCE_METADATA_PROJECT_URL,
                _METADATA_PROJECT_TIMEOUT_SECONDS,
            )
            if status == 200:
                cand = str(body or "").strip()
                if cand and "\n" not in cand and len(cand) <= 128:
                    discovered = cand
        except Exception:
            discovered = ""

        with self._metadata_lock:
            self._cached_project_id = discovered or None
            self._cached_project_expires_mono = (
                float(self._monotonic_fn()) + _METADATA_PROJECT_CACHE_TTL_SECONDS
            )
        return discovered

    def _get_gce_access_token(self) -> str:
        now_mono = float(self._monotonic_fn())
        with self._metadata_lock:
            if (
                self._cached_access_token
                and now_mono < self._cached_token_expires_mono
            ):
                return self._cached_access_token

        try:
            status, body = self._metadata_fetch_fn(
                GCE_METADATA_TOKEN_URL,
                _METADATA_TOKEN_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            if _is_timeout_exception(exc):
                raise _BriefingCallError(
                    "auth_error", "Metadata token request timed out."
                ) from exc
            raise _BriefingCallError(
                "auth_error", "Failed to reach GCE Metadata server for access token."
            ) from exc

        if status != 200:
            raise _BriefingCallError(
                "auth_error",
                f"GCE Metadata token endpoint returned HTTP {status}.",
            )
        try:
            parsed = json.loads(body)
        except (ValueError, TypeError) as exc:
            raise _BriefingCallError(
                "auth_error", "Invalid JSON from GCE Metadata token endpoint."
            ) from exc

        token = str((parsed or {}).get("access_token") or "").strip()
        if not token:
            raise _BriefingCallError(
                "auth_error", "GCE Metadata token response missing access_token."
            )
        raw_exp = (parsed or {}).get("expires_in", 300)
        try:
            expires_in = float(raw_exp)
            if not math.isfinite(expires_in) or expires_in <= 0:
                expires_in = 300.0
        except (ValueError, TypeError):
            expires_in = 300.0

        ttl = max(30.0, expires_in - 60.0)
        with self._metadata_lock:
            self._cached_access_token = token
            self._cached_token_expires_mono = float(self._monotonic_fn()) + ttl
        return token

    def resolve_provider_config(self) -> dict[str, Any]:
        """Resolve active AI provider configuration dynamically from environment & GCE Metadata."""
        raw_provider = str(os.getenv("AI_PROVIDER") or "").strip().lower()
        location = (
            str(os.getenv("VERTEX_LOCATION") or DEFAULT_VERTEX_LOCATION).strip()
            or DEFAULT_VERTEX_LOCATION
        )
        model = (
            str(os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
            or DEFAULT_GEMINI_MODEL
        )
        env_project_id = str(os.getenv("VERTEX_PROJECT_ID") or "").strip()
        api_key = str(os.getenv("GEMINI_API_KEY") or "").strip()
        timeout_seconds = _safe_float_env(
            "AI_BRIEFING_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS, min_val=1.0
        )
        stale_hours = _safe_float_env(
            "AI_BRIEFING_STALE_HOURS", DEFAULT_STALE_HOURS, min_val=0.01
        )
        cooldown_seconds = _safe_float_env(
            "AI_BRIEFING_COOLDOWN_SECONDS", DEFAULT_COOLDOWN_SECONDS, min_val=0.0
        )

        if raw_provider == "disabled":
            return {
                "provider": "disabled",
                "ai_configured": False,
                "project_id": "",
                "location": location,
                "model": model,
                "api_key": "",
                "timeout_seconds": timeout_seconds,
                "stale_hours": stale_hours,
                "cooldown_seconds": cooldown_seconds,
            }

        if raw_provider == "vertex":
            project_id = env_project_id or self._discover_gce_project_id()
            return {
                "provider": "vertex",
                "ai_configured": bool(project_id),
                "project_id": project_id,
                "location": location,
                "model": model,
                "api_key": "",
                "timeout_seconds": timeout_seconds,
                "stale_hours": stale_hours,
                "cooldown_seconds": cooldown_seconds,
            }

        if raw_provider == "aistudio":
            return {
                "provider": "aistudio",
                "ai_configured": bool(api_key),
                "project_id": "",
                "location": location,
                "model": model,
                "api_key": api_key,
                "timeout_seconds": timeout_seconds,
                "stale_hours": stale_hours,
                "cooldown_seconds": cooldown_seconds,
            }

        if raw_provider == "":
            project_id = env_project_id or self._discover_gce_project_id()
            if project_id:
                return {
                    "provider": "vertex",
                    "ai_configured": True,
                    "project_id": project_id,
                    "location": location,
                    "model": model,
                    "api_key": "",
                    "timeout_seconds": timeout_seconds,
                    "stale_hours": stale_hours,
                    "cooldown_seconds": cooldown_seconds,
                }
            if api_key:
                return {
                    "provider": "aistudio",
                    "ai_configured": True,
                    "project_id": "",
                    "location": location,
                    "model": model,
                    "api_key": api_key,
                    "timeout_seconds": timeout_seconds,
                    "stale_hours": stale_hours,
                    "cooldown_seconds": cooldown_seconds,
                }

        return {
            "provider": "disabled",
            "ai_configured": False,
            "project_id": "",
            "location": location,
            "model": model,
            "api_key": "",
            "timeout_seconds": timeout_seconds,
            "stale_hours": stale_hours,
            "cooldown_seconds": cooldown_seconds,
        }

    # ------------------------------------------------------------------
    # Query Parameter Normalization & Cache Key Computation
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_query_params(
        query_params: Optional[dict[str, Any]],
    ) -> dict[str, str]:
        params: dict[str, str] = {}
        if not query_params:
            return params

        for str_key in ("range", "start_date", "end_date"):
            if str_key in query_params and query_params[str_key] is not None:
                val = query_params[str_key]
                if not isinstance(val, str):
                    raise AnalyticsError(
                        422,
                        f"'{str_key}' must be a string.",
                        error_code="invalid_briefing_params",
                    )
                cleaned = val.strip()
                if cleaned:
                    params[str_key] = cleaned

        for adm_key in ("exclude_admin", "exclude_admins"):
            if adm_key in query_params and query_params[adm_key] is not None:
                val = query_params[adm_key]
                if isinstance(val, bool):
                    params[adm_key] = "1" if val else "0"
                elif isinstance(val, int) and val in (0, 1):
                    params[adm_key] = str(val)
                elif isinstance(val, str):
                    cleaned = val.strip()
                    if cleaned:
                        params[adm_key] = cleaned
                else:
                    raise AnalyticsError(
                        422,
                        "exclude_admin must be a boolean, 0/1, or string flag.",
                        error_code="invalid_exclude_admin",
                    )

        return params

    def _resolve_scope(
        self, query_params: Optional[dict[str, Any]]
    ) -> tuple[dict[str, str], dict[str, Any], bool, str]:
        norm_params = self._normalize_query_params(query_params)
        exclude_admin = self.analytics_service._resolve_exclude_admin(norm_params)
        self.analytics_service.parse_date_range(norm_params)
        with self.repository.connection() as conn:
            spec = self.analytics_service._resolve_date_range(conn, norm_params)
        range_dict = spec.to_dict()
        adm_flag = 1 if exclude_admin else 0
        if spec.key == "custom":
            cache_key = (
                f"{self.repository.AI_BRIEFING_CACHE_PREFIX}"
                f"custom:{spec.start_date}:{spec.end_date}:{adm_flag}"
            )
        else:
            cache_key = (
                f"{self.repository.AI_BRIEFING_CACHE_PREFIX}"
                f"{spec.key}:{adm_flag}"
            )
        return norm_params, range_dict, exclude_admin, cache_key

    # ------------------------------------------------------------------
    # PII-Free Grounding Context Collection (6 Datasets)
    # ------------------------------------------------------------------
    def _collect_demand_heatmap_summary(self) -> dict[str, Any]:
        if self.demand_heatmap_service is None:
            return {
                "enabled": False,
                "live_seats_share_pct": 0.0,
                "top_cells": [],
            }

        enabled = False
        total_cells = 0
        live_seat_cells = 0
        candidates: list[tuple[tuple[int, int, int, str, str], dict[str, Any]]] = []

        for mode in ("months", "holidays"):
            try:
                hm = self.demand_heatmap_service.get_public_heatmap(
                    mode=mode,
                    only_available=False,
                )
            except Exception:
                continue

            if not isinstance(hm, dict) or not hm.get("enabled"):
                continue
            enabled = True
            col_labels: dict[str, str] = {}
            for col in hm.get("columns") or []:
                if isinstance(col, dict):
                    c_key = str(col.get("key") or "").strip()
                    if c_key:
                        col_labels[c_key] = str(col.get("label_he") or c_key).strip()

            for row in hm.get("rows") or []:
                if not isinstance(row, dict):
                    continue
                dest_iata = str(row.get("destination_iata") or "").strip().upper()
                city_he = str(row.get("city_he") or dest_iata).strip()
                city_en = str(row.get("city_en") or dest_iata).strip()
                cells = row.get("cells")
                if not dest_iata or not isinstance(cells, dict):
                    continue

                for period_key, cell in cells.items():
                    if not isinstance(cell, dict):
                        continue
                    total_cells += 1
                    has_live = bool(cell.get("has_live_seats"))
                    if has_live:
                        live_seat_cells += 1
                    tier = str(cell.get("heat_tier") or "INSUFFICIENT_DATA").strip().upper()
                    score = int(cell.get("heat_score") or 0)
                    avail_bucket = str(cell.get("available_days_bucket") or "NONE").strip().upper()
                    top_sigs = [
                        str(s).strip()
                        for s in (cell.get("top_signals") or [])
                        if str(s).strip()
                    ][:4]

                    if not has_live and tier == "INSUFFICIENT_DATA" and score <= 0:
                        continue

                    tier_rank = _HEAT_TIER_RANK.get(tier, 0)
                    sort_key = (
                        -(1 if has_live else 0),
                        -tier_rank,
                        -score,
                        dest_iata,
                        str(period_key),
                    )
                    candidates.append(
                        (
                            sort_key,
                            {
                                "destination_iata": dest_iata,
                                "city_he": city_he,
                                "city_en": city_en,
                                "mode": mode,
                                "period_key": str(period_key),
                                "period_label_he": col_labels.get(
                                    str(period_key), str(period_key)
                                ),
                                "heat_tier": tier,
                                "heat_score": score,
                                "has_live_seats": has_live,
                                "available_days_bucket": avail_bucket,
                                "top_signals": top_sigs,
                            },
                        )
                    )

        candidates.sort(key=lambda pair: pair[0])
        top_cells = [item for _, item in candidates[:8]]
        live_share = (
            round(100.0 * live_seat_cells / total_cells, 1) if total_cells > 0 else 0.0
        )
        return {
            "enabled": enabled,
            "live_seats_share_pct": live_share,
            "top_cells": top_cells,
        }

    def _collect_grounded_context(
        self, query_params: Optional[dict[str, Any]] = None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        norm_params = self._normalize_query_params(query_params)
        self.analytics_service._resolve_exclude_admin(norm_params)
        self.analytics_service.parse_date_range(norm_params)

        summary = self.analytics_service.get_summary(norm_params)
        funnel = self.analytics_service.get_funnel(norm_params)
        zero_results = self.analytics_service.get_zero_results(
            {**norm_params, "limit": "15"}
        )
        alerts = self.analytics_service.get_alerts_analytics(norm_params)
        audience = self.analytics_service.get_audience_analytics(norm_params)

        summary = summary if isinstance(summary, dict) else {}
        funnel = funnel if isinstance(funnel, dict) else {}
        zero_results = zero_results if isinstance(zero_results, dict) else {}
        alerts = alerts if isinstance(alerts, dict) else {}
        audience = audience if isinstance(audience, dict) else {}

        deterministic_briefing = build_analytics_briefing(
            summary, funnel, zero_results, alerts, audience
        )
        deterministic_briefing = (
            deterministic_briefing if isinstance(deterministic_briefing, dict) else {}
        )
        demand_heatmap = self._collect_demand_heatmap_summary()

        # Trim & extract clean aggregates from each of the 6 datasets
        daily_rows = list(summary.get("daily_searches") or [])[-14:]
        zr_items = [
            {
                "destination_iata": row.get("destination_iata"),
                "holiday_code": row.get("holiday_code"),
                "travel_month": row.get("travel_month"),
                "avg_seated_pax": row.get("avg_seated_pax"),
                "zero_searches_count": row.get("zero_searches_count"),
                "strict_zero_results_count": row.get("strict_zero_results_count"),
                "zero_bonus_seats_count": row.get("zero_bonus_seats_count"),
                "affected_visitors": row.get("affected_visitors"),
            }
            for row in (zero_results.get("items") or [])[:15]
            if isinstance(row, dict)
        ]

        ref_split = (
            audience.get("referrer_split")
            if isinstance(audience.get("referrer_split"), dict)
            else {}
        )
        utm_camp = (
            audience.get("utm_campaigns")
            if isinstance(audience.get("utm_campaigns"), dict)
            else {}
        )
        browser_split = (
            audience.get("browser_split")
            if isinstance(audience.get("browser_split"), dict)
            else {}
        )
        israel_time = (
            audience.get("activity_israel_time")
            if isinstance(audience.get("activity_israel_time"), dict)
            else {}
        )
        by_hour = [
            h
            for h in (israel_time.get("by_hour") or [])
            if isinstance(h, dict) and int(h.get("searches") or 0) > 0
        ]
        by_hour.sort(
            key=lambda h: (-int(h.get("searches") or 0), int(h.get("hour") or 0))
        )

        det_items_compact = [
            {
                "id": it.get("id"),
                "rule": it.get("rule"),
                "category": it.get("category"),
                "severity": it.get("severity"),
                "title_he": it.get("title_he"),
                "body_he": it.get("body_he"),
                "metric_badge": it.get("metric_badge"),
                "target_tab": it.get("target_tab"),
                "target_element_id": it.get("target_element_id"),
            }
            for it in (deterministic_briefing.get("items") or [])
            if isinstance(it, dict)
        ]

        raw_payload: dict[str, Any] = {
            "range": summary.get("range") or {},
            "filters": summary.get("filters") or {},
            "summary": {
                "kpis": summary.get("kpis") or {},
                "daily_searches": daily_rows,
                "device_split": summary.get("device_split") or [],
                "locale_split": summary.get("locale_split") or [],
                "popular_holidays": list(summary.get("popular_holidays") or [])[:10],
                "popular_destinations": list(summary.get("popular_destinations") or [])[:12],
            },
            "funnel": {
                "overall_conversion_pct": funnel.get("overall_conversion_pct", 0.0),
                "ordered_steps": funnel.get("ordered_steps") or [],
                "outbound_targets": funnel.get("outbound_targets") or [],
                "outbound_by_source": funnel.get("outbound_by_source") or [],
                "search_quality": (
                    funnel.get("search_quality")
                    if isinstance(funnel.get("search_quality"), dict)
                    else {}
                ),
                "intent_breakdown": (
                    funnel.get("intent_breakdown")
                    if isinstance(funnel.get("intent_breakdown"), dict)
                    else {}
                ),
                "handoff_conversion": (
                    funnel.get("handoff_conversion")
                    if isinstance(funnel.get("handoff_conversion"), dict)
                    else {}
                ),
            },
            "zero_results": {
                "count": len(zr_items),
                "items": zr_items,
            },
            "alerts": {
                "deliveries_in_range": alerts.get("deliveries_in_range") or {},
                "alerts_inventory": alerts.get("alerts_inventory") or {},
                "attribution_funnel": alerts.get("attribution_funnel") or {},
                "top_tracked_destinations": list(
                    alerts.get("top_tracked_destinations") or []
                )[:8],
                "top_tracked_holidays": list(alerts.get("top_tracked_holidays") or [])[:8],
            },
            "audience": {
                "users": audience.get("users") or {},
                "referrer_split": {
                    "tracked_visits": ref_split.get("tracked_visits", 0),
                    "items": list(ref_split.get("items") or [])[:8],
                },
                "utm_campaigns": {
                    "tracked_utm_visits": utm_camp.get("tracked_utm_visits", 0),
                    "unique_utm_visitors": utm_camp.get("unique_utm_visitors", 0),
                    "utm_share_pct": utm_camp.get("utm_share_pct", 0.0),
                    "items": list(utm_camp.get("items") or [])[:10],
                },
                "browser_split": {
                    "tracked_visits": browser_split.get("tracked_visits", 0),
                    "items": list(browser_split.get("items") or [])[:6],
                },
                "pwa_split": audience.get("pwa_split") or {},
                "search_profile": audience.get("search_profile") or {},
                "activity_israel_time": {
                    "timezone": israel_time.get("timezone", "Asia/Jerusalem"),
                    "by_weekday": israel_time.get("by_weekday") or [],
                    "peak_hours": by_hour[:5],
                    "tuesday_comparison": israel_time.get("tuesday_comparison") or {},
                },
                "system_health": audience.get("system_health") or {},
            },
            "deterministic_signals": {
                "has_sufficient_data": bool(
                    deterministic_briefing.get("has_sufficient_data", False)
                ),
                "sample_stats": deterministic_briefing.get("sample_stats") or {},
                "counts": deterministic_briefing.get("counts") or {},
                "items": det_items_compact,
            },
            "demand_heatmap": demand_heatmap,
        }

        sanitized = _strip_pii_recursive(raw_payload)
        canonical_json = json.dumps(
            sanitized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        sanitized["data_fingerprint"] = hashlib.sha256(
            canonical_json.encode("utf-8")
        ).hexdigest()[:16]
        return sanitized, deterministic_briefing

    def build_grounded_briefing_payload(
        self, query_params: Optional[dict[str, Any]] = None
    ) -> dict[str, Any]:
        """Collect and sanitize all 6 PII-free first-party datasets for LLM grounding."""
        grounded, _ = self._collect_grounded_context(query_params)
        return grounded

    # ------------------------------------------------------------------
    # LLM Request Construction & Invocation (Vertex AI / AI Studio)
    # ------------------------------------------------------------------
    def _build_provider_endpoint(
        self, cfg: dict[str, Any]
    ) -> tuple[str, dict[str, str]]:
        provider = cfg["provider"]
        model_q = urllib.parse.quote(str(cfg["model"]), safe="-._")

        if provider == "vertex":
            project_q = urllib.parse.quote(str(cfg["project_id"]), safe="-._")
            location_raw = str(cfg["location"] or DEFAULT_VERTEX_LOCATION).strip()
            location_q = urllib.parse.quote(location_raw, safe="-._")
            if location_raw.lower() == "global":
                url = (
                    f"https://aiplatform.googleapis.com/v1/projects/{project_q}"
                    f"/locations/global/publishers/google/models/{model_q}:generateContent"
                )
            else:
                url = (
                    f"https://{location_q}-aiplatform.googleapis.com/v1/projects/{project_q}"
                    f"/locations/{location_q}/publishers/google/models/{model_q}:generateContent"
                )
            access_token = self._get_gce_access_token()
            headers = {
                "Content-Type": "application/json; charset=utf-8",
                "Accept": "application/json",
                "Authorization": f"Bearer {access_token}",
            }
            return url, headers

        if provider == "aistudio":
            api_key = str(cfg.get("api_key") or "").strip()
            if not api_key:
                raise _BriefingCallError(
                    "ai_not_configured", "GEMINI_API_KEY is not configured."
                )
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model_q}:generateContent"
            )
            headers = {
                "Content-Type": "application/json; charset=utf-8",
                "Accept": "application/json",
                "x-goog-api-key": api_key,
            }
            return url, headers

        raise _BriefingCallError(
            "ai_not_configured", f"AI provider '{provider}' is not active."
        )

    @staticmethod
    def _build_llm_request_body(
        grounded_payload: dict[str, Any],
        *,
        model: str = DEFAULT_GEMINI_MODEL,
    ) -> bytes:
        prompt_text = (
            "Analyze the following verified, PII-free analytics snapshot for bonusflights.co.il "
            "and produce the executive briefing JSON matching the required response schema.\n\n"
            + json.dumps(grounded_payload, ensure_ascii=False, separators=(",", ":"))
        )
        model_l = str(model or "").strip().lower()
        is_gemini_3_or_4 = model_l.startswith(("gemini-3", "gemini-4"))
        gen_cfg: dict[str, Any] = {
            # Gemini 3/4 reasoning models work best at temperature=1.0; lower values can
            # trigger reasoning loops and burn output budget.
            "temperature": 1.0 if is_gemini_3_or_4 else 0.2,
            # Thinking tokens count toward maxOutputTokens on Gemini 3.x; 32768 gives
            # full headroom for HIGH thinking + complete bilingual JSON without MAX_TOKENS truncation.
            "maxOutputTokens": 32768 if is_gemini_3_or_4 else 8192,
            "responseMimeType": "application/json",
            "responseSchema": BRIEFING_RESPONSE_SCHEMA,
        }
        raw_think = str(os.getenv("AI_BRIEFING_THINKING_LEVEL") or DEFAULT_THINKING_LEVEL).strip().upper()
        if raw_think in _VALID_THINKING_LEVELS and is_gemini_3_or_4:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": raw_think}

        body_obj: dict[str, Any] = {
            "systemInstruction": {
                "parts": [{"text": _build_system_instruction()}],
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": prompt_text}],
                }
            ],
            "generationConfig": gen_cfg,
        }
        return json.dumps(body_obj, ensure_ascii=False).encode("utf-8")

    def _call_llm(
        self,
        cfg: dict[str, Any],
        grounded_payload: dict[str, Any],
    ) -> dict[str, Any]:
        if not cfg.get("ai_configured"):
            raise _BriefingCallError(
                "ai_not_configured", "AI provider is not configured."
            )

        url, headers = self._build_provider_endpoint(cfg)
        model_name = str(cfg.get("model") or DEFAULT_GEMINI_MODEL)
        body_bytes = self._build_llm_request_body(grounded_payload, model=model_name)
        timeout = float(cfg.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)

        try:
            status_code, resp_text = self._http_request_fn(
                url, headers, body_bytes, timeout
            )
        except _BriefingCallError:
            raise
        except Exception as exc:
            if _is_timeout_exception(exc):
                raise _BriefingCallError(
                    "timeout", "LLM request timed out."
                ) from exc
            raise _BriefingCallError(
                "provider_http_error",
                f"LLM HTTP transport failed: {redact_pii(str(exc))}",
            ) from exc

        if status_code in (401, 403):
            # Clear cached token on auth rejection so subsequent calls refresh cleanly.
            with self._metadata_lock:
                self._cached_access_token = None
                self._cached_token_expires_mono = 0.0
            raise _BriefingCallError(
                "auth_error",
                f"LLM provider rejected credentials (HTTP {status_code}).",
            )
        if status_code == 408 or status_code == 504:
            raise _BriefingCallError(
                "timeout", f"LLM provider timed out (HTTP {status_code})."
            )
        if status_code < 200 or status_code >= 300:
            raise _BriefingCallError(
                "provider_http_error",
                f"LLM provider returned HTTP {status_code}.",
            )

        try:
            outer = json.loads(resp_text)
        except (ValueError, TypeError) as exc:
            raise _BriefingCallError(
                "invalid_response", "LLM provider returned non-JSON body."
            ) from exc

        if not isinstance(outer, dict):
            raise _BriefingCallError(
                "invalid_response", "LLM response root is not a JSON object."
            )

        candidates = outer.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise _BriefingCallError(
                "invalid_response", "LLM response missing candidates."
            )

        first = candidates[0] if isinstance(candidates[0], dict) else {}
        finish_reason = str(first.get("finishReason") or "").strip()
        usage_meta = outer.get("usageMetadata") if isinstance(outer.get("usageMetadata"), dict) else {}
        usage_summary = (
            f"finishReason={finish_reason or 'unknown'} "
            f"promptTok={usage_meta.get('promptTokenCount')} "
            f"thoughtTok={usage_meta.get('thoughtsTokenCount')} "
            f"candTok={usage_meta.get('candidatesTokenCount')} "
            f"totalTok={usage_meta.get('totalTokenCount')}"
        )
        content = first.get("content") if isinstance(first.get("content"), dict) else {}
        parts = content.get("parts") if isinstance(content.get("parts"), list) else []
        text_chunks = [
            str(p.get("text"))
            for p in parts
            if isinstance(p, dict)
            and isinstance(p.get("text"), str)
            and not bool(p.get("thought"))
        ]
        raw_json_text = "".join(text_chunks).strip()
        if not raw_json_text:
            raise _BriefingCallError(
                "invalid_response",
                f"LLM candidate returned empty text ({usage_summary}, parts={len(parts)}).",
            )

        fence_match = _CODE_FENCE_RE.match(raw_json_text)
        if fence_match:
            raw_json_text = fence_match.group(1).strip()

        parsed: Any = None
        try:
            parsed = json.loads(raw_json_text)
        except (ValueError, TypeError) as exc:
            # Last-resort extraction if JSON object was wrapped with stray text
            first_brace = raw_json_text.find("{")
            last_brace = raw_json_text.rfind("}")
            if first_brace >= 0 and last_brace > first_brace:
                try:
                    parsed = json.loads(raw_json_text[first_brace : last_brace + 1])
                except (ValueError, TypeError):
                    parsed = None
            if parsed is None:
                raise _BriefingCallError(
                    "invalid_response",
                    f"LLM text payload is not valid JSON ({usage_summary}, len={len(raw_json_text)}).",
                ) from exc

        if not isinstance(parsed, dict):
            raise _BriefingCallError(
                "invalid_response", "LLM JSON payload must be an object."
            )
        return parsed

    # ------------------------------------------------------------------
    # Response Sanitization, Critical Guardrail Merge & Fallback
    # ------------------------------------------------------------------
    @staticmethod
    def _sanitize_top_priority_action(raw: Any) -> Optional[dict[str, str]]:
        if not isinstance(raw, dict):
            return None
        title_he = _scrub_forbidden_copy(raw.get("title_he"))
        title_en = _scrub_forbidden_copy(raw.get("title_en"))
        action_he = _scrub_forbidden_copy(raw.get("action_he"))
        action_en = _scrub_forbidden_copy(raw.get("action_en"))
        if not (title_he or title_en or action_he or action_en):
            return None
        tab, elem = sanitize_jump_target(
            raw.get("target_tab"), raw.get("target_element_id")
        )
        return {
            "title_he": title_he or title_en,
            "title_en": title_en or title_he,
            "action_he": action_he or action_en,
            "action_en": action_en or action_he,
            "target_tab": tab,
            "target_element_id": elem,
        }

    @staticmethod
    def _sanitize_campaign_idea(raw: Any) -> Optional[dict[str, str]]:
        if not isinstance(raw, dict):
            return None
        title_he = _scrub_forbidden_copy(raw.get("title_he"))
        title_en = _scrub_forbidden_copy(raw.get("title_en"))
        rationale_he = _scrub_forbidden_copy(raw.get("rationale_he"))
        rationale_en = _scrub_forbidden_copy(raw.get("rationale_en"))
        raw_hook = raw.get("suggested_hook_he")
        hook_he = _truncate_hook_he(raw_hook) if isinstance(raw_hook, str) else ""
        if not (title_he or title_en or rationale_he or rationale_en or hook_he):
            return None
        raw_type_val = raw.get("suggested_campaign_type")
        raw_type = (
            raw_type_val.strip().lower() if isinstance(raw_type_val, str) else ""
        )
        campaign_type = (
            raw_type if raw_type in VALID_CAMPAIGN_TYPES else DEFAULT_CAMPAIGN_TYPE
        )
        return {
            "title_he": title_he or title_en,
            "title_en": title_en or title_he,
            "rationale_he": rationale_he or rationale_en,
            "rationale_en": rationale_en or rationale_he,
            "suggested_hook_he": hook_he,
            "suggested_campaign_type": campaign_type,
        }

    @staticmethod
    def _sanitize_ai_items(raw_items: Any) -> list[dict[str, Any]]:
        if not isinstance(raw_items, list):
            return []
        sanitized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx, raw in enumerate(raw_items, start=1):
            if len(sanitized) >= _MAX_AI_ITEMS:
                break
            if not isinstance(raw, dict):
                continue
            title_he = _scrub_forbidden_copy(raw.get("title_he"))
            title_en = _scrub_forbidden_copy(raw.get("title_en"))
            body_he = _scrub_forbidden_copy(raw.get("body_he"))
            body_en = _scrub_forbidden_copy(raw.get("body_en"))
            if not (title_he or title_en or body_he or body_en):
                continue
            action_he = _scrub_forbidden_copy(raw.get("action_he"))
            action_en = _scrub_forbidden_copy(raw.get("action_en"))
            metric_badge = _scrub_forbidden_copy(raw.get("metric_badge"))[:48]

            raw_cat = str(raw.get("category") or "").strip().lower()
            raw_sev = str(raw.get("severity") or "").strip().lower()
            if raw_cat not in VALID_CATEGORIES:
                if raw_sev in ("critical", "warning"):
                    category = "problem"
                elif raw_sev == "positive":
                    category = "strength"
                else:
                    category = "opportunity"
            else:
                category = raw_cat

            if raw_sev not in VALID_SEVERITIES:
                severity = {
                    "problem": "warning",
                    "strength": "positive",
                    "opportunity": "opportunity",
                }[category]
            else:
                severity = raw_sev

            raw_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(raw.get("id") or "").strip())
            item_id = raw_id[:64] if raw_id else f"ai_item_{idx}"
            if item_id in seen_ids:
                item_id = f"{item_id}_{idx}"
            seen_ids.add(item_id)

            raw_rule = re.sub(
                r"[^a-zA-Z0-9_\-]", "_", str(raw.get("rule") or "").strip()
            )
            rule = raw_rule[:64] if raw_rule else item_id

            tab, elem = sanitize_jump_target(
                raw.get("target_tab"), raw.get("target_element_id")
            )
            sanitized.append(
                {
                    "id": item_id,
                    "rule": rule,
                    "source": "ai",
                    "category": category,
                    "severity": severity,
                    "title_he": title_he or title_en,
                    "title_en": title_en or title_he,
                    "body_he": body_he or body_en,
                    "body_en": body_en or body_he,
                    "action_he": action_he or action_en,
                    "action_en": action_en or action_he,
                    "metric_badge": metric_badge,
                    "target_tab": tab,
                    "target_element_id": elem,
                }
            )
        return sanitized

    @staticmethod
    def _merge_critical_guardrails(
        ai_items: list[dict[str, Any]],
        deterministic_briefing: dict[str, Any],
    ) -> list[dict[str, Any]]:
        det_items = deterministic_briefing.get("items") or []
        ai_criticals = [it for it in ai_items if it.get("severity") == "critical"]
        ai_crit_ids = {
            str(it.get("id") or "").strip().lower() for it in ai_criticals if it.get("id")
        }
        ai_crit_rules = {
            str(it.get("rule") or "").strip().lower()
            for it in ai_criticals
            if it.get("rule")
        }
        ai_crit_targets = {
            str(it.get("target_element_id") or "").strip()
            for it in ai_criticals
            if it.get("target_element_id")
        }

        guardrails: list[dict[str, Any]] = []
        for d_item in det_items:
            if not isinstance(d_item, dict):
                continue
            if str(d_item.get("severity") or "").strip().lower() != "critical":
                continue
            d_id = str(d_item.get("id") or "").strip().lower()
            d_rule = str(d_item.get("rule") or "").strip().lower()
            d_tab, d_elem = sanitize_jump_target(
                d_item.get("target_tab"), d_item.get("target_element_id")
            )
            covered = (
                (bool(d_id) and (d_id in ai_crit_ids or d_id in ai_crit_rules))
                or (bool(d_rule) and (d_rule in ai_crit_ids or d_rule in ai_crit_rules))
                or (bool(d_elem) and d_elem in ai_crit_targets)
            )
            if covered:
                continue
            guardrails.append(
                {
                    "id": str(d_item.get("id") or "critical_guardrail"),
                    "rule": str(d_item.get("rule") or d_item.get("id") or "critical_guardrail"),
                    "source": "deterministic_guardrail",
                    "category": "problem",
                    "severity": "critical",
                    "title_he": _scrub_forbidden_copy(d_item.get("title_he")),
                    "title_en": _scrub_forbidden_copy(d_item.get("title_en")),
                    "body_he": _scrub_forbidden_copy(d_item.get("body_he")),
                    "body_en": _scrub_forbidden_copy(d_item.get("body_en")),
                    "action_he": _scrub_forbidden_copy(d_item.get("action_he")),
                    "action_en": _scrub_forbidden_copy(d_item.get("action_en")),
                    "metric_badge": _scrub_forbidden_copy(d_item.get("metric_badge")),
                    "target_tab": d_tab,
                    "target_element_id": d_elem,
                }
            )

        merged = guardrails + list(ai_items)
        merged.sort(
            key=lambda it: (
                0 if it.get("source") == "deterministic_guardrail" else 1,
                _SEVERITY_RANK.get(str(it.get("severity") or ""), 99),
            )
        )
        return merged

    @staticmethod
    def _compute_counts(items: list[dict[str, Any]]) -> dict[str, int]:
        return {
            "total": len(items),
            "problem": sum(1 for it in items if it.get("category") == "problem"),
            "strength": sum(1 for it in items if it.get("category") == "strength"),
            "opportunity": sum(
                1 for it in items if it.get("category") == "opportunity"
            ),
            "critical": sum(1 for it in items if it.get("severity") == "critical"),
        }

    def _sanitize_and_assemble_ai_briefing(
        self,
        raw_llm: dict[str, Any],
        *,
        cfg: dict[str, Any],
        grounded_payload: dict[str, Any],
        deterministic_briefing: dict[str, Any],
        range_dict: dict[str, Any],
        exclude_admin: bool,
        generated_at_iso: str,
    ) -> dict[str, Any]:
        headline_he = _scrub_forbidden_copy(raw_llm.get("executive_headline_he"))
        headline_en = _scrub_forbidden_copy(raw_llm.get("executive_headline_en"))
        ai_items = self._sanitize_ai_items(raw_llm.get("items"))

        if not headline_he and not headline_en and not ai_items:
            raise _BriefingCallError(
                "invalid_response",
                "LLM response contained empty headline and no valid items.",
            )

        merged_items = self._merge_critical_guardrails(
            ai_items, deterministic_briefing
        )
        top_priority = self._sanitize_top_priority_action(
            raw_llm.get("top_priority_action")
        )
        campaign_idea = self._sanitize_campaign_idea(raw_llm.get("campaign_idea"))
        counts = self._compute_counts(merged_items)

        return {
            "source": "ai",
            "is_fallback": False,
            "fallback_reason": None,
            "provider": cfg["provider"],
            "model": cfg["model"],
            "generated_at": generated_at_iso,
            "data_fingerprint": str(grounded_payload.get("data_fingerprint") or ""),
            "range": range_dict,
            "filters": {"exclude_admin": exclude_admin},
            "has_sufficient_data": bool(
                deterministic_briefing.get("has_sufficient_data", False)
            ),
            "sample_stats": dict(
                deterministic_briefing.get("sample_stats")
                or {"visitors": 0, "searches": 0}
            ),
            "executive_headline_he": headline_he or headline_en,
            "executive_headline_en": headline_en or headline_he,
            "top_priority_action": top_priority,
            "items": merged_items,
            "counts": counts,
            "campaign_idea": campaign_idea,
        }

    def _build_fallback_briefing(
        self,
        *,
        reason_code: str,
        cfg: dict[str, Any],
        grounded_payload: dict[str, Any],
        deterministic_briefing: dict[str, Any],
        range_dict: dict[str, Any],
        exclude_admin: bool,
        generated_at_iso: str,
    ) -> dict[str, Any]:
        raw_det_items = deterministic_briefing.get("items") or []
        det_items: list[dict[str, Any]] = []
        for it in raw_det_items:
            if not isinstance(it, dict):
                continue
            tab, elem = sanitize_jump_target(
                it.get("target_tab"), it.get("target_element_id")
            )
            det_items.append(
                {
                    "id": str(it.get("id") or ""),
                    "rule": str(it.get("rule") or it.get("id") or ""),
                    "source": "deterministic_fallback",
                    "category": str(it.get("category") or "problem"),
                    "severity": str(it.get("severity") or "warning"),
                    "title_he": _scrub_forbidden_copy(it.get("title_he")),
                    "title_en": _scrub_forbidden_copy(it.get("title_en")),
                    "body_he": _scrub_forbidden_copy(it.get("body_he")),
                    "body_en": _scrub_forbidden_copy(it.get("body_en")),
                    "action_he": _scrub_forbidden_copy(it.get("action_he")),
                    "action_en": _scrub_forbidden_copy(it.get("action_en")),
                    "metric_badge": _scrub_forbidden_copy(it.get("metric_badge")),
                    "target_tab": tab,
                    "target_element_id": elem,
                }
            )

        counts = self._compute_counts(det_items)
        has_sufficient = bool(deterministic_briefing.get("has_sufficient_data", False))
        sample_stats = dict(
            deterministic_briefing.get("sample_stats")
            or {"visitors": 0, "searches": 0}
        )
        visitors = int(sample_stats.get("visitors") or 0)
        searches = int(sample_stats.get("searches") or 0)

        if counts["critical"] > 0:
            headline_he = (
                f"זוהו {counts['critical']} התראות תפעוליות קריטיות מתוך {counts['total']} אותות בטווח הנבחר — "
                "מומלץ לטפל בהן לפני פעולות צמיחה נוספות."
            )
            headline_en = (
                f"{counts['critical']} critical operational alert(s) detected out of {counts['total']} signals "
                "in this range — address them before growth actions."
            )
        elif counts["total"] > 0:
            headline_he = (
                f"בטווח הנבחר נרשמו {visitors:,} מבקרים ו-{searches:,} חיפושים עם {counts['total']} אותות תפעוליים "
                f"({counts['problem']} לטיפול, {counts['strength']} חוזקות, {counts['opportunity']} הזדמנויות)."
            )
            headline_en = (
                f"This range logged {visitors:,} visitors and {searches:,} searches across {counts['total']} signals "
                f"({counts['problem']} issues, {counts['strength']} strengths, {counts['opportunity']} opportunities)."
            )
        elif not has_sufficient:
            headline_he = (
                f"נפח נתונים ראשוני בטווח הנבחר ({visitors:,} מבקרים, {searches:,} חיפושים) — "
                "לא זוהו תקלות תפעוליות קריטיות."
            )
            headline_en = (
                f"Low sample volume in this range ({visitors:,} visitors, {searches:,} searches) — "
                "no critical operational issues detected."
            )
        else:
            headline_he = (
                f"המערכת תקינה בטווח הנבחר ({visitors:,} מבקרים, {searches:,} חיפושים) ללא התראות חריגות."
            )
            headline_en = (
                f"Operations look healthy in this range ({visitors:,} visitors, {searches:,} searches) "
                "with no abnormal alerts."
            )

        top_priority: Optional[dict[str, str]] = None
        if det_items:
            first = det_items[0]
            top_priority = {
                "title_he": first["title_he"],
                "title_en": first["title_en"],
                "action_he": first["action_he"],
                "action_en": first["action_en"],
                "target_tab": first["target_tab"],
                "target_element_id": first["target_element_id"],
            }

        return {
            "source": "deterministic_fallback",
            "is_fallback": True,
            "fallback_reason": reason_code,
            "provider": cfg["provider"],
            "model": cfg["model"],
            "generated_at": generated_at_iso,
            "data_fingerprint": str(grounded_payload.get("data_fingerprint") or ""),
            "range": range_dict,
            "filters": {"exclude_admin": exclude_admin},
            "has_sufficient_data": has_sufficient,
            "sample_stats": sample_stats,
            "executive_headline_he": headline_he,
            "executive_headline_en": headline_en,
            "top_priority_action": top_priority,
            "items": det_items,
            "counts": counts,
            "campaign_idea": None,
        }

    # ------------------------------------------------------------------
    # Envelope Helpers & Public API
    # ------------------------------------------------------------------
    def _compute_cache_age_and_staleness(
        self,
        cached_briefing: Optional[dict[str, Any]],
        *,
        stale_hours: float,
    ) -> tuple[Optional[float], bool]:
        if not isinstance(cached_briefing, dict) or cached_briefing.get("source") != "ai":
            return None, True
        gen_dt = _parse_iso_utc(cached_briefing.get("generated_at"))
        if gen_dt is None:
            return None, True
        age_seconds = max(0.0, (self._utc_now() - gen_dt).total_seconds())
        is_stale = age_seconds > (stale_hours * 3600.0)
        return age_seconds, is_stale

    @staticmethod
    def _build_envelope(
        *,
        cfg: dict[str, Any],
        cached: bool,
        regenerated: bool,
        cooldown_active: bool,
        cooldown_remaining_seconds: int,
        is_stale: bool,
        cache_key: str,
        range_dict: dict[str, Any],
        exclude_admin: bool,
        briefing: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        stale_hours_val = cfg["stale_hours"]
        stale_after_hours: int | float = (
            int(stale_hours_val)
            if abs(stale_hours_val - round(stale_hours_val)) < 1e-9
            else stale_hours_val
        )
        return {
            "status": "ok",
            "ai_configured": bool(cfg["ai_configured"]),
            "provider": str(cfg["provider"]),
            "model": str(cfg["model"]),
            "cached": bool(cached),
            "regenerated": bool(regenerated),
            "in_progress": False,
            "started_at": None,
            "cooldown_active": bool(cooldown_active),
            "cooldown_remaining_seconds": int(max(0, cooldown_remaining_seconds)),
            "is_stale": bool(is_stale),
            "stale_after_hours": stale_after_hours,
            "cache_key": cache_key,
            "range": range_dict,
            "filters": {"exclude_admin": bool(exclude_admin)},
            "briefing": briefing,
        }

    def _prune_bg_jobs_locked(self, now_mono: float) -> None:
        if len(self._bg_jobs) < _MAX_BG_JOBS:
            return
        stale_keys = [
            k
            for k, st in self._bg_jobs.items()
            if not st.get("in_progress")
            and (now_mono - float(st.get("updated_mono") or 0.0)) > _BG_ERROR_TTL_SECONDS
        ]
        for k in stale_keys:
            self._bg_jobs.pop(k, None)
        if len(self._bg_jobs) >= _MAX_BG_JOBS:
            idle = [k for k, st in self._bg_jobs.items() if not st.get("in_progress")]
            for k in idle[: max(1, len(idle) // 2)]:
                self._bg_jobs.pop(k, None)

    def get_cached_briefing(
        self, query_params: Optional[dict[str, Any]] = None
    ) -> dict[str, Any]:
        """Instant cache-only lookup (`0ms` LLM) for `GET /api/v1/admin/analytics/briefing/ai`."""
        _, range_dict, exclude_admin, cache_key = self._resolve_scope(query_params)
        cfg = self.resolve_provider_config()
        cached_doc = self.repository.get_ai_briefing_cache(cache_key)
        valid_cached = (
            cached_doc
            if isinstance(cached_doc, dict) and cached_doc.get("source") == "ai"
            else None
        )
        _, is_stale = self._compute_cache_age_and_staleness(
            valid_cached, stale_hours=float(cfg["stale_hours"])
        )

        now_mono = float(self._monotonic_fn())
        with self._bg_jobs_lock:
            job = dict(self._bg_jobs.get(cache_key) or {})

        in_progress = bool(job.get("in_progress"))
        started_at = str(job.get("started_at")) if in_progress and job.get("started_at") else None
        last_fallback = job.get("last_fallback_briefing")
        fallback_recent = (
            isinstance(last_fallback, dict)
            and not in_progress
            and (now_mono - float(job.get("updated_mono") or 0.0)) <= _BG_ERROR_TTL_SECONDS
        )
        # If no valid cached AI briefing exists (or a fresh background attempt failed after cache),
        # surface the recent fallback payload so polling finishes with the exact diagnostic reason.
        out_briefing = valid_cached
        out_cached = valid_cached is not None
        out_stale = is_stale if valid_cached is not None else True
        if fallback_recent and (
            valid_cached is None
            or str(last_fallback.get("generated_at") or "") > str(valid_cached.get("generated_at") or "")
        ):
            out_briefing = last_fallback
            out_cached = False
            out_stale = True

        env = self._build_envelope(
            cfg=cfg,
            cached=out_cached,
            regenerated=False,
            cooldown_active=False,
            cooldown_remaining_seconds=0,
            is_stale=out_stale,
            cache_key=cache_key,
            range_dict=range_dict,
            exclude_admin=exclude_admin,
            briefing=out_briefing,
        )
        env["in_progress"] = in_progress
        env["started_at"] = started_at
        if in_progress:
            env["status"] = "generating"
        return env

    def start_background_briefing(
        self,
        query_params: Optional[dict[str, Any]] = None,
        *,
        force: bool = False,
        updated_by_user_id: Optional[str] = None,
    ) -> tuple[int, dict[str, Any]]:
        """Start deep AI briefing generation in a background daemon thread and return immediately (`202`)."""
        norm_params, range_dict, exclude_admin, cache_key = self._resolve_scope(
            query_params
        )
        cfg = self.resolve_provider_config()
        stale_hours = float(cfg["stale_hours"])
        cooldown_seconds = float(cfg["cooldown_seconds"])

        cached_doc = self.repository.get_ai_briefing_cache(cache_key)
        valid_cached = (
            cached_doc
            if isinstance(cached_doc, dict) and cached_doc.get("source") == "ai"
            else None
        )
        age_seconds, is_stale = self._compute_cache_age_and_staleness(
            valid_cached, stale_hours=stale_hours
        )

        # Fast-path 1: active cooldown -> return cached immediately (200)
        if (
            valid_cached is not None
            and not is_stale
            and age_seconds is not None
            and cooldown_seconds > 0
            and age_seconds < cooldown_seconds
        ):
            remaining = int(math.ceil(cooldown_seconds - age_seconds))
            return 200, self._build_envelope(
                cfg=cfg,
                cached=True,
                regenerated=False,
                cooldown_active=True,
                cooldown_remaining_seconds=max(1, remaining),
                is_stale=False,
                cache_key=cache_key,
                range_dict=range_dict,
                exclude_admin=exclude_admin,
                briefing=valid_cached,
            )

        # Fast-path 2: fresh cache and force=False -> return cached immediately (200)
        if valid_cached is not None and not is_stale and not force:
            return 200, self._build_envelope(
                cfg=cfg,
                cached=True,
                regenerated=False,
                cooldown_active=False,
                cooldown_remaining_seconds=0,
                is_stale=False,
                cache_key=cache_key,
                range_dict=range_dict,
                exclude_admin=exclude_admin,
                briefing=valid_cached,
            )

        # Fast-path 3: AI disabled/unconfigured -> return deterministic fallback synchronously (200)
        if not cfg.get("ai_configured"):
            return 200, self.generate_ai_briefing(
                norm_params,
                force=force,
                updated_by_user_id=updated_by_user_id,
            )

        now_iso = _format_iso_utc(self._utc_now())
        now_mono = float(self._monotonic_fn())
        should_spawn = False
        with self._bg_jobs_lock:
            self._prune_bg_jobs_locked(now_mono)
            existing = self._bg_jobs.get(cache_key)
            if existing and existing.get("in_progress"):
                started_at = str(existing.get("started_at") or now_iso)
            else:
                started_at = now_iso
                self._bg_jobs[cache_key] = {
                    "in_progress": True,
                    "started_at": started_at,
                    "updated_mono": now_mono,
                    "last_fallback_briefing": None,
                }
                should_spawn = True

        if should_spawn:
            def _worker() -> None:
                fallback_to_store: Optional[dict[str, Any]] = None
                try:
                    res = self.generate_ai_briefing(
                        norm_params,
                        force=force,
                        updated_by_user_id=updated_by_user_id,
                    )
                    b_doc = res.get("briefing") if isinstance(res, dict) else None
                    if isinstance(b_doc, dict) and b_doc.get("is_fallback"):
                        fallback_to_store = b_doc
                except Exception:
                    fallback_to_store = None
                finally:
                    with self._bg_jobs_lock:
                        self._bg_jobs[cache_key] = {
                            "in_progress": False,
                            "started_at": started_at,
                            "updated_mono": float(self._monotonic_fn()),
                            "last_fallback_briefing": fallback_to_store,
                        }

            t = threading.Thread(
                target=_worker,
                name=f"ai-briefing-{cache_key}",
                daemon=True,
            )
            t.start()

        env = self._build_envelope(
            cfg=cfg,
            cached=valid_cached is not None,
            regenerated=False,
            cooldown_active=False,
            cooldown_remaining_seconds=0,
            is_stale=is_stale if valid_cached is not None else True,
            cache_key=cache_key,
            range_dict=range_dict,
            exclude_admin=exclude_admin,
            briefing=valid_cached,
        )
        env["status"] = "generating"
        env["in_progress"] = True
        env["started_at"] = started_at
        return 202, env

    def generate_ai_briefing(
        self,
        query_params: Optional[dict[str, Any]] = None,
        *,
        force: bool = False,
        updated_by_user_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Generate or serve a cached AI briefing under a per-`cache_key` Single-Flight lock."""
        norm_params, range_dict, exclude_admin, cache_key = self._resolve_scope(
            query_params
        )
        cfg = self.resolve_provider_config()
        stale_hours = float(cfg["stale_hours"])
        cooldown_seconds = float(cfg["cooldown_seconds"])

        key_lock = self._get_cache_key_lock(cache_key)
        with key_lock:
            cached_doc = self.repository.get_ai_briefing_cache(cache_key)
            valid_cached = (
                cached_doc
                if isinstance(cached_doc, dict) and cached_doc.get("source") == "ai"
                else None
            )
            age_seconds, is_stale = self._compute_cache_age_and_staleness(
                valid_cached, stale_hours=stale_hours
            )

            # 1. Active cooldown (< cooldown_seconds): return cached for BOTH force=True and force=False.
            if (
                valid_cached is not None
                and not is_stale
                and age_seconds is not None
                and cooldown_seconds > 0
                and age_seconds < cooldown_seconds
            ):
                remaining = int(math.ceil(cooldown_seconds - age_seconds))
                return self._build_envelope(
                    cfg=cfg,
                    cached=True,
                    regenerated=False,
                    cooldown_active=True,
                    cooldown_remaining_seconds=max(1, remaining),
                    is_stale=False,
                    cache_key=cache_key,
                    range_dict=range_dict,
                    exclude_admin=exclude_admin,
                    briefing=valid_cached,
                )

            # 2. Fresh cache (cooldown <= age <= stale_hours) and force=False: serve cached.
            if valid_cached is not None and not is_stale and not force:
                return self._build_envelope(
                    cfg=cfg,
                    cached=True,
                    regenerated=False,
                    cooldown_active=False,
                    cooldown_remaining_seconds=0,
                    is_stale=False,
                    cache_key=cache_key,
                    range_dict=range_dict,
                    exclude_admin=exclude_admin,
                    briefing=valid_cached,
                )

            # 3. Collect grounded context and call LLM (or return Graceful Fallback without overwriting cache).
            grounded_payload, deterministic_briefing = self._collect_grounded_context(
                norm_params
            )

            try:
                if not cfg.get("ai_configured"):
                    raise _BriefingCallError(
                        "ai_not_configured", "AI provider is not configured."
                    )
                raw_llm = self._call_llm(cfg, grounded_payload)
                generated_at_iso = _format_iso_utc(self._utc_now())
                assembled = self._sanitize_and_assemble_ai_briefing(
                    raw_llm,
                    cfg=cfg,
                    grounded_payload=grounded_payload,
                    deterministic_briefing=deterministic_briefing,
                    range_dict=range_dict,
                    exclude_admin=exclude_admin,
                    generated_at_iso=generated_at_iso,
                )
            except _BriefingCallError as exc:
                logger.warning(
                    "AI briefing fallback cache_key=%s provider=%s model=%s reason=%s detail=%s",
                    cache_key,
                    cfg.get("provider"),
                    cfg.get("model"),
                    exc.reason_code,
                    exc.safe_detail,
                )
                fallback_briefing = self._build_fallback_briefing(
                    reason_code=exc.reason_code,
                    cfg=cfg,
                    grounded_payload=grounded_payload,
                    deterministic_briefing=deterministic_briefing,
                    range_dict=range_dict,
                    exclude_admin=exclude_admin,
                    generated_at_iso=_format_iso_utc(self._utc_now()),
                )
                return self._build_envelope(
                    cfg=cfg,
                    cached=False,
                    regenerated=False,
                    cooldown_active=False,
                    cooldown_remaining_seconds=0,
                    is_stale=True,
                    cache_key=cache_key,
                    range_dict=range_dict,
                    exclude_admin=exclude_admin,
                    briefing=fallback_briefing,
                )
            except Exception as exc:
                logger.warning(
                    "AI briefing unexpected fallback cache_key=%s provider=%s model=%s err=%s",
                    cache_key,
                    cfg.get("provider"),
                    cfg.get("model"),
                    redact_pii(str(exc)),
                )
                fallback_briefing = self._build_fallback_briefing(
                    reason_code="provider_http_error",
                    cfg=cfg,
                    grounded_payload=grounded_payload,
                    deterministic_briefing=deterministic_briefing,
                    range_dict=range_dict,
                    exclude_admin=exclude_admin,
                    generated_at_iso=_format_iso_utc(self._utc_now()),
                )
                return self._build_envelope(
                    cfg=cfg,
                    cached=False,
                    regenerated=False,
                    cooldown_active=False,
                    cooldown_remaining_seconds=0,
                    is_stale=True,
                    cache_key=cache_key,
                    range_dict=range_dict,
                    exclude_admin=exclude_admin,
                    briefing=fallback_briefing,
                )

            saved = self.repository.set_ai_briefing_cache(
                cache_key,
                assembled,
                updated_by_user_id=updated_by_user_id,
            )
            return self._build_envelope(
                cfg=cfg,
                cached=False,
                regenerated=True,
                cooldown_active=False,
                cooldown_remaining_seconds=0,
                is_stale=False,
                cache_key=cache_key,
                range_dict=range_dict,
                exclude_admin=exclude_admin,
                briefing=saved,
            )

"""Account-Linked El Al Bonus-Seat Hunter ("צייד הבונוסים", `M4` Re-implementation).

Provides a decoupled two-phase Bonus-Seat Hunter engine (`saved_alerts` + `alert_deliveries`):
- Phase A (In-App Live Resolution & State Sync):
  - Evaluates all `ACTIVE` and `TRIGGERED` hunts directly against live `#live` El Al award inventory
    without `INNER JOIN` starvation (updating `last_checked_at` even on 0 matches).
  - Auto-expires past windows (`window_end_date < today_utc` -> `EXPIRED`).
  - Enforces Ben Gurion Airport Yom Kippur closure ALWAYS (even when `avoid_shabbat_and_yom_kippur=0`),
    while allowing trips staying abroad across Yom Kippur; filters Shabbat (Friday >= 14:00 or overnight /
    Saturday < 20:30) when `avoid_shabbat_and_yom_kippur=1`.
  - Supports metropolitan cross-airport round-trip pairing (`LON`: LHR/LTN, `NYC`: JFK/EWR, `MIA_AREA`: MIA/FLL),
    El Al `0`/`1`/`2+` seat cap & split-cabin matching, round-trip vs one-way `max_points_per_ticket`,
    deterministic ranking before top-6 slicing, lightweight `proposal` attachment for 1-click favorites/booking,
    and automatic sold-out clearing (`TRIGGERED` -> `ACTIVE`).
  - Immediate live evaluation on `create_alert`, `update_alert`, `check_alert`, and `check_all_alerts`.
  - Duplicate hunt prevention (`409 duplicate_alert` + `existing_alert_id`), 15-active quota enforcement
    across `ACTIVE` + `TRIGGERED` on create & resume, canonical aliases, and `mark_alert_seen`.
- Phase B (Optional Non-Blocking Email Delivery & RFC 8058 Unsubscribe):
  - Respects per-alert `notify_email` (4-cell consent matrix) and account `notifications_enabled`.
  - Deduplicates against `alert_deliveries` (`SENT`/`TEST_OUTBOX`), enforces `FAILED_SMTP` retry cap
    (`retry_count < 2`), applies `cooldown_hours` with Upgrade Override (`ONE_WAY -> ROUND_TRIP` or `1 -> 2+`),
    composes Hebrew RTL deep-linked emails (`/?view=hunter&alert_id=<id>`), and derives stable HMAC
    RFC 8058 unsubscribe tokens (zero rotation across repeat emails).
  - Never blocks or hides Phase A in-app matches when SMTP is unconfigured or fails.
"""

from __future__ import annotations

import base64
from datetime import UTC, date, datetime, timedelta
import hashlib
import hmac
import html
import json
import math
import os
import queue
import re
import sqlite3
import threading
from typing import Any, Callable, Optional
import urllib.parse
import uuid
from zoneinfo import ZoneInfo

from backend.app.analytics_service import AnalyticsService
from backend.app.calendar_engine.moe_calendar_service import (
    IsraeliWorkplaceCalendarService,
)
from backend.app.planner_synthesizer.bonus_planner_service import (
    _build_passenger_specs,
    _PassengerSpec,
    build_elal_google_flights_url,
    resolve_google_flights_place_name,
)
from backend.app.providers.elal_rbd_client import METRO_IATA_EXPANSION
from backend.app.share_email_service import (
    ShareEmailError,
    ShareEmailService,
    _clean_single_line,
)
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import DESTINATION_CATALOG


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _now_iso() -> str:
    return _utc_now().isoformat().replace("+00:00", "Z")


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


_MAX_ACTIVE_ALERTS = 15
_ELAL_BOOKING_URL = "https://www.elal.com/heb/israel"
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")
_DEFAULT_ALERT_MAX_MATCH_AGE_HOURS = 4.0
_MAX_RESOLVED_MATCHES = 200
_EN_MONTH_ABBR = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    """Parse an ISO-8601 or SQLite UTC timestamp string into an aware UTC datetime, else None."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    elif " " in s and "T" not in s and "t" not in s:
        s = s.replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _format_iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _resolve_max_match_age_hours(max_match_age_hours: Optional[float]) -> float:
    raw: Any = (
        max_match_age_hours
        if max_match_age_hours is not None
        else os.environ.get("ALERT_MAX_MATCH_AGE_HOURS", "").strip()
    )
    if raw is None or raw == "" or isinstance(raw, bool):
        return _DEFAULT_ALERT_MAX_MATCH_AGE_HOURS
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return _DEFAULT_ALERT_MAX_MATCH_AGE_HOURS
    if not math.isfinite(val) or val <= 0.0 or val > 8760.0:
        return _DEFAULT_ALERT_MAX_MATCH_AGE_HOURS
    return val


def _is_match_fresh(
    match: dict[str, Any],
    *,
    now_dt: datetime,
    max_age_h: float,
) -> bool:
    v_dt = _parse_iso_utc(match.get("verified_at"))
    if v_dt is None:
        return False
    if not math.isfinite(max_age_h) or max_age_h <= 0.0:
        return False
    return (now_dt - v_dt).total_seconds() <= float(max_age_h) * 3600.0


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _parse_token_set(raw_json: Optional[str]) -> set[str]:
    if not raw_json or not isinstance(raw_json, str):
        return set()
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return set()
    if not isinstance(parsed, list):
        return set()
    return {str(tok).strip() for tok in parsed if isinstance(tok, str) and tok.strip()}


def _extract_tokens_from_delivery_matches(raw_json: Optional[str]) -> set[str]:
    """Extract canonical `fp_token`s from `alert_deliveries.matched_flights_json` (with legacy fallback)."""
    if not raw_json or not isinstance(raw_json, str):
        return set()
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return set()
    if not isinstance(parsed, list):
        return set()
    tokens: set[str] = set()
    for m in parsed:
        if not isinstance(m, dict):
            continue
        direct_tok = m.get("fp_token")
        if isinstance(direct_tok, str) and direct_tok.strip():
            tokens.add(direct_tok.strip())
            continue
        m_type = str(m.get("match_type") or m.get("type") or "").strip().upper()
        if m_type == "ROUND_TRIP":
            ob = m.get("outbound_flight")
            ib = m.get("inbound_flight")
            if not isinstance(ob, dict) or not isinstance(ib, dict):
                continue
            ob_num = str(ob.get("flight_number") or "").strip()
            ob_date = str(ob.get("flight_date") or "").strip()[:10]
            ib_num = str(ib.get("flight_number") or "").strip()
            ib_date = str(ib.get("flight_date") or "").strip()[:10]
            if not (ob_num and ob_date and ib_num and ib_date):
                continue
            ob_id = f"{ob_num}_{ob_date}"
            ib_id = f"{ib_num}_{ib_date}"
            ob_seats = _safe_int(m.get("outbound_seats"), 0)
            ib_seats = _safe_int(m.get("inbound_seats"), 0)
            ob_tier = "2+" if (bool(m.get("outbound_is_two_plus")) or ob_seats >= 2) else "1"
            ib_tier = "2+" if (bool(m.get("inbound_is_two_plus")) or ib_seats >= 2) else "1"
            tokens.add(f"RT:{ob_id}:{ob_tier}|{ib_id}:{ib_tier}")
        elif m_type == "ONE_WAY":
            leg = m.get("outbound_flight") or m.get("inbound_flight")
            if not isinstance(leg, dict):
                continue
            leg_num = str(leg.get("flight_number") or "").strip()
            leg_date = str(leg.get("flight_date") or "").strip()[:10]
            if not (leg_num and leg_date):
                continue
            leg_id = f"{leg_num}_{leg_date}"
            raw_tier = m.get("seat_tier")
            if isinstance(raw_tier, str) and raw_tier.strip() in ("1", "2+"):
                tier = raw_tier.strip()
            else:
                ob_seats = _safe_int(m.get("outbound_seats"), 0)
                ib_seats = _safe_int(m.get("inbound_seats"), 0)
                tier = (
                    "2+"
                    if (
                        bool(m.get("outbound_is_two_plus"))
                        or bool(m.get("inbound_is_two_plus"))
                        or ob_seats >= 2
                        or ib_seats >= 2
                    )
                    else "1"
                )
            tokens.add(f"OW:{leg_id}:{tier}")
    return tokens


def _build_known_token_index(known_tokens: set[str]) -> tuple[set[str], dict[str, int]]:
    """Build O(1) lookup index mapping known RT leg flight IDs to their max seen tier (1 or 2)."""
    rt_leg_max_tier: dict[str, int] = {}
    for tok in known_tokens:
        if not isinstance(tok, str) or not tok.startswith("RT:"):
            continue
        body = tok[3:]
        if "|" not in body:
            continue
        ob_part, ib_part = body.split("|", 1)
        for part in (ob_part, ib_part):
            if ":" not in part:
                continue
            fid, tier = part.rsplit(":", 1)
            if not fid:
                continue
            rank = 2 if tier == "2+" else 1
            if rank > rt_leg_max_tier.get(fid, 0):
                rt_leg_max_tier[fid] = rank
    return known_tokens, rt_leg_max_tier


def _is_token_covered_by_index(
    token: str,
    known_index: tuple[set[str], dict[str, int]],
) -> bool:
    """Return True if `token` is already known or represents a downgrade of a known token."""
    known_tokens, rt_leg_max_tier = known_index
    if not token or not known_tokens:
        return False
    if token in known_tokens:
        return True
    if token.startswith("OW:"):
        body = token[3:]
        if ":" not in body:
            return False
        fid, tier = body.rsplit(":", 1)
        if not fid:
            return False
        if tier == "1" and f"OW:{fid}:2+" in known_tokens:
            return True
        cand_rank = 2 if tier == "2+" else 1
        if rt_leg_max_tier.get(fid, 0) >= cand_rank:
            return True
        return False
    if token.startswith("RT:"):
        body = token[3:]
        if "|" not in body:
            return False
        ob_part, ib_part = body.split("|", 1)
        if ":" not in ob_part or ":" not in ib_part:
            return False
        ob_id, ob_t = ob_part.rsplit(":", 1)
        ib_id, ib_t = ib_part.rsplit(":", 1)
        if not ob_id or not ib_id:
            return False
        ob_cands = ("1", "2+") if ob_t == "1" else (ob_t,)
        ib_cands = ("1", "2+") if ib_t == "1" else (ib_t,)
        for ob_k in ob_cands:
            for ib_k in ib_cands:
                if f"RT:{ob_id}:{ob_k}|{ib_id}:{ib_k}" in known_tokens:
                    return True
        return False
    return False


def _parse_strict_iso_date(
    raw_val: Any,
    field_name: str,
    *,
    allow_empty: bool = False,
) -> str:
    """Strictly parse `YYYY-MM-DD` (or valid ISO-8601 datetime) without blind `[:10]` slicing."""
    if raw_val is None:
        if allow_empty:
            return ""
        raise AlertError(422, f"{field_name} must be YYYY-MM-DD.", error_code="invalid_dates")
    if isinstance(raw_val, datetime):
        return raw_val.date().isoformat()
    if isinstance(raw_val, date):
        return raw_val.isoformat()
    if not isinstance(raw_val, str):
        raise AlertError(422, f"{field_name} must be YYYY-MM-DD.", error_code="invalid_dates")
    cleaned = raw_val.strip()
    if not cleaned:
        if allow_empty:
            return ""
        raise AlertError(422, f"{field_name} must be YYYY-MM-DD.", error_code="invalid_dates")
    if len(cleaned) > 64:
        raise AlertError(422, f"{field_name} must be YYYY-MM-DD.", error_code="invalid_dates")
    if len(cleaned) > 10:
        if cleaned[10] not in ("T", "t", " ") or not _ISO_DATE_RE.match(cleaned[:10]):
            raise AlertError(422, f"{field_name} must be YYYY-MM-DD.", error_code="invalid_dates")
        try:
            dt = datetime.fromisoformat(
                cleaned.replace("Z", "+00:00").replace("z", "+00:00")
            )
        except ValueError as exc:
            raise AlertError(
                422,
                f"{field_name} must be a valid calendar date (YYYY-MM-DD).",
                error_code="invalid_dates",
            ) from exc
        return dt.date().isoformat()
    if not _ISO_DATE_RE.match(cleaned):
        raise AlertError(422, f"{field_name} must be YYYY-MM-DD.", error_code="invalid_dates")
    try:
        return date.fromisoformat(cleaned).isoformat()
    except ValueError as exc:
        raise AlertError(
            422,
            f"{field_name} must be a valid calendar date (YYYY-MM-DD).",
            error_code="invalid_dates",
        ) from exc
_VALID_CABINS = frozenset({"ECONOMY", "PREMIUM", "BUSINESS"})
_VALID_DIRECTIONS = frozenset({"BOTH_DIRECTIONS", "ANY_DIRECTION", "OUTBOUND_ONLY", "INBOUND_ONLY"})
_VALID_DATE_MODES = frozenset({"SPECIFIC_DATES", "HOLIDAY_DIRECT_INTENT"})
_VALID_MUTABLE_STATUSES = frozenset({"ACTIVE", "PAUSED"})
_VALID_METRO_CODES = frozenset(METRO_IATA_EXPANSION.keys())

_HOLIDAY_LABELS_HE: dict[str, str] = {
    "PESACH": "פסח",
    "SUKKOT": "סוכות",
    "HANUKKAH": "חנוכה",
    "ROSH_HASHANAH": "ראש השנה",
    "SHAVUOT": "שבועות",
    "PURIM": "פורים",
    "YOM_HAATZMAUT": "יום העצמאות",
    "LAG_BAOMER": "ל״ג בעומר",
    "SUMMER_JUNE_20_30": "תחילת החופש הגדול (20–30 ביוני)",
    "SUMMER_JULY": "יולי (חופש גדול)",
    "SUMMER_AUGUST": "אוגוסט (חופש גדול)",
    "YOM_KIPPUR_SUKKOT": "יום כיפור וסוכות",
    "YOM_KIPPUR_SUKKOT_BRIDGE": "גשר כיפור-סוכות",
    "ROSH_HASHANAH_KIPPUR_BRIDGE": "גשר ראש השנה–כיפור",
    "FULL_TISHREI": "חגי תשרי",
    "BEST_YEAR_MAXIMIZER": "החופשה הכי משתלמת בשנה הקרובה",
    "WEEKEND_GETAWAY": "סופ״שים (חמישי–שבת)",
}

_CABIN_LABELS_HE: dict[str, str] = {
    "ECONOMY": "תיירים",
    "PREMIUM": "פרימיום",
    "BUSINESS": "עסקים",
}

_METRO_CITY_NAMES: dict[str, tuple[str, str]] = {
    "LON": ("לונדון", "London"),
    "NYC": ("ניו יורק", "New York"),
    "MIA_AREA": ("מיאמי", "Miami"),
    "ROM": ("רומא", "Rome"),
    "PAR": ("פריז", "Paris"),
    "MIL": ("מילאנו", "Milan"),
    "TYO": ("טוקיו", "Tokyo"),
    "KIV": ("קישינב", "Chisinau"),
}

_AIRPORT_TO_METRO: dict[str, str] = {}
for _metro_code, _airports in METRO_IATA_EXPANSION.items():
    for _ap in _airports:
        _AIRPORT_TO_METRO[str(_ap).strip().upper()] = str(_metro_code).strip().upper()


def _are_same_metro(iata_a: str, iata_b: str) -> bool:
    a = str(iata_a or "").strip().upper()
    b = str(iata_b or "").strip().upper()
    if not a or not b:
        return False
    if a == b:
        return True
    ma = _AIRPORT_TO_METRO.get(a)
    mb = _AIRPORT_TO_METRO.get(b)
    return bool(ma and mb and ma == mb)


def _resolve_city_names(code: str) -> tuple[str, str]:
    c = str(code or "").strip().upper()
    if not c:
        return ("", "")
    if c in _METRO_CITY_NAMES:
        return _METRO_CITY_NAMES[c]
    cat = DESTINATION_CATALOG.get(c)
    if cat:
        return (str(cat.get("city_he") or c), str(cat.get("city_en") or c))
    expanded = METRO_IATA_EXPANSION.get(c)
    if expanded:
        first_cat = DESTINATION_CATALOG.get(str(expanded[0]).upper())
        if first_cat:
            return (str(first_cat.get("city_he") or c), str(first_cat.get("city_en") or c))
    return (c, c)


def _format_cabin_he(cabin_str: str) -> str:
    parts = [p.strip().upper() for p in str(cabin_str or "").split("+") if p.strip()]
    if not parts:
        return "תיירים"
    return " + ".join(_CABIN_LABELS_HE.get(p, p) for p in parts)


def _normalize_alert_input_aliases(raw_body: dict[str, Any]) -> dict[str, Any]:
    """Normalize optional shorthand aliases into canonical DB/API field names."""
    body = dict(raw_body)
    if "name" in body and "alert_name" not in body:
        body["alert_name"] = body["name"]
    if "min_seats_required" in body and "required_seats" not in body:
        body["required_seats"] = body["min_seats_required"]
    if "cabins" in body and "preferred_cabins" not in body:
        body["preferred_cabins"] = body["cabins"]
    if "date_selection_mode" in body:
        d_raw = str(body["date_selection_mode"] or "").strip().upper()
        if d_raw == "EXPLICIT_DATES":
            body["date_selection_mode"] = "SPECIFIC_DATES"
    return body


def _parse_hhmm_minutes(time_str: Optional[str]) -> Optional[int]:
    if not time_str or ":" not in str(time_str):
        return None
    try:
        parts = str(time_str).strip().split(":", 1)
        hh = int(parts[0])
        mm = int(parts[1][:2])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh * 60 + mm
    except (ValueError, IndexError):
        return None
    return None


class AlertError(Exception):
    """Structured HTTP-mapped error raised by `AlertService`."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        error_code: str = "alert_error",
        message_he: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = str(detail)
        self.error_code = str(error_code)
        self.extra = dict(extra or {})
        if message_he:
            self.extra["message_he"] = message_he


def expand_destination_airports(dest_codes: list[str]) -> list[str]:
    """Expand metro codes (`ROM` -> `FCO`, `LON` -> `LHR,LTN`, etc.) into deduplicated 3-letter airport IATAs."""
    expanded: list[str] = []
    seen: set[str] = set()
    for raw in dest_codes:
        tok = str(raw or "").strip().upper()
        if not tok or tok in ("ANYWHERE", "ALL", "*"):
            continue
        airports = METRO_IATA_EXPANSION.get(tok, [tok])
        for ap in airports:
            ap_u = str(ap).strip().upper()
            if len(ap_u) == 3 and ap_u.isalpha() and ap_u.isascii() and ap_u not in seen:
                seen.add(ap_u)
                expanded.append(ap_u)
    return expanded


def _validate_alert_destinations(raw_dests: Any) -> tuple[list[str], list[str]]:
    if not isinstance(raw_dests, list) or not (1 <= len(raw_dests) <= 5):
        raise AlertError(
            422,
            "destination_iatas must be a list of 1 to 5 destination codes.",
            error_code="invalid_destinations",
            message_he="יש לבחור בין יעד אחד ל-5 יעדים למעקב.",
        )
    dests: list[str] = []
    seen: set[str] = set()
    for raw in raw_dests:
        if not isinstance(raw, str):
            raise AlertError(
                422,
                "Each destination code must be a string.",
                error_code="invalid_destinations",
            )
        tok = raw.strip().upper()
        if tok in ("ANYWHERE", "ALL", "*"):
            raise AlertError(
                422,
                "Please choose 1 to 5 specific destinations for bonus-seat alerts.",
                error_code="invalid_destinations",
                message_he="יש לבחור בין 1 ל-5 יעדים ספציפיים עבור צייד הבונוסים.",
            )
        if tok not in _VALID_METRO_CODES and not (len(tok) == 3 and tok.isalpha() and tok.isascii()):
            raise AlertError(
                422,
                f"Invalid destination code: {tok!r}",
                error_code="invalid_destinations",
            )
        if tok not in seen:
            seen.add(tok)
            dests.append(tok)
    expanded = expand_destination_airports(dests)
    if not expanded:
        raise AlertError(
            422,
            "No valid destination airports resolved.",
            error_code="invalid_destinations",
        )
    return dests, expanded


def _validate_cabins(raw_cabins: Any) -> list[str]:
    if raw_cabins is None:
        return ["ECONOMY"]
    if not isinstance(raw_cabins, list) or not raw_cabins:
        raise AlertError(
            422,
            "preferred_cabins must be a non-empty list.",
            error_code="invalid_cabins",
            message_he="יש לבחור לפחות מחלקת טיסה אחת.",
        )
    out: list[str] = []
    for c in raw_cabins:
        cu = str(c or "").strip().upper()
        if cu not in _VALID_CABINS:
            raise AlertError(
                422,
                f"Invalid cabin: {cu!r}",
                error_code="invalid_cabins",
            )
        if cu not in out:
            out.append(cu)
    return out


def _resolve_holiday_window(
    repository: SQLiteRepository,
    holiday_code: str,
    target_year: int,
) -> tuple[str, str]:
    """Resolve concrete `[window_start_date, window_end_date]` for a holiday + calendar year."""
    h_code = str(holiday_code or "").strip().upper()
    with repository.connection() as conn:
        row = conn.execute(
            """
            SELECT MIN(start_date) AS s_d, MAX(end_date) AS e_d
            FROM moe_vacation_windows
            WHERE UPPER(holiday_code) = ?
              AND (substr(start_date, 1, 4) = ? OR substr(end_date, 1, 4) = ?)
            """,
            (h_code, str(target_year), str(target_year)),
        ).fetchone()
    if row is not None and row["s_d"] and row["e_d"]:
        s_d = date.fromisoformat(str(row["s_d"])[:10]) - timedelta(days=3)
        e_d = date.fromisoformat(str(row["e_d"])[:10]) + timedelta(days=3)
        return s_d.isoformat(), e_d.isoformat()

    # Fallback to workplace calendar service
    try:
        wp_cal = IsraeliWorkplaceCalendarService()
        for sy in (f"{target_year - 1}-{target_year}", f"{target_year}-{target_year + 1}"):
            for item in wp_cal.get_workplace_holidays_for_school_year(sy):
                if str(item.get("holiday_code") or "").upper() == h_code:
                    sd = str(item.get("start_date") or "")[:10]
                    ed = str(item.get("end_date") or "")[:10]
                    if sd.startswith(str(target_year)) or ed.startswith(str(target_year)):
                        return (
                            (date.fromisoformat(sd) - timedelta(days=3)).isoformat(),
                            (date.fromisoformat(ed) + timedelta(days=3)).isoformat(),
                        )
    except Exception:
        pass

    # Deterministic month fallback for summer/named holidays
    month_defaults: dict[str, tuple[int, int, int]] = {
        "SUMMER_JUNE_20_30": (6, 20, 30),
        "SUMMER_JULY": (7, 1, 31),
        "SUMMER_AUGUST": (8, 1, 31),
        "PESACH": (4, 1, 30),
        "HANUKKAH": (12, 1, 31),
        "ROSH_HASHANAH": (9, 1, 30),
        "PURIM": (3, 1, 31),
        "YOM_HAATZMAUT": (4, 15, 30),
        "LAG_BAOMER": (5, 1, 28),
    }
    if h_code in ("SUKKOT", "YOM_KIPPUR_SUKKOT", "YOM_KIPPUR_SUKKOT_BRIDGE", "FULL_TISHREI"):
        return f"{target_year}-09-20", f"{target_year}-10-28"
    if h_code == "ROSH_HASHANAH_KIPPUR_BRIDGE":
        return f"{target_year}-09-10", f"{target_year}-10-10"
    if h_code == "SHAVUOT":
        return f"{target_year}-05-15", f"{target_year}-06-15"
    if h_code in month_defaults:
        m, d1, d2 = month_defaults[h_code]
        return f"{target_year}-{m:02d}-{d1:02d}", f"{target_year}-{m:02d}-{d2:02d}"
    return f"{target_year}-01-01", f"{target_year}-12-31"


def build_zero_bonus_alert_suggestion(
    *,
    query: Any,
    profile: Any,
    proposals: list[Any],
    repository: SQLiteRepository,
    workdays_budget_exceeded: bool = False,
) -> Optional[dict[str, Any]]:
    """Build additive `zero_bonus_alert_suggestion` when an EL AL bonus search returns 0 bonus seats."""
    if str(getattr(query.airline_selection_mode, "value", query.airline_selection_mode)) != "EL_AL_ONLY":
        return None
    if not bool(getattr(query, "search_elal_bonus_tickets", True)):
        return None
    if workdays_budget_exceeded and not proposals:
        return None

    bonus_results_count = sum(
        1
        for p in proposals
        if getattr(p, "itinerary", None) is not None
        and getattr(p.itinerary, "bonus_direction_coverage", "NONE") != "NONE"
    )
    if bonus_results_count > 0:
        return None

    raw_dests = [
        str(d).strip().upper()
        for d in (getattr(query, "destination_iatas", None) or [])
        if str(d).strip().upper() not in ("", "ANYWHERE", "ALL", "*")
    ][:5]
    d_mode = str(getattr(query.date_selection_mode, "value", query.date_selection_mode))
    dw_mode = str(getattr(query, "date_window_mode", "EXACT") or "EXACT").strip().upper()
    holiday_code = (
        str(getattr(query, "direct_holiday_code", None) or "").strip().upper() or None
        if d_mode == "HOLIDAY_DIRECT_INTENT"
        else None
    )
    target_year = (
        getattr(query, "_resolved_target_year", None) or getattr(query, "direct_target_year", None)
        if d_mode == "HOLIDAY_DIRECT_INTENT"
        else None
    )

    win_start = ""
    win_end = ""
    min_nights_sugg = max(1, int(getattr(query, "min_trip_nights", 4) or 4))
    max_nights_sugg = max(min_nights_sugg, int(getattr(query, "max_trip_nights", 10) or 10))
    if d_mode == "SPECIFIC_DATES" and query.specific_departure_date and query.specific_return_date:
        s_d = (
            query.specific_departure_date
            if isinstance(query.specific_departure_date, date)
            else date.fromisoformat(str(query.specific_departure_date)[:10])
        )
        e_d = (
            query.specific_return_date
            if isinstance(query.specific_return_date, date)
            else date.fromisoformat(str(query.specific_return_date)[:10])
        )
        if dw_mode == "FLEXIBLE_RANGE":
            win_start = s_d.isoformat()
            win_end = e_d.isoformat()
            min_nights_sugg = max(1, int(getattr(query, "min_trip_nights", 4) or 4))
            max_nights_sugg = max(min_nights_sugg, int(getattr(query, "max_trip_nights", 10) or 10))
        else:
            flex = max(0, min(7, int(getattr(query, "flex_days_plus_minus", 0) or 0)))
            win_start = (s_d - timedelta(days=flex)).isoformat()
            win_end = (e_d + timedelta(days=flex)).isoformat()
    elif holiday_code == "WEEKEND_GETAWAY":
        today = _utc_now().date()
        win_start = (today + timedelta(days=7)).isoformat()
        win_end = (today + timedelta(days=105)).isoformat()
        min_nights_sugg = 2
        max_nights_sugg = 4
    elif holiday_code and target_year:
        win_start, win_end = _resolve_holiday_window(repository, holiday_code, int(target_year))
    else:
        today = _utc_now().date()
        win_start = (today + timedelta(days=14)).isoformat()
        win_end = (today + timedelta(days=120)).isoformat()

    # Count seated passengers accurately: adults + children >= 2 + INFANT_SEAT (exclude INFANT_LAP)
    seated_pax = 0
    try:
        pax_specs = _build_passenger_specs(profile)
        seated_pax = sum(1 for p in pax_specs if p.requires_seat)
    except Exception:
        seated_pax = int(getattr(profile, "adults_count", 2) or 2) + sum(
            1
            for c in (getattr(profile, "children", None) or [])
            if int(getattr(c, "child_age_years", 6) or 0) >= 2
            or str(getattr(c, "passenger_Current_type", "") or "").upper() == "INFANT_SEAT"
        )
    required_seats = max(1, min(8, seated_pax or 2))
    pref_cabins = [
        str(c).upper()
        for c in (getattr(query, "preferred_cabins", None) or ["ECONOMY"])
        if str(c).upper() in _VALID_CABINS
    ] or ["ECONOMY"]

    raw_sdir = str(getattr(query, "search_direction", "ROUND_TRIP") or "ROUND_TRIP").strip().upper()
    suggested_match_dir = (
        raw_sdir if raw_sdir in ("OUTBOUND_ONLY", "INBOUND_ONLY") else "BOTH_DIRECTIONS"
    )

    suggestion: dict[str, Any] = {
        "should_prompt": True,
        "reason": "NO_BONUS_SEATS_IN_WINDOW",
        "origin_iata": str(getattr(query, "origin_iata", "TLV") or "TLV").upper(),
        "destination_iatas": raw_dests,
        "destination_labels_he": [_resolve_city_names(d)[0] for d in raw_dests],
        "requires_destination_selection": len(raw_dests) == 0,
        "date_selection_mode": d_mode if d_mode in _VALID_DATE_MODES else "HOLIDAY_DIRECT_INTENT",
        "holiday_code": holiday_code,
        "holiday_label_he": _HOLIDAY_LABELS_HE.get(holiday_code or "", holiday_code) if holiday_code else None,
        "target_year": None if holiday_code in ("BEST_YEAR_MAXIMIZER", "WEEKEND_GETAWAY") else (int(target_year) if target_year else None),
        "window_start_date": win_start,
        "window_end_date": win_end,
        "min_trip_nights": min_nights_sugg,
        "max_trip_nights": max_nights_sugg,
        "required_seats": required_seats,
        "match_direction": suggested_match_dir,
        "preferred_cabins": pref_cabins,
        "allow_split_cabin": True,
        "include_sundor_flights": bool(getattr(query, "include_sundor_flights", True)),
        "notify_email": False,
        "created_from_zero_bonus": True,
        "two_plus_cap_notice_he": (
            f"מחשבון אל על מדווח עד 2+ מושבים לטיסה — בהתראה ל-{required_seats} מושבים נעדכן כאן באתר "
            f"(ובמייל אם תבחרו) ברגע שייפתחו 2+ מושבים או שילוב מחלקות, לאימות מהיר בצ׳ק-אאוט של אל על."
            if required_seats >= 3
            else "נבדוק בכל סנכרון של אל על ונעדכן כאן באתר (ובאופציה גם במייל) ברגע שייפתחו מושבי בונוס מתאימים."
        ),
    }
    if d_mode == "SPECIFIC_DATES" and dw_mode == "FLEXIBLE_RANGE":
        suggestion["date_window_mode"] = "FLEXIBLE_RANGE"
    return suggestion


def _seat_match_candidates_for_flight(
    row: dict[str, Any],
    *,
    required_seats: int,
    preferred_cabins: list[str],
    allow_split_cabin: bool,
    max_points_per_ticket: Optional[int],
) -> list[dict[str, Any]]:
    """Return all qualifying cabin/split-cabin match candidates for a single live flight."""
    cabin_info: list[dict[str, Any]] = []
    for cab in preferred_cabins:
        prefix = cab.lower()
        seats = int(row.get(f"{prefix}_award_seats") or 0)
        is_two_plus = bool(row.get(f"{prefix}_seats_is_two_plus"))
        pts_raw = row.get(f"{prefix}_points_per_pax")
        pts = int(pts_raw) if pts_raw is not None else None
        if max_points_per_ticket is not None and pts is not None and pts > int(max_points_per_ticket):
            continue
        if seats > 0:
            cabin_info.append(
                {
                    "cabin": cab,
                    "seats": seats,
                    "is_two_plus": is_two_plus,
                    "points_per_pax": pts,
                }
            )
    if not cabin_info:
        return []

    candidates: list[dict[str, Any]] = []

    # 1. Exact match (required_seats <= 2)
    if required_seats <= 2:
        for ci in cabin_info:
            if ci["seats"] >= required_seats:
                is_tp = bool(ci["is_two_plus"] or ci["seats"] >= 2)
                tier = "2+" if is_tp else "1"
                candidates.append(
                    {
                        "match_strategy": "EXACT_CABIN_BONUS",
                        "matched_cabin": ci["cabin"],
                        "seats": ci["seats"],
                        "is_two_plus": is_tp,
                        "seat_tier": tier,
                        "requires_two_plus_verification": False,
                        "points_per_pax": ci["points_per_pax"],
                    }
                )
    else:
        # 2. Single-cabin 2+ match (required_seats >= 3)
        for ci in cabin_info:
            if ci["is_two_plus"]:
                candidates.append(
                    {
                        "match_strategy": "TWO_PLUS_SINGLE_CABIN",
                        "matched_cabin": ci["cabin"],
                        "seats": max(2, ci["seats"]),
                        "is_two_plus": True,
                        "seat_tier": "2+",
                        "requires_two_plus_verification": True,
                        "points_per_pax": ci["points_per_pax"],
                    }
                )

        # 3. Split-cabin match (required_seats >= 3 and allow_split_cabin)
        if allow_split_cabin and len(cabin_info) >= 2:
            total_reported = sum(ci["seats"] for ci in cabin_info)
            two_plus_cnt = sum(1 for ci in cabin_info if ci["is_two_plus"])
            if total_reported >= min(required_seats, 4) or two_plus_cnt >= 2:
                cabs_str = "+".join(ci["cabin"] for ci in cabin_info)
                min_pts = min(
                    (ci["points_per_pax"] for ci in cabin_info if ci["points_per_pax"] is not None),
                    default=None,
                )
                candidates.append(
                    {
                        "match_strategy": "SPLIT_CABIN_BONUS",
                        "matched_cabin": cabs_str,
                        "seats": total_reported,
                        "is_two_plus": True,
                        "seat_tier": "2+",
                        "requires_two_plus_verification": True,
                        "points_per_pax": min_pts,
                    }
                )

    candidates.sort(
        key=lambda c: (
            0 if c["match_strategy"] != "SPLIT_CABIN_BONUS" else 1,
            0 if c["seat_tier"] == "2+" else 1,
            c["points_per_pax"] if c["points_per_pax"] is not None else 10**9,
            preferred_cabins.index(c["matched_cabin"]) if c["matched_cabin"] in preferred_cabins else 99,
        )
    )
    return candidates


def _is_flight_blocked_by_tlv_yom_kippur(fl: dict[str, Any], origin_iata: str = "TLV") -> bool:
    """ALWAYS filter flights departing or arriving at TLV during Ben Gurion Yom Kippur closure.

    Staying abroad across Yom Kippur (departing before Yom Kippur and returning after) is ALLOWED.
    """
    orig_u = str(origin_iata or "TLV").strip().upper()
    if orig_u != "TLV":
        return False

    fl_orig = str(fl.get("origin_iata") or "").strip().upper()
    fl_dest = str(fl.get("destination_iata") or "").strip().upper()
    fl_date_str = str(fl.get("flight_date") or "")[:10]
    if not _ISO_DATE_RE.match(fl_date_str):
        return False
    fl_d = date.fromisoformat(fl_date_str)
    dep_time = fl.get("departure_time_local")
    arr_time = fl.get("arrival_time_local")

    # Outbound departing TLV
    if fl_orig == "TLV":
        if IsraeliWorkplaceCalendarService.is_tlv_yom_kippur_closure(fl_d, dep_time or None):
            return True

    # Inbound arriving TLV (including overnight crossing midnight into yk_eve/yk_day)
    if fl_dest == "TLV":
        dep_mins = _parse_hhmm_minutes(dep_time)
        arr_mins = _parse_hhmm_minutes(arr_time)
        arr_d = (
            fl_d + timedelta(days=1)
            if (dep_mins is not None and arr_mins is not None and arr_mins < dep_mins)
            else fl_d
        )
        if IsraeliWorkplaceCalendarService.is_tlv_yom_kippur_closure(arr_d, arr_time or None):
            return True

    return False


def _is_shabbat_flight(
    flight_date_str: str,
    dep_time_local: Optional[str],
    arrival_time_local: Optional[str] = None,
) -> bool:
    """Shabbat filter (Friday dep >= 14:00 or arr >= 14:00 or overnight, Saturday dep < 20:30 or daytime arr < 20:30)."""
    try:
        d = date.fromisoformat(str(flight_date_str)[:10])
    except ValueError:
        return False
    wd = d.weekday()  # Mon=0 .. Thu=3, Fri=4, Sat=5
    dep_mins = _parse_hhmm_minutes(dep_time_local)
    arr_mins = _parse_hhmm_minutes(arrival_time_local)

    if wd == 3:  # Thursday overnight landing on Friday afternoon
        if dep_mins is not None and arr_mins is not None and arr_mins < dep_mins and arr_mins >= 14 * 60:
            return True
    if wd == 4:  # Friday
        if dep_mins is None:
            return True
        if dep_mins >= 14 * 60:
            return True
        if arr_mins is not None:
            if arr_mins >= 14 * 60 or arr_mins < dep_mins:
                return True
    if wd == 5:  # Saturday
        if dep_mins is None or dep_mins < 20 * 60 + 30:
            return True
        if arr_mins is not None and arr_mins >= dep_mins and arr_mins < 20 * 60 + 30:
            return True
    return False


def _build_default_passenger_specs(required_seats: int) -> list[_PassengerSpec]:
    n = max(1, min(8, int(required_seats or 2)))
    return [
        _PassengerSpec(
            passenger_id=f"ADULT_{i}",
            passenger_label=f"מבוגר {i}",
            is_adult=True,
            age_years=35,
            fare_type="ADULT",
            requires_seat=True,
            is_under_12=False,
        )
        for i in range(1, n + 1)
    ]


def _build_one_way_google_flights_url(
    *,
    origin_iata: str,
    dest_iata: str,
    flight_date_str: str,
    required_seats: int,
    primary_cabin: str,
) -> str:
    orig_place = resolve_google_flights_place_name(origin_iata)
    dest_place = resolve_google_flights_place_name(dest_iata)
    n = max(1, min(8, int(required_seats or 2)))
    pax_phrase = "1 adult" if n == 1 else f"{n} adults"
    norm_cab = str(primary_cabin or "ECONOMY").split("+", 1)[0].strip().upper()
    cabin_phrase = ""
    if norm_cab == "BUSINESS":
        cabin_phrase = " business class"
    elif norm_cab == "PREMIUM":
        cabin_phrase = " premium economy"
    q = f"One way flights to {dest_place} from {orig_place} on {flight_date_str} with {pax_phrase}{cabin_phrase} nonstop"
    params = [("q", q), ("curr", "USD"), ("gl", "IL"), ("hl", "en")]
    return f"https://www.google.com/travel/flights?{urllib.parse.urlencode(params)}"


def _alert_canonical_key(
    *,
    origin_iata: str,
    expanded_airport_iatas: list[str],
    window_start_date: str,
    window_end_date: str,
    min_trip_nights: int,
    max_trip_nights: int,
    required_seats: int,
    preferred_cabins: list[str],
    match_direction: str,
) -> tuple[Any, ...]:
    norm_dir = str(match_direction or "BOTH_DIRECTIONS").strip().upper()
    if norm_dir in ("OUTBOUND_ONLY", "INBOUND_ONLY"):
        norm_min_nights = 0
        norm_max_nights = 0
    else:
        norm_min_nights = int(min_trip_nights)
        norm_max_nights = int(max_trip_nights)
    return (
        str(origin_iata or "TLV").strip().upper(),
        tuple(sorted(str(x).strip().upper() for x in expanded_airport_iatas)),
        str(window_start_date)[:10],
        str(window_end_date)[:10],
        norm_min_nights,
        norm_max_nights,
        int(required_seats),
        tuple(sorted(str(c).strip().upper() for c in preferred_cabins)),
        norm_dir,
    )


def _match_rank_key(m: dict[str, Any]) -> tuple[Any, ...]:
    is_ow = 0 if m.get("match_type") == "ROUND_TRIP" else 1
    tier_rank = 0 if m.get("seat_tier") == "2+" else 1
    metro_rank = 0 if not m.get("is_cross_airport_metro") else 1
    pts_val = m.get("min_points_per_bonus_ticket")
    pts_rank = int(pts_val) if pts_val is not None else 10**9
    dep_or_ret = str(m.get("departure_date") or m.get("return_date") or "9999-99-99")
    ret_d = str(m.get("return_date") or "9999-99-99")
    dest = str(m.get("destination_iata") or "")
    return (is_ow, tier_rank, metro_rank, pts_rank, dep_or_ret, ret_d, dest)


class AlertService:
    """Manages account-linked Bonus-Seat Hunter watchlists, live evaluation, email delivery, and RFC 8058 unsubscribe."""

    def __init__(
        self,
        repository: SQLiteRepository,
        share_email_service: ShareEmailService,
        analytics_service: Optional[AnalyticsService] = None,
        planner_service: Optional[Any] = None,
    ) -> None:
        self.repository = repository
        self.share_email_service = share_email_service
        self.analytics_service = analytics_service
        self.planner_service = planner_service

    # ------------------------------------------------------------------
    # Stable HMAC Unsubscribe Token Helpers
    # ------------------------------------------------------------------
    def _get_unsubscribe_hmac_secret(self) -> bytes:
        secret = (
            os.environ.get("ALERT_UNSUBSCRIBE_SECRET", "").strip()
            or os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
            or os.environ.get("SMTP_PASSWORD", "").strip()
            or f"fvp-local-unsub-key:{self.repository.db_path}"
        )
        return secret.encode("utf-8")

    def _derive_unsubscribe_token(self, alert_id: str, user_id: str, version: int = 1) -> str:
        digest = hmac.new(
            self._get_unsubscribe_hmac_secret(),
            f"alert-unsub:v{version}:{alert_id}:{user_id}".encode("utf-8"),
            hashlib.sha256,
        ).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    # ------------------------------------------------------------------
    # Sync Diagnostics, Consent & Duplicate Helpers
    # ------------------------------------------------------------------
    def _get_live_sync_health(self) -> tuple[Optional[str], Optional[float], str]:
        """Return `(last_bonus_sync_at, last_sync_age_hours, sync_health_status)` for live inventory only."""
        try:
            diag = self.repository.get_bonus_sync_diagnostics()
        except Exception:
            return None, None, "empty"
        if str(diag.get("inventory_source") or "").upper() != "LIVE":
            return None, None, "empty"
        return (
            diag.get("last_synced_at_utc"),
            diag.get("last_sync_age_hours"),
            str(diag.get("overall_status") or "empty"),
        )

    @staticmethod
    def _find_duplicate_alert_id(
        conn: Any,
        *,
        user_id: str,
        canonical_key: tuple[Any, ...],
        exclude_alert_id: Optional[str] = None,
    ) -> Optional[str]:
        rows = conn.execute(
            """
            SELECT id, origin_iata, expanded_airport_iatas_json, window_start_date, window_end_date,
                   min_trip_nights, max_trip_nights, required_seats, preferred_cabins_json, match_direction
            FROM saved_alerts
            WHERE user_id = ? AND status IN ('ACTIVE', 'TRIGGERED')
            """,
            (user_id,),
        ).fetchall()
        for r in rows:
            rid = str(r["id"])
            if exclude_alert_id and rid == exclude_alert_id:
                continue
            r_key = _alert_canonical_key(
                origin_iata=str(r["origin_iata"] or "TLV"),
                expanded_airport_iatas=json.loads(str(r["expanded_airport_iatas_json"] or "[]")),
                window_start_date=str(r["window_start_date"]),
                window_end_date=str(r["window_end_date"]),
                min_trip_nights=int(r["min_trip_nights"]),
                max_trip_nights=int(r["max_trip_nights"]),
                required_seats=int(r["required_seats"]),
                preferred_cabins=json.loads(str(r["preferred_cabins_json"] or '["ECONOMY"]')),
                match_direction=str(r["match_direction"] or "BOTH_DIRECTIONS"),
            )
            if r_key == canonical_key:
                return rid
        return None

    @staticmethod
    def _ensure_email_consent_if_needed(
        conn: Any,
        *,
        user_id: str,
        notify_email: bool,
        enable_notifications: bool,
        now_iso: str,
    ) -> bool:
        """Enforce docs/08 §4.4 consent matrix; return effective `users.notifications_enabled`."""
        u_row = conn.execute(
            "SELECT email, email_verified, notification_email, notifications_enabled, notification_preferences_json FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if u_row is None:
            raise AlertError(401, "Authenticated user not found.", error_code="unauthorized")

        notif_enabled = int(u_row["notifications_enabled"] or 0) == 1
        if not notify_email:
            return notif_enabled

        if int(u_row["email_verified"] or 0) != 1:
            raise AlertError(
                403,
                "Verified Gmail address is required for email alerts.",
                error_code="email_not_verified",
                message_he="נדרשת כתובת Gmail מאומתת כדי להפעיל התראות מייל.",
            )

        if not notif_enabled:
            if not enable_notifications:
                raise AlertError(
                    409,
                    "Explicit email notification opt-in is required before enabling bonus-seat email alerts.",
                    error_code="notifications_opt_in_required",
                    message_he="נדרש אישור מפורש לקבלת התראות במייל לפני הפעלת מייל לצייד הבונוסים (ניתן גם להפעיל מעקב באתר בלבד).",
                )
            try:
                prefs = json.loads(str(u_row["notification_preferences_json"] or "{}"))
                if not isinstance(prefs, dict):
                    prefs = {}
            except Exception:
                prefs = {}
            prefs["award_seat_alerts"] = True
            conn.execute(
                """
                UPDATE users
                SET notifications_enabled = 1,
                    notification_preferences_json = ?,
                    notification_consent_updated_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(prefs, ensure_ascii=False), now_iso, now_iso, user_id),
            )
            return True
        return True

    @staticmethod
    def _fetch_last_delivery(conn: Any, alert_id: str) -> Optional[dict[str, Any]]:
        deliv = conn.execute(
            """
            SELECT id, delivery_status, retry_count, error_code, sent_at
            FROM alert_deliveries
            WHERE alert_id = ?
            ORDER BY sent_at DESC
            LIMIT 1
            """,
            (alert_id,),
        ).fetchone()
        if deliv is None:
            return None
        return {
            "id": str(deliv["id"]),
            "delivery_status": str(deliv["delivery_status"]),
            "retry_count": int(deliv["retry_count"] or 0),
            "error_code": deliv["error_code"],
            "sent_at": str(deliv["sent_at"]),
        }

    # ------------------------------------------------------------------
    # Row Serialization
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_alert(
        row: Any,
        last_delivery: Optional[dict[str, Any]] = None,
        live_matches: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        rd = dict(row)
        status = str(rd["status"])
        h_code = rd.get("holiday_code")
        h_label = _HOLIDAY_LABELS_HE.get(str(h_code or ""), h_code) if h_code else None
        matches_list = list(live_matches) if live_matches is not None else []
        live_cnt = int(rd.get("live_matches_count") or 0)
        if live_matches is not None:
            live_cnt = len(matches_list)
        last_matched_fp = rd.get("last_matched_fingerprint")
        last_seen_fp = rd.get("last_seen_match_fingerprint")
        has_unseen = bool(
            status == "TRIGGERED"
            and live_cnt > 0
            and last_matched_fp
            and str(last_matched_fp) != str(last_seen_fp or "")
        )
        return {
            "id": str(rd["id"]),
            "alert_name": str(rd["alert_name"] or ""),
            "origin_iata": str(rd["origin_iata"] or "TLV"),
            "destination_iatas": json.loads(str(rd["destination_iatas_json"] or "[]")),
            "expanded_airport_iatas": json.loads(str(rd["expanded_airport_iatas_json"] or "[]")),
            "date_selection_mode": str(rd["date_selection_mode"]),
            "holiday_code": h_code,
            "holiday_label_he": h_label,
            "target_year": rd.get("target_year"),
            "window_start_date": str(rd["window_start_date"]),
            "window_end_date": str(rd["window_end_date"]),
            "min_trip_nights": int(rd["min_trip_nights"]),
            "max_trip_nights": int(rd["max_trip_nights"]),
            "required_seats": int(rd["required_seats"]),
            "match_direction": str(rd["match_direction"]),
            "preferred_cabins": json.loads(str(rd["preferred_cabins_json"] or '["ECONOMY"]')),
            "allow_split_cabin": bool(rd["allow_split_cabin"]),
            "include_sundor_flights": bool(rd["include_sundor_flights"]),
            "avoid_shabbat_and_yom_kippur": bool(rd["avoid_shabbat_and_yom_kippur"]),
            "max_points_per_ticket": rd.get("max_points_per_ticket"),
            "created_from_zero_bonus": bool(rd["created_from_zero_bonus"]),
            "notify_email": bool(rd.get("notify_email", 1)),
            "cooldown_hours": int(rd["cooldown_hours"]),
            "status": status,
            "live_matches_count": live_cnt,
            "has_unseen_matches": has_unseen,
            "last_checked_at": rd.get("last_checked_at"),
            "last_matched_at": rd.get("last_matched_at"),
            "last_matched_fingerprint": last_matched_fp,
            "last_seen_match_fingerprint": last_seen_fp,
            "last_notified_at": rd.get("last_notified_at"),
            "notification_count": int(rd.get("notification_count") or 0),
            "last_delivery": last_delivery,
            "live_matches": matches_list,
            "created_at": str(rd["created_at"]),
            "updated_at": str(rd["updated_at"]),
        }

    # ------------------------------------------------------------------
    # Phase A: Live Match Resolution & State Sync (Decoupled from Email)
    # ------------------------------------------------------------------
    def _resolve_live_matches_with_pool(
        self,
        conn: Any,
        alert_row: dict[str, Any],
        *,
        now_iso: str,
        today_str: str,
    ) -> tuple[list[dict[str, Any]], Optional[str], list[dict[str, Any]]]:
        """Resolve and rank live matches (bounded to `_MAX_RESOLVED_MATCHES`), returning `(top_6, match_fp, all_ranked)`."""
        origin_iata = str(alert_row.get("origin_iata") or "TLV").strip().upper()
        expanded_json = str(alert_row.get("expanded_airport_iatas_json") or "[]")
        cabins_json = str(alert_row.get("preferred_cabins_json") or '["ECONOMY"]')
        pref_cabins = json.loads(cabins_json)
        win_start = str(alert_row["window_start_date"])[:10]
        win_end = str(alert_row["window_end_date"])[:10]
        match_dir = str(alert_row.get("match_direction") or "BOTH_DIRECTIONS").strip().upper()
        include_sundor = 1 if bool(alert_row.get("include_sundor_flights", 1)) else 0
        avoid_shabbat = bool(alert_row.get("avoid_shabbat_and_yom_kippur", 0))
        req_seats = int(alert_row.get("required_seats") or 2)
        allow_split = bool(alert_row.get("allow_split_cabin", 1))
        max_pts = alert_row.get("max_points_per_ticket")
        min_n = int(alert_row.get("min_trip_nights") or 4)
        max_n = int(alert_row.get("max_trip_nights") or 10)
        h_code = alert_row.get("holiday_code")

        rows = conn.execute(
            """
            SELECT
                f.id AS flight_id,
                f.direction,
                f.origin_iata,
                f.destination_iata,
                f.flight_number,
                f.operating_carrier,
                f.flight_date,
                f.departure_time_local,
                f.arrival_time_local,
                f.fetched_at,
                f.economy_award_seats,
                f.economy_seats_is_two_plus,
                f.economy_points_per_pax,
                f.premium_award_seats,
                f.premium_seats_is_two_plus,
                f.premium_points_per_pax,
                f.business_award_seats,
                f.business_seats_is_two_plus,
                f.business_points_per_pax
            FROM elal_bonus_availability f
            WHERE f.flight_date BETWEEN :win_start AND :win_end
              AND f.flight_date >= :today_date
              AND f.expires_at >= :now_iso
              AND f.source_url LIKE '%#live%'
              AND (:include_sundor = 1 OR f.operating_carrier != '2U')
              AND (
                  (f.direction = 'OUTBOUND' AND :match_dir != 'INBOUND_ONLY' AND f.origin_iata = :origin_iata AND EXISTS (
                      SELECT 1 FROM json_each(:expanded_json) jd
                      WHERE UPPER(CAST(jd.value AS TEXT)) = f.destination_iata
                  ))
                  OR
                  (f.direction = 'INBOUND' AND :match_dir != 'OUTBOUND_ONLY' AND f.destination_iata = :origin_iata AND EXISTS (
                      SELECT 1 FROM json_each(:expanded_json) jd
                      WHERE UPPER(CAST(jd.value AS TEXT)) = f.origin_iata
                  ))
              )
              AND (
                  (f.economy_award_seats > 0 AND EXISTS (SELECT 1 FROM json_each(:cabins_json) jc WHERE UPPER(CAST(jc.value AS TEXT)) = 'ECONOMY'))
                  OR (f.premium_award_seats > 0 AND EXISTS (SELECT 1 FROM json_each(:cabins_json) jc WHERE UPPER(CAST(jc.value AS TEXT)) = 'PREMIUM'))
                  OR (f.business_award_seats > 0 AND EXISTS (SELECT 1 FROM json_each(:cabins_json) jc WHERE UPPER(CAST(jc.value AS TEXT)) = 'BUSINESS'))
              )
            ORDER BY f.flight_date ASC, f.departure_time_local ASC
            """,
            {
                "win_start": win_start,
                "win_end": win_end,
                "today_date": today_str,
                "now_iso": now_iso,
                "include_sundor": include_sundor,
                "origin_iata": origin_iata,
                "expanded_json": expanded_json,
                "match_dir": match_dir,
                "cabins_json": cabins_json,
            },
        ).fetchall()

        matched_out: list[dict[str, Any]] = []
        matched_in: list[dict[str, Any]] = []

        for r in rows:
            fl = dict(r)
            # ALWAYS block TLV Yom Kippur closure regardless of avoid_shabbat_and_yom_kippur
            if _is_flight_blocked_by_tlv_yom_kippur(fl, origin_iata=origin_iata):
                continue
            # Filter Shabbat only when user opted in
            if avoid_shabbat and _is_shabbat_flight(
                str(fl["flight_date"]),
                fl.get("departure_time_local"),
                fl.get("arrival_time_local"),
            ):
                continue
            cands = _seat_match_candidates_for_flight(
                fl,
                required_seats=req_seats,
                preferred_cabins=pref_cabins,
                allow_split_cabin=allow_split,
                max_points_per_ticket=max_pts,
            )
            if not cands:
                continue
            leg_entry = {
                "flight_id": str(fl["flight_id"]),
                "direction": str(fl["direction"]).upper(),
                "origin_iata": str(fl["origin_iata"]).upper(),
                "destination_iata": str(fl["destination_iata"]).upper(),
                "flight_number": str(fl["flight_number"]),
                "operating_carrier": str(fl.get("operating_carrier") or "LY"),
                "flight_date": str(fl["flight_date"])[:10],
                "departure_time_local": fl.get("departure_time_local"),
                "arrival_time_local": fl.get("arrival_time_local"),
                "fetched_at": str(fl.get("fetched_at") or "").strip(),
                "candidates": cands,
            }
            if leg_entry["direction"] == "OUTBOUND":
                matched_out.append(leg_entry)
            else:
                matched_in.append(leg_entry)

        pax_specs = _build_default_passenger_specs(req_seats)

        def _leg_public_dict(leg: dict[str, Any]) -> dict[str, Any]:
            return {
                "flight_number": leg["flight_number"],
                "operating_carrier": leg["operating_carrier"],
                "origin_iata": leg["origin_iata"],
                "destination_iata": leg["destination_iata"],
                "flight_date": leg["flight_date"],
                "departure_time_local": leg["departure_time_local"],
                "arrival_time_local": leg["arrival_time_local"],
            }

        def _build_rt_match(
            ob: dict[str, Any],
            ib: dict[str, Any],
            ob_c: dict[str, Any],
            ib_c: dict[str, Any],
            nights: int,
            combined_pts: Optional[int],
        ) -> dict[str, Any]:
            dest_iata = ob["destination_iata"]
            ret_orig = ib["origin_iata"]
            is_cross = dest_iata != ret_orig
            city_he, city_en = _resolve_city_names(dest_iata)
            cab_str = (
                ob_c["matched_cabin"]
                if ob_c["matched_cabin"] == ib_c["matched_cabin"]
                else f"{ob_c['matched_cabin']}+{ib_c['matched_cabin']}"
            )
            primary_cab = str(ob_c["matched_cabin"]).split("+", 1)[0]
            tier = "2+" if (ob_c["seat_tier"] == "2+" and ib_c["seat_tier"] == "2+") else "1"
            req_verify = bool(ob_c["requires_two_plus_verification"] or ib_c["requires_two_plus_verification"])
            if "SPLIT_CABIN_BONUS" in (ob_c["match_strategy"], ib_c["match_strategy"]):
                strat = "SPLIT_CABIN_BONUS"
            elif req_verify:
                strat = "TWO_PLUS_SINGLE_CABIN"
            else:
                strat = "EXACT_CABIN_BONUS"

            dep_d = date.fromisoformat(ob["flight_date"])
            ret_d = date.fromisoformat(ib["flight_date"])
            gf_url = build_elal_google_flights_url(
                origin_iata,
                dest_iata,
                ret_orig,
                dep_d,
                ret_d,
                pax_specs,
                primary_cabin=primary_cab,
            )
            ob_pub = _leg_public_dict(ob)
            ib_pub = _leg_public_dict(ib)
            ob_dt = _parse_iso_utc(ob.get("fetched_at"))
            ib_dt = _parse_iso_utc(ib.get("fetched_at"))
            verified_at = (
                _format_iso_utc(min(ob_dt, ib_dt))
                if (ob_dt is not None and ib_dt is not None)
                else None
            )

            proposal_dict: dict[str, Any] = {
                "id": f"hunter-{dest_iata.lower()}-{ob['flight_date']}-{ib['flight_date']}",
                "associated_holiday_codes": [h_code] if h_code else [],
                "holiday_code": h_code,
                "origin_iata": origin_iata,
                "destination_iata": dest_iata,
                "return_origin_iata": ret_orig,
                "destination_city_he": city_he,
                "destination_city_en": city_en,
                "departure_date": ob["flight_date"],
                "return_date": ib["flight_date"],
                "trip_nights": nights,
                "primary_cabin": primary_cab,
                "preferred_cabins": list(pref_cabins),
                "seated_passengers_count": req_seats,
                "itinerary": {
                    "origin_iata": origin_iata,
                    "destination_iata": dest_iata,
                    "return_origin_iata": ret_orig,
                    "destination_city_he": city_he,
                    "destination_city_en": city_en,
                    "departure_date": ob["flight_date"],
                    "return_date": ib["flight_date"],
                    "trip_nights": nights,
                    "primary_cabin": primary_cab,
                    "preferred_cabins": list(pref_cabins),
                    "bonus_direction_coverage": "BOTH_DIRECTIONS",
                    "fulfillment_strategy": (
                        "SPLIT_CABIN_BONUS"
                        if (strat == "SPLIT_CABIN_BONUS" or ob_c["matched_cabin"] != ib_c["matched_cabin"])
                        else "FULL_BONUS_SAME_CABIN"
                    ),
                    "seated_passengers_count": req_seats,
                    "outbound_bonus_id": ob["flight_id"],
                    "inbound_bonus_id": ib["flight_id"],
                    "outbound_bonus_seats": ob_c["seats"],
                    "inbound_bonus_seats": ib_c["seats"],
                    "outbound_bonus_seats_is_two_plus": ob_c["is_two_plus"],
                    "inbound_bonus_seats_is_two_plus": ib_c["is_two_plus"],
                    "min_points_per_bonus_ticket": combined_pts,
                    "min_points_per_ticket": combined_pts,
                    "min_points_basis": "ROUND_TRIP",
                    "total_matmid_points": (combined_pts * req_seats) if combined_pts else 0,
                    "outbound_legs": [
                        {
                            **ob_pub,
                            "departure_date": ob["flight_date"],
                        }
                    ],
                    "inbound_legs": [
                        {
                            **ib_pub,
                            "departure_date": ib["flight_date"],
                        }
                    ],
                    "booking_deep_link_url": _ELAL_BOOKING_URL,
                    "elal_google_flights_url": gf_url,
                    "rbddataclients_verify_url": _ELAL_BOOKING_URL,
                },
            }

            return {
                "match_type": "ROUND_TRIP",
                "destination_iata": dest_iata,
                "return_origin_iata": ret_orig,
                "is_cross_airport_metro": is_cross,
                "destination_city_he": city_he,
                "destination_city_en": city_en,
                "departure_date": ob["flight_date"],
                "return_date": ib["flight_date"],
                "trip_nights": nights,
                "cabin": cab_str,
                "match_strategy": strat,
                "outbound_flight": ob_pub,
                "inbound_flight": ib_pub,
                "outbound_seats": ob_c["seats"],
                "inbound_seats": ib_c["seats"],
                "outbound_is_two_plus": ob_c["is_two_plus"],
                "inbound_is_two_plus": ib_c["is_two_plus"],
                "seat_tier": tier,
                "requires_two_plus_verification": req_verify,
                "min_points_per_bonus_ticket": combined_pts,
                "min_points_basis": "ROUND_TRIP",
                "booking_url": _ELAL_BOOKING_URL,
                "google_flights_url": gf_url,
                "verified_at": verified_at,
                "fp_token": f"RT:{ob['flight_id']}:{ob_c['seat_tier']}|{ib['flight_id']}:{ib_c['seat_tier']}",
                "proposal": proposal_dict,
            }

        def _build_ow_match(leg: dict[str, Any], cand: dict[str, Any]) -> dict[str, Any]:
            is_ob = leg["direction"] == "OUTBOUND"
            dest_iata = leg["destination_iata"] if is_ob else leg["origin_iata"]
            city_he, city_en = _resolve_city_names(dest_iata)
            leg_pub = _leg_public_dict(leg)
            v_dt = _parse_iso_utc(leg.get("fetched_at"))
            verified_at = _format_iso_utc(v_dt)
            gf_url = _build_one_way_google_flights_url(
                origin_iata=leg["origin_iata"],
                dest_iata=leg["destination_iata"],
                flight_date_str=leg["flight_date"],
                required_seats=req_seats,
                primary_cabin=cand["matched_cabin"],
            )
            return {
                "match_type": "ONE_WAY",
                "destination_iata": dest_iata,
                "return_origin_iata": None if is_ob else leg["origin_iata"],
                "is_cross_airport_metro": False,
                "destination_city_he": city_he,
                "destination_city_en": city_en,
                "departure_date": leg["flight_date"] if is_ob else None,
                "return_date": None if is_ob else leg["flight_date"],
                "trip_nights": None,
                "cabin": cand["matched_cabin"],
                "match_strategy": cand["match_strategy"],
                "outbound_flight": leg_pub if is_ob else None,
                "inbound_flight": None if is_ob else leg_pub,
                "outbound_seats": cand["seats"] if is_ob else None,
                "inbound_seats": None if is_ob else cand["seats"],
                "outbound_is_two_plus": cand["is_two_plus"] if is_ob else False,
                "inbound_is_two_plus": False if is_ob else cand["is_two_plus"],
                "seat_tier": cand["seat_tier"],
                "requires_two_plus_verification": cand["requires_two_plus_verification"],
                "min_points_per_bonus_ticket": cand["points_per_pax"],
                "min_points_basis": "ONE_WAY",
                "booking_url": _ELAL_BOOKING_URL,
                "google_flights_url": gf_url,
                "verified_at": verified_at,
                "fp_token": f"OW:{leg['flight_id']}:{cand['seat_tier']}",
                "proposal": None,
            }

        def _collect_rt_pairs() -> tuple[list[dict[str, Any]], set[str]]:
            rt_matches: list[dict[str, Any]] = []
            paired_ids: set[str] = set()
            for ob in matched_out:
                ob_d = date.fromisoformat(ob["flight_date"])
                for ib in matched_in:
                    if not _are_same_metro(ob["destination_iata"], ib["origin_iata"]):
                        continue
                    ib_d = date.fromisoformat(ib["flight_date"])
                    nights = (ib_d - ob_d).days
                    if not (min_n <= nights <= max_n):
                        continue
                    # Pick best (ob_cand, ib_cand) satisfying RT max_points_per_ticket
                    best_combo: Optional[tuple[tuple[Any, ...], dict[str, Any], dict[str, Any], Optional[int]]] = None
                    for ob_c in ob["candidates"]:
                        for ib_c in ib["candidates"]:
                            if not allow_split and ob_c["matched_cabin"] != ib_c["matched_cabin"]:
                                continue
                            p_ob = ob_c["points_per_pax"]
                            p_ib = ib_c["points_per_pax"]
                            if p_ob is not None and p_ib is not None:
                                comb_pts: Optional[int] = p_ob + p_ib
                            elif p_ob is not None or p_ib is not None:
                                comb_pts = p_ob if p_ob is not None else p_ib
                            else:
                                comb_pts = None
                            if max_pts is not None and comb_pts is not None and comb_pts > int(max_pts):
                                continue
                            combo_tier = 0 if (ob_c["seat_tier"] == "2+" and ib_c["seat_tier"] == "2+") else 1
                            same_cab = 0 if ob_c["matched_cabin"] == ib_c["matched_cabin"] else 1
                            split_pen = (
                                1
                                if "SPLIT_CABIN_BONUS" in (ob_c["match_strategy"], ib_c["match_strategy"])
                                else 0
                            )
                            pts_sort = comb_pts if comb_pts is not None else 10**9
                            rank = (combo_tier, same_cab, split_pen, pts_sort)
                            if best_combo is None or rank < best_combo[0]:
                                best_combo = (rank, ob_c, ib_c, comb_pts)
                    if best_combo is not None:
                        _, ob_c, ib_c, comb_pts = best_combo
                        rt_matches.append(_build_rt_match(ob, ib, ob_c, ib_c, nights, comb_pts))
                        paired_ids.add(ob["flight_id"])
                        paired_ids.add(ib["flight_id"])
            return rt_matches, paired_ids

        all_matches: list[dict[str, Any]] = []
        if match_dir == "BOTH_DIRECTIONS":
            rt_matches, _ = _collect_rt_pairs()
            all_matches.extend(rt_matches)
        elif match_dir == "OUTBOUND_ONLY":
            for ob in matched_out:
                all_matches.append(_build_ow_match(ob, ob["candidates"][0]))
        elif match_dir == "INBOUND_ONLY":
            for ib in matched_in:
                all_matches.append(_build_ow_match(ib, ib["candidates"][0]))
        else:  # ANY_DIRECTION
            rt_matches, paired_ids = _collect_rt_pairs()
            all_matches.extend(rt_matches)
            for leg in matched_out + matched_in:
                if leg["flight_id"] not in paired_ids:
                    all_matches.append(_build_ow_match(leg, leg["candidates"][0]))

        if not all_matches:
            return [], None, []

        # Rank ALL matches BEFORE bounding to _MAX_RESOLVED_MATCHES and slicing top 6 for Phase A
        all_matches.sort(key=_match_rank_key)
        ranked_pool = all_matches[:_MAX_RESOLVED_MATCHES]
        top_matches = ranked_pool[:6]
        fp_tokens = sorted(str(m["fp_token"]) for m in top_matches)
        match_fp = _sha256_hex("|".join(fp_tokens))

        cleaned_pool: list[dict[str, Any]] = [
            {k: v for k, v in m.items() if not k.startswith("_")} for m in ranked_pool
        ]
        return cleaned_pool[:6], match_fp, cleaned_pool

    def _resolve_live_matches_for_alert(
        self,
        conn: Any,
        alert_row: dict[str, Any],
        *,
        now_iso: str,
        today_str: str,
    ) -> tuple[list[dict[str, Any]], Optional[str]]:
        """Resolve, rank, and slice top-6 live matches for a single alert against `#live` flights."""
        top_matches, match_fp, _ = self._resolve_live_matches_with_pool(
            conn, alert_row, now_iso=now_iso, today_str=today_str
        )
        return top_matches, match_fp

    def _sync_alert_live_state_with_pool(
        self,
        conn: Any,
        alert_row: Any,
        *,
        now_iso: str,
        today_str: str,
        update_last_checked: bool,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], Optional[str], list[dict[str, Any]]]:
        """Phase A state sync for a single alert row, also returning the ranked pool (`<= 200`). Never sends emails."""
        rd = dict(alert_row)
        aid = str(rd["id"])
        curr_status = str(rd["status"])

        if curr_status in ("PAUSED", "EXPIRED"):
            return rd, [], None, []

        # Expire past window
        if str(rd["window_end_date"])[:10] < today_str:
            set_clauses = [
                "status = 'EXPIRED'",
                "live_matches_count = 0",
                "last_matched_fingerprint = NULL",
                "last_seen_match_fingerprint = NULL",
                "baseline_match_tokens_json = NULL",
                "last_matched_at = NULL",
                "updated_at = ?",
            ]
            params: list[Any] = [now_iso]
            if update_last_checked:
                set_clauses.append("last_checked_at = ?")
                params.append(now_iso)
            params.append(aid)
            conn.execute(f"UPDATE saved_alerts SET {', '.join(set_clauses)} WHERE id = ?", params)
            refreshed = conn.execute("SELECT * FROM saved_alerts WHERE id = ?", (aid,)).fetchone()
            rd_refreshed = dict(refreshed)
            rd_refreshed["last_seen_match_fingerprint"] = None
            rd_refreshed["baseline_match_tokens_json"] = None
            return rd_refreshed, [], None, []

        live_matches, match_fp, all_ranked = self._resolve_live_matches_with_pool(
            conn, rd, now_iso=now_iso, today_str=today_str
        )

        prev_status = curr_status
        prev_cnt = int(rd.get("live_matches_count") or 0)
        prev_fp = rd.get("last_matched_fingerprint")
        prev_seen_fp = rd.get("last_seen_match_fingerprint")
        prev_baseline = rd.get("baseline_match_tokens_json")
        prev_matched_at = rd.get("last_matched_at")

        if live_matches and match_fp:
            new_status = "TRIGGERED"
            new_cnt = len(live_matches)
            new_fp: Optional[str] = match_fp
            new_seen_fp: Optional[str] = prev_seen_fp
            new_baseline: Optional[str] = prev_baseline
            new_matched_at: Optional[str] = prev_matched_at if (prev_fp == match_fp and prev_matched_at) else now_iso
        else:
            # Sold-out clearing: return to ACTIVE and clear phantom fingerprint/seen/baseline state/timestamp
            new_status = "ACTIVE"
            new_cnt = 0
            new_fp = None
            new_seen_fp = None
            new_baseline = None
            new_matched_at = None

        state_changed = (
            new_status != prev_status
            or new_cnt != prev_cnt
            or new_fp != prev_fp
            or new_seen_fp != prev_seen_fp
            or new_baseline != prev_baseline
            or new_matched_at != prev_matched_at
        )

        if state_changed or update_last_checked:
            set_clauses = [
                "status = ?",
                "live_matches_count = ?",
                "last_matched_fingerprint = ?",
                "last_seen_match_fingerprint = ?",
                "baseline_match_tokens_json = ?",
                "last_matched_at = ?",
            ]
            params = [new_status, new_cnt, new_fp, new_seen_fp, new_baseline, new_matched_at]
            if update_last_checked:
                set_clauses.append("last_checked_at = ?")
                params.append(now_iso)
            if state_changed:
                set_clauses.append("updated_at = ?")
                params.append(now_iso)
            params.append(aid)
            conn.execute(f"UPDATE saved_alerts SET {', '.join(set_clauses)} WHERE id = ?", params)
            refreshed = conn.execute("SELECT * FROM saved_alerts WHERE id = ?", (aid,)).fetchone()
            rd = dict(refreshed)
            if new_seen_fp is None:
                rd["last_seen_match_fingerprint"] = None
            if new_baseline is None:
                rd["baseline_match_tokens_json"] = None

        return rd, live_matches, match_fp, all_ranked

    def _sync_alert_live_state(
        self,
        conn: Any,
        alert_row: Any,
        *,
        now_iso: str,
        today_str: str,
        update_last_checked: bool,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], Optional[str]]:
        """Phase A state sync for a single alert row. Never sends emails."""
        rd, live_matches, match_fp, _ = self._sync_alert_live_state_with_pool(
            conn,
            alert_row,
            now_iso=now_iso,
            today_str=today_str,
            update_last_checked=update_last_checked,
        )
        return rd, live_matches, match_fp

    # ------------------------------------------------------------------
    # Public Read / Check / Mark-Seen API
    # ------------------------------------------------------------------
    def _collect_user_alerts_envelope(
        self,
        *,
        user_id: str,
        request_headers: Optional[dict[str, str]] = None,
        update_last_checked: bool = False,
    ) -> tuple[dict[str, Any], str]:
        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        today_str = now_dt.date().isoformat()

        with self.repository.connection() as conn:
            u_row = conn.execute(
                "SELECT email, email_verified, notification_email, notifications_enabled FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if u_row is None:
                raise AlertError(401, "User account not found.", error_code="unauthorized")

            raw_rows = conn.execute(
                "SELECT * FROM saved_alerts WHERE user_id = ?",
                (user_id,),
            ).fetchall()

            synced_items: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
            for ar in raw_rows:
                synced_row, live_matches, _ = self._sync_alert_live_state(
                    conn,
                    ar,
                    now_iso=now_iso,
                    today_str=today_str,
                    update_last_checked=update_last_checked,
                )
                synced_items.append((synced_row, live_matches))

            # Sort: TRIGGERED (0) -> ACTIVE (1) -> PAUSED (2) -> EXPIRED (3), then updated_at DESC
            status_order = {"TRIGGERED": 0, "ACTIVE": 1, "PAUSED": 2, "EXPIRED": 3}
            synced_items.sort(key=lambda pair: str(pair[0].get("updated_at") or ""), reverse=True)
            synced_items.sort(key=lambda pair: status_order.get(str(pair[0].get("status") or ""), 3))

            alerts_out: list[dict[str, Any]] = []
            for s_row, live_matches in synced_items:
                last_deliv = self._fetch_last_delivery(conn, str(s_row["id"]))
                alerts_out.append(
                    self._row_to_alert(s_row, last_delivery=last_deliv, live_matches=live_matches)
                )

        last_sync_at, _last_sync_age, sync_health = self._get_live_sync_health()
        total_unseen = sum(1 for a in alerts_out if a["has_unseen_matches"])
        active_cnt = sum(1 for a in alerts_out if a["status"] in ("ACTIVE", "TRIGGERED"))
        matched_cnt = sum(1 for a in alerts_out if a["status"] == "TRIGGERED")
        email_configured = bool(self.share_email_service.is_configured(request_headers))

        envelope = {
            "alerts": alerts_out,
            "total_unseen_matches": total_unseen,
            "active_count": active_cnt,
            "matched_count": matched_cnt,
            "max_active": _MAX_ACTIVE_ALERTS,
            "last_bonus_sync_at": last_sync_at,
            "sync_health_status": sync_health,
            "notifications_enabled": bool(u_row["notifications_enabled"]),
            "email_configured": email_configured,
            "notification_email": str(u_row["notification_email"] or u_row["email"]),
            "email_verified": bool(u_row["email_verified"]),
        }
        return envelope, now_iso

    def list_alerts(
        self,
        *,
        user_id: str,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        envelope, _ = self._collect_user_alerts_envelope(
            user_id=user_id,
            request_headers=request_headers,
            update_last_checked=False,
        )
        return envelope

    def check_alert(
        self,
        *,
        user_id: str,
        alert_id: str,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Run immediate live evaluation (Phase A only, no emails) on a single alert."""
        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        today_str = now_dt.date().isoformat()

        with self.repository.connection() as conn:
            row = conn.execute(
                "SELECT * FROM saved_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()
            if row is None:
                raise AlertError(404, "Alert not found.", error_code="not_found")

            # Idempotent 200 OK no-op on PAUSED or EXPIRED
            if str(row["status"]) in ("PAUSED", "EXPIRED"):
                last_deliv = self._fetch_last_delivery(conn, alert_id)
                alert_dict = self._row_to_alert(row, last_delivery=last_deliv, live_matches=[])
            else:
                synced_row, live_matches, _ = self._sync_alert_live_state(
                    conn,
                    row,
                    now_iso=now_iso,
                    today_str=today_str,
                    update_last_checked=True,
                )
                last_deliv = self._fetch_last_delivery(conn, alert_id)
                alert_dict = self._row_to_alert(
                    synced_row, last_delivery=last_deliv, live_matches=live_matches
                )

        last_sync_at, _, _ = self._get_live_sync_health()
        return {
            "alert": alert_dict,
            "checked_at": now_iso,
            "last_bonus_sync_at": last_sync_at,
        }

    def check_all_alerts(
        self,
        *,
        user_id: str,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Run immediate live evaluation (Phase A only, no emails) on all non-paused alerts of `user_id`."""
        envelope, now_iso = self._collect_user_alerts_envelope(
            user_id=user_id,
            request_headers=request_headers,
            update_last_checked=True,
        )
        envelope["checked_at"] = now_iso
        return envelope

    def mark_alert_seen(self, *, user_id: str, alert_id: str) -> dict[str, Any]:
        """Persist `last_seen_match_fingerprint = last_matched_fingerprint` and recompute unseen count."""
        now_iso = _now_iso()
        with self.repository.connection() as conn:
            row = conn.execute(
                "SELECT id, last_matched_fingerprint FROM saved_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()
            if row is None:
                raise AlertError(404, "Alert not found.", error_code="not_found")
            seen_fp = row["last_matched_fingerprint"]
            conn.execute(
                "UPDATE saved_alerts SET last_seen_match_fingerprint = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (seen_fp, now_iso, alert_id, user_id),
            )
            unseen_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM saved_alerts
                WHERE user_id = ?
                  AND status = 'TRIGGERED'
                  AND live_matches_count > 0
                  AND last_matched_fingerprint IS NOT NULL
                  AND COALESCE(last_seen_match_fingerprint, '') != last_matched_fingerprint
                """,
                (user_id,),
            ).fetchone()
            total_unseen = int(unseen_row["cnt"] or 0) if unseen_row is not None else 0

        return {
            "alert": {
                "id": alert_id,
                "has_unseen_matches": False,
                "last_seen_match_fingerprint": seen_fp,
            },
            "total_unseen_matches": total_unseen,
        }

    # ------------------------------------------------------------------
    # CRUD: Create, Full Update, Delete
    # ------------------------------------------------------------------
    def create_alert(
        self,
        *,
        session: dict[str, Any],
        body: Any,
        request_headers: Optional[dict[str, str]] = None,
        remote_addr: Optional[str] = None,
    ) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise AlertError(422, "Request body must be a JSON object.")
        body = _normalize_alert_input_aliases(body)
        user_id = str(session["user_id"])

        dests, expanded_airports = _validate_alert_destinations(body.get("destination_iatas"))
        cabins = _validate_cabins(body.get("preferred_cabins"))

        origin = _clean_single_line(body.get("origin_iata") or "TLV", 8).upper()
        if len(origin) != 3 or not origin.isalpha():
            raise AlertError(422, "origin_iata must be a 3-letter IATA code.")

        d_mode = str(body.get("date_selection_mode") or "HOLIDAY_DIRECT_INTENT").strip().upper()
        if d_mode not in _VALID_DATE_MODES:
            raise AlertError(422, f"Invalid date_selection_mode: {d_mode!r}", error_code="invalid_dates")

        holiday_code = _clean_single_line(body.get("holiday_code") or "", 64).upper() or None
        target_year_raw = body.get("target_year")
        target_year: Optional[int] = None
        if target_year_raw is not None and target_year_raw != "":
            try:
                target_year = int(target_year_raw)
            except (TypeError, ValueError) as exc:
                raise AlertError(
                    422, "target_year must be an integer between 2025 and 2035.", error_code="invalid_dates"
                ) from exc
            if not (2025 <= target_year <= 2035):
                raise AlertError(422, "target_year must be between 2025 and 2035.", error_code="invalid_dates")

        allow_empty_dates = d_mode == "HOLIDAY_DIRECT_INTENT"
        win_start = _parse_strict_iso_date(
            body.get("window_start_date"),
            "window_start_date",
            allow_empty=allow_empty_dates,
        )
        win_end = _parse_strict_iso_date(
            body.get("window_end_date"),
            "window_end_date",
            allow_empty=allow_empty_dates,
        )
        if (not _ISO_DATE_RE.match(win_start) or not _ISO_DATE_RE.match(win_end)) and d_mode == "HOLIDAY_DIRECT_INTENT":
            if not holiday_code or not target_year:
                raise AlertError(
                    422,
                    "HOLIDAY_DIRECT_INTENT requires holiday_code & target_year (or explicit window_start_date & window_end_date).",
                    error_code="invalid_dates",
                )
            win_start, win_end = _resolve_holiday_window(self.repository, holiday_code, target_year)

        if not _ISO_DATE_RE.match(win_start) or not _ISO_DATE_RE.match(win_end):
            raise AlertError(
                422, "window_start_date and window_end_date must be YYYY-MM-DD.", error_code="invalid_dates"
            )
        try:
            date.fromisoformat(win_start)
            date.fromisoformat(win_end)
        except ValueError as exc:
            raise AlertError(
                422,
                "window_start_date and window_end_date must be valid calendar dates (YYYY-MM-DD).",
                error_code="invalid_dates",
            ) from exc
        if win_end < win_start:
            raise AlertError(
                422, "window_end_date must be >= window_start_date.", error_code="invalid_dates"
            )
        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        today_str = now_dt.date().isoformat()
        if win_end < today_str:
            raise AlertError(
                422,
                "window_end_date must be today or in the future.",
                error_code="invalid_dates",
                message_he="תאריך סיום החלון חייב להיות היום או בעתיד.",
            )

        try:
            min_nights = max(1, min(30, int(body.get("min_trip_nights") if body.get("min_trip_nights") is not None else 4)))
            max_nights_raw = body.get("max_trip_nights")
            max_nights = max(min_nights, min(45, int(max_nights_raw if max_nights_raw is not None else max(10, min_nights))))
            req_seats_raw = body.get("required_seats")
            req_seats = int(req_seats_raw if req_seats_raw is not None else 2)
            cooldown_raw = body.get("cooldown_hours")
            cooldown = int(cooldown_raw if cooldown_raw is not None else 24)
        except (TypeError, ValueError) as exc:
            raise AlertError(422, "Invalid numeric alert parameter.", error_code="invalid_seats") from exc
        if not (1 <= req_seats <= 8):
            raise AlertError(
                422,
                "required_seats must be between 1 and 8.",
                error_code="invalid_seats",
                message_he="מספר המושבים חייב להיות בין 1 ל-8.",
            )
        if not (1 <= cooldown <= 168):
            raise AlertError(422, "cooldown_hours must be between 1 and 168.")

        match_dir = str(body.get("match_direction") or "BOTH_DIRECTIONS").strip().upper()
        if match_dir not in _VALID_DIRECTIONS:
            raise AlertError(422, f"Invalid match_direction: {match_dir!r}")

        max_pts = body.get("max_points_per_ticket")
        if max_pts is not None and max_pts != "":
            try:
                max_pts = int(max_pts)
            except (TypeError, ValueError) as exc:
                raise AlertError(422, "max_points_per_ticket must be a positive integer.") from exc
            if max_pts <= 0:
                raise AlertError(422, "max_points_per_ticket must be > 0.")
        else:
            max_pts = None

        allow_split = bool(body.get("allow_split_cabin", True))
        include_sundor = bool(body.get("include_sundor_flights", True))
        avoid_shabbat = bool(body.get("avoid_shabbat_and_yom_kippur", False))
        from_zero = bool(body.get("created_from_zero_bonus", False))
        notify_email = bool(body.get("notify_email", True))
        enable_notif = body.get("enable_notifications") is True

        alert_name = _clean_single_line(body.get("alert_name") or "", 120)
        if not alert_name:
            dest_lbl_he = ", ".join(_resolve_city_names(d)[0] for d in dests[:3])
            if holiday_code:
                h_lbl = _HOLIDAY_LABELS_HE.get(holiday_code, holiday_code)
                year_suffix = f" {target_year}" if target_year else ""
                alert_name = f"{h_lbl}{year_suffix} · {dest_lbl_he}"[:120]
            else:
                date_span = win_start if win_start == win_end else f"{win_start}–{win_end}"
                alert_name = f"{dest_lbl_he} · {date_span}"[:120]

        alert_id = str(uuid.uuid4())
        raw_unsub_token = self._derive_unsubscribe_token(alert_id, user_id)
        unsub_hash = _sha256_hex(raw_unsub_token)

        canonical_key = _alert_canonical_key(
            origin_iata=origin,
            expanded_airport_iatas=expanded_airports,
            window_start_date=win_start,
            window_end_date=win_end,
            min_trip_nights=min_nights,
            max_trip_nights=max_nights,
            required_seats=req_seats,
            preferred_cabins=cabins,
            match_direction=match_dir,
        )

        with self.repository.connection() as conn:
            effective_notif_enabled = self._ensure_email_consent_if_needed(
                conn,
                user_id=user_id,
                notify_email=notify_email,
                enable_notifications=enable_notif,
                now_iso=now_iso,
            )

            # Duplicate active/triggered alert prevention
            dup_id = self._find_duplicate_alert_id(
                conn, user_id=user_id, canonical_key=canonical_key
            )
            if dup_id is not None:
                raise AlertError(
                    409,
                    "An identical active bonus-seat alert already exists.",
                    error_code="duplicate_alert",
                    message_he="ציד זהה כבר פעיל אצלך",
                    extra={"existing_alert_id": dup_id},
                )

            # Active quota (ACTIVE + TRIGGERED)
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM saved_alerts WHERE user_id = ? AND status IN ('ACTIVE', 'TRIGGERED')",
                (user_id,),
            ).fetchone()
            if int(cnt_row["cnt"] or 0) >= _MAX_ACTIVE_ALERTS:
                raise AlertError(
                    409,
                    f"Maximum of {_MAX_ACTIVE_ALERTS} active bonus-seat alerts reached.",
                    error_code="alert_limit_reached",
                    message_he=f"הגעת לתקרה של {_MAX_ACTIVE_ALERTS} צידים פעילים. ניתן להשהות או למחוק ציד קיים.",
                )

            conn.execute(
                """
                INSERT INTO saved_alerts (
                    id, user_id, alert_name, origin_iata, destination_iatas_json,
                    expanded_airport_iatas_json, date_selection_mode, holiday_code, target_year,
                    window_start_date, window_end_date, min_trip_nights, max_trip_nights,
                    required_seats, match_direction, preferred_cabins_json, allow_split_cabin,
                    include_sundor_flights, avoid_shabbat_and_yom_kippur, max_points_per_ticket,
                    created_from_zero_bonus, notify_email, status, cooldown_hours,
                    unsubscribe_token_sha256, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?)
                """,
                (
                    alert_id,
                    user_id,
                    alert_name,
                    origin,
                    json.dumps(dests, ensure_ascii=False),
                    json.dumps(expanded_airports, ensure_ascii=False),
                    d_mode,
                    holiday_code,
                    target_year,
                    win_start,
                    win_end,
                    min_nights,
                    max_nights,
                    req_seats,
                    match_dir,
                    json.dumps(cabins, ensure_ascii=False),
                    1 if allow_split else 0,
                    1 if include_sundor else 0,
                    1 if avoid_shabbat else 0,
                    max_pts,
                    1 if from_zero else 0,
                    1 if notify_email else 0,
                    cooldown,
                    unsub_hash,
                    now_iso,
                    now_iso,
                ),
            )
            saved_row = conn.execute(
                "SELECT * FROM saved_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()

            # Immediate Phase A live evaluation (send_emails=False)
            synced_row, live_matches, _, all_ranked = self._sync_alert_live_state_with_pool(
                conn,
                saved_row,
                now_iso=now_iso,
                today_str=today_str,
                update_last_checked=True,
            )
            if all_ranked:
                baseline_tokens_json = json.dumps(
                    sorted({str(m["fp_token"]) for m in all_ranked}),
                    ensure_ascii=False,
                )
                conn.execute(
                    "UPDATE saved_alerts SET baseline_match_tokens_json = ? WHERE id = ? AND user_id = ?",
                    (baseline_tokens_json, alert_id, user_id),
                )
                synced_row["baseline_match_tokens_json"] = baseline_tokens_json

        if self.analytics_service is not None:
            self.analytics_service.record_event(
                event_type="alert_created",
                remote_addr=remote_addr,
                request_headers=request_headers,
                user_id=user_id,
                is_authenticated=True,
                destination_iata=dests[0],
                destinations_list=dests,
                holiday_code=holiday_code,
                travel_month=win_start[:7],
                metadata={
                    "created_from_zero_bonus": from_zero,
                    "required_seats": req_seats,
                    "notify_email": notify_email,
                    "immediate_matches_count": len(live_matches),
                },
            )

        res = self._row_to_alert(synced_row, last_delivery=None, live_matches=live_matches)
        res["notifications_enabled"] = effective_notif_enabled
        return res

    def update_alert(
        self,
        *,
        user_id: str,
        alert_id: str,
        body: Any,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise AlertError(422, "Request body must be a JSON object.")
        body = _normalize_alert_input_aliases(body)

        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        today_str = now_dt.date().isoformat()

        with self.repository.connection() as conn:
            # 1. Ownership check FIRST (404 before any validation/quota/duplicate leakage)
            existing = conn.execute(
                "SELECT * FROM saved_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()
            if existing is None:
                raise AlertError(404, "Alert not found.", error_code="not_found")

            ex = dict(existing)
            curr_status = str(ex["status"])

            # Effective values initialized from existing row
            eff_alert_name = str(ex["alert_name"] or "")
            eff_origin = str(ex["origin_iata"] or "TLV")
            eff_dests = json.loads(str(ex["destination_iatas_json"] or "[]"))
            eff_expanded = json.loads(str(ex["expanded_airport_iatas_json"] or "[]"))
            eff_d_mode = str(ex["date_selection_mode"])
            eff_holiday = ex.get("holiday_code")
            eff_year = ex.get("target_year")
            eff_win_start = str(ex["window_start_date"])[:10]
            eff_win_end = str(ex["window_end_date"])[:10]
            eff_min_nights = int(ex["min_trip_nights"])
            eff_max_nights = int(ex["max_trip_nights"])
            eff_req_seats = int(ex["required_seats"])
            eff_match_dir = str(ex["match_direction"])
            eff_cabins = json.loads(str(ex["preferred_cabins_json"] or '["ECONOMY"]'))
            eff_allow_split = bool(ex["allow_split_cabin"])
            eff_sundor = bool(ex["include_sundor_flights"])
            eff_shabbat = bool(ex["avoid_shabbat_and_yom_kippur"])
            eff_max_pts = ex.get("max_points_per_ticket")
            eff_cooldown = int(ex["cooldown_hours"])
            eff_notify_email = bool(ex.get("notify_email", 1))
            eff_status = curr_status

            any_field_touched = False
            criteria_changed = False
            holiday_re_resolve_needed = False

            if "status" in body:
                st = str(body["status"] or "").strip().upper()
                if st not in _VALID_MUTABLE_STATUSES:
                    raise AlertError(422, "status must be ACTIVE or PAUSED.")
                eff_status = st
                any_field_touched = True

            if "alert_name" in body:
                eff_alert_name = _clean_single_line(body["alert_name"] or "", 120)
                any_field_touched = True

            if "origin_iata" in body:
                orig = _clean_single_line(body["origin_iata"] or "TLV", 8).upper()
                if len(orig) != 3 or not orig.isalpha():
                    raise AlertError(422, "origin_iata must be a 3-letter IATA code.")
                if orig != eff_origin:
                    criteria_changed = True
                eff_origin = orig
                any_field_touched = True

            if "destination_iatas" in body:
                new_dests, new_expanded = _validate_alert_destinations(body["destination_iatas"])
                if sorted(new_expanded) != sorted(eff_expanded):
                    criteria_changed = True
                eff_dests = new_dests
                eff_expanded = new_expanded
                any_field_touched = True

            if "date_selection_mode" in body:
                dm = str(body["date_selection_mode"] or "").strip().upper()
                if dm not in _VALID_DATE_MODES:
                    raise AlertError(422, f"Invalid date_selection_mode: {dm!r}", error_code="invalid_dates")
                if dm != eff_d_mode:
                    criteria_changed = True
                    if dm == "HOLIDAY_DIRECT_INTENT":
                        holiday_re_resolve_needed = True
                eff_d_mode = dm
                any_field_touched = True

            if "holiday_code" in body:
                hc = _clean_single_line(body["holiday_code"] or "", 64).upper() or None
                if hc != eff_holiday:
                    criteria_changed = True
                    holiday_re_resolve_needed = True
                eff_holiday = hc
                any_field_touched = True

            if "target_year" in body:
                ty_raw = body["target_year"]
                if ty_raw is None or ty_raw == "":
                    ty_val = None
                else:
                    try:
                        ty_val = int(ty_raw)
                    except (TypeError, ValueError) as exc:
                        raise AlertError(
                            422, "target_year must be an integer between 2025 and 2035.", error_code="invalid_dates"
                        ) from exc
                    if not (2025 <= ty_val <= 2035):
                        raise AlertError(
                            422, "target_year must be between 2025 and 2035.", error_code="invalid_dates"
                        )
                if ty_val != eff_year:
                    criteria_changed = True
                    holiday_re_resolve_needed = True
                eff_year = ty_val
                any_field_touched = True

            explicit_dates_supplied = "window_start_date" in body or "window_end_date" in body
            if "window_start_date" in body:
                ws = _parse_strict_iso_date(
                    body["window_start_date"],
                    "window_start_date",
                    allow_empty=False,
                )
                if ws != eff_win_start:
                    criteria_changed = True
                eff_win_start = ws
                any_field_touched = True

            if "window_end_date" in body:
                we = _parse_strict_iso_date(
                    body["window_end_date"],
                    "window_end_date",
                    allow_empty=False,
                )
                if we != eff_win_end:
                    criteria_changed = True
                eff_win_end = we
                any_field_touched = True

            if (
                eff_d_mode == "HOLIDAY_DIRECT_INTENT"
                and holiday_re_resolve_needed
                and not explicit_dates_supplied
            ):
                if not eff_holiday or not eff_year:
                    raise AlertError(
                        422,
                        "HOLIDAY_DIRECT_INTENT requires holiday_code & target_year.",
                        error_code="invalid_dates",
                    )
                eff_win_start, eff_win_end = _resolve_holiday_window(
                    self.repository, eff_holiday, int(eff_year)
                )
                criteria_changed = True

            if eff_win_end < eff_win_start:
                raise AlertError(
                    422, "window_end_date must be >= window_start_date.", error_code="invalid_dates"
                )
            # Updating dates/holiday on an EXPIRED alert: reject past window (unless pausing)
            # and auto-reactivate into ACTIVE when no explicit status was supplied.
            if curr_status == "EXPIRED" and (explicit_dates_supplied or holiday_re_resolve_needed):
                if eff_status != "PAUSED" and eff_win_end < today_str:
                    raise AlertError(
                        422,
                        "window_end_date must be today or in the future.",
                        error_code="invalid_dates",
                        message_he="תאריך סיום החלון חייב להיות היום או בעתיד.",
                    )
                if "status" not in body and eff_win_end >= today_str:
                    eff_status = "ACTIVE"

            # If user is activating or editing dates into active state, ensure window_end_date >= today
            if (eff_status in ("ACTIVE", "TRIGGERED") and (explicit_dates_supplied or holiday_re_resolve_needed or "status" in body)):
                if eff_win_end < today_str:
                    raise AlertError(
                        422,
                        "window_end_date must be today or in the future.",
                        error_code="invalid_dates",
                        message_he="תאריך סיום החלון חייב להיות היום או בעתיד.",
                    )

            if "min_trip_nights" in body:
                try:
                    mn = int(body["min_trip_nights"])
                except (TypeError, ValueError) as exc:
                    raise AlertError(422, "min_trip_nights must be an integer.") from exc
                if not (1 <= mn <= 30):
                    raise AlertError(422, "min_trip_nights must be between 1 and 30.")
                if mn != eff_min_nights:
                    criteria_changed = True
                eff_min_nights = mn
                any_field_touched = True

            if "max_trip_nights" in body:
                try:
                    mx = int(body["max_trip_nights"])
                except (TypeError, ValueError) as exc:
                    raise AlertError(422, "max_trip_nights must be an integer.") from exc
                if not (1 <= mx <= 45):
                    raise AlertError(422, "max_trip_nights must be between 1 and 45.")
                if mx != eff_max_nights:
                    criteria_changed = True
                eff_max_nights = mx
                any_field_touched = True

            if eff_max_nights < eff_min_nights:
                if "min_trip_nights" in body and "max_trip_nights" not in body:
                    eff_max_nights = eff_min_nights
                else:
                    raise AlertError(422, "max_trip_nights must be >= min_trip_nights.")

            if "required_seats" in body:
                try:
                    rs = int(body["required_seats"])
                except (TypeError, ValueError) as exc:
                    raise AlertError(422, "required_seats must be an integer.", error_code="invalid_seats") from exc
                if not (1 <= rs <= 8):
                    raise AlertError(422, "required_seats must be between 1 and 8.", error_code="invalid_seats")
                if rs != eff_req_seats:
                    criteria_changed = True
                eff_req_seats = rs
                any_field_touched = True

            if "match_direction" in body:
                md = str(body["match_direction"] or "").strip().upper()
                if md not in _VALID_DIRECTIONS:
                    raise AlertError(422, f"Invalid match_direction: {md!r}")
                if md != eff_match_dir:
                    criteria_changed = True
                eff_match_dir = md
                any_field_touched = True

            if "preferred_cabins" in body:
                cabs = _validate_cabins(body["preferred_cabins"])
                if sorted(cabs) != sorted(eff_cabins):
                    criteria_changed = True
                eff_cabins = cabs
                any_field_touched = True

            if "allow_split_cabin" in body:
                val = bool(body["allow_split_cabin"])
                if val != eff_allow_split:
                    criteria_changed = True
                eff_allow_split = val
                any_field_touched = True

            if "include_sundor_flights" in body:
                val = bool(body["include_sundor_flights"])
                if val != eff_sundor:
                    criteria_changed = True
                eff_sundor = val
                any_field_touched = True

            if "avoid_shabbat_and_yom_kippur" in body:
                val = bool(body["avoid_shabbat_and_yom_kippur"])
                if val != eff_shabbat:
                    criteria_changed = True
                eff_shabbat = val
                any_field_touched = True

            if "max_points_per_ticket" in body:
                mp_raw = body["max_points_per_ticket"]
                if mp_raw is None or mp_raw == "":
                    mp_val = None
                else:
                    try:
                        mp_val = int(mp_raw)
                    except (TypeError, ValueError) as exc:
                        raise AlertError(422, "max_points_per_ticket must be a positive integer.") from exc
                    if mp_val <= 0:
                        raise AlertError(422, "max_points_per_ticket must be > 0.")
                if mp_val != eff_max_pts:
                    criteria_changed = True
                eff_max_pts = mp_val
                any_field_touched = True

            if "cooldown_hours" in body:
                try:
                    cd = int(body["cooldown_hours"])
                except (TypeError, ValueError) as exc:
                    raise AlertError(422, "cooldown_hours must be an integer.") from exc
                if not (1 <= cd <= 168):
                    raise AlertError(422, "cooldown_hours must be between 1 and 168.")
                eff_cooldown = cd
                any_field_touched = True

            if "notify_email" in body:
                eff_notify_email = bool(body["notify_email"])
                any_field_touched = True

            if not any_field_touched:
                raise AlertError(422, "No valid alert fields provided to update.")

            # Consent enforcement if notify_email is being turned on (or explicitly sent as True)
            if "notify_email" in body and eff_notify_email:
                self._ensure_email_consent_if_needed(
                    conn,
                    user_id=user_id,
                    notify_email=True,
                    enable_notifications=(body.get("enable_notifications") is True),
                    now_iso=now_iso,
                )

            becoming_active = (curr_status in ("PAUSED", "EXPIRED")) and (eff_status == "ACTIVE")
            is_resulting_active = eff_status in ("ACTIVE", "TRIGGERED")

            # Enforce 15-active quota on PAUSED/EXPIRED -> ACTIVE resume
            if becoming_active:
                cnt_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM saved_alerts WHERE user_id = ? AND status IN ('ACTIVE', 'TRIGGERED')",
                    (user_id,),
                ).fetchone()
                if int(cnt_row["cnt"] or 0) >= _MAX_ACTIVE_ALERTS:
                    raise AlertError(
                        409,
                        f"Maximum of {_MAX_ACTIVE_ALERTS} active bonus-seat alerts reached.",
                        error_code="alert_limit_reached",
                        message_he=f"הגעת לתקרה של {_MAX_ACTIVE_ALERTS} צידים פעילים. ניתן להשהות או למחוק ציד קיים.",
                    )

            # Duplicate check when resulting hunt is active/triggered
            if is_resulting_active:
                canonical_key = _alert_canonical_key(
                    origin_iata=eff_origin,
                    expanded_airport_iatas=eff_expanded,
                    window_start_date=eff_win_start,
                    window_end_date=eff_win_end,
                    min_trip_nights=eff_min_nights,
                    max_trip_nights=eff_max_nights,
                    required_seats=eff_req_seats,
                    preferred_cabins=eff_cabins,
                    match_direction=eff_match_dir,
                )
                dup_id = self._find_duplicate_alert_id(
                    conn,
                    user_id=user_id,
                    canonical_key=canonical_key,
                    exclude_alert_id=alert_id,
                )
                if dup_id is not None:
                    raise AlertError(
                        409,
                        "An identical active bonus-seat alert already exists.",
                        error_code="duplicate_alert",
                        message_he="ציד זהה כבר פעיל אצלך",
                        extra={"existing_alert_id": dup_id},
                    )

            # Reset fingerprints/baseline if criteria changed (or if paused, zero live_matches_count)
            new_last_matched_fp = None if criteria_changed else ex.get("last_matched_fingerprint")
            new_last_seen_fp = None if criteria_changed else ex.get("last_seen_match_fingerprint")
            new_baseline_tokens_json = None if criteria_changed else ex.get("baseline_match_tokens_json")
            new_last_matched_at = None if criteria_changed else ex.get("last_matched_at")
            new_live_cnt = 0 if (criteria_changed or eff_status == "PAUSED") else int(ex.get("live_matches_count") or 0)

            conn.execute(
                """
                UPDATE saved_alerts
                SET alert_name = ?,
                    origin_iata = ?,
                    destination_iatas_json = ?,
                    expanded_airport_iatas_json = ?,
                    date_selection_mode = ?,
                    holiday_code = ?,
                    target_year = ?,
                    window_start_date = ?,
                    window_end_date = ?,
                    min_trip_nights = ?,
                    max_trip_nights = ?,
                    required_seats = ?,
                    match_direction = ?,
                    preferred_cabins_json = ?,
                    allow_split_cabin = ?,
                    include_sundor_flights = ?,
                    avoid_shabbat_and_yom_kippur = ?,
                    max_points_per_ticket = ?,
                    cooldown_hours = ?,
                    notify_email = ?,
                    status = ?,
                    last_matched_fingerprint = ?,
                    last_seen_match_fingerprint = ?,
                    baseline_match_tokens_json = ?,
                    last_matched_at = ?,
                    live_matches_count = ?,
                    updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    eff_alert_name,
                    eff_origin,
                    json.dumps(eff_dests, ensure_ascii=False),
                    json.dumps(eff_expanded, ensure_ascii=False),
                    eff_d_mode,
                    eff_holiday,
                    eff_year,
                    eff_win_start,
                    eff_win_end,
                    eff_min_nights,
                    eff_max_nights,
                    eff_req_seats,
                    eff_match_dir,
                    json.dumps(eff_cabins, ensure_ascii=False),
                    1 if eff_allow_split else 0,
                    1 if eff_sundor else 0,
                    1 if eff_shabbat else 0,
                    eff_max_pts,
                    eff_cooldown,
                    1 if eff_notify_email else 0,
                    eff_status,
                    new_last_matched_fp,
                    new_last_seen_fp,
                    new_baseline_tokens_json,
                    new_last_matched_at,
                    new_live_cnt,
                    now_iso,
                    alert_id,
                    user_id,
                ),
            )

            updated_row = conn.execute(
                "SELECT * FROM saved_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()

            if is_resulting_active:
                synced_row, live_matches, _, all_ranked = self._sync_alert_live_state_with_pool(
                    conn,
                    updated_row,
                    now_iso=now_iso,
                    today_str=today_str,
                    update_last_checked=True,
                )
                if criteria_changed and all_ranked:
                    baseline_tokens_json = json.dumps(
                        sorted({str(m["fp_token"]) for m in all_ranked}),
                        ensure_ascii=False,
                    )
                    conn.execute(
                        "UPDATE saved_alerts SET baseline_match_tokens_json = ? WHERE id = ? AND user_id = ?",
                        (baseline_tokens_json, alert_id, user_id),
                    )
                    synced_row["baseline_match_tokens_json"] = baseline_tokens_json
            else:
                synced_row = dict(updated_row)
                live_matches = []

            last_deliv = self._fetch_last_delivery(conn, alert_id)

        return self._row_to_alert(synced_row, last_delivery=last_deliv, live_matches=live_matches)

    def delete_alert(self, *, user_id: str, alert_id: str) -> dict[str, Any]:
        with self.repository.connection() as conn:
            cur = conn.execute(
                "DELETE FROM saved_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            )
            if int(cur.rowcount or 0) == 0:
                raise AlertError(404, "Alert not found.", error_code="not_found")
        return {"deleted": True, "id": alert_id}

    # ------------------------------------------------------------------
    # RFC 8058 Safe Unsubscribe (Read-Only GET + One-Click POST)
    # ------------------------------------------------------------------
    def render_unsubscribe_confirm_html(self, raw_token: str) -> tuple[int, str]:
        """Strictly READ-ONLY confirmation page (zero DB writes — safe from mail prefetchers)."""
        tok = str(raw_token or "").strip()
        if not tok or len(tok) > 128:
            return 404, self._build_unsub_html(
                title="קישור ההסרה אינו תקף",
                body="הקישור אינו מוכר או שכבר הוסר.",
                form_html="",
            )
        token_hash = _sha256_hex(tok)
        with self.repository.connection() as conn:
            row = conn.execute(
                "SELECT id, alert_name, status FROM saved_alerts WHERE unsubscribe_token_sha256 = ?",
                (token_hash,),
            ).fetchone()
        if row is None:
            return 404, self._build_unsub_html(
                title="קישור ההסרה אינו תקף",
                body="הקישור אינו מוכר או שההתראה נמחקה.",
                form_html="",
            )
        esc = html.escape
        safe_tok = urllib.parse.quote(tok, safe="")
        form_html = f"""
        <form method="POST" action="/api/v1/alerts/unsubscribe/{safe_tok}" style="margin-top:18px;">
          <label style="display:flex;align-items:center;gap:8px;margin-bottom:16px;font-size:14px;color:#334155;cursor:pointer;">
            <input type="checkbox" name="scope" value="all_notifications" />
            <span>כבה את כל התראות המייל בחשבון שלי</span>
          </label>
          <button type="submit" style="width:100%;padding:12px 18px;background:#1452A6;color:#FFFFFF;border:none;border-radius:10px;font-size:15px;font-weight:700;cursor:pointer;">
            כן, השהה התראה זו
          </button>
        </form>"""
        return 200, self._build_unsub_html(
            title="השהיית התראת מושבי בונוס",
            body=f"האם להשהות את ההתראה: <strong>{esc(str(row['alert_name'] or ''))}</strong>?",
            form_html=form_html,
        )

    def process_unsubscribe_post(
        self,
        raw_token: str,
        *,
        scope: str = "single",
    ) -> tuple[int, str, dict[str, Any]]:
        """RFC 8058 one-click POST pause (without requiring login)."""
        tok = str(raw_token or "").strip()
        if not tok or len(tok) > 128:
            return 404, self._build_unsub_html(
                title="קישור ההסרה אינו תקף",
                body="לא נמצאה התראה תואמת.",
                form_html="",
            ), {"status": "not_found"}

        token_hash = _sha256_hex(tok)
        now_iso = _now_iso()
        all_off = str(scope or "").strip().lower() == "all_notifications"

        with self.repository.connection() as conn:
            row = conn.execute(
                "SELECT id, user_id, alert_name FROM saved_alerts WHERE unsubscribe_token_sha256 = ?",
                (token_hash,),
            ).fetchone()
            if row is None:
                return 404, self._build_unsub_html(
                    title="קישור ההסרה אינו תקף",
                    body="לא נמצאה התראה תואמת.",
                    form_html="",
                ), {"status": "not_found"}

            conn.execute(
                "UPDATE saved_alerts SET status = 'PAUSED', updated_at = ? WHERE id = ?",
                (now_iso, str(row["id"])),
            )
            if all_off:
                conn.execute(
                    """
                    UPDATE users
                    SET notifications_enabled = 0,
                        notification_consent_updated_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (now_iso, now_iso, str(row["user_id"])),
                )

        esc = html.escape
        msg = (
            "כל התראות המייל בחשבון כובו והציד הושהה בהצלחה."
            if all_off
            else f"ההתראה <strong>{esc(str(row['alert_name'] or ''))}</strong> הושהתה בהצלחה. לא יישלחו עוד מיילים עבור מעקב זה."
        )
        return 200, self._build_unsub_html(
            title="ההתראה הושהתה בהצלחה",
            body=msg,
            form_html='<div style="margin-top:18px;text-align:center;"><a href="/?view=hunter" style="color:#1452A6;font-weight:700;text-decoration:none;">חזרה לצייד הבונוסים</a></div>',
        ), {"status": "paused", "alert_id": str(row["id"]), "all_notifications_disabled": all_off}

    @staticmethod
    def _build_unsub_html(*, title: str, body: str, form_html: str) -> str:
        return f"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)} | BonusFlights</title>
</head>
<body style="margin:0;padding:24px;background:#F2F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;direction:rtl;text-align:right;color:#0B1F3A;">
  <div style="max-width:480px;margin:40px auto;background:#FFFFFF;border:1px solid #CBD5E1;border-radius:16px;overflow:hidden;box-shadow:0 8px 24px rgba(11,31,58,0.08);">
    <div style="background:#0B1F3A;padding:18px 22px;color:#FFFFFF;">
      <div style="font-size:12px;color:#F5B841;font-weight:700;">צייד הבונוסים · <span dir="ltr" style="unicode-bidi:isolate;">BonusFlights</span></div>
      <h1 style="margin:6px 0 0 0;font-size:19px;">{html.escape(title)}</h1>
    </div>
    <div style="padding:20px 22px;font-size:15px;line-height:1.55;">
      <p style="margin:0;">{body}</p>
      {form_html}
    </div>
  </div>
</body>
</html>"""

    # ------------------------------------------------------------------
    # Phase B: Email Composer & Two-Phase Evaluation Engine
    # ------------------------------------------------------------------
    def _compose_alert_email(
        self,
        *,
        alert_row: dict[str, Any],
        matches: list[dict[str, Any]],
        base_url: str,
        unsubscribe_url: str,
        locale: str = "he",
    ) -> tuple[str, str, str]:
        is_he = str(locale or "he").strip().lower() != "en"
        esc = html.escape
        clean_base = base_url.rstrip("/")
        aid = str(alert_row.get("id") or alert_row.get("alert_id") or "")
        hunter_deep_link = f"{clean_base}/?view=hunter&alert_id={urllib.parse.quote(aid, safe='')}&src=email"
        hunter_footer_link = f"{clean_base}/?view=hunter&alert_id={urllib.parse.quote(aid, safe='')}&src=email_footer"

        dests = json.loads(str(alert_row.get("destination_iatas_json") or "[]"))
        first_dest = dests[0] if dests else ""
        city_he, city_en = _resolve_city_names(first_dest)
        dest_name = city_he if is_he else city_en
        h_code = str(alert_row.get("holiday_code") or "")
        h_lbl = _HOLIDAY_LABELS_HE.get(h_code, h_code) if is_he else h_code
        t_year = alert_row.get("target_year") or ""
        req_seats = int(alert_row.get("required_seats") or 2)
        needs_two_plus_note = any(m.get("requires_two_plus_verification") for m in matches)

        win_start_lbl = str(alert_row["window_start_date"])
        win_end_lbl = str(alert_row["window_end_date"])
        date_span_lbl = (
            win_start_lbl if win_start_lbl == win_end_lbl else f"{win_start_lbl}–{win_end_lbl}"
        )
        window_lbl = f"{h_lbl} {t_year}".strip() if h_lbl else date_span_lbl
        alert_match_dir = str(alert_row.get("match_direction") or "").strip().upper()
        if alert_match_dir == "INBOUND_ONLY":
            if is_he:
                subject = f"🎯 נפתחו מושבי בונוס חזור מ{dest_name} ({window_lbl}) — {req_seats} מושבים במעקב | BonusFlights"
            else:
                subject = f"🎯 EL AL Return Bonus Seats Opened from {dest_name} ({window_lbl}) — {req_seats} seats | BonusFlights"
        elif is_he:
            subject = f"🎯 נפתחו מושבי בונוס ל{dest_name} ({window_lbl}) — {req_seats} מושבים במעקב | BonusFlights"
        else:
            subject = f"🎯 EL AL Bonus Seats Opened for {dest_name} ({window_lbl}) — {req_seats} seats | BonusFlights"

        # Conservative earliest verified_at across displayed matches (Asia/Jerusalem)
        verified_dts = [
            dt
            for m in matches[:5]
            if (dt := _parse_iso_utc(m.get("verified_at"))) is not None
        ]
        verified_at_min_dt = min(verified_dts) if verified_dts else None
        if verified_at_min_dt is not None:
            il_dt = verified_at_min_dt.astimezone(_ISRAEL_TZ)
            if is_he:
                il_ts_str = f"{il_dt.strftime('%d/%m')} ב־{il_dt.strftime('%H:%M')}"
                verified_line = (
                    f"אומת מול מאגר אל על: {il_ts_str} (שעון ישראל) · "
                    f"זמינות מושבי בונוס משתנה בזמן אמת — מומלץ לאמת בהקדם באתר אל על."
                )
            else:
                en_ts_str = f"{_EN_MONTH_ABBR[il_dt.month - 1]} {il_dt.day} at {il_dt.strftime('%H:%M')}"
                verified_line = (
                    f"Verified against EL AL inventory: {en_ts_str} (Israel time) · "
                    f"Bonus-seat availability changes in real time — please verify promptly on elal.com."
                )
        else:
            verified_line = (
                "זמינות מושבי בונוס משתנה בזמן אמת — מומלץ לאמת בהקדם באתר אל על."
                if is_he
                else "Bonus-seat availability changes in real time — please verify promptly on elal.com."
            )

        # Plain-text body
        lines: list[str] = []
        if is_he:
            lines.append(f"צייד הבונוסים מצא זמינות חדשה עבור: {alert_row['alert_name']}")
            lines.append("=" * 44)
            for idx, m in enumerate(matches[:5], start=1):
                cab_lbl = _format_cabin_he(str(m.get("cabin") or "ECONOMY"))
                if m.get("match_type") == "ROUND_TRIP":
                    ob = m["outbound_flight"]
                    ib = m["inbound_flight"]
                    metro_note = " (חזרה משדה סמוך)" if m.get("is_cross_airport_metro") else ""
                    pts_v = m.get("min_points_per_bonus_ticket")
                    pts_s = f" · החל מ-{int(pts_v):,} נק׳ הלוך-חזור" if pts_v else ""
                    lines.append(
                        f"{idx}. {m.get('destination_city_he', dest_name)}{metro_note}: "
                        f"הלוך {ob['flight_number']} ({ob['flight_date']} {ob['origin_iata']}→{ob['destination_iata']}, {'2+' if m.get('outbound_is_two_plus') else m.get('outbound_seats')}) | "
                        f"חזור {ib['flight_number']} ({ib['flight_date']} {ib['origin_iata']}→{ib['destination_iata']}, {'2+' if m.get('inbound_is_two_plus') else m.get('inbound_seats')}) · "
                        f"{m.get('trip_nights')} לילות · {cab_lbl}{pts_s}"
                    )
                else:
                    leg = m.get("outbound_flight") or m.get("inbound_flight") or {}
                    dir_lbl = "הלוך" if m.get("outbound_flight") else "חזור"
                    lines.append(
                        f"{idx}. {dir_lbl} {leg.get('flight_number', '')} ({leg.get('flight_date', '')} {leg.get('origin_iata', '')}→{leg.get('destination_iata', '')}, {m.get('seat_tier')} ב-{cab_lbl})"
                    )
            if needs_two_plus_note:
                lines.append("")
                lines.append(
                    f"הערה חשובה: מאגר אל על מדווח עד 2+ מושבים — מומלץ לאמת {req_seats} מושבים (או שילוב מחלקות) בצ׳ק-אאוט של אל על."
                )
            lines.append("")
            lines.append(verified_line)
            lines.append("")
            lines.append(f"צפייה בהתאמות והזמנה באתר: {hunter_deep_link}")
            lines.append(f"הסרה בלחיצה אחת מהתראה זו: {unsubscribe_url}")
            lines.append("אפליקציית BonusFlights היא מתכנן חופשות עצמאי ואינה שייכת לאל על.")
        else:
            lines.append(f"BonusFlights Bonus-Seat Hunter found new availability for: {alert_row['alert_name']}")
            lines.append("=" * 44)
            for idx, m in enumerate(matches[:5], start=1):
                if m.get("match_type") == "ROUND_TRIP":
                    ob = m["outbound_flight"]
                    ib = m["inbound_flight"]
                    metro_note = " (cross-airport metro return)" if m.get("is_cross_airport_metro") else ""
                    pts_v = m.get("min_points_per_bonus_ticket")
                    pts_s = f" · from {int(pts_v):,} pts RT" if pts_v else ""
                    lines.append(
                        f"{idx}. {m.get('destination_city_en', dest_name)}{metro_note}: "
                        f"Outbound {ob['flight_number']} ({ob['flight_date']} {ob['origin_iata']}→{ob['destination_iata']}, {'2+' if m.get('outbound_is_two_plus') else m.get('outbound_seats')}) | "
                        f"Return {ib['flight_number']} ({ib['flight_date']} {ib['origin_iata']}→{ib['destination_iata']}, {'2+' if m.get('inbound_is_two_plus') else m.get('inbound_seats')}) · "
                        f"{m.get('trip_nights')} nights · {m.get('cabin')}{pts_s}"
                    )
                else:
                    leg = m.get("outbound_flight") or m.get("inbound_flight") or {}
                    dir_lbl = "Outbound" if m.get("outbound_flight") else "Return"
                    lines.append(
                        f"{idx}. {dir_lbl} {leg.get('flight_number', '')} ({leg.get('flight_date', '')} {leg.get('origin_iata', '')}→{leg.get('destination_iata', '')}, {m.get('seat_tier')} {m.get('cabin')})"
                    )
            if needs_two_plus_note:
                lines.append("")
                lines.append(
                    f"Important: EL AL reports up to 2+ seats per cabin — please verify {req_seats} seats at checkout on elal.com."
                )
            lines.append("")
            lines.append(verified_line)
            lines.append("")
            lines.append(f"View matches & book on site: {hunter_deep_link}")
            lines.append(f"One-click pause/unsubscribe: {unsubscribe_url}")
            lines.append("BonusFlights is an independent planner not affiliated with EL AL.")
        plain_body = "\n".join(lines)

        # HTML body
        dir_attr = "rtl" if is_he else "ltr"
        align = "right" if is_he else "left"
        cards_html: list[str] = []
        for m in matches[:5]:
            cab_lbl = _format_cabin_he(str(m.get("cabin") or "ECONOMY")) if is_he else str(m.get("cabin") or "ECONOMY")
            pts_val = m.get("min_points_per_bonus_ticket")
            if m.get("match_type") == "ROUND_TRIP":
                ob = m["outbound_flight"]
                ib = m["inbound_flight"]
                city_lbl = str(m.get("destination_city_he") if is_he else m.get("destination_city_en") or dest_name)
                if m.get("is_cross_airport_metro"):
                    route_ltr = f"{esc(ob['origin_iata'])} → {esc(ob['destination_iata'])} · {esc(ib['origin_iata'])} → {esc(ib['destination_iata'])}"
                    metro_badge = (
                        '<span style="font-size:12px;color:#C67A12;font-weight:600;"> · חזרה משדה סמוך</span>'
                        if is_he
                        else '<span style="font-size:12px;color:#C67A12;font-weight:600;"> · nearby airport return</span>'
                    )
                else:
                    route_ltr = f"{esc(ob['origin_iata'])} ⇄ {esc(ob['destination_iata'])}"
                    metro_badge = ""
                ob_seat_lbl = "2+" if m.get("outbound_is_two_plus") else str(m.get("outbound_seats") or 1)
                ib_seat_lbl = "2+" if m.get("inbound_is_two_plus") else str(m.get("inbound_seats") or 1)
                pts_txt = (
                    f"החל מ-{int(pts_val):,} נק׳ לכרטיס הלוך-חזור"
                    if (is_he and pts_val)
                    else (f"From {int(pts_val):,} pts round-trip" if pts_val else "")
                )
                pts_div = (
                    f'<div style="margin-top:5px;font-size:13px;color:#1452A6;font-weight:700;">{esc(pts_txt)}</div>'
                    if pts_txt
                    else ""
                )
                cards_html.append(
                    f'<div style="margin:0 0 12px 0;padding:13px 15px;background:#FFFFFF;border:1px dashed #B8CFF0;border-radius:12px;text-align:{align};">'
                    f'<div style="font-size:15px;font-weight:800;color:#0B1F3A;">'
                    f'{esc(city_lbl)} · <span dir="ltr" style="unicode-bidi:isolate;">{route_ltr}</span> · {m["trip_nights"]} {"לילות" if is_he else "nights"}{metro_badge}'
                    f"</div>"
                    f'<div style="font-size:13px;color:#334155;margin-top:5px;">'
                    f'{"הלוך" if is_he else "Outbound"}: <strong dir="ltr" style="unicode-bidi:isolate;">{esc(ob["flight_number"])}</strong> (<span dir="ltr" style="unicode-bidi:isolate;">{esc(ob["flight_date"])}</span>) · <span style="color:#0C7A60;font-weight:700;"><span dir="ltr" style="unicode-bidi:isolate;">{esc(ob_seat_lbl)}</span> {esc(cab_lbl)}</span><br/>'
                    f'{"חזור" if is_he else "Return"}: <strong dir="ltr" style="unicode-bidi:isolate;">{esc(ib["flight_number"])}</strong> (<span dir="ltr" style="unicode-bidi:isolate;">{esc(ib["flight_date"])}</span>) · <span style="color:#0C7A60;font-weight:700;"><span dir="ltr" style="unicode-bidi:isolate;">{esc(ib_seat_lbl)}</span> {esc(cab_lbl)}</span>'
                    f"</div>"
                    f"{pts_div}"
                    f"</div>"
                )
            else:
                leg = m.get("outbound_flight") or m.get("inbound_flight") or {}
                dir_lbl = ("הלוך" if m.get("outbound_flight") else "חזור") if is_he else ("Outbound" if m.get("outbound_flight") else "Return")
                pts_txt = (
                    f"החל מ-{int(pts_val):,} נק׳ לכיוון"
                    if (is_he and pts_val)
                    else (f"From {int(pts_val):,} pts one-way" if pts_val else "")
                )
                pts_div = (
                    f'<div style="margin-top:5px;font-size:13px;color:#1452A6;font-weight:700;">{esc(pts_txt)}</div>'
                    if pts_txt
                    else ""
                )
                cards_html.append(
                    f'<div style="margin:0 0 12px 0;padding:13px 15px;background:#FFFFFF;border:1px dashed #B8CFF0;border-radius:12px;text-align:{align};">'
                    f'<div style="font-size:14px;font-weight:800;color:#0B1F3A;">'
                    f'{esc(dir_lbl)} · <span dir="ltr" style="unicode-bidi:isolate;">{esc(str(leg.get("flight_number", "")))} · {esc(str(leg.get("origin_iata", "")))} → {esc(str(leg.get("destination_iata", "")))} · {esc(str(leg.get("flight_date", "")))}</span>'
                    f"</div>"
                    f'<div style="font-size:13px;color:#0C7A60;font-weight:700;margin-top:4px;"><span dir="ltr" style="unicode-bidi:isolate;">{esc(str(m.get("seat_tier", "")))}</span> {esc(cab_lbl)}</div>'
                    f"{pts_div}"
                    f"</div>"
                )

        two_plus_html = ""
        if needs_two_plus_note:
            note_txt = (
                f"מדווחים 2+ מושבים במאגר אל על — מומלץ לאמת {req_seats} מושבים (או שילוב מחלקות) ישירות בצ׳ק-אאוט של אל על."
                if is_he
                else f"EL AL reports 2+ seats — please verify {req_seats} seats directly on elal.com checkout."
            )
            two_plus_html = (
                f'<div style="margin:12px 0;padding:11px 14px;background:#FEF5E7;border:1px solid #F3CE8E;border-radius:10px;color:#78350F;font-size:13px;">'
                f"ℹ️ {esc(note_txt)}</div>"
            )

        verified_html = (
            f'<div style="margin:12px 0;padding:10px 13px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:9px;color:#475569;font-size:12px;line-height:1.5;text-align:{align};">'
            f"🕒 {esc(verified_line)}</div>"
        )

        cta_lbl = "צפייה בהתאמות והזמנה באתר" if is_he else "View Matches & Book on Site"
        manage_lbl = "ניהול הצידים באתר" if is_he else "Manage Alerts"
        unsub_lbl = "הסרה בלחיצה אחת מהתראה זו" if is_he else "Pause / Unsubscribe from this alert"
        disclaimer = (
            "אפליקציית BonusFlights היא מתכנן חופשות עצמאי שאינה שייכת או קשורה לאל על."
            if is_he
            else "BonusFlights is an independent vacation planner not affiliated with EL AL."
        )
        brand_header = (
            '🎯 צייד הבונוסים · <span dir="ltr" style="unicode-bidi:isolate;">BonusFlights</span>'
            if is_he
            else "🎯 Bonus-Seat Hunter · BonusFlights"
        )

        html_body = f"""<!DOCTYPE html>
<html lang="{'he' if is_he else 'en'}" dir="{dir_attr}">
<head><meta charset="utf-8" /></head>
<body style="margin:0;padding:16px;background:#F2F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;direction:{dir_attr};text-align:{align};">
  <div style="max-width:600px;margin:0 auto;background:#FFFFFF;border-radius:14px;overflow:hidden;border:1px solid #CBD5E1;">
    <div style="background:#0B1F3A;padding:18px 22px;color:#FFFFFF;text-align:{align};">
      <div style="font-size:13px;color:#F5B841;font-weight:700;">{brand_header}</div>
      <div style="font-size:19px;font-weight:800;margin-top:4px;">{esc(str(alert_row['alert_name']))}</div>
    </div>
    <div style="padding:18px 22px;">
      {''.join(cards_html)}
      {two_plus_html}
      {verified_html}
      <div style="margin:18px 0 8px 0;text-align:center;">
        <a href="{esc(hunter_deep_link)}" style="display:inline-block;padding:12px 22px;background:#1452A6;color:#FFFFFF;text-decoration:none;border-radius:10px;font-weight:700;font-size:15px;">{esc(cta_lbl)}</a>
      </div>
    </div>
    <div style="background:#F8FAFC;padding:12px 22px;border-top:1px solid #E2E8F0;font-size:12px;color:#64748B;text-align:{align};">
      <div><a href="{esc(hunter_footer_link)}" style="color:#1452A6;text-decoration:none;font-weight:700;">{esc(manage_lbl)}</a> · <a href="{esc(unsubscribe_url)}" style="color:#64748B;text-decoration:underline;">{esc(unsub_lbl)}</a></div>
      <div style="margin-top:6px;">{esc(disclaimer)}</div>
    </div>
  </div>
</body>
</html>"""
        return subject, plain_body, html_body

    def evaluate_alerts(
        self,
        *,
        touched_destinations: Optional[list[str]] = None,
        min_date: Optional[str] = None,
        max_date: Optional[str] = None,
        base_url: str = "https://bonusflights.co.il",
        request_headers: Optional[dict[str, str]] = None,
        override_unsubscribe_tokens: Optional[dict[str, str]] = None,
        max_match_age_hours: Optional[float] = None,
    ) -> dict[str, Any]:
        """Three-phase evaluation across all ACTIVE/TRIGGERED hunts:
        Phase 1: Short SQLite read, Phase A live state sync, Freshness + New-or-Upgraded + Cooldown/Consent gates.
        Phase 2: Lock-free SMTP dispatch (zero SQLite locks held across network I/O).
        Phase 3: Short SQLite persistence with per-item SAVEPOINT FK isolation + post-transaction analytics.
        """
        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        today_str = now_dt.date().isoformat()
        touched_set = set(expand_destination_airports(touched_destinations or []))
        max_age_h = _resolve_max_match_age_hours(max_match_age_hours)

        expired_count = 0
        checked_count = 0
        triggered_count = 0
        cleared_count = 0
        sent_count = 0
        skipped_cooldown = 0
        skipped_opt_out = 0
        skipped_in_app_only = 0
        skipped_stale = 0
        skipped_baseline = 0
        skipped_no_new_matches = 0
        failed_smtp = 0
        pending_dispatches: list[dict[str, Any]] = []
        pending_analytics_events: list[dict[str, Any]] = []

        # ------------------------------------------------------------------
        # Phase 1: Short SQLite transaction (Phase A sync + Phase B gating)
        # ------------------------------------------------------------------
        with self.repository.connection() as conn:
            # 1. Auto-expire past-window ACTIVE & TRIGGERED alerts
            exp_cur = conn.execute(
                """
                UPDATE saved_alerts
                SET status = 'EXPIRED',
                    live_matches_count = 0,
                    last_matched_fingerprint = NULL,
                    last_seen_match_fingerprint = NULL,
                    baseline_match_tokens_json = NULL,
                    last_matched_at = NULL,
                    updated_at = ?
                WHERE status IN ('ACTIVE', 'TRIGGERED') AND window_end_date < ?
                """,
                (now_iso, today_str),
            )
            expired_count = int(exp_cur.rowcount or 0)

            # 2. Load ALL non-expired ACTIVE & TRIGGERED hunts (NO INNER JOIN to flights!)
            alert_rows = conn.execute(
                """
                SELECT *
                FROM saved_alerts
                WHERE status IN ('ACTIVE', 'TRIGGERED')
                  AND window_end_date >= ?
                ORDER BY id ASC
                """,
                (today_str,),
            ).fetchall()

            for ar in alert_rows:
                rd = dict(ar)
                aid = str(rd["id"])

                # Optional post-sync slice scoping
                if touched_set:
                    ap_list = set(json.loads(str(rd["expanded_airport_iatas_json"] or "[]")))
                    if not (ap_list & touched_set):
                        continue
                if min_date and str(rd["window_end_date"])[:10] < str(min_date)[:10]:
                    continue
                if max_date and str(rd["window_start_date"])[:10] > str(max_date)[:10]:
                    continue

                prev_status = str(rd["status"])
                checked_count += 1

                # Phase A: Live resolution & state sync (always updates last_checked_at!)
                synced_row, live_matches, phase_a_fp, all_ranked = self._sync_alert_live_state_with_pool(
                    conn,
                    rd,
                    now_iso=now_iso,
                    today_str=today_str,
                    update_last_checked=True,
                )

                if not live_matches or not phase_a_fp:
                    if prev_status == "TRIGGERED":
                        cleared_count += 1
                    continue

                triggered_count += 1

                # Phase B: Optional Non-Blocking Email Delivery
                # 1) Check notify_email == 0 FIRST (preserves in-app-only semantics & counters)
                if int(synced_row.get("notify_email", 1) or 0) == 0:
                    skipped_in_app_only += 1
                    continue

                # 2) Freshness Gate over ranked pool BEFORE slicing to top 6
                fresh_matches = [
                    m for m in all_ranked if _is_match_fresh(m, now_dt=now_dt, max_age_h=max_age_h)
                ]
                if not fresh_matches:
                    skipped_stale += 1
                    continue

                # 3) New-or-Upgraded Match Gate (O(1) coverage index + single indexed prev_deliv query)
                baseline_tokens = _parse_token_set(synced_row.get("baseline_match_tokens_json"))
                prev_deliv = conn.execute(
                    """
                    SELECT matched_flights_json FROM alert_deliveries
                    WHERE alert_id = ? AND delivery_status IN ('SENT', 'TEST_OUTBOX')
                    ORDER BY sent_at DESC
                    LIMIT 1
                    """,
                    (aid,),
                ).fetchone()
                last_sent_tokens = (
                    _extract_tokens_from_delivery_matches(prev_deliv["matched_flights_json"])
                    if prev_deliv is not None
                    else set()
                )
                known_tokens = baseline_tokens | last_sent_tokens
                known_index = _build_known_token_index(known_tokens)
                novel_matches = [
                    m
                    for m in fresh_matches
                    if not _is_token_covered_by_index(str(m["fp_token"]), known_index)
                ]
                if not novel_matches:
                    if prev_deliv is not None:
                        skipped_no_new_matches += 1
                    else:
                        skipped_baseline += 1
                    continue

                # Prioritize novel fresh matches first, then other fresh matches, bounded to top 6
                novel_token_set = {str(m["fp_token"]) for m in novel_matches}
                ordered_fresh = (
                    novel_matches
                    + [m for m in fresh_matches if str(m["fp_token"]) not in novel_token_set]
                )[:6]
                match_fp = _sha256_hex("|".join(sorted(str(m["fp_token"]) for m in ordered_fresh)))

                # Dedup against alert_deliveries (already delivered for this exact match fingerprint)
                already_sent = conn.execute(
                    """
                    SELECT 1 FROM alert_deliveries
                    WHERE alert_id = ? AND match_fingerprint = ?
                      AND delivery_status IN ('SENT', 'TEST_OUTBOX')
                    LIMIT 1
                    """,
                    (aid, match_fp),
                ).fetchone()
                if already_sent is not None:
                    continue

                # Enforce FAILED_SMTP retry cap (retry_count < 2: initial=0, retry1=1, retry2=2 -> stop)
                fail_row = conn.execute(
                    """
                    SELECT COUNT(*) AS fail_cnt, COALESCE(MAX(retry_count), -1) AS max_rc
                    FROM alert_deliveries
                    WHERE alert_id = ? AND match_fingerprint = ? AND delivery_status = 'FAILED_SMTP'
                    """,
                    (aid, match_fp),
                ).fetchone()
                fail_cnt = int(fail_row["fail_cnt"] or 0) if fail_row is not None else 0
                max_rc = int(fail_row["max_rc"]) if fail_row is not None else -1
                if fail_cnt > 0 and (max_rc >= 2 or fail_cnt >= 3):
                    continue
                next_retry_count = (max_rc + 1) if fail_cnt > 0 else 0

                # Compact audit payload (without heavyweight nested proposal dict; keeps fp_token & verified_at)
                audit_matches = [
                    {k: v for k, v in m.items() if k != "proposal"} for m in ordered_fresh
                ]
                audit_matches_json = json.dumps(audit_matches, ensure_ascii=False)

                # Cooldown check with Upgrade Override evaluated ONLY over novel_matches (reusing prev_deliv!)
                in_cooldown = False
                last_notified = synced_row.get("last_notified_at")
                if last_notified:
                    ln_dt = _parse_iso_utc(last_notified)
                    if ln_dt is not None:
                        cd_h = int(synced_row.get("cooldown_hours") or 24)
                        if (now_dt - ln_dt) < timedelta(hours=cd_h):
                            in_cooldown = True

                if in_cooldown:
                    is_upgrade = False
                    if prev_deliv is not None:
                        try:
                            prev_matches = json.loads(str(prev_deliv["matched_flights_json"] or "[]"))
                            if isinstance(prev_matches, list):
                                prev_had_rt = any(
                                    isinstance(pm, dict) and (pm.get("match_type") or pm.get("type")) == "ROUND_TRIP"
                                    for pm in prev_matches
                                )
                                curr_has_rt = any(cm.get("match_type") == "ROUND_TRIP" for cm in novel_matches)
                                prev_had_two_plus = any(
                                    isinstance(pm, dict) and pm.get("seat_tier") == "2+"
                                    for pm in prev_matches
                                )
                                curr_has_two_plus = any(cm.get("seat_tier") == "2+" for cm in novel_matches)
                                if (curr_has_rt and not prev_had_rt) or (curr_has_two_plus and not prev_had_two_plus):
                                    is_upgrade = True
                        except Exception:
                            is_upgrade = False
                    if not is_upgrade:
                        skipped_cooldown += 1
                        conn.execute(
                            """
                            INSERT INTO alert_deliveries (
                                id, alert_id, user_id, match_fingerprint, matched_flights_json,
                                delivery_status, retry_count, sent_at
                            ) VALUES (?, ?, ?, ?, ?, 'SKIPPED_COOLDOWN', 0, ?)
                            """,
                            (
                                str(uuid.uuid4()),
                                aid,
                                str(synced_row["user_id"]),
                                match_fp,
                                audit_matches_json,
                                now_iso,
                            ),
                        )
                        continue

                # Re-verify user consent immediately prior to dispatch
                fresh_user = conn.execute(
                    "SELECT notifications_enabled, email_verified, notification_email, email, notification_preferences_json FROM users WHERE id = ?",
                    (str(synced_row["user_id"]),),
                ).fetchone()
                if (
                    fresh_user is None
                    or int(fresh_user["notifications_enabled"] or 0) != 1
                    or int(fresh_user["email_verified"] or 0) != 1
                ):
                    skipped_opt_out += 1
                    conn.execute(
                        """
                        INSERT INTO alert_deliveries (
                            id, alert_id, user_id, match_fingerprint, matched_flights_json,
                            delivery_status, retry_count, sent_at
                        ) VALUES (?, ?, ?, ?, ?, 'SKIPPED_OPT_OUT', 0, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            aid,
                            str(synced_row["user_id"]),
                            match_fp,
                            audit_matches_json,
                            now_iso,
                        ),
                    )
                    continue

                recipient = str(fresh_user["notification_email"] or fresh_user["email"]).strip().lower()
                locale = "he"
                try:
                    u_prefs = json.loads(str(fresh_user["notification_preferences_json"] or "{}"))
                    if u_prefs.get("preferred_locale") == "en":
                        locale = "en"
                except Exception:
                    pass

                # Stable HMAC RFC 8058 unsubscribe token (NEVER rotates across repeat emails!)
                if override_unsubscribe_tokens and aid in override_unsubscribe_tokens:
                    raw_unsub = str(override_unsubscribe_tokens[aid])
                else:
                    raw_unsub = self._derive_unsubscribe_token(aid, str(synced_row["user_id"]))
                expected_hash = _sha256_hex(raw_unsub)
                if str(synced_row.get("unsubscribe_token_sha256") or "") != expected_hash:
                    conn.execute(
                        "UPDATE saved_alerts SET unsubscribe_token_sha256 = ? WHERE id = ?",
                        (expected_hash, aid),
                    )

                unsub_url = f"{base_url.rstrip('/')}/api/v1/alerts/unsubscribe/{raw_unsub}"
                subject, plain_body, html_body = self._compose_alert_email(
                    alert_row=synced_row,
                    matches=ordered_fresh,
                    base_url=base_url,
                    unsubscribe_url=unsub_url,
                    locale=locale,
                )

                all_live_tokens = {str(m["fp_token"]) for m in all_ranked}
                fresh_tokens = {str(m["fp_token"]) for m in fresh_matches}
                merged_baseline_json = json.dumps(
                    sorted((baseline_tokens & all_live_tokens) | fresh_tokens)[:_MAX_RESOLVED_MATCHES],
                    ensure_ascii=False,
                )
                dests = json.loads(str(synced_row.get("destination_iatas_json") or "[]"))

                pending_dispatches.append(
                    {
                        "alert_id": aid,
                        "user_id": str(synced_row["user_id"]),
                        "recipient": recipient,
                        "subject": subject,
                        "plain_body": plain_body,
                        "html_body": html_body,
                        "unsub_url": unsub_url,
                        "raw_unsub": raw_unsub,
                        "locale": locale,
                        "match_fp": match_fp,
                        "audit_matches_json": audit_matches_json,
                        "matches_count": len(ordered_fresh),
                        "next_retry_count": next_retry_count,
                        "merged_baseline_json": merged_baseline_json,
                        "expected_updated_at": str(synced_row.get("updated_at") or ""),
                        "expected_baseline_json": str(synced_row.get("baseline_match_tokens_json") or ""),
                        "expected_phase_a_fp": str(synced_row.get("last_matched_fingerprint") or ""),
                        "expected_expanded_iatas": str(synced_row.get("expanded_airport_iatas_json") or ""),
                        "expected_window_start": str(synced_row.get("window_start_date") or ""),
                        "expected_window_end": str(synced_row.get("window_end_date") or ""),
                        "expected_match_direction": str(synced_row.get("match_direction") or ""),
                        "expected_required_seats": int(synced_row.get("required_seats") or 1),
                        "expected_preferred_cabins": str(synced_row.get("preferred_cabins_json") or ""),
                        "first_dest": dests[0] if dests else None,
                        "holiday_code": synced_row.get("holiday_code"),
                        "travel_month": str(synced_row.get("window_start_date") or "")[:7],
                    }
                )

        # ------------------------------------------------------------------
        # Phase 2: Lock-free SMTP dispatch (zero SQLite locks held)
        # ------------------------------------------------------------------
        dispatch_results: list[tuple[dict[str, Any], str, Optional[str]]] = []
        for item in pending_dispatches:
            try:
                send_res = self.share_email_service.send_raw_email(
                    recipients=[item["recipient"]],
                    subject=item["subject"],
                    plain_body=item["plain_body"],
                    html_body=item["html_body"],
                    extra_headers={
                        "List-Unsubscribe": f"<{item['unsub_url']}>",
                        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                    },
                    request_headers=request_headers,
                    outbox_meta={
                        "kind": "bonus_seat_alert",
                        "alert_id": item["alert_id"],
                        "user_id": item["user_id"],
                        "unsubscribe_url": item["unsub_url"],
                        "unsubscribe_token": item["raw_unsub"],
                        "locale": item["locale"],
                    },
                )
                deliv_status = "TEST_OUTBOX" if send_res.get("delivery_mode") == "test_outbox" else "SENT"
                dispatch_results.append((item, deliv_status, None))
            except ShareEmailError as se:
                dispatch_results.append((item, "FAILED_SMTP", se.error_code[:64]))
            except Exception:
                dispatch_results.append((item, "FAILED_SMTP", "smtp_unexpected_error"))

        # ------------------------------------------------------------------
        # Phase 3: Short SQLite persistence with per-item SAVEPOINT isolation
        # ------------------------------------------------------------------
        if dispatch_results:
            with self.repository.connection() as conn:
                for item, deliv_status, error_code in dispatch_results:
                    aid = item["alert_id"]
                    uid = item["user_id"]
                    conn.execute("SAVEPOINT sp_alert_deliv")
                    try:
                        still_exists = conn.execute(
                            "SELECT 1 FROM saved_alerts WHERE id = ? AND user_id = ?",
                            (aid, uid),
                        ).fetchone()
                        if still_exists is None:
                            conn.execute("RELEASE SAVEPOINT sp_alert_deliv")
                            continue

                        if deliv_status in ("SENT", "TEST_OUTBOX"):
                            conn.execute(
                                """
                                INSERT INTO alert_deliveries (
                                    id, alert_id, user_id, match_fingerprint, matched_flights_json,
                                    delivery_status, retry_count, sent_at
                                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                                """,
                                (
                                    str(uuid.uuid4()),
                                    aid,
                                    uid,
                                    item["match_fp"],
                                    item["audit_matches_json"],
                                    deliv_status,
                                    now_iso,
                                ),
                            )
                            conn.execute(
                                """
                                UPDATE saved_alerts
                                SET last_notified_at = ?,
                                    notification_count = notification_count + 1,
                                    baseline_match_tokens_json = CASE
                                        WHEN updated_at = ?
                                         AND COALESCE(baseline_match_tokens_json, '') = ?
                                         AND COALESCE(last_matched_fingerprint, '') = ?
                                         AND expanded_airport_iatas_json = ?
                                         AND window_start_date = ?
                                         AND window_end_date = ?
                                         AND match_direction = ?
                                         AND required_seats = ?
                                         AND preferred_cabins_json = ?
                                        THEN ?
                                        ELSE baseline_match_tokens_json
                                    END,
                                    updated_at = CASE
                                        WHEN updated_at > ? THEN updated_at
                                        ELSE ?
                                    END
                                WHERE id = ? AND user_id = ?
                                """,
                                (
                                    now_iso,
                                    item["expected_updated_at"],
                                    item["expected_baseline_json"],
                                    item["expected_phase_a_fp"],
                                    item["expected_expanded_iatas"],
                                    item["expected_window_start"],
                                    item["expected_window_end"],
                                    item["expected_match_direction"],
                                    item["expected_required_seats"],
                                    item["expected_preferred_cabins"],
                                    item["merged_baseline_json"],
                                    now_iso,
                                    now_iso,
                                    aid,
                                    uid,
                                ),
                            )
                            conn.execute("RELEASE SAVEPOINT sp_alert_deliv")
                            sent_count += 1
                            if self.analytics_service is not None:
                                pending_analytics_events.append(
                                    {
                                        "event_type": "alert_triggered",
                                        "user_id": uid,
                                        "is_authenticated": True,
                                        "destination_iata": item["first_dest"],
                                        "holiday_code": item["holiday_code"],
                                        "travel_month": item["travel_month"],
                                        "metadata": {
                                            "alert_id": aid,
                                            "delivery_status": deliv_status,
                                            "matches_count": item["matches_count"],
                                        },
                                        "skip_bots": False,
                                    }
                                )
                        else:
                            conn.execute(
                                """
                                INSERT INTO alert_deliveries (
                                    id, alert_id, user_id, match_fingerprint, matched_flights_json,
                                    delivery_status, retry_count, error_code, sent_at
                                ) VALUES (?, ?, ?, ?, ?, 'FAILED_SMTP', ?, ?, ?)
                                """,
                                (
                                    str(uuid.uuid4()),
                                    aid,
                                    uid,
                                    item["match_fp"],
                                    item["audit_matches_json"],
                                    item["next_retry_count"],
                                    error_code,
                                    now_iso,
                                ),
                            )
                            conn.execute("RELEASE SAVEPOINT sp_alert_deliv")
                            failed_smtp += 1
                    except sqlite3.IntegrityError:
                        conn.execute("ROLLBACK TO SAVEPOINT sp_alert_deliv")
                        conn.execute("RELEASE SAVEPOINT sp_alert_deliv")
                        continue

        if self.analytics_service is not None and pending_analytics_events:
            for ev_payload in pending_analytics_events:
                self.analytics_service.record_event(**ev_payload)

        return {
            "status": "ok",
            "checked_alerts": checked_count,
            "expired_alerts": expired_count,
            "triggered_alerts": triggered_count,
            "cleared_alerts": cleared_count,
            "sent_alerts": sent_count,
            "skipped_cooldown": skipped_cooldown,
            "skipped_opt_out": skipped_opt_out,
            "skipped_in_app_only": skipped_in_app_only,
            "skipped_stale": skipped_stale,
            "skipped_baseline": skipped_baseline,
            "skipped_no_new_matches": skipped_no_new_matches,
            "failed_smtp": failed_smtp,
            "evaluated_at": now_iso,
        }


class AlertEvaluatorWorker:
    """Non-blocking background daemon thread triggered after `POST /api/v1/elal-bonus/sync`."""

    def __init__(
        self,
        alert_service: AlertService,
        base_url: str = "https://bonusflights.co.il",
        *,
        award_chart_service: Optional[Any] = None,
        on_post_sync_callback: Optional[Callable[[], None]] = None,
    ) -> None:
        self.alert_service = alert_service
        self.base_url = base_url
        self.award_chart_service = award_chart_service
        self.on_post_sync_callback = on_post_sync_callback
        self._queue: queue.Queue[Optional[dict[str, Any]]] = queue.Queue(maxsize=256)
        self._thread: Optional[threading.Thread] = None
        self._started = False
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._thread = threading.Thread(
                target=self._run_loop,
                name="bonusflights-alert-evaluator",
                daemon=True,
            )
            self._thread.start()

    def enqueue(
        self,
        *,
        touched_destinations: Optional[list[str]] = None,
        min_date: Optional[str] = None,
        max_date: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> None:
        if not self._started:
            return
        try:
            self._queue.put_nowait(
                {
                    "touched_destinations": list(touched_destinations or []),
                    "min_date": min_date,
                    "max_date": max_date,
                    "base_url": base_url,
                }
            )
        except queue.Full:
            pass

    def stop(self) -> None:
        with self._lock:
            if not self._started:
                return
            self._started = False
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                pass

    def _run_loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                break
            try:
                try:
                    self.alert_service.evaluate_alerts(
                        touched_destinations=item.get("touched_destinations"),
                        min_date=item.get("min_date"),
                        max_date=item.get("max_date"),
                        base_url=item.get("base_url") or self.base_url,
                    )
                except Exception:
                    pass
                if self.award_chart_service is not None:
                    try:
                        self.award_chart_service.maybe_send_expiry_reminder()
                    except Exception:
                        pass
                if self.on_post_sync_callback is not None:
                    try:
                        self.on_post_sync_callback()
                    except Exception:
                        pass
            finally:
                self._queue.task_done()

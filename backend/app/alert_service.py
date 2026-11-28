"""Account-Linked El Al Bonus-Seat Email Alerts ("צייד כרטיסי בונוס", `M6c` Part B).

Provides:
- Verified-Gmail & explicit `notifications_enabled` consent enforcement
  (atomic opt-in when `enable_notifications: true`; `409 notifications_opt_in_required` otherwise).
- Metropolitan IATA expansion via `METRO_IATA_EXPANSION` stored in `expanded_airport_iatas_json`.
- Additive `zero_bonus_alert_suggestion` builder for `POST /api/v1/vacations/search`.
- El Al `0`/`1`/`2+` seat cap & split-cabin matching logic + Sun d'Or & Shabbat filters.
- Deduplication, `cooldown_hours` with Upgrade Override (`BOTH_DIRECTIONS` or `1` -> `2+` seats),
  and failed-SMTP retry tracking (`retry_count < 2`).
- RFC 8058 safe unsubscribe: read-only GET confirmation HTML + immediate one-click POST pause.
- Non-blocking in-process daemon worker (`AlertEvaluatorWorker`) triggered post-sync.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import hashlib
import html
import json
import queue
import re
import secrets
import threading
from typing import Any, Optional
import urllib.parse
import uuid

from backend.app.analytics_service import AnalyticsService
from backend.app.calendar_engine.moe_calendar_service import (
    IsraeliWorkplaceCalendarService,
    MoECalendarService,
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
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_VALID_CABINS = frozenset({"ECONOMY", "PREMIUM", "BUSINESS"})
_VALID_DIRECTIONS = frozenset({"BOTH_DIRECTIONS", "ANY_DIRECTION", "OUTBOUND_ONLY"})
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
    "SUMMER_JULY": "יולי (חופש גדול)",
    "SUMMER_AUGUST": "אוגוסט (חופש גדול)",
    "YOM_KIPPUR_SUKKOT_BRIDGE": "גשר כיפור-סוכות",
    "FULL_TISHREI": "חגי תשרי",
}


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
        )
    dests: list[str] = []
    seen: set[str] = set()
    for raw in raw_dests:
        if not isinstance(raw, str):
            raise AlertError(422, "Each destination code must be a string.", error_code="invalid_destinations")
        tok = raw.strip().upper()
        if tok in ("ANYWHERE", "ALL", "*"):
            raise AlertError(
                422,
                "Please choose 1 to 5 specific destinations for bonus-seat alerts.",
                error_code="invalid_destinations",
            )
        if tok not in _VALID_METRO_CODES and not (len(tok) == 3 and tok.isalpha() and tok.isascii()):
            raise AlertError(422, f"Invalid destination code: {tok!r}", error_code="invalid_destinations")
        if tok not in seen:
            seen.add(tok)
            dests.append(tok)
    expanded = expand_destination_airports(dests)
    if not expanded:
        raise AlertError(422, "No valid destination airports resolved.", error_code="invalid_destinations")
    return dests, expanded


def _validate_cabins(raw_cabins: Any) -> list[str]:
    if raw_cabins is None:
        return ["ECONOMY"]
    if not isinstance(raw_cabins, list) or not raw_cabins:
        raise AlertError(422, "preferred_cabins must be a non-empty list.", error_code="invalid_cabins")
    out: list[str] = []
    for c in raw_cabins:
        cu = str(c or "").strip().upper()
        if cu not in _VALID_CABINS:
            raise AlertError(422, f"Invalid cabin: {cu!r}", error_code="invalid_cabins")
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

    # Deterministic month fallback for summer/named months
    month_defaults = {
        "SUMMER_JULY": (7, 1, 31),
        "SUMMER_AUGUST": (8, 1, 31),
        "PESACH": (4, 1, 30),
        "SUKKOT": (9, 20, 10),
        "HANUKKAH": (12, 1, 31),
        "ROSH_HASHANAH": (9, 1, 30),
        "SHAVUOT": (5, 15, 6),
        "PURIM": (3, 1, 31),
    }
    if h_code == "SUKKOT":
        return f"{target_year}-09-20", f"{target_year}-10-28"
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
    holiday_code = str(getattr(query, "direct_holiday_code", None) or "").strip().upper() or None
    target_year = getattr(query, "_resolved_target_year", None) or getattr(query, "direct_target_year", None)

    win_start = ""
    win_end = ""
    if d_mode == "SPECIFIC_DATES" and query.specific_departure_date and query.specific_return_date:
        flex = max(0, min(7, int(getattr(query, "flex_days_plus_minus", 0) or 0)))
        s_d = query.specific_departure_date if isinstance(query.specific_departure_date, date) else date.fromisoformat(str(query.specific_departure_date)[:10])
        e_d = query.specific_return_date if isinstance(query.specific_return_date, date) else date.fromisoformat(str(query.specific_return_date)[:10])
        win_start = (s_d - timedelta(days=flex)).isoformat()
        win_end = (e_d + timedelta(days=flex)).isoformat()
    elif holiday_code and target_year:
        win_start, win_end = _resolve_holiday_window(repository, holiday_code, int(target_year))
    else:
        today = _utc_now().date()
        win_start = (today + timedelta(days=14)).isoformat()
        win_end = (today + timedelta(days=120)).isoformat()

    seated_pax = int(getattr(profile, "adults_count", 2) or 2) + sum(
        1 for c in (getattr(profile, "children", None) or []) if int(getattr(c, "child_age_years", 6) or 0) >= 2
    )
    required_seats = max(1, min(8, seated_pax))
    pref_cabins = [
        str(c).upper()
        for c in (getattr(query, "preferred_cabins", None) or ["ECONOMY"])
        if str(c).upper() in _VALID_CABINS
    ] or ["ECONOMY"]

    return {
        "should_prompt": True,
        "reason": "NO_BONUS_SEATS_IN_WINDOW",
        "origin_iata": str(getattr(query, "origin_iata", "TLV") or "TLV").upper(),
        "destination_iatas": raw_dests,
        "date_selection_mode": d_mode if d_mode in _VALID_DATE_MODES else "HOLIDAY_DIRECT_INTENT",
        "holiday_code": holiday_code,
        "target_year": int(target_year) if target_year else None,
        "window_start_date": win_start,
        "window_end_date": win_end,
        "min_trip_nights": max(1, int(getattr(query, "min_trip_nights", 4) or 4)),
        "max_trip_nights": max(1, int(getattr(query, "max_trip_nights", 10) or 10)),
        "required_seats": required_seats,
        "preferred_cabins": pref_cabins,
        "allow_split_cabin": True,
        "include_sundor_flights": bool(getattr(query, "include_sundor_flights", True)),
        "created_from_zero_bonus": True,
        "two_plus_cap_notice_he": (
            f"מאגר אל על מדווח עד 2+ מושבים לטיסה — בהתראה ל-{required_seats} מושבים נעדכן ברגע שייפתחו 2+ מושבים "
            f"(או שילוב מחלקות) ונציין אימות מהיר בצ׳ק-אאוט."
            if required_seats >= 3
            else "נעדכן במייל ברגע שייפתחו מושבי בונוס מתאימים באל על עבור הבחירה שלך."
        ),
    }


def _seat_match_for_flight(
    row: dict[str, Any],
    *,
    required_seats: int,
    preferred_cabins: list[str],
    allow_split_cabin: bool,
    max_points_per_ticket: Optional[int],
) -> Optional[dict[str, Any]]:
    """Apply El Al `0`/`1`/`2+` seat cap and split-cabin domain rules to a single live flight."""
    cabin_info: list[dict[str, Any]] = []
    for cab in preferred_cabins:
        prefix = cab.lower()
        seats = int(row.get(f"{prefix}_award_seats") or 0)
        is_two_plus = bool(row.get(f"{prefix}_seats_is_two_plus"))
        pts = row.get(f"{prefix}_points_per_pax")
        if max_points_per_ticket is not None and pts is not None and int(pts) > int(max_points_per_ticket):
            continue
        if seats > 0:
            cabin_info.append(
                {
                    "cabin": cab,
                    "seats": seats,
                    "is_two_plus": is_two_plus,
                    "points_per_pax": int(pts) if pts is not None else None,
                }
            )
    if not cabin_info:
        return None

    # 1. Exact match (required_seats <= 2)
    if required_seats <= 2:
        for ci in cabin_info:
            if ci["seats"] >= required_seats:
                tier = "2+" if (ci["is_two_plus"] or ci["seats"] >= 2) else "1"
                return {
                    "match_strategy": "EXACT_CABIN_BONUS",
                    "matched_cabin": ci["cabin"],
                    "seat_tier": tier,
                    "requires_two_plus_verification": False,
                    "points_per_pax": ci["points_per_pax"],
                }
        return None

    # 2. Single-cabin 2+ match (required_seats >= 3)
    for ci in cabin_info:
        if ci["is_two_plus"]:
            return {
                "match_strategy": "TWO_PLUS_SINGLE_CABIN",
                "matched_cabin": ci["cabin"],
                "seat_tier": "2+",
                "requires_two_plus_verification": True,
                "points_per_pax": ci["points_per_pax"],
            }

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
            return {
                "match_strategy": "SPLIT_CABIN_BONUS",
                "matched_cabin": cabs_str,
                "seat_tier": "2+",
                "requires_two_plus_verification": True,
                "points_per_pax": min_pts,
            }
    return None


def _is_shabbat_flight(flight_date_str: str, dep_time_local: Optional[str]) -> bool:
    """Conservative Shabbat check (Friday >= 15:30 or Saturday < 20:30)."""
    try:
        d = date.fromisoformat(flight_date_str[:10])
    except ValueError:
        return False
    wd = d.weekday()  # Mon=0 .. Fri=4, Sat=5
    hh = 12
    mm = 0
    if dep_time_local and ":" in str(dep_time_local):
        try:
            parts = str(dep_time_local).split(":", 1)
            hh = int(parts[0])
            mm = int(parts[1][:2])
        except ValueError:
            pass
    mins = hh * 60 + mm
    if wd == 4 and mins >= 15 * 60 + 30:
        return True
    if wd == 5 and mins < 20 * 60 + 30:
        return True
    return False


class AlertService:
    """Manages account-linked bonus-seat watchlists, evaluation, email delivery, and RFC 8058 unsubscribe."""

    def __init__(
        self,
        repository: SQLiteRepository,
        share_email_service: ShareEmailService,
        analytics_service: Optional[AnalyticsService] = None,
    ) -> None:
        self.repository = repository
        self.share_email_service = share_email_service
        self.analytics_service = analytics_service

    @staticmethod
    def _row_to_alert(row: Any, last_delivery: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "alert_name": str(row["alert_name"] or ""),
            "origin_iata": str(row["origin_iata"] or "TLV"),
            "destination_iatas": json.loads(str(row["destination_iatas_json"] or "[]")),
            "expanded_airport_iatas": json.loads(str(row["expanded_airport_iatas_json"] or "[]")),
            "date_selection_mode": str(row["date_selection_mode"]),
            "holiday_code": row["holiday_code"],
            "target_year": row["target_year"],
            "window_start_date": str(row["window_start_date"]),
            "window_end_date": str(row["window_end_date"]),
            "min_trip_nights": int(row["min_trip_nights"]),
            "max_trip_nights": int(row["max_trip_nights"]),
            "required_seats": int(row["required_seats"]),
            "match_direction": str(row["match_direction"]),
            "preferred_cabins": json.loads(str(row["preferred_cabins_json"] or '["ECONOMY"]')),
            "allow_split_cabin": bool(row["allow_split_cabin"]),
            "include_sundor_flights": bool(row["include_sundor_flights"]),
            "avoid_shabbat_and_yom_kippur": bool(row["avoid_shabbat_and_yom_kippur"]),
            "max_points_per_ticket": row["max_points_per_ticket"],
            "created_from_zero_bonus": bool(row["created_from_zero_bonus"]),
            "status": str(row["status"]),
            "cooldown_hours": int(row["cooldown_hours"]),
            "last_checked_at": row["last_checked_at"],
            "last_notified_at": row["last_notified_at"],
            "notification_count": int(row["notification_count"] or 0),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "last_delivery": last_delivery,
        }

    def list_alerts(self, *, user_id: str) -> dict[str, Any]:
        with self.repository.connection() as conn:
            u_row = conn.execute(
                "SELECT email, email_verified, notification_email, notifications_enabled FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if u_row is None:
                raise AlertError(401, "User account not found.", error_code="unauthorized")

            alert_rows = conn.execute(
                """
                SELECT * FROM saved_alerts
                WHERE user_id = ?
                ORDER BY CASE status WHEN 'ACTIVE' THEN 0 WHEN 'TRIGGERED' THEN 1 WHEN 'PAUSED' THEN 2 ELSE 3 END,
                         updated_at DESC
                """,
                (user_id,),
            ).fetchall()

            alerts_out: list[dict[str, Any]] = []
            for ar in alert_rows:
                deliv = conn.execute(
                    """
                    SELECT id, delivery_status, matched_flights_json, retry_count, error_code, sent_at
                    FROM alert_deliveries
                    WHERE alert_id = ?
                    ORDER BY sent_at DESC
                    LIMIT 1
                    """,
                    (str(ar["id"]),),
                ).fetchone()
                last_deliv = None
                if deliv is not None:
                    last_deliv = {
                        "id": str(deliv["id"]),
                        "delivery_status": str(deliv["delivery_status"]),
                        "retry_count": int(deliv["retry_count"] or 0),
                        "error_code": deliv["error_code"],
                        "sent_at": str(deliv["sent_at"]),
                    }
                alerts_out.append(self._row_to_alert(ar, last_delivery=last_deliv))

        return {
            "notifications_enabled": bool(u_row["notifications_enabled"]),
            "notification_email": str(u_row["notification_email"] or u_row["email"]),
            "email_verified": bool(u_row["email_verified"]),
            "max_active": _MAX_ACTIVE_ALERTS,
            "alerts": alerts_out,
        }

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
        user_id = str(session["user_id"])

        dests, expanded_airports = _validate_alert_destinations(body.get("destination_iatas"))
        cabins = _validate_cabins(body.get("preferred_cabins"))

        origin = _clean_single_line(body.get("origin_iata") or "TLV", 8).upper()
        if len(origin) != 3 or not origin.isalpha():
            raise AlertError(422, "origin_iata must be a 3-letter IATA code.")

        d_mode = str(body.get("date_selection_mode") or "HOLIDAY_DIRECT_INTENT").strip().upper()
        if d_mode not in _VALID_DATE_MODES:
            raise AlertError(422, f"Invalid date_selection_mode: {d_mode!r}")

        holiday_code = _clean_single_line(body.get("holiday_code") or "", 64).upper() or None
        target_year_raw = body.get("target_year")
        target_year: Optional[int] = None
        if target_year_raw is not None and target_year_raw != "":
            try:
                target_year = int(target_year_raw)
            except (TypeError, ValueError) as exc:
                raise AlertError(422, "target_year must be an integer between 2025 and 2035.") from exc
            if not (2025 <= target_year <= 2035):
                raise AlertError(422, "target_year must be between 2025 and 2035.")

        win_start = str(body.get("window_start_date") or "").strip()[:10]
        win_end = str(body.get("window_end_date") or "").strip()[:10]
        if (not _ISO_DATE_RE.match(win_start) or not _ISO_DATE_RE.match(win_end)) and d_mode == "HOLIDAY_DIRECT_INTENT":
            if not holiday_code or not target_year:
                raise AlertError(
                    422,
                    "HOLIDAY_DIRECT_INTENT requires holiday_code & target_year (or explicit window_start_date & window_end_date).",
                )
            win_start, win_end = _resolve_holiday_window(self.repository, holiday_code, target_year)

        if not _ISO_DATE_RE.match(win_start) or not _ISO_DATE_RE.match(win_end):
            raise AlertError(422, "window_start_date and window_end_date must be YYYY-MM-DD.")
        if win_end < win_start:
            raise AlertError(422, "window_end_date must be >= window_start_date.")
        today_str = _utc_now().date().isoformat()
        if win_end < today_str:
            raise AlertError(422, "window_end_date must be today or in the future.")

        try:
            min_nights = max(1, min(30, int(body.get("min_trip_nights") or 4)))
            max_nights = max(min_nights, min(45, int(body.get("max_trip_nights") or max(10, min_nights))))
            req_seats = int(body.get("required_seats") or 2)
            cooldown = int(body.get("cooldown_hours") or 24)
        except (TypeError, ValueError) as exc:
            raise AlertError(422, "Invalid numeric alert parameter.") from exc
        if not (1 <= req_seats <= 8):
            raise AlertError(422, "required_seats must be between 1 and 8.")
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
        enable_notif = body.get("enable_notifications") is True
        alert_name = _clean_single_line(body.get("alert_name") or "", 120)
        if not alert_name:
            dest_lbl = ", ".join(dests[:3])
            h_lbl = _HOLIDAY_LABELS_HE.get(holiday_code or "", holiday_code or f"{win_start}–{win_end}")
            alert_name = f"{dest_lbl} · {h_lbl}{f' {target_year}' if target_year and holiday_code else ''}"[:120]

        now_iso = _now_iso()
        alert_id = str(uuid.uuid4())
        raw_unsub_token = secrets.token_urlsafe(32)
        unsub_hash = _sha256_hex(raw_unsub_token)

        with self.repository.connection() as conn:
            u_row = conn.execute(
                "SELECT email, email_verified, notification_email, notifications_enabled, notification_preferences_json FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if u_row is None:
                raise AlertError(401, "Authenticated user not found.", error_code="unauthorized")
            if int(u_row["email_verified"] or 0) != 1:
                raise AlertError(403, "Verified Gmail address is required for alerts.", error_code="email_not_verified")

            # Enforce explicit consent (zero silent opt-in)
            if int(u_row["notifications_enabled"] or 0) == 0:
                if not enable_notif:
                    raise AlertError(
                        409,
                        "Explicit email notification opt-in is required before enabling bonus-seat alerts.",
                        error_code="notifications_opt_in_required",
                        message_he="נדרש אישור מפורש לקבלת התראות במייל לפני הפעלת צייד הבונוס",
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

            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM saved_alerts WHERE user_id = ? AND status = 'ACTIVE'",
                (user_id,),
            ).fetchone()
            if int(cnt_row["cnt"] or 0) >= _MAX_ACTIVE_ALERTS:
                raise AlertError(
                    409,
                    f"Maximum of {_MAX_ACTIVE_ALERTS} active bonus-seat alerts reached.",
                    error_code="alert_limit_reached",
                )

            conn.execute(
                """
                INSERT INTO saved_alerts (
                    id, user_id, alert_name, origin_iata, destination_iatas_json,
                    expanded_airport_iatas_json, date_selection_mode, holiday_code, target_year,
                    window_start_date, window_end_date, min_trip_nights, max_trip_nights,
                    required_seats, match_direction, preferred_cabins_json, allow_split_cabin,
                    include_sundor_flights, avoid_shabbat_and_yom_kippur, max_points_per_ticket,
                    created_from_zero_bonus, status, cooldown_hours, unsubscribe_token_sha256,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?)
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
                metadata={"created_from_zero_bonus": from_zero, "required_seats": req_seats},
            )

        res = self._row_to_alert(saved_row)
        res["notifications_enabled"] = True
        return res

    def update_alert(self, *, user_id: str, alert_id: str, body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise AlertError(422, "Request body must be a JSON object.")
        updates: list[str] = []
        params: list[Any] = []

        if "status" in body:
            st = str(body["status"] or "").strip().upper()
            if st not in _VALID_MUTABLE_STATUSES:
                raise AlertError(422, "status must be ACTIVE or PAUSED.")
            updates.append("status = ?")
            params.append(st)
        if "alert_name" in body:
            updates.append("alert_name = ?")
            params.append(_clean_single_line(body["alert_name"] or "", 120))
        if "required_seats" in body:
            rs = int(body["required_seats"])
            if not (1 <= rs <= 8):
                raise AlertError(422, "required_seats must be between 1 and 8.")
            updates.append("required_seats = ?")
            params.append(rs)
        if "preferred_cabins" in body:
            cabs = _validate_cabins(body["preferred_cabins"])
            updates.append("preferred_cabins_json = ?")
            params.append(json.dumps(cabs, ensure_ascii=False))
        if "allow_split_cabin" in body:
            updates.append("allow_split_cabin = ?")
            params.append(1 if bool(body["allow_split_cabin"]) else 0)
        if "destination_iatas" in body:
            dests, expanded = _validate_alert_destinations(body["destination_iatas"])
            updates.append("destination_iatas_json = ?")
            params.append(json.dumps(dests, ensure_ascii=False))
            updates.append("expanded_airport_iatas_json = ?")
            params.append(json.dumps(expanded, ensure_ascii=False))
        if "cooldown_hours" in body:
            cd = int(body["cooldown_hours"])
            if not (1 <= cd <= 168):
                raise AlertError(422, "cooldown_hours must be between 1 and 168.")
            updates.append("cooldown_hours = ?")
            params.append(cd)

        if not updates:
            raise AlertError(422, "No valid alert fields provided to update.")

        updates.append("updated_at = ?")
        params.append(_now_iso())
        params.extend([alert_id, user_id])

        with self.repository.connection() as conn:
            cur = conn.execute(
                f"UPDATE saved_alerts SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
                params,
            )
            if int(cur.rowcount or 0) == 0:
                raise AlertError(404, "Alert not found.", error_code="not_found")
            row = conn.execute(
                "SELECT * FROM saved_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()
        return self._row_to_alert(row)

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
            "כל התראות המייל בחשבון כובו וההתראה הושהתה בהצלחה."
            if all_off
            else f"ההתראה <strong>{esc(str(row['alert_name'] or ''))}</strong> הושהתה בהצלחה. לא יישלחו עוד מיילים עבור מעקב זה."
        )
        return 200, self._build_unsub_html(
            title="ההתראה הושהתה בהצלחה",
            body=msg,
            form_html='<div style="margin-top:18px;text-align:center;"><a href="/" style="color:#1452A6;font-weight:700;text-decoration:none;">חזרה למתכנן החופשות</a></div>',
        ), {"status": "paused", "alert_id": str(row["id"]), "all_notifications_disabled": all_off}

    @staticmethod
    def _build_unsub_html(*, title: str, body: str, form_html: str) -> str:
        return f"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)} | breezyflights</title>
</head>
<body style="margin:0;padding:24px;background:#F2F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;direction:rtl;text-align:right;color:#0B1F3A;">
  <div style="max-width:480px;margin:40px auto;background:#FFFFFF;border:1px solid #CBD5E1;border-radius:16px;overflow:hidden;box-shadow:0 8px 24px rgba(11,31,58,0.08);">
    <div style="background:#0B1F3A;padding:18px 22px;color:#FFFFFF;">
      <div style="font-size:12px;color:#F5B841;font-weight:700;">breezyflights</div>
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
    # Evaluation & Delivery Engine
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
        dests = json.loads(str(alert_row.get("destination_iatas_json") or "[]"))
        first_dest = dests[0] if dests else ""
        cat = DESTINATION_CATALOG.get(first_dest) or {}
        dest_name = str(cat.get("city_he" if is_he else "city") or first_dest)
        h_code = str(alert_row.get("holiday_code") or "")
        h_lbl = _HOLIDAY_LABELS_HE.get(h_code, h_code) if is_he else h_code
        t_year = alert_row.get("target_year") or ""
        req_seats = int(alert_row.get("required_seats") or 2)
        needs_two_plus_note = any(m.get("requires_two_plus_verification") for m in matches)

        window_lbl = f"{h_lbl} {t_year}".strip() if h_lbl else f"{alert_row['window_start_date']}–{alert_row['window_end_date']}"
        if is_he:
            subject = f"🎯 נפתחו מושבי בונוס ל{dest_name} ({window_lbl}) — {req_seats} מושבים במעקב | breezyflights"
        else:
            subject = f"🎯 EL AL Bonus Seats Opened for {dest_name} ({window_lbl}) — {req_seats} seats | breezyflights"

        # Plain-text body
        lines: list[str] = []
        if is_he:
            lines.append(f"צייד כרטיסי הבונוס של breezyflights מצא זמינות חדשה עבור: {alert_row['alert_name']}")
            lines.append("=" * 44)
            for idx, m in enumerate(matches[:5], start=1):
                if m["type"] == "ROUND_TRIP":
                    lines.append(
                        f"{idx}. הלוך {m['outbound']['flight_number']} ({m['outbound']['flight_date']} {m['outbound']['origin_iata']}→{m['outbound']['destination_iata']}, {m['outbound']['seat_tier']} ב-{m['outbound']['matched_cabin']}) | "
                        f"חזור {m['inbound']['flight_number']} ({m['inbound']['flight_date']}, {m['inbound']['seat_tier']} ב-{m['inbound']['matched_cabin']}) · {m['nights']} לילות"
                    )
                else:
                    leg = m["leg"]
                    lines.append(
                        f"{idx}. {leg['direction']} {leg['flight_number']} ({leg['flight_date']} {leg['origin_iata']}→{leg['destination_iata']}, {leg['seat_tier']} ב-{leg['matched_cabin']})"
                    )
            if needs_two_plus_note:
                lines.append("")
                lines.append(
                    f"הערה חשובה: מאגר אל על מדווח עד 2+ מושבים — מומלץ לאמת {req_seats} מושבים (או שילוב מחלקות) בצ׳ק-אאוט של אל על."
                )
            lines.append("")
            lines.append(f"בדיקה והזמנה באתר: {clean_base}/")
            lines.append(f"הסרה בלחיצה אחת מהתראה זו: {unsubscribe_url}")
            lines.append("breezyflights היא אפליקציה עצמאית שאינה שייכת לאל על.")
        else:
            lines.append(f"breezyflights Bonus-Seat Hunter found new availability for: {alert_row['alert_name']}")
            lines.append("=" * 44)
            for idx, m in enumerate(matches[:5], start=1):
                if m["type"] == "ROUND_TRIP":
                    lines.append(
                        f"{idx}. Outbound {m['outbound']['flight_number']} ({m['outbound']['flight_date']} {m['outbound']['origin_iata']}→{m['outbound']['destination_iata']}, {m['outbound']['seat_tier']} {m['outbound']['matched_cabin']}) | "
                        f"Return {m['inbound']['flight_number']} ({m['inbound']['flight_date']}, {m['inbound']['seat_tier']} {m['inbound']['matched_cabin']}) · {m['nights']} nights"
                    )
                else:
                    leg = m["leg"]
                    lines.append(
                        f"{idx}. {leg['direction']} {leg['flight_number']} ({leg['flight_date']} {leg['origin_iata']}→{leg['destination_iata']}, {leg['seat_tier']} {leg['matched_cabin']})"
                    )
            if needs_two_plus_note:
                lines.append("")
                lines.append(
                    f"Important: EL AL reports up to 2+ seats per cabin — please verify {req_seats} seats at checkout on elal.com."
                )
            lines.append("")
            lines.append(f"Check & book on site: {clean_base}/")
            lines.append(f"One-click pause/unsubscribe: {unsubscribe_url}")
            lines.append("breezyflights is an independent planner not affiliated with EL AL.")
        plain_body = "\n".join(lines)

        # HTML body
        dir_attr = "rtl" if is_he else "ltr"
        align = "right" if is_he else "left"
        cards_html: list[str] = []
        for m in matches[:5]:
            if m["type"] == "ROUND_TRIP":
                ob = m["outbound"]
                ib = m["inbound"]
                pts = (ob.get("points_per_pax") or 0) + (ib.get("points_per_pax") or 0)
                pts_txt = (f"החל מ-{pts:,} נק׳ לכרטיס הלוך-חזור" if is_he else f"From {pts:,} pts round-trip") if pts > 0 else ""
                cards_html.append(
                    f'<div style="margin:0 0 12px 0;padding:13px 15px;background:#FFFFFF;border:1px dashed #B8CFF0;border-radius:12px;text-align:{align};">'
                    f'<div style="font-size:15px;font-weight:800;color:#0B1F3A;">'
                    f'<span dir="ltr">{esc(ob["origin_iata"])} ⇄ {esc(ob["destination_iata"])}</span> · {m["nights"]} {"לילות" if is_he else "nights"}'
                    f"</div>"
                    f'<div style="font-size:13px;color:#334155;margin-top:5px;">'
                    f'{"הלוך" if is_he else "Outbound"}: <strong dir="ltr">{esc(ob["flight_number"])}</strong> (<span dir="ltr">{esc(ob["flight_date"])}</span>) · <span style="color:#0C7A60;font-weight:700;">{esc(ob["seat_tier"])} {esc(ob["matched_cabin"])}</span><br/>'
                    f'{"חזור" if is_he else "Return"}: <strong dir="ltr">{esc(ib["flight_number"])}</strong> (<span dir="ltr">{esc(ib["flight_date"])}</span>) · <span style="color:#0C7A60;font-weight:700;">{esc(ib["seat_tier"])} {esc(ib["matched_cabin"])}</span>'
                    f"</div>"
                    f'{f"<div style=margin-top:5px;font-size:13px;color:#1452A6;font-weight:700;>{esc(pts_txt)}</div>" if pts_txt else ""}'
                    f"</div>"
                )
            else:
                leg = m["leg"]
                cards_html.append(
                    f'<div style="margin:0 0 12px 0;padding:13px 15px;background:#FFFFFF;border:1px dashed #B8CFF0;border-radius:12px;text-align:{align};">'
                    f'<div style="font-size:14px;font-weight:800;color:#0B1F3A;">'
                    f'<span dir="ltr">{esc(leg["flight_number"])} · {esc(leg["origin_iata"])} → {esc(leg["destination_iata"])} · {esc(leg["flight_date"])}</span>'
                    f"</div>"
                    f'<div style="font-size:13px;color:#0C7A60;font-weight:700;margin-top:4px;">{esc(leg["seat_tier"])} {esc(leg["matched_cabin"])}</div>'
                    f"</div>"
                )

        two_plus_html = ""
        if needs_two_plus_note:
            note_txt = (
                f"2+ מושבים מדווחים במאגר — מומלץ לאמת {req_seats} מושבים (או שילוב מחלקות) ישירות בצ׳ק-אאוט של אל על."
                if is_he
                else f"EL AL reports 2+ seats — please verify {req_seats} seats directly on elal.com checkout."
            )
            two_plus_html = (
                f'<div style="margin:12px 0;padding:11px 14px;background:#FEF5E7;border:1px solid #F3CE8E;border-radius:10px;color:#78350F;font-size:13px;">'
                f"ℹ️ {esc(note_txt)}</div>"
            )

        cta_lbl = "בדיקה והזמנה באתר" if is_he else "Check & Book on Site"
        manage_lbl = "ניהול התראות" if is_he else "Manage Alerts"
        unsub_lbl = "הסרה בלחיצה אחת מהתראה זו" if is_he else "Pause / Unsubscribe from this alert"
        disclaimer = (
            "breezyflights היא אפליקציית תכנון חופשות עצמאית שאינה שייכת או קשורה לאל על."
            if is_he
            else "breezyflights is an independent vacation planner not affiliated with EL AL."
        )

        html_body = f"""<!DOCTYPE html>
<html lang="{'he' if is_he else 'en'}" dir="{dir_attr}">
<head><meta charset="utf-8" /></head>
<body style="margin:0;padding:16px;background:#F2F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;direction:{dir_attr};text-align:{align};">
  <div style="max-width:600px;margin:0 auto;background:#FFFFFF;border-radius:14px;overflow:hidden;border:1px solid #CBD5E1;">
    <div style="background:#0B1F3A;padding:18px 22px;color:#FFFFFF;text-align:{align};">
      <div style="font-size:13px;color:#F5B841;font-weight:700;">breezyflights · 🎯 צייד כרטיסי בונוס</div>
      <div style="font-size:19px;font-weight:800;margin-top:4px;">{esc(str(alert_row['alert_name']))}</div>
    </div>
    <div style="padding:18px 22px;">
      {''.join(cards_html)}
      {two_plus_html}
      <div style="margin:18px 0 8px 0;text-align:center;">
        <a href="{esc(clean_base)}/" style="display:inline-block;padding:12px 22px;background:#1452A6;color:#FFFFFF;text-decoration:none;border-radius:10px;font-weight:700;font-size:15px;">{esc(cta_lbl)}</a>
      </div>
    </div>
    <div style="background:#F8FAFC;padding:12px 22px;border-top:1px solid #E2E8F0;font-size:12px;color:#64748B;text-align:{align};">
      <div><a href="{esc(clean_base)}/" style="color:#1452A6;text-decoration:none;font-weight:700;">{esc(manage_lbl)}</a> · <a href="{esc(unsubscribe_url)}" style="color:#64748B;text-decoration:underline;">{esc(unsub_lbl)}</a></div>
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
        base_url: str = "https://breezyflights.com",
        request_headers: Optional[dict[str, str]] = None,
        override_unsubscribe_tokens: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Evaluate active bonus-seat alerts against live synced inventory and dispatch matching emails."""
        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        today_str = now_dt.date().isoformat()
        touched_set = set(expand_destination_airports(touched_destinations or []))

        expired_count = 0
        checked_count = 0
        sent_count = 0
        skipped_cooldown = 0
        skipped_opt_out = 0
        failed_smtp = 0

        with self.repository.connection() as conn:
            # 1. Expire past-window alerts
            exp_cur = conn.execute(
                """
                UPDATE saved_alerts
                SET status = 'EXPIRED', updated_at = ?
                WHERE status = 'ACTIVE' AND window_end_date < ?
                """,
                (now_iso, today_str),
            )
            expired_count = int(exp_cur.rowcount or 0)

            # 2. Candidate live flights pre-filter (verified Section 5.4 SQL query)
            cand_rows = conn.execute(
                """
                SELECT
                    a.id AS alert_id,
                    a.user_id,
                    a.alert_name,
                    a.destination_iatas_json,
                    a.expanded_airport_iatas_json,
                    a.holiday_code,
                    a.target_year,
                    a.window_start_date,
                    a.window_end_date,
                    a.required_seats,
                    a.match_direction,
                    a.preferred_cabins_json,
                    a.allow_split_cabin,
                    a.avoid_shabbat_and_yom_kippur,
                    a.max_points_per_ticket,
                    a.cooldown_hours,
                    a.last_matched_fingerprint,
                    a.last_notified_at,
                    u.notification_email,
                    u.notifications_enabled,
                    u.email_verified,
                    u.notification_preferences_json,
                    a.min_trip_nights,
                    a.max_trip_nights,
                    f.id AS flight_id,
                    f.direction,
                    f.origin_iata,
                    f.destination_iata,
                    f.flight_number,
                    f.operating_carrier,
                    f.flight_date,
                    f.departure_time_local,
                    f.economy_award_seats,
                    f.economy_seats_is_two_plus,
                    f.economy_points_per_pax,
                    f.premium_award_seats,
                    f.premium_seats_is_two_plus,
                    f.premium_points_per_pax,
                    f.business_award_seats,
                    f.business_seats_is_two_plus,
                    f.business_points_per_pax
                FROM saved_alerts a
                JOIN users u ON u.id = a.user_id
                JOIN elal_bonus_availability f
                  ON f.flight_date BETWEEN a.window_start_date AND a.window_end_date
                 AND f.expires_at >= :now_iso
                 AND f.source_url LIKE '%#live%'
                 AND (a.include_sundor_flights = 1 OR f.operating_carrier != '2U')
                 AND (
                     (f.direction = 'OUTBOUND' AND f.origin_iata = a.origin_iata AND EXISTS (
                         SELECT 1 FROM json_each(a.expanded_airport_iatas_json) jd
                         WHERE UPPER(CAST(jd.value AS TEXT)) = f.destination_iata
                     ))
                     OR
                     (f.direction = 'INBOUND' AND a.match_direction != 'OUTBOUND_ONLY' AND f.destination_iata = a.origin_iata AND EXISTS (
                         SELECT 1 FROM json_each(a.expanded_airport_iatas_json) jd
                         WHERE UPPER(CAST(jd.value AS TEXT)) = f.origin_iata
                     ))
                 )
                WHERE a.status = 'ACTIVE'
                  AND a.window_end_date >= :today_date
                  AND (
                      (f.economy_award_seats > 0 AND EXISTS (SELECT 1 FROM json_each(a.preferred_cabins_json) jc WHERE jc.value = 'ECONOMY'))
                      OR (f.premium_award_seats > 0 AND EXISTS (SELECT 1 FROM json_each(a.preferred_cabins_json) jc WHERE jc.value = 'PREMIUM'))
                      OR (f.business_award_seats > 0 AND EXISTS (SELECT 1 FROM json_each(a.preferred_cabins_json) jc WHERE jc.value = 'BUSINESS'))
                  )
                ORDER BY a.id, f.flight_date ASC
                """,
                {"now_iso": now_iso, "today_date": today_str},
            ).fetchall()

            # Group flights by alert_id
            grouped: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
            for r in cand_rows:
                rd = dict(r)
                aid = str(rd["alert_id"])
                if touched_set:
                    ap_list = set(json.loads(str(rd["expanded_airport_iatas_json"] or "[]")))
                    if not (ap_list & touched_set):
                        continue
                if min_date and str(rd["window_end_date"]) < min_date:
                    continue
                if max_date and str(rd["window_start_date"]) > max_date:
                    continue
                if aid not in grouped:
                    grouped[aid] = (rd, [])
                grouped[aid][1].append(rd)

            for aid, (alert_meta, flights) in grouped.items():
                checked_count += 1
                conn.execute(
                    "UPDATE saved_alerts SET last_checked_at = ? WHERE id = ?",
                    (now_iso, aid),
                )

                req_seats = int(alert_meta["required_seats"] or 2)
                pref_cabins = json.loads(str(alert_meta["preferred_cabins_json"] or '["ECONOMY"]'))
                allow_split = bool(alert_meta["allow_split_cabin"])
                avoid_shabbat = bool(alert_meta["avoid_shabbat_and_yom_kippur"])
                max_pts = alert_meta["max_points_per_ticket"]
                match_dir = str(alert_meta["match_direction"] or "BOTH_DIRECTIONS")
                min_n = int(alert_meta["min_trip_nights"] or 4)
                max_n = int(alert_meta["max_trip_nights"] or 10)

                matched_out: list[dict[str, Any]] = []
                matched_in: list[dict[str, Any]] = []
                for fl in flights:
                    if avoid_shabbat and _is_shabbat_flight(str(fl["flight_date"]), fl.get("departure_time_local")):
                        continue
                    sm = _seat_match_for_flight(
                        fl,
                        required_seats=req_seats,
                        preferred_cabins=pref_cabins,
                        allow_split_cabin=allow_split,
                        max_points_per_ticket=max_pts,
                    )
                    if sm is None:
                        continue
                    leg_obj = {
                        "flight_id": str(fl["flight_id"]),
                        "direction": str(fl["direction"]),
                        "origin_iata": str(fl["origin_iata"]),
                        "destination_iata": str(fl["destination_iata"]),
                        "flight_number": str(fl["flight_number"]),
                        "flight_date": str(fl["flight_date"]),
                        **sm,
                    }
                    if leg_obj["direction"] == "OUTBOUND":
                        matched_out.append(leg_obj)
                    else:
                        matched_in.append(leg_obj)

                matches: list[dict[str, Any]] = []
                if match_dir == "BOTH_DIRECTIONS":
                    for ob in matched_out:
                        ob_d = date.fromisoformat(ob["flight_date"][:10])
                        for ib in matched_in:
                            if ib["origin_iata"] != ob["destination_iata"]:
                                continue
                            ib_d = date.fromisoformat(ib["flight_date"][:10])
                            nights = (ib_d - ob_d).days
                            if min_n <= nights <= max_n:
                                matches.append(
                                    {
                                        "type": "ROUND_TRIP",
                                        "outbound": ob,
                                        "inbound": ib,
                                        "nights": nights,
                                        "seat_tier": "2+" if (ob["seat_tier"] == "2+" and ib["seat_tier"] == "2+") else "1",
                                        "requires_two_plus_verification": bool(
                                            ob["requires_two_plus_verification"] or ib["requires_two_plus_verification"]
                                        ),
                                    }
                                )
                                if len(matches) >= 6:
                                    break
                        if len(matches) >= 6:
                            break
                elif match_dir == "OUTBOUND_ONLY":
                    for ob in matched_out[:6]:
                        matches.append(
                            {
                                "type": "ONE_WAY",
                                "leg": ob,
                                "seat_tier": ob["seat_tier"],
                                "requires_two_plus_verification": ob["requires_two_plus_verification"],
                            }
                        )
                else:  # ANY_DIRECTION
                    for leg in (matched_out + matched_in)[:6]:
                        matches.append(
                            {
                                "type": "ONE_WAY",
                                "leg": leg,
                                "seat_tier": leg["seat_tier"],
                                "requires_two_plus_verification": leg["requires_two_plus_verification"],
                            }
                        )

                if not matches:
                    continue

                # Deterministic fingerprint
                fp_tokens: list[str] = []
                for m in matches[:6]:
                    if m["type"] == "ROUND_TRIP":
                        fp_tokens.append(
                            f"RT:{m['outbound']['flight_id']}:{m['outbound']['seat_tier']}|{m['inbound']['flight_id']}:{m['inbound']['seat_tier']}"
                        )
                    else:
                        fp_tokens.append(f"OW:{m['leg']['flight_id']}:{m['leg']['seat_tier']}")
                match_fp = _sha256_hex("|".join(sorted(fp_tokens)))

                if str(alert_meta.get("last_matched_fingerprint") or "") == match_fp:
                    continue

                # Cooldown check with Upgrade Override
                in_cooldown = False
                last_notified = alert_meta.get("last_notified_at")
                if last_notified:
                    try:
                        ln_dt = datetime.fromisoformat(str(last_notified).replace("Z", "+00:00"))
                        cd_h = int(alert_meta.get("cooldown_hours") or 24)
                        if (now_dt - ln_dt) < timedelta(hours=cd_h):
                            in_cooldown = True
                    except ValueError:
                        in_cooldown = False

                if in_cooldown:
                    # Check previous delivery for upgrade override (BOTH_DIRECTIONS or 1 -> 2+)
                    prev_deliv = conn.execute(
                        """
                        SELECT matched_flights_json FROM alert_deliveries
                        WHERE alert_id = ? AND delivery_status IN ('SENT', 'TEST_OUTBOX')
                        ORDER BY sent_at DESC LIMIT 1
                        """,
                        (aid,),
                    ).fetchone()
                    is_upgrade = False
                    if prev_deliv is not None:
                        try:
                            prev_matches = json.loads(str(prev_deliv["matched_flights_json"] or "[]"))
                            prev_had_rt = any(pm.get("type") == "ROUND_TRIP" for pm in prev_matches)
                            curr_has_rt = any(cm.get("type") == "ROUND_TRIP" for cm in matches)
                            prev_had_two_plus = any(pm.get("seat_tier") == "2+" for pm in prev_matches)
                            curr_has_two_plus = any(cm.get("seat_tier") == "2+" for cm in matches)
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
                            (str(uuid.uuid4()), aid, str(alert_meta["user_id"]), match_fp, json.dumps(matches, ensure_ascii=False), now_iso),
                        )
                        continue

                # Re-verify user consent immediately prior to dispatch
                fresh_user = conn.execute(
                    "SELECT notifications_enabled, email_verified, notification_email, email, notification_preferences_json FROM users WHERE id = ?",
                    (str(alert_meta["user_id"]),),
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
                        (str(uuid.uuid4()), aid, str(alert_meta["user_id"]), match_fp, json.dumps(matches, ensure_ascii=False), now_iso),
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

                # Generate/rotate fresh unsubscribe token per alert email if needed or use provided test token
                raw_unsub = (override_unsubscribe_tokens or {}).get(aid) or secrets.token_urlsafe(32)
                conn.execute(
                    "UPDATE saved_alerts SET unsubscribe_token_sha256 = ? WHERE id = ?",
                    (_sha256_hex(raw_unsub), aid),
                )
                unsub_url = f"{base_url.rstrip('/')}/api/v1/alerts/unsubscribe/{raw_unsub}"
                subject, plain_body, html_body = self._compose_alert_email(
                    alert_row=alert_meta,
                    matches=matches,
                    base_url=base_url,
                    unsubscribe_url=unsub_url,
                    locale=locale,
                )

                try:
                    send_res = self.share_email_service.send_raw_email(
                        recipients=[recipient],
                        subject=subject,
                        plain_body=plain_body,
                        html_body=html_body,
                        extra_headers={
                            "List-Unsubscribe": f"<{unsub_url}>",
                            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                        },
                        request_headers=request_headers,
                        outbox_meta={
                            "kind": "bonus_seat_alert",
                            "alert_id": aid,
                            "user_id": str(alert_meta["user_id"]),
                            "unsubscribe_url": unsub_url,
                            "unsubscribe_token": raw_unsub,
                            "locale": locale,
                        },
                    )
                    deliv_status = "TEST_OUTBOX" if send_res.get("delivery_mode") == "test_outbox" else "SENT"
                    conn.execute(
                        """
                        INSERT INTO alert_deliveries (
                            id, alert_id, user_id, match_fingerprint, matched_flights_json,
                            delivery_status, retry_count, sent_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                        """,
                        (str(uuid.uuid4()), aid, str(alert_meta["user_id"]), match_fp, json.dumps(matches, ensure_ascii=False), deliv_status, now_iso),
                    )
                    conn.execute(
                        """
                        UPDATE saved_alerts
                        SET last_matched_fingerprint = ?,
                            last_notified_at = ?,
                            notification_count = notification_count + 1,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (match_fp, now_iso, now_iso, aid),
                    )
                    sent_count += 1
                    if self.analytics_service is not None:
                        dests = json.loads(str(alert_meta.get("destination_iatas_json") or "[]"))
                        self.analytics_service.record_event(
                            event_type="alert_triggered",
                            user_id=str(alert_meta["user_id"]),
                            is_authenticated=True,
                            destination_iata=dests[0] if dests else None,
                            holiday_code=alert_meta.get("holiday_code"),
                            travel_month=str(alert_meta.get("window_start_date") or "")[:7],
                            metadata={"delivery_status": deliv_status, "matches_count": len(matches)},
                        )
                except ShareEmailError as se:
                    failed_smtp += 1
                    conn.execute(
                        """
                        INSERT INTO alert_deliveries (
                            id, alert_id, user_id, match_fingerprint, matched_flights_json,
                            delivery_status, retry_count, error_code, sent_at
                        ) VALUES (?, ?, ?, ?, ?, 'FAILED_SMTP', 0, ?, ?)
                        """,
                        (str(uuid.uuid4()), aid, str(alert_meta["user_id"]), match_fp, json.dumps(matches, ensure_ascii=False), se.error_code[:64], now_iso),
                    )

        return {
            "status": "ok",
            "checked_alerts": checked_count,
            "expired_alerts": expired_count,
            "sent_alerts": sent_count,
            "skipped_cooldown": skipped_cooldown,
            "skipped_opt_out": skipped_opt_out,
            "failed_smtp": failed_smtp,
            "evaluated_at": now_iso,
        }


class AlertEvaluatorWorker:
    """Non-blocking background daemon thread triggered after `POST /api/v1/elal-bonus/sync`."""

    def __init__(self, alert_service: AlertService, base_url: str = "https://breezyflights.com") -> None:
        self.alert_service = alert_service
        self.base_url = base_url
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
                name="breezyflights-alert-evaluator",
                daemon=True,
            )
            self._thread.start()

    def enqueue(
        self,
        *,
        touched_destinations: Optional[list[str]] = None,
        min_date: Optional[str] = None,
        max_date: Optional[str] = None,
    ) -> None:
        if not self._started:
            return
        try:
            self._queue.put_nowait(
                {
                    "touched_destinations": list(touched_destinations or []),
                    "min_date": min_date,
                    "max_date": max_date,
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
                self.alert_service.evaluate_alerts(
                    touched_destinations=item.get("touched_destinations"),
                    min_date=item.get("min_date"),
                    max_date=item.get("max_date"),
                    base_url=self.base_url,
                )
            except Exception:
                pass
            finally:
                self._queue.task_done()

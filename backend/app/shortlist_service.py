"""Saved Favorite Vacations (`Shortlist`) with Always-Live Full-Card Rehydration (`M3` / `R2`).

Provides:
- User-scoped `saved_proposals` CRUD with deterministic Open-Jaw-safe `proposal_fingerprint`
  upserts and zero cascading FK dependency on `vacation_option_proposals` (survives live sync sweeps).
- Always-live full-card rehydration against `elal_bonus_availability`, current user profile,
  MoE/workplace calendar, and weather on every `GET`, `POST`, and `PATCH` call — returning a
  canonical `VacationOptionProposal.to_dict()` (`live_proposal`) identical in structure to
  `POST /api/v1/vacations/search`.
- Change delta reporting (`live_changes`) comparing saved baselines vs. live inventory.
- Strict Iron Rule enforcement for non-bookable items (`SOLD_OUT`, `DATE_PASSED`, `UNAVAILABLE`):
  zeros seats/flags, sets coverage to `NONE`, clears points and all 4 booking/verify URLs so stale
  inventory is never exposed as bookable.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import Enum
import hashlib
import json
import re
import sqlite3
from typing import Any, Optional
import uuid
from zoneinfo import ZoneInfo

from backend.app.analytics_service import AnalyticsService
from backend.app.calendar_engine.moe_calendar_service import (
    IsraeliWorkplaceCalendarService,
)
from backend.app.planner_synthesizer.bonus_planner_service import (
    BonusVacationPlannerService,
    _bonus_direction_coverage,
    _build_passenger_specs,
    _cabin_award_info,
    _direction_bonus_seats,
    _min_one_way_points,
    build_elal_google_flights_url,
)
from backend.app.pricing.elal_award_chart_service import (
    ElAlAwardChartService,
    compute_active_one_way_min_points,
)
from backend.app.tuesday_deal_service import TuesdayDealService
from backend.app.schemas.domain import (
    AirlineSelectionMode,
    DateSelectionMode,
    ElAlBonusAvailability,
    FamilyProfile,
    FlightItinerary,
    FlightLeg,
    FlightSearchQuery,
    FulfillmentStrategy,
)
from backend.app.share_email_service import (
    _clean_multiline,
    _clean_single_line,
)
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import (
    DESTINATION_CATALOG,
    build_clean_guest_profile,
)


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _now_iso() -> str:
    return _utc_now().isoformat().replace("+00:00", "Z")


def _israel_today() -> date:
    try:
        return datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    except Exception:
        return datetime.now(UTC).date()


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _clamp_seats(value: Optional[int]) -> Optional[int]:
    if value is None:
        return None
    return max(0, min(9, int(value)))


def _clamp_non_negative_seats(value: Optional[int]) -> Optional[int]:
    if value is None:
        return None
    return max(0, int(value))


def _parse_optional_int(value: Any) -> Optional[int]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


_MAX_ACTIVE_FAVORITES = 50
_MAX_SNAPSHOT_BYTES = 32 * 1024
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_VALID_CABINS = frozenset({"ECONOMY", "PREMIUM", "BUSINESS"})
_VALID_COVERAGES = frozenset({"BOTH_DIRECTIONS", "OUTBOUND_ONLY", "INBOUND_ONLY", "NONE"})
_VALID_BONUS_STRATEGIES = frozenset(
    {
        "FULL_BONUS_SAME_CABIN",
        "SPLIT_CABIN_BONUS",
        "HYBRID_BONUS_PLUS_CASH",
        "ONE_WAY_BONUS_ONE_WAY_CASH",
        "CASH_AND_POINTS",
        "MULTI_CLUB_PER_PASSENGER_SPLIT",
    }
)

# Defensive fallback mapping used ONLY if an un-migrated legacy SQLite connection
# still enforces the pre-M3 5-value CHECK constraint on saved_proposals.live_availability_status.
_DB_STATUS_MAP: dict[str, str] = {
    "AVAILABLE": "AVAILABLE",
    "PARTIAL_AVAILABLE": "LOW_SEATS",
    "SOLD_OUT": "SOLD_OUT",
    "DATE_PASSED": "DATE_PASSED",
    "UNAVAILABLE": "UNKNOWN",
}


class ShortlistError(Exception):
    """Structured HTTP-mapped error raised by `ShortlistService`."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        error_code: str = "shortlist_error",
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = str(detail)
        self.error_code = str(error_code)
        self.extra = dict(extra or {})


def _normalize_flight_number(raw: Any) -> Optional[str]:
    clean = _clean_single_line(raw or "", 24).upper()
    if not clean:
        return None
    return clean


def _first_present_value(*values: Any) -> Any:
    for val in values:
        if val is not None and str(val).strip() != "":
            return val
    return None


def _parse_optional_iso_date(
    raw_val: Any, field_name: str
) -> tuple[Optional[str], Optional[date]]:
    if raw_val is None:
        return None, None
    if isinstance(raw_val, datetime):
        d = raw_val.date()
        return d.isoformat(), d
    if isinstance(raw_val, date):
        return raw_val.isoformat(), raw_val
    if not isinstance(raw_val, str):
        raise ShortlistError(
            422,
            f"proposal_snapshot.{field_name} must be a valid YYYY-MM-DD date.",
            error_code="invalid_snapshot",
        )
    cleaned = raw_val.strip()
    if not cleaned:
        return None, None
    if len(cleaned) > 64:
        raise ShortlistError(
            422,
            f"Invalid {field_name}: expected YYYY-MM-DD.",
            error_code="invalid_snapshot",
        )
    if len(cleaned) > 10:
        if cleaned[10] not in ("T", "t", " ") or not _ISO_DATE_RE.match(cleaned[:10]):
            raise ShortlistError(
                422,
                f"Invalid {field_name}: expected YYYY-MM-DD.",
                error_code="invalid_snapshot",
            )
        try:
            dt = datetime.fromisoformat(
                cleaned.replace("Z", "+00:00").replace("z", "+00:00")
            )
        except ValueError as exc:
            raise ShortlistError(
                422,
                f"Invalid {field_name}: expected YYYY-MM-DD.",
                error_code="invalid_snapshot",
            ) from exc
        d = dt.date()
        return d.isoformat(), d
    if not _ISO_DATE_RE.match(cleaned):
        raise ShortlistError(
            422,
            f"Invalid {field_name}: expected YYYY-MM-DD.",
            error_code="invalid_snapshot",
        )
    try:
        return cleaned, date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ShortlistError(
            422,
            f"Invalid {field_name}: {cleaned} is not a valid calendar date.",
            error_code="invalid_snapshot",
        ) from exc


def _normalize_yk_legs(
    raw_legs: Any,
    *,
    default_origin: str,
    default_dest: str,
    default_date: Optional[date],
) -> list[dict[str, Any]]:
    if not isinstance(raw_legs, list) or default_date is None:
        return []
    normalized: list[dict[str, Any]] = []
    for leg in raw_legs:
        if not isinstance(leg, dict):
            continue
        raw_ld = leg.get("flight_date") or leg.get("departure_date")
        eff_ld: date = default_date
        if isinstance(raw_ld, datetime):
            eff_ld = raw_ld.date()
        elif isinstance(raw_ld, date):
            eff_ld = raw_ld
        elif isinstance(raw_ld, str) and len(raw_ld.strip()) >= 10:
            try:
                eff_ld = date.fromisoformat(raw_ld.strip()[:10])
            except ValueError:
                eff_ld = default_date
        normalized.append(
            {
                "origin_iata": str(leg.get("origin_iata") or default_origin).upper(),
                "destination_iata": str(leg.get("destination_iata") or default_dest).upper(),
                "flight_date": eff_ld,
                "departure_time_local": str(leg.get("departure_time_local") or ""),
                "arrival_time_local": str(leg.get("arrival_time_local") or ""),
            }
        )
    return normalized


def _extract_snapshot_fields(raw_snap: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized denormalized columns, M3 live-baseline columns & Open-Jaw fingerprint."""
    if not isinstance(raw_snap, dict):
        raise ShortlistError(
            422, "proposal_snapshot must be a JSON object.", error_code="invalid_snapshot"
        )

    it = raw_snap.get("itinerary") if isinstance(raw_snap.get("itinerary"), dict) else {}
    out_legs = it.get("outbound_legs") if isinstance(it.get("outbound_legs"), list) else []
    in_legs = it.get("inbound_legs") if isinstance(it.get("inbound_legs"), list) else []
    first_out = out_legs[0] if out_legs and isinstance(out_legs[0], dict) else {}
    first_in = in_legs[0] if in_legs and isinstance(in_legs[0], dict) else {}

    origin_iata = _clean_single_line(
        raw_snap.get("origin_iata")
        or it.get("origin_iata")
        or first_out.get("origin_iata")
        or first_in.get("destination_iata")
        or "TLV",
        8,
    ).upper()
    dest_iata = _clean_single_line(
        raw_snap.get("destination_iata")
        or it.get("destination_iata")
        or first_out.get("destination_iata")
        or raw_snap.get("return_origin_iata")
        or it.get("return_origin_iata")
        or first_in.get("origin_iata")
        or "",
        8,
    ).upper()
    return_origin_iata = _clean_single_line(
        raw_snap.get("return_origin_iata")
        or it.get("return_origin_iata")
        or first_in.get("origin_iata")
        or dest_iata,
        8,
    ).upper() or dest_iata

    raw_dep_val = _first_present_value(
        raw_snap.get("departure_date"),
        it.get("departure_date"),
        first_out.get("flight_date"),
        first_out.get("departure_date"),
    )
    raw_ret_val = _first_present_value(
        raw_snap.get("return_date"),
        it.get("return_date"),
        first_in.get("flight_date"),
        first_in.get("departure_date"),
    )
    dep_str, dep_d = _parse_optional_iso_date(raw_dep_val, "departure_date")
    ret_str, ret_d = _parse_optional_iso_date(raw_ret_val, "return_date")

    if dep_d is None and ret_d is None:
        raw_flight_date = _first_present_value(
            raw_snap.get("flight_date"),
            it.get("flight_date"),
        )
        if raw_flight_date is not None:
            dir_hint = _clean_single_line(
                raw_snap.get("one_way_direction")
                or it.get("one_way_direction")
                or raw_snap.get("bonus_direction_coverage")
                or it.get("bonus_direction_coverage")
                or "",
                24,
            ).upper()
            if dir_hint in ("OUTBOUND", "OUTBOUND_ONLY"):
                dep_str, dep_d = _parse_optional_iso_date(raw_flight_date, "flight_date")
            elif dir_hint in ("INBOUND", "INBOUND_ONLY"):
                ret_str, ret_d = _parse_optional_iso_date(raw_flight_date, "flight_date")

    if not dest_iata or (dep_d is None and ret_d is None):
        raise ShortlistError(
            422,
            "proposal_snapshot must include destination_iata and at least one of departure_date or return_date (YYYY-MM-DD).",
            error_code="invalid_snapshot",
        )

    explicit_one_way = (raw_snap.get("is_one_way") is True) or (it.get("is_one_way") is True)
    if explicit_one_way and dep_d is not None and ret_d is not None:
        raw_ow_dir = _clean_single_line(
            raw_snap.get("one_way_direction") or it.get("one_way_direction") or "",
            16,
        ).upper()
        raw_ow_cov = _clean_single_line(
            raw_snap.get("bonus_direction_coverage") or it.get("bonus_direction_coverage") or "",
            24,
        ).upper()
        if raw_ow_dir == "INBOUND" or (not raw_ow_dir and raw_ow_cov == "INBOUND_ONLY"):
            dep_str, dep_d = None, None
        elif raw_ow_dir == "OUTBOUND" or (not raw_ow_dir and raw_ow_cov == "OUTBOUND_ONLY"):
            ret_str, ret_d = None, None
        elif raw_ow_cov == "INBOUND_ONLY":
            dep_str, dep_d = None, None
        else:
            ret_str, ret_d = None, None

    if dep_d is not None and ret_d is not None and ret_d < dep_d:
        raise ShortlistError(
            422,
            "return_date must be on or after departure_date.",
            error_code="invalid_snapshot",
        )

    is_one_way = (dep_d is None) != (ret_d is None)
    one_way_direction: Optional[str] = (
        ("OUTBOUND" if dep_d is not None else "INBOUND") if is_one_way else None
    )

    trip_nights: Optional[int]
    if is_one_way:
        trip_nights = None
    else:
        assert dep_d is not None and ret_d is not None
        computed_nights = max(1, (ret_d - dep_d).days)
        raw_nights = raw_snap.get("trip_nights") or it.get("trip_nights") or computed_nights
        try:
            trip_nights = max(1, min(60, int(raw_nights)))
        except (TypeError, ValueError):
            trip_nights = computed_nights

    cat_entry = DESTINATION_CATALOG.get(dest_iata) or {}
    city_he = _clean_single_line(
        raw_snap.get("destination_city_he")
        or raw_snap.get("destination_name_he")
        or it.get("destination_city_he")
        or cat_entry.get("city_he")
        or dest_iata,
        80,
    )
    city_en = _clean_single_line(
        raw_snap.get("destination_city_en")
        or raw_snap.get("destination_name_en")
        or it.get("destination_city_en")
        or cat_entry.get("city_en")
        or dest_iata,
        80,
    )

    holidays = raw_snap.get("associated_holiday_codes") or []
    holiday_code = _clean_single_line(
        raw_snap.get("holiday_code")
        or (holidays[0] if isinstance(holidays, list) and holidays else ""),
        64,
    ).upper() or None

    flight_date_holiday_he = (
        _clean_single_line(raw_snap.get("flight_date_holiday_he") or "", 160) or None
    )
    flight_date_holiday_en = (
        _clean_single_line(raw_snap.get("flight_date_holiday_en") or "", 160) or None
    )

    outbound_bonus_id = _clean_single_line(
        raw_snap.get("outbound_bonus_id") or it.get("outbound_bonus_id") or "", 128
    ) or None
    inbound_bonus_id = _clean_single_line(
        raw_snap.get("inbound_bonus_id") or it.get("inbound_bonus_id") or "", 128
    ) or None

    out_flt = _normalize_flight_number(
        raw_snap.get("outbound_flight_number") or first_out.get("flight_number")
    )
    in_flt = _normalize_flight_number(
        raw_snap.get("inbound_flight_number") or first_in.get("flight_number")
    )

    cabin = _clean_single_line(
        raw_snap.get("primary_cabin") or it.get("primary_cabin") or "ECONOMY", 16
    ).upper()
    if cabin not in _VALID_CABINS:
        cabin = "ECONOMY"

    raw_out_seats = _parse_optional_int(
        it.get("outbound_bonus_seats")
        if it.get("outbound_bonus_seats") is not None
        else (
            raw_snap.get("outbound_bonus_seats")
            if raw_snap.get("outbound_bonus_seats") is not None
            else raw_snap.get("saved_outbound_seats")
        )
    )
    raw_in_seats = _parse_optional_int(
        it.get("inbound_bonus_seats")
        if it.get("inbound_bonus_seats") is not None
        else (
            raw_snap.get("inbound_bonus_seats")
            if raw_snap.get("inbound_bonus_seats") is not None
            else raw_snap.get("saved_inbound_seats")
        )
    )
    saved_outbound_seats = _clamp_non_negative_seats(raw_out_seats)
    saved_inbound_seats = _clamp_non_negative_seats(raw_in_seats)

    if is_one_way:
        if one_way_direction == "OUTBOUND":
            in_flt = None
            inbound_bonus_id = None
            saved_inbound_seats = None
        else:
            out_flt = None
            outbound_bonus_id = None
            saved_outbound_seats = None

    raw_cov = _clean_single_line(
        raw_snap.get("bonus_direction_coverage") or it.get("bonus_direction_coverage") or "",
        24,
    ).upper()
    if is_one_way:
        expected_cov = "OUTBOUND_ONLY" if one_way_direction == "OUTBOUND" else "INBOUND_ONLY"
        cov = raw_cov if raw_cov in (expected_cov, "NONE") else expected_cov
    elif raw_cov in _VALID_COVERAGES:
        cov = raw_cov
    elif saved_outbound_seats is not None or saved_inbound_seats is not None:
        cov = _bonus_direction_coverage(saved_outbound_seats, saved_inbound_seats)
    else:
        cov = "BOTH_DIRECTIONS"

    default_strategy = (
        "ONE_WAY_BONUS_ONE_WAY_CASH" if is_one_way else "FULL_BONUS_SAME_CABIN"
    )
    strategy = _clean_single_line(
        raw_snap.get("fulfillment_strategy")
        or it.get("fulfillment_strategy")
        or default_strategy,
        48,
    ).upper()

    try:
        pax_cnt = max(
            1,
            min(
                12,
                int(
                    raw_snap.get("seated_passengers_count")
                    or it.get("seated_passengers_count")
                    or 2
                ),
            ),
        )
    except (TypeError, ValueError):
        pax_cnt = 2

    try:
        total_pts = max(
            0,
            int(
                raw_snap.get("total_matmid_points")
                or it.get("total_matmid_points")
                or 0
            ),
        )
    except (TypeError, ValueError):
        total_pts = 0

    saved_min_pts: Optional[int] = None
    for candidate_pts in (
        it.get("min_points_per_bonus_ticket"),
        raw_snap.get("min_points_per_bonus_ticket"),
        it.get("min_points_per_ticket"),
        raw_snap.get("min_points_per_ticket"),
        it.get("min_round_trip_points_per_pax"),
        raw_snap.get("saved_min_points_per_bonus_ticket"),
    ):
        parsed_pts = _parse_optional_int(candidate_pts)
        if parsed_pts is not None and parsed_pts > 0:
            saved_min_pts = parsed_pts
            break
    if saved_min_pts is None and total_pts > 0:
        est = int(round(total_pts / max(1, pax_cnt)))
        if est > 0:
            saved_min_pts = est
    min_pts_legacy = int(saved_min_pts) if saved_min_pts is not None else 0

    workdays_off: Optional[float] = None
    if not is_one_way:
        raw_wd = raw_snap.get("workplace_vacation_days_cost")
        if raw_wd is None:
            raw_wd = raw_snap.get("workdays_off_required")
        if raw_wd is None and isinstance(raw_snap.get("workplace_metrics"), dict):
            raw_wd = raw_snap["workplace_metrics"].get("workdays_off_required")
        if raw_wd is not None and raw_wd != "":
            try:
                workdays_off = round(max(0.0, float(raw_wd)), 2)
            except (TypeError, ValueError):
                workdays_off = None

    try:
        ctos = float(raw_snap.get("combined_trip_optimization_score") or 0.0)
        ctos = max(0.0, min(100.0, round(ctos, 2)))
    except (TypeError, ValueError):
        ctos = 0.0

    # Include return_origin_iata and null-safe date slots so Open-Jaw, RT, and one-way never collide
    fp_raw = (
        f"{origin_iata}|{dest_iata}|{return_origin_iata}|{dep_str or ''}|{ret_str or ''}|"
        f"{out_flt or ''}|{in_flt or ''}|{cabin}|{strategy}"
    )
    fingerprint = _sha256_hex(fp_raw)

    return {
        "proposal_fingerprint": fingerprint,
        "origin_iata": origin_iata,
        "destination_iata": dest_iata,
        "return_origin_iata": return_origin_iata,
        "destination_city_he": city_he,
        "destination_city_en": city_en,
        "departure_date": dep_str,
        "return_date": ret_str,
        "trip_nights": trip_nights,
        "is_one_way": is_one_way,
        "one_way_direction": one_way_direction,
        "flight_date_holiday_he": flight_date_holiday_he,
        "flight_date_holiday_en": flight_date_holiday_en,
        "holiday_code": holiday_code,
        "outbound_flight_number": out_flt,
        "inbound_flight_number": in_flt,
        "outbound_bonus_id": outbound_bonus_id,
        "inbound_bonus_id": inbound_bonus_id,
        "primary_cabin": cabin,
        "bonus_direction_coverage": cov,
        "fulfillment_strategy": strategy,
        "seated_passengers_count": pax_cnt,
        "min_points_per_ticket": min_pts_legacy,
        "saved_min_points_per_bonus_ticket": saved_min_pts,
        "saved_outbound_seats": saved_outbound_seats,
        "saved_inbound_seats": saved_inbound_seats,
        "total_matmid_points": total_pts,
        "workdays_off_required": workdays_off,
        "combined_trip_optimization_score": ctos,
    }


def _has_live_seats(award: Optional[ElAlBonusAvailability], pref_cabins: list[str]) -> bool:
    if award is None:
        return False
    seats, _ = _direction_bonus_seats(award, pref_cabins)
    return bool(seats and seats > 0)


def _rank_leg_candidate(
    award: ElAlBonusAvailability, pref_cabins: list[str]
) -> tuple[int, int, str]:
    total_seats = 0
    best_pts = 10**9
    for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
        if cab not in pref_cabins:
            continue
        s, _two_p, _rbd, pts = _cabin_award_info(award, cab)
        if s > 0 and pts > 0:
            total_seats += int(s)
            if pts < best_pts:
                best_pts = int(pts)
    return (-total_seats, best_pts, str(award.flight_number or ""))


def _compute_live_min_points(
    out_award: Optional[ElAlBonusAvailability],
    in_award: Optional[ElAlBonusAvailability],
    pref_cabins: list[str],
) -> tuple[Optional[int], Optional[str]]:
    """Compute canonical `(min_points_per_bonus_ticket, min_points_basis)` directly from live awards."""
    out_pts_by_cab: dict[str, int] = {}
    in_pts_by_cab: dict[str, int] = {}
    for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
        if cab not in pref_cabins:
            continue
        if out_award is not None:
            s, _tp, _rbd, pts = _cabin_award_info(out_award, cab)
            if s > 0 and pts > 0:
                out_pts_by_cab[cab] = int(pts)
        if in_award is not None:
            s, _tp, _rbd, pts = _cabin_award_info(in_award, cab)
            if s > 0 and pts > 0:
                in_pts_by_cab[cab] = int(pts)

    if out_pts_by_cab and in_pts_by_cab:
        common = [
            out_pts_by_cab[c] + in_pts_by_cab[c]
            for c in ("ECONOMY", "PREMIUM", "BUSINESS")
            if c in out_pts_by_cab and c in in_pts_by_cab
        ]
        if common:
            return min(common), "ROUND_TRIP"
        return min(out_pts_by_cab.values()) + min(in_pts_by_cab.values()), "ROUND_TRIP"
    if out_pts_by_cab:
        return min(out_pts_by_cab.values()), "ONE_WAY"
    if in_pts_by_cab:
        return min(in_pts_by_cab.values()), "ONE_WAY"
    return None, None


def _unavailable_explanation_he(canonical_status: str) -> str:
    if canonical_status == "DATE_PASSED":
        return "תאריך הטיסה כבר חלף — ההצעה נשמרה לעיון בלבד ואינה זמינה עוד להזמנה."
    if canonical_status == "SOLD_OUT":
        return "מושבי הבונוס בהצעה זו אזלו בסנכרון האחרון — ההצעה אינה זמינה עוד להזמנה."
    return "ההצעה אינה זמינה עוד במלאי הבונוס העדכני ואינה פתוחה להזמנה."


def _enforce_unavailable_iron_rule(
    live_proposal: dict[str, Any], canonical_status: str
) -> dict[str, Any]:
    """Unconditionally strip all bookable seats, points, and booking URLs for unavailable items."""
    it = live_proposal.get("itinerary")
    if isinstance(it, dict):
        it["outbound_bonus_seats"] = 0
        it["inbound_bonus_seats"] = 0
        it["outbound_bonus_seats_is_two_plus"] = False
        it["inbound_bonus_seats_is_two_plus"] = False
        it["bonus_direction_coverage"] = "NONE"
        it["min_points_per_bonus_ticket"] = None
        it["min_points_basis"] = None
        it["min_points_one_way"] = None
        it["elal_award_pricing"] = None
        it["booking_deep_link_url"] = None
        it["elal_google_flights_url"] = None
        it["elal_google_flights_single_adult_url"] = None
        it["rbddataclients_verify_url"] = None
        it["utilizes_elal_bonus"] = False
        it["bonus_tickets_count"] = 0
        it["cash_tickets_count"] = 0
        it["requires_two_plus_seat_verification"] = False
        it["outbound_bonus_id"] = None
        it["inbound_bonus_id"] = None
    live_proposal["flight_bonus_value_score"] = 0.0
    live_proposal["alternative_strategies"] = []
    live_proposal["explanation_summary_he"] = _unavailable_explanation_he(canonical_status)
    return live_proposal


def _resolve_one_way_points(
    min_pts: Optional[int],
    one_way_pts: Optional[int],
    basis: Optional[str],
    coverage: Optional[str],
) -> Optional[int]:
    """Resolve a canonical one-way bonus points figure for delta comparison."""
    ow = _parse_optional_int(one_way_pts)
    if ow is not None and ow > 0:
        return ow
    mp = _parse_optional_int(min_pts)
    if mp is None or mp <= 0:
        return None
    norm_basis = str(basis or "").strip().upper()
    norm_cov = str(coverage or "").strip().upper()
    if norm_basis == "ONE_WAY" or (
        norm_basis != "ROUND_TRIP" and norm_cov in ("OUTBOUND_ONLY", "INBOUND_ONLY")
    ):
        return mp
    return int(round(mp / 2))


def _compute_live_changes(
    *,
    is_bookable: bool,
    canonical_status: str,
    saved_coverage: str,
    live_coverage: str,
    saved_min_points: Optional[int],
    live_min_points: Optional[int],
    saved_outbound_seats: Optional[int],
    live_outbound_seats: int,
    saved_inbound_seats: Optional[int],
    live_inbound_seats: int,
    saved_min_points_one_way: Optional[int] = None,
    live_min_points_one_way: Optional[int] = None,
) -> dict[str, Any]:
    cmp_saved_pts = (
        saved_min_points_one_way if saved_min_points_one_way is not None else saved_min_points
    )
    cmp_live_pts = (
        live_min_points_one_way if live_min_points_one_way is not None else live_min_points
    )
    seats_changed = (
        (saved_outbound_seats is not None and int(saved_outbound_seats) != int(live_outbound_seats))
        or (saved_inbound_seats is not None and int(saved_inbound_seats) != int(live_inbound_seats))
    )
    points_changed = (
        cmp_saved_pts is not None
        and cmp_live_pts is not None
        and int(cmp_saved_pts) != int(cmp_live_pts)
    )
    coverage_changed = str(saved_coverage or "").upper() != str(live_coverage or "").upper()
    has_changes = bool(seats_changed or points_changed or coverage_changed or not is_bookable)

    summary_he = ""
    if not is_bookable:
        if canonical_status == "DATE_PASSED":
            summary_he = "תאריך הטיסה כבר חלף — ההצעה אינה זמינה עוד להזמנה"
        elif canonical_status == "SOLD_OUT":
            summary_he = "מושבי הבונוס אזלו בסנכרון האחרון — ההצעה אינה זמינה עוד להזמנה"
        else:
            summary_he = "ההצעה אינה זמינה עוד להזמנה במלאי העדכני"
    elif has_changes:
        parts: list[str] = []
        if coverage_changed:
            if live_coverage == "OUTBOUND_ONLY":
                parts.append("טיסת החזור אזלה — נותר בונוס בהלוך בלבד")
            elif live_coverage == "INBOUND_ONLY":
                parts.append("טיסת ההלוך אזלה — נותר בונוס בחזור בלבד")
            elif live_coverage == "BOTH_DIRECTIONS":
                parts.append("זמינות הבונוס התרחבה לשני הכיוונים")
        if seats_changed:
            if (
                saved_outbound_seats is not None
                and int(saved_outbound_seats) != int(live_outbound_seats)
                and not (coverage_changed and live_outbound_seats == 0)
            ):
                parts.append(
                    f"מושבי הלוך עודכנו מ-{int(saved_outbound_seats)} ל-{int(live_outbound_seats)}"
                )
            if (
                saved_inbound_seats is not None
                and int(saved_inbound_seats) != int(live_inbound_seats)
                and not (coverage_changed and live_inbound_seats == 0)
            ):
                parts.append(
                    f"מושבי חזור עודכנו מ-{int(saved_inbound_seats)} ל-{int(live_inbound_seats)}"
                )
        if points_changed and cmp_saved_pts is not None and cmp_live_pts is not None:
            parts.append(
                f"מחיר הנקודות עודכן מ-{int(cmp_saved_pts):,} ל-{int(cmp_live_pts):,} נק׳"
            )
        summary_he = " · ".join(parts) if parts else "נתוני הזמינות עודכנו בסנכרון האחרון"

    return {
        "has_changes": has_changes,
        "seats_changed": seats_changed,
        "points_changed": points_changed,
        "coverage_changed": coverage_changed,
        "saved_min_points": saved_min_points,
        "live_min_points": live_min_points,
        "saved_min_points_one_way": cmp_saved_pts,
        "live_min_points_one_way": cmp_live_pts,
        "saved_outbound_seats": saved_outbound_seats,
        "live_outbound_seats": int(live_outbound_seats),
        "saved_inbound_seats": saved_inbound_seats,
        "live_inbound_seats": int(live_inbound_seats),
        "summary_he": summary_he,
    }


class ShortlistService:
    """Manages user-scoped saved favorite vacations with always-live full-card rehydration."""

    def __init__(
        self,
        repository: SQLiteRepository,
        planner_service: Optional[BonusVacationPlannerService] = None,
        analytics_service: Optional[AnalyticsService] = None,
        award_chart_service: Optional[ElAlAwardChartService] = None,
        tuesday_deal_service: Optional[TuesdayDealService] = None,
    ) -> None:
        self.repository = repository
        self.planner_service = (
            planner_service
            if planner_service is not None
            else BonusVacationPlannerService(repository=self.repository)
        )
        self.analytics_service = analytics_service
        self.award_chart_service: ElAlAwardChartService = (
            award_chart_service
            or getattr(self.planner_service, "award_chart_service", None)
            or ElAlAwardChartService(repository=self.repository)
        )
        self.tuesday_deal_service: TuesdayDealService = (
            tuesday_deal_service
            or getattr(self.planner_service, "tuesday_deal_service", None)
            or TuesdayDealService(repository=self.repository)
        )

    def _resolve_active_tuesday_deal(self) -> Optional[dict[str, Any]]:
        try:
            tue_status = self.tuesday_deal_service.get_tuesday_deal_status()
            return (
                tue_status.get("deal")
                if tue_status.get("should_show_banner")
                else None
            )
        except Exception:
            return None

    def _apply_official_pricing(
        self,
        itinerary: FlightItinerary,
        *,
        profile: FamilyProfile,
        active_tuesday_deal: Optional[dict[str, Any]] = None,
    ) -> None:
        strat_str = (
            itinerary.fulfillment_strategy.value
            if isinstance(itinerary.fulfillment_strategy, Enum)
            else str(itinerary.fulfillment_strategy or "").strip().upper()
        )
        if strat_str in ("CASH_AND_POINTS", "COMMERCIAL_CASH_ONLY"):
            itinerary.elal_award_pricing = None
            itinerary.min_points_per_bonus_ticket = None
            itinerary.min_points_basis = None
            itinerary.min_points_one_way = None
            return
        cov = str(itinerary.bonus_direction_coverage or "NONE").strip().upper()
        if not itinerary.is_elal_flight or cov == "NONE":
            itinerary.elal_award_pricing = None
            return
        pricing = self.award_chart_service.price_itinerary(
            dest_iata=itinerary.destination_iata,
            return_origin_iata=itinerary.return_origin_iata,
            dep_date=itinerary.departure_date,
            ret_date=itinerary.return_date,
            cabin=itinerary.primary_cabin,
            bonus_direction_coverage=cov,
            has_flycard=bool(profile.has_flycard),
            tuesday_deal=active_tuesday_deal,
        )
        if pricing is not None:
            itinerary.elal_award_pricing = pricing
            itinerary.min_points_per_bonus_ticket = int(pricing["active_points"])
            itinerary.min_points_basis = str(pricing["basis"])
            itinerary.min_points_one_way = compute_active_one_way_min_points(pricing)
            itinerary.points_are_estimated = False
        else:
            itinerary.elal_award_pricing = None
            itinerary.min_points_per_bonus_ticket = None
            itinerary.min_points_basis = None
            itinerary.min_points_one_way = None
            itinerary.points_are_estimated = False

    def _get_user_profile(self, user_id: str) -> FamilyProfile:
        prof = self.repository.get_profile_for_user(user_id)
        return prof if prof is not None else build_clean_guest_profile()

    @staticmethod
    def _has_any_live_row(conn: Any, now_iso: str) -> bool:
        r = conn.execute(
            """
            SELECT 1 FROM elal_bonus_availability
            WHERE source_url LIKE '%#live%' AND expires_at > ?
            LIMIT 1
            """,
            (now_iso,),
        ).fetchone()
        return r is not None

    def _lookup_live_leg(
        self,
        conn: Any,
        *,
        direction: str,
        origin_iata: str,
        dest_iata: str,
        flight_date: str,
        bonus_id: Optional[str],
        flight_number: Optional[str],
        pref_cabins: list[str],
        now_iso: str,
        has_any_live_row: bool,
    ) -> Optional[ElAlBonusAvailability]:
        """3-tier direct SQL lookup against `elal_bonus_availability` preserving live points."""
        live_mode = self.repository.is_live_fetch_mode()
        restrict_live = bool(live_mode or has_any_live_row)
        live_clause = " AND source_url LIKE '%#live%'" if restrict_live else ""

        # Tier 1: Exact bonus_id
        if bonus_id:
            r1 = conn.execute(
                f"""
                SELECT * FROM elal_bonus_availability
                WHERE id = ? AND expires_at > ?{live_clause}
                LIMIT 1
                """,
                (bonus_id, now_iso),
            ).fetchone()
            if r1 is not None:
                aw = ElAlBonusAvailability.from_dict(dict(r1))
                if _has_live_seats(aw, pref_cabins):
                    return aw

        # Tier 2: Route + Date + Exact flight_number
        # If a specific bonus_id was saved and missed Tier 1, restrict Tier 2 strictly to #live rows
        # so wiped #live rows with real EL AL flight numbers can never fall back to offline seeded rows.
        tier2_live_clause = " AND source_url LIKE '%#live%'" if (restrict_live or bool(bonus_id)) else ""
        norm_flt = _normalize_flight_number(flight_number)
        if norm_flt:
            r2_rows = conn.execute(
                f"""
                SELECT * FROM elal_bonus_availability
                WHERE direction = ? AND origin_iata = ? AND destination_iata = ?
                  AND flight_date = ? AND UPPER(flight_number) = ?
                  AND expires_at > ?{tier2_live_clause}
                ORDER BY CASE WHEN source_url LIKE '%#live%' THEN 0 ELSE 1 END ASC, fetched_at DESC
                """,
                (direction, origin_iata, dest_iata, flight_date, norm_flt, now_iso),
            ).fetchall()
            for r2 in r2_rows:
                aw = ElAlBonusAvailability.from_dict(dict(r2))
                if _has_live_seats(aw, pref_cabins):
                    return aw

        # Tier 3a: Route + Date #live fallback (handles flight number changes & Sun d'Or 2U)
        r3_live = conn.execute(
            """
            SELECT * FROM elal_bonus_availability
            WHERE direction = ? AND origin_iata = ? AND destination_iata = ?
              AND flight_date = ? AND expires_at > ? AND source_url LIKE '%#live%'
            """,
            (direction, origin_iata, dest_iata, flight_date, now_iso),
        ).fetchall()
        live_cands = [
            aw
            for r in r3_live
            if _has_live_seats(aw := ElAlBonusAvailability.from_dict(dict(r)), pref_cabins)
        ]
        if live_cands:
            live_cands.sort(key=lambda a: _rank_leg_candidate(a, pref_cabins))
            return live_cands[0]

        # Tier 3b: Offline non-#live fallback ONLY when DB has no #live rows AND no specific
        # flight ID/number was saved (prevents phantom seeded fallback after live reconcile wipes).
        if not live_mode and not has_any_live_row and not norm_flt and not bonus_id:
            r3_seed = conn.execute(
                """
                SELECT * FROM elal_bonus_availability
                WHERE direction = ? AND origin_iata = ? AND destination_iata = ?
                  AND flight_date = ? AND expires_at > ?
                """,
                (direction, origin_iata, dest_iata, flight_date, now_iso),
            ).fetchall()
            seed_cands = [
                aw
                for r in r3_seed
                if _has_live_seats(aw := ElAlBonusAvailability.from_dict(dict(r)), pref_cabins)
            ]
            if seed_cands:
                seed_cands.sort(key=lambda a: _rank_leg_candidate(a, pref_cabins))
                return seed_cands[0]

        return None

    def _build_live_itinerary(
        self,
        *,
        profile: FamilyProfile,
        origin_iata: str,
        dest_iata: str,
        return_origin_iata: str,
        dep_date: Optional[date],
        ret_date: Optional[date],
        trip_nights: Optional[int],
        city_he: str,
        city_en: str,
        saved_cabin: str,
        saved_strategy: str,
        pref_cabins: list[str],
        out_award: Optional[ElAlBonusAvailability],
        in_award: Optional[ElAlBonusAvailability],
        live_out_seats: int,
        live_in_seats: int,
        out_two_plus: bool,
        in_two_plus: bool,
        live_coverage: str,
        saved_is_one_way: bool = False,
    ) -> FlightItinerary:
        """Build a canonical live `FlightItinerary` via `wallet_engine` + deterministic fallback."""
        wallet_engine = self.planner_service.wallet_engine
        passengers = _build_passenger_specs(profile)
        seated_passengers = [p for p in passengers if p.requires_seat]
        n_seated = max(1, len(seated_passengers))

        norm_saved_strategy = (
            "FULL_BONUS_SAME_CABIN"
            if saved_strategy == "PURE_BONUS_ALL_PASSENGERS"
            else saved_strategy
        )
        is_open_jaw = return_origin_iata != dest_iata
        is_live_one_way = live_coverage in ("OUTBOUND_ONLY", "INBOUND_ONLY")
        eff_dep_date: Optional[date] = dep_date if live_coverage != "INBOUND_ONLY" else None
        eff_ret_date: Optional[date] = ret_date if live_coverage != "OUTBOUND_ONLY" else None
        eff_trip_nights: Optional[int] = (
            trip_nights if live_coverage == "BOTH_DIRECTIONS" else None
        )

        if live_coverage == "BOTH_DIRECTIONS":
            if is_open_jaw:
                strategies = [
                    "FULL_BONUS_SAME_CABIN",
                    "SPLIT_CABIN_BONUS",
                    "HYBRID_BONUS_PLUS_CASH",
                    "ONE_WAY_BONUS_ONE_WAY_CASH",
                    "CASH_AND_POINTS",
                ]
            else:
                strategies = [
                    "FULL_BONUS_SAME_CABIN",
                    "SPLIT_CABIN_BONUS",
                    "HYBRID_BONUS_PLUS_CASH",
                    "MULTI_CLUB_PER_PASSENGER_SPLIT",
                    "CASH_AND_POINTS",
                ]
            if norm_saved_strategy in _VALID_BONUS_STRATEGIES:
                strategies = [norm_saved_strategy] + [
                    s for s in strategies if s != norm_saved_strategy
                ]
        else:
            strategies = ["ONE_WAY_BONUS_ONE_WAY_CASH"]

        allocated_dict: Optional[dict[str, Any]] = None
        for strat in strategies:
            res = wallet_engine.allocate_family_tickets(
                profile=profile,
                outbound_award=out_award,
                inbound_award=in_award,
                cash_benchmark_per_pax=0.0,
                strategy=strat,
                preferred_cabins=pref_cabins,
                fallback_departure_date=eff_dep_date,
                fallback_return_date=eff_ret_date,
            )
            if res is not None:
                allocated_dict = res
                break

        calc_min_pts, calc_basis = _compute_live_min_points(out_award, in_award, pref_cabins)

        if allocated_dict is not None:
            itinerary = FlightItinerary.from_dict(allocated_dict)
            # Patch missing min_points (e.g. if CASH_AND_POINTS was chosen)
            if itinerary.min_points_per_bonus_ticket is None and calc_min_pts is not None:
                itinerary.min_points_per_bonus_ticket = calc_min_pts
                itinerary.min_points_basis = calc_basis
                itinerary.min_points_one_way = _min_one_way_points(
                    out_award,
                    in_award,
                    pref_cabins,
                    min_points=calc_min_pts,
                    min_points_basis=calc_basis,
                )
            # Explicitly restore Open-Jaw metadata & honest one-way URLs when one leg is None
            if is_open_jaw and (out_award is None or in_award is None):
                meta_dest = DESTINATION_CATALOG.get(dest_iata, {})
                itinerary.destination_iata = dest_iata
                itinerary.return_origin_iata = return_origin_iata
                itinerary.destination_city_he = str(meta_dest.get("city_he") or city_he or dest_iata)
                itinerary.destination_city_en = str(meta_dest.get("city_en") or city_en or dest_iata)
                out_legs_fixed, in_legs_fixed = wallet_engine._build_legs(
                    outbound_award=out_award,
                    inbound_award=in_award,
                    commercial_offer=None,
                    origin_iata=origin_iata,
                    dest_iata=dest_iata,
                    return_origin_iata=return_origin_iata,
                    dep_date=eff_dep_date,
                    ret_date=eff_ret_date,
                    is_one_way=True,
                )
                itinerary.outbound_legs = out_legs_fixed
                itinerary.inbound_legs = in_legs_fixed
                itinerary.elal_google_flights_url = build_elal_google_flights_url(
                    origin_iata=origin_iata,
                    dest_iata=dest_iata,
                    return_origin_iata=return_origin_iata,
                    dep_date=eff_dep_date,
                    ret_date=eff_ret_date,
                    passengers=passengers,
                    primary_cabin=itinerary.primary_cabin,
                )
                itinerary.elal_google_flights_single_adult_url = build_elal_google_flights_url(
                    origin_iata=origin_iata,
                    dest_iata=dest_iata,
                    return_origin_iata=return_origin_iata,
                    dep_date=eff_dep_date,
                    ret_date=eff_ret_date,
                    passengers=passengers,
                    primary_cabin=itinerary.primary_cabin,
                    single_adult_only=True,
                )
            if saved_is_one_way:
                itinerary.outbound_bonus_seats = (
                    live_out_seats if live_coverage == "OUTBOUND_ONLY" else None
                )
                itinerary.inbound_bonus_seats = (
                    live_in_seats if live_coverage == "INBOUND_ONLY" else None
                )
            else:
                itinerary.outbound_bonus_seats = live_out_seats
                itinerary.inbound_bonus_seats = live_in_seats
            itinerary.outbound_bonus_seats_is_two_plus = bool(out_two_plus)
            itinerary.inbound_bonus_seats_is_two_plus = bool(in_two_plus)
            itinerary.bonus_direction_coverage = live_coverage
            return itinerary

        # Deterministic fallback when allocate_family_tickets returned None (e.g., Saturday return or
        # single-adult + child PNR split edge case) even though valid surviving bonus legs exist.
        out_legs, in_legs = wallet_engine._build_legs(
            outbound_award=out_award,
            inbound_award=in_award,
            commercial_offer=None,
            origin_iata=origin_iata,
            dest_iata=dest_iata,
            return_origin_iata=return_origin_iata,
            dep_date=eff_dep_date,
            ret_date=eff_ret_date,
            is_one_way=is_live_one_way,
        )
        primary_carrier = (
            out_legs[0].operating_carrier
            if out_legs
            else (
                in_legs[0].operating_carrier
                if in_legs
                else (
                    out_award.operating_carrier
                    if out_award is not None
                    else (in_award.operating_carrier if in_award is not None else "LY")
                )
            )
        )
        is_elal = primary_carrier in ("LY", "2U")
        eff_cabin = saved_cabin if saved_cabin in _VALID_CABINS else "ECONOMY"
        if pref_cabins and eff_cabin not in pref_cabins:
            eff_cabin = next(
                (c for c in ("ECONOMY", "PREMIUM", "BUSINESS") if c in pref_cabins),
                eff_cabin,
            )
        strat_enum = (
            FulfillmentStrategy.HYBRID_BONUS_PLUS_CASH
            if live_coverage == "BOTH_DIRECTIONS"
            else FulfillmentStrategy.ONE_WAY_BONUS_ONE_WAY_CASH
        )
        avail_slots = (
            min(live_out_seats, live_in_seats)
            if live_coverage == "BOTH_DIRECTIONS"
            else max(live_out_seats, live_in_seats)
        )
        bonus_cnt = min(n_seated, max(1, avail_slots))
        cash_cnt = max(0, n_seated - bonus_cnt)
        eff_out_seats: Optional[int] = (
            (live_out_seats if live_coverage == "OUTBOUND_ONLY" else None)
            if saved_is_one_way
            else live_out_seats
        )
        eff_in_seats: Optional[int] = (
            (live_in_seats if live_coverage == "INBOUND_ONLY" else None)
            if saved_is_one_way
            else live_in_seats
        )
        return FlightItinerary(
            id=str(uuid.uuid4()),
            origin_iata=origin_iata,
            destination_iata=dest_iata,
            return_origin_iata=return_origin_iata,
            destination_city_he=city_he,
            destination_city_en=city_en,
            departure_date=eff_dep_date,
            return_date=eff_ret_date,
            trip_nights=eff_trip_nights,
            primary_carrier_iata=primary_carrier,
            is_elal_flight=is_elal,
            utilizes_elal_bonus=True,
            fulfillment_strategy=strat_enum,
            outbound_legs=out_legs,
            inbound_legs=in_legs,
            outbound_bonus_id=out_award.id if out_award is not None else None,
            inbound_bonus_id=in_award.id if in_award is not None else None,
            seated_passengers_count=n_seated,
            bonus_tickets_count=bonus_cnt,
            cash_tickets_count=cash_cnt,
            primary_cabin=eff_cabin,
            requires_two_plus_seat_verification=bool(
                n_seated >= 3 and (out_two_plus or in_two_plus)
            ),
            rbddataclients_verify_url="https://www.elal.com/rbddataclients/" if is_elal else None,
            booking_deep_link_url="https://www.elal.com/heb/israel" if is_elal else None,
            elal_google_flights_url=(
                build_elal_google_flights_url(
                    origin_iata=origin_iata,
                    dest_iata=dest_iata,
                    return_origin_iata=return_origin_iata,
                    dep_date=eff_dep_date,
                    ret_date=eff_ret_date,
                    passengers=passengers,
                    primary_cabin=eff_cabin,
                )
                if is_elal
                else None
            ),
            elal_google_flights_single_adult_url=(
                build_elal_google_flights_url(
                    origin_iata=origin_iata,
                    dest_iata=dest_iata,
                    return_origin_iata=return_origin_iata,
                    dep_date=eff_dep_date,
                    ret_date=eff_ret_date,
                    passengers=passengers,
                    primary_cabin=eff_cabin,
                    single_adult_only=True,
                )
                if is_elal
                else None
            ),
            bonus_direction_coverage=live_coverage,
            outbound_bonus_seats=eff_out_seats,
            inbound_bonus_seats=eff_in_seats,
            outbound_bonus_seats_is_two_plus=bool(out_two_plus),
            inbound_bonus_seats_is_two_plus=bool(in_two_plus),
            min_points_per_bonus_ticket=calc_min_pts,
            min_points_basis=calc_basis,
            points_are_estimated=True,
            min_points_one_way=_min_one_way_points(
                out_award,
                in_award,
                pref_cabins,
                min_points=calc_min_pts,
                min_points_basis=calc_basis,
            ),
        )

    def _build_readonly_unavailable_itinerary(
        self,
        *,
        profile: FamilyProfile,
        origin_iata: str,
        dest_iata: str,
        return_origin_iata: str,
        dep_date: Optional[date],
        ret_date: Optional[date],
        trip_nights: Optional[int],
        city_he: str,
        city_en: str,
        saved_cabin: str,
        snap_it: dict[str, Any],
        saved_out_flt: Optional[str],
        saved_in_flt: Optional[str],
    ) -> FlightItinerary:
        """Build a read-only itinerary skeleton for unavailable favorites before Iron Rule scrub."""
        passengers = _build_passenger_specs(profile)
        n_seated = max(1, sum(1 for p in passengers if p.requires_seat))
        meta_out = DESTINATION_CATALOG.get(dest_iata, {})
        meta_in = DESTINATION_CATALOG.get(return_origin_iata, meta_out)

        def _leg_from_snap(
            legs_list: Any,
            *,
            flt_fallback: Optional[str],
            orig: str,
            dest: str,
            f_date: Optional[date],
            meta: dict[str, Any],
        ) -> list[FlightLeg]:
            if f_date is None:
                return []
            if isinstance(legs_list, list) and legs_list and isinstance(legs_list[0], dict):
                raw_l = legs_list[0]
                flt_num = (
                    _normalize_flight_number(raw_l.get("flight_number"))
                    or _normalize_flight_number(flt_fallback)
                    or ""
                )
                inferred_carrier = (
                    "2U"
                    if flt_num.startswith("2U")
                    else str(meta.get("operating_carrier", "LY"))
                )
                return [
                    FlightLeg(
                        flight_number=flt_num,
                        operating_carrier=str(
                            raw_l.get("operating_carrier") or inferred_carrier
                        ),
                        origin_iata=str(raw_l.get("origin_iata") or orig).upper(),
                        destination_iata=str(raw_l.get("destination_iata") or dest).upper(),
                        flight_date=f_date,
                        departure_time_local=str(raw_l.get("departure_time_local") or ""),
                        arrival_time_local=str(raw_l.get("arrival_time_local") or ""),
                        aircraft_type=str(
                            raw_l.get("aircraft_type") or meta.get("aircraft_type", "789")
                        ),
                        duration_minutes=int(
                            raw_l.get("duration_minutes") or meta.get("duration_minutes", 225)
                        ),
                        is_direct=bool(raw_l.get("is_direct", True)),
                    )
                ]
            norm_fallback = _normalize_flight_number(flt_fallback)
            if norm_fallback:
                inferred_carrier = (
                    "2U"
                    if norm_fallback.startswith("2U")
                    else str(meta.get("operating_carrier", "LY"))
                )
                return [
                    FlightLeg(
                        flight_number=norm_fallback,
                        operating_carrier=inferred_carrier,
                        origin_iata=orig,
                        destination_iata=dest,
                        flight_date=f_date,
                        departure_time_local="",
                        arrival_time_local="",
                        aircraft_type=str(meta.get("aircraft_type", "789")),
                        duration_minutes=int(meta.get("duration_minutes", 225)),
                        is_direct=True,
                    )
                ]
            return []

        out_legs = _leg_from_snap(
            snap_it.get("outbound_legs"),
            flt_fallback=saved_out_flt,
            orig=origin_iata,
            dest=dest_iata,
            f_date=dep_date,
            meta=meta_out,
        )
        in_legs = _leg_from_snap(
            snap_it.get("inbound_legs"),
            flt_fallback=saved_in_flt,
            orig=return_origin_iata,
            dest=origin_iata,
            f_date=ret_date,
            meta=meta_in,
        )
        primary_carrier = (
            out_legs[0].operating_carrier
            if out_legs
            else (in_legs[0].operating_carrier if in_legs else "LY")
        )
        is_elal = primary_carrier in ("LY", "2U")
        eff_cabin = saved_cabin if saved_cabin in _VALID_CABINS else "ECONOMY"
        return FlightItinerary(
            id=str(uuid.uuid4()),
            origin_iata=origin_iata,
            destination_iata=dest_iata,
            return_origin_iata=return_origin_iata,
            destination_city_he=city_he,
            destination_city_en=city_en,
            departure_date=dep_date,
            return_date=ret_date,
            trip_nights=trip_nights,
            primary_carrier_iata=primary_carrier,
            is_elal_flight=is_elal,
            utilizes_elal_bonus=False,
            fulfillment_strategy=FulfillmentStrategy.COMMERCIAL_CASH_ONLY,
            outbound_legs=out_legs,
            inbound_legs=in_legs,
            outbound_bonus_id=None,
            inbound_bonus_id=None,
            seated_passengers_count=n_seated,
            bonus_tickets_count=0,
            cash_tickets_count=0,
            primary_cabin=eff_cabin,
            requires_two_plus_seat_verification=False,
            rbddataclients_verify_url=None,
            booking_deep_link_url=None,
            elal_google_flights_url=None,
            elal_google_flights_single_adult_url=None,
            bonus_direction_coverage="NONE",
            outbound_bonus_seats=0,
            inbound_bonus_seats=0,
            outbound_bonus_seats_is_two_plus=False,
            inbound_bonus_seats_is_two_plus=False,
            min_points_per_bonus_ticket=None,
            min_points_basis=None,
            points_are_estimated=False,
        )

    def _persist_live_recheck(
        self,
        conn: Any,
        *,
        fav_id: str,
        user_id: str,
        canonical_status: str,
        live_out_seats: int,
        live_in_seats: int,
        now_iso: str,
    ) -> None:
        db_out = _clamp_seats(live_out_seats)
        db_in = _clamp_seats(live_in_seats)
        sql = """
            UPDATE saved_proposals
            SET live_availability_status = ?,
                live_outbound_seats = ?,
                live_inbound_seats = ?,
                last_rechecked_at = ?
            WHERE id = ? AND user_id = ?
        """
        try:
            conn.execute(sql, (canonical_status, db_out, db_in, now_iso, fav_id, user_id))
        except sqlite3.IntegrityError:
            fallback_status = _DB_STATUS_MAP.get(canonical_status, "UNKNOWN")
            conn.execute(sql, (fallback_status, db_out, db_in, now_iso, fav_id, user_id))

    def _rehydrate_row(
        self,
        conn: Any,
        row: Any,
        *,
        profile: FamilyProfile,
        today_il: date,
        now_iso: str,
        has_any_live_row: bool,
        backfill_null_baselines: bool = False,
        active_tuesday_deal: Optional[dict[str, Any]] = None,
        tuesday_deal_resolved: bool = False,
    ) -> dict[str, Any]:
        """Always-live full-card rehydration for one `saved_proposals` row."""
        row_dict = dict(row)
        try:
            snap = json.loads(str(row_dict.get("proposal_snapshot_json") or "{}"))
            if not isinstance(snap, dict):
                snap = {}
        except Exception:
            snap = {}
        snap_it = snap.get("itinerary") if isinstance(snap.get("itinerary"), dict) else {}

        fav_id = str(row_dict["id"])
        user_id = str(row_dict["user_id"])
        origin_iata = str(row_dict.get("origin_iata") or "TLV").upper()
        dest_iata = str(row_dict.get("destination_iata") or "").upper()
        return_origin_iata = str(
            row_dict.get("return_origin_iata")
            or snap_it.get("return_origin_iata")
            or snap.get("return_origin_iata")
            or dest_iata
        ).upper() or dest_iata

        raw_dep_str = str(row_dict.get("departure_date") or "").strip()[:10]
        raw_ret_str = str(row_dict.get("return_date") or "").strip()[:10]
        dep_str: Optional[str] = raw_dep_str if raw_dep_str else None
        ret_str: Optional[str] = raw_ret_str if raw_ret_str else None
        dep_date: Optional[date] = date.fromisoformat(dep_str) if dep_str else None
        ret_date: Optional[date] = date.fromisoformat(ret_str) if ret_str else None
        saved_is_one_way = (dep_date is None) != (ret_date is None)
        saved_one_way_dir: Optional[str] = (
            ("OUTBOUND" if dep_date is not None else "INBOUND") if saved_is_one_way else None
        )
        saved_flight_date: Optional[date] = (
            (dep_date or ret_date) if saved_is_one_way else None
        )
        trip_nights: Optional[int]
        if saved_is_one_way:
            trip_nights = None
        else:
            assert dep_date is not None and ret_date is not None
            trip_nights = max(1, int(row_dict.get("trip_nights") or (ret_date - dep_date).days or 1))

        cat_entry = DESTINATION_CATALOG.get(dest_iata) or {}
        city_he = str(
            row_dict.get("destination_city_he") or cat_entry.get("city_he") or dest_iata
        )
        city_en = str(
            row_dict.get("destination_city_en") or cat_entry.get("city_en") or dest_iata
        )

        saved_cabin = str(row_dict.get("primary_cabin") or "ECONOMY").upper()
        if saved_cabin not in _VALID_CABINS:
            saved_cabin = "ECONOMY"
        default_saved_cov = (
            ("OUTBOUND_ONLY" if saved_one_way_dir == "OUTBOUND" else "INBOUND_ONLY")
            if saved_is_one_way
            else "BOTH_DIRECTIONS"
        )
        saved_coverage = str(row_dict.get("bonus_direction_coverage") or default_saved_cov).upper()
        if saved_coverage not in _VALID_COVERAGES:
            saved_coverage = default_saved_cov
        default_saved_strategy = (
            "ONE_WAY_BONUS_ONE_WAY_CASH" if saved_is_one_way else "FULL_BONUS_SAME_CABIN"
        )
        saved_strategy = str(
            snap_it.get("fulfillment_strategy")
            or snap.get("fulfillment_strategy")
            or default_saved_strategy
        ).upper()

        saved_out_bonus_id = row_dict.get("outbound_bonus_id") or snap_it.get("outbound_bonus_id")
        saved_in_bonus_id = row_dict.get("inbound_bonus_id") or snap_it.get("inbound_bonus_id")
        saved_out_flt = _normalize_flight_number(row_dict.get("outbound_flight_number"))
        saved_in_flt = _normalize_flight_number(row_dict.get("inbound_flight_number"))
        if saved_is_one_way:
            if saved_one_way_dir == "OUTBOUND":
                saved_in_bonus_id = None
                saved_in_flt = None
            else:
                saved_out_bonus_id = None
                saved_out_flt = None

        # Baselines from the 6 M1 columns, falling back to snapshot JSON for pre-M1 rows
        saved_min_pts = _parse_optional_int(row_dict.get("saved_min_points_per_bonus_ticket"))
        if saved_min_pts is None:
            for cand in (
                snap_it.get("min_points_per_bonus_ticket"),
                snap.get("min_points_per_bonus_ticket"),
                row_dict.get("min_points_per_ticket"),
                snap_it.get("min_points_per_ticket"),
            ):
                p_val = _parse_optional_int(cand)
                if p_val is not None and p_val > 0:
                    saved_min_pts = p_val
                    break

        saved_out_seats = (
            _parse_optional_int(row_dict.get("saved_outbound_seats"))
            if dep_date is not None
            else None
        )
        if dep_date is not None and saved_out_seats is None:
            saved_out_seats = _parse_optional_int(snap_it.get("outbound_bonus_seats"))
        saved_in_seats = (
            _parse_optional_int(row_dict.get("saved_inbound_seats"))
            if ret_date is not None
            else None
        )
        if ret_date is not None and saved_in_seats is None:
            saved_in_seats = _parse_optional_int(snap_it.get("inbound_bonus_seats"))

        # Resolve tracked cabins: honor explicit preferred_cabins if provided in snapshot
        explicit_pref_cabins: list[str] = []
        for raw_list in (snap_it.get("preferred_cabins"), snap.get("preferred_cabins")):
            if isinstance(raw_list, list):
                parsed: list[str] = []
                for c in raw_list:
                    c_up = str(c or "").strip().upper()
                    if c_up in _VALID_CABINS and c_up not in parsed:
                        parsed.append(c_up)
                if parsed:
                    explicit_pref_cabins = parsed
                    break

        if explicit_pref_cabins:
            pref_cabins = explicit_pref_cabins
        else:
            is_split_cabin = saved_strategy == "SPLIT_CABIN_BONUS" or (
                (saved_out_seats is not None and saved_out_seats > 2)
                or (saved_in_seats is not None and saved_in_seats > 2)
            )
            pref_cabins = (
                ["ECONOMY", "PREMIUM", "BUSINESS"] if is_split_cabin else [saved_cabin]
            )

        # Fresh calendar / holiday / workday / school evaluation
        assoc_holidays = [
            str(h).upper()
            for h in (snap.get("associated_holiday_codes") or [])
            if str(h).strip()
        ]
        if not assoc_holidays and row_dict.get("holiday_code"):
            assoc_holidays = [str(row_dict["holiday_code"]).upper()]

        win_start = dep_date if dep_date is not None else saved_flight_date
        win_end = ret_date if ret_date is not None else saved_flight_date
        assert win_start is not None and win_end is not None
        window = self.planner_service.maximizer.evaluate_window(
            profile=profile,
            start_date=win_start,
            end_date=win_end,
            window_set_type="SPECIFIC_USER_WINDOW",
            associated_holidays=assoc_holidays or None,
        )

        passengers = _build_passenger_specs(profile)
        n_seated = max(1, sum(1 for p in passengers if p.requires_seat))
        query_nights = trip_nights if trip_nights is not None else 1
        synth_query = FlightSearchQuery(
            id=f"fav-live-{fav_id}",
            family_profile_id=profile.id,
            date_selection_mode=DateSelectionMode.SPECIFIC_DATES,
            airline_selection_mode=AirlineSelectionMode.EL_AL_ONLY,
            search_elal_bonus_tickets=True,
            include_sundor_flights=True,
            origin_iata=origin_iata,
            destination_iatas=[dest_iata],
            specific_departure_date=dep_date,
            specific_return_date=ret_date,
            min_trip_nights=query_nights,
            max_trip_nights=query_nights,
            preferred_cabins=list(pref_cabins),
        )

        # Step 3: Check DATE_PASSED (Israel local date)
        canonical_status: Optional[str] = None
        effective_check_date = dep_date if dep_date is not None else ret_date
        if effective_check_date is not None and effective_check_date < today_il:
            canonical_status = "DATE_PASSED"
        # Step 4: Check non-bonus or TLV Yom Kippur airport closure
        elif (
            saved_strategy == "COMMERCIAL_CASH_ONLY"
            or saved_coverage == "NONE"
            or (
                dep_date is not None
                and self.planner_service.calendar_service.is_tlv_airport_closed(dep_date)
            )
            or (
                ret_date is not None
                and self.planner_service.calendar_service.is_tlv_airport_closed(ret_date)
            )
        ):
            canonical_status = "UNAVAILABLE"

        out_award: Optional[ElAlBonusAvailability] = None
        in_award: Optional[ElAlBonusAvailability] = None
        if canonical_status is None:
            if dep_str is not None:
                out_award = self._lookup_live_leg(
                    conn,
                    direction="OUTBOUND",
                    origin_iata=origin_iata,
                    dest_iata=dest_iata,
                    flight_date=dep_str,
                    bonus_id=str(saved_out_bonus_id) if saved_out_bonus_id else None,
                    flight_number=saved_out_flt,
                    pref_cabins=pref_cabins,
                    now_iso=now_iso,
                    has_any_live_row=has_any_live_row,
                )
            if ret_str is not None:
                in_award = self._lookup_live_leg(
                    conn,
                    direction="INBOUND",
                    origin_iata=return_origin_iata,
                    dest_iata=origin_iata,
                    flight_date=ret_str,
                    bonus_id=str(saved_in_bonus_id) if saved_in_bonus_id else None,
                    flight_number=saved_in_flt,
                    pref_cabins=pref_cabins,
                    now_iso=now_iso,
                    has_any_live_row=has_any_live_row,
                )
            # Enforce timed & overnight Ben Gurion Yom Kippur closure on live/snapshot legs
            yk_out_legs: Any = (
                [out_award]
                if out_award is not None
                else _normalize_yk_legs(
                    snap_it.get("outbound_legs"),
                    default_origin=origin_iata,
                    default_dest=dest_iata,
                    default_date=dep_date,
                )
            )
            yk_in_legs: Any = (
                [in_award]
                if in_award is not None
                else _normalize_yk_legs(
                    snap_it.get("inbound_legs"),
                    default_origin=return_origin_iata,
                    default_dest=origin_iata,
                    default_date=ret_date,
                )
            )
            if IsraeliWorkplaceCalendarService.is_itinerary_blocked_by_tlv_yom_kippur(
                dep_date=dep_date,
                ret_date=ret_date,
                outbound_legs=yk_out_legs,
                inbound_legs=yk_in_legs,
                origin_iata=origin_iata,
            ):
                canonical_status = "UNAVAILABLE"

        out_seats_opt, out_two_plus = _direction_bonus_seats(out_award, pref_cabins)
        in_seats_opt, in_two_plus = _direction_bonus_seats(in_award, pref_cabins)
        live_out_seats = int(out_seats_opt or 0) if canonical_status is None else 0
        live_in_seats = int(in_seats_opt or 0) if canonical_status is None else 0
        live_coverage = (
            _bonus_direction_coverage(live_out_seats, live_in_seats)
            if canonical_status is None
            else "NONE"
        )

        if canonical_status is None and live_coverage != "NONE":
            is_bookable = True
            if live_coverage == "BOTH_DIRECTIONS":
                canonical_status = "AVAILABLE"
            else:
                canonical_status = (
                    "PARTIAL_AVAILABLE" if saved_coverage != live_coverage else "AVAILABLE"
                )

            itinerary = self._build_live_itinerary(
                profile=profile,
                origin_iata=origin_iata,
                dest_iata=dest_iata,
                return_origin_iata=return_origin_iata,
                dep_date=dep_date,
                ret_date=ret_date,
                trip_nights=trip_nights,
                city_he=city_he,
                city_en=city_en,
                saved_cabin=saved_cabin,
                saved_strategy=saved_strategy,
                pref_cabins=pref_cabins,
                out_award=out_award,
                in_award=in_award,
                live_out_seats=live_out_seats,
                live_in_seats=live_in_seats,
                out_two_plus=out_two_plus,
                in_two_plus=in_two_plus,
                live_coverage=live_coverage,
                saved_is_one_way=saved_is_one_way,
            )
            eff_tuesday_deal = (
                active_tuesday_deal
                if tuesday_deal_resolved
                else self._resolve_active_tuesday_deal()
            )
            self._apply_official_pricing(
                itinerary,
                profile=profile,
                active_tuesday_deal=eff_tuesday_deal,
            )
            proposal = self.planner_service._make_proposal_from_itinerary(
                query=synth_query,
                window=window,
                itinerary=itinerary,
                n_seated=n_seated,
                profile=profile,
            )
            live_proposal = proposal.to_dict()
        else:
            is_bookable = False
            if canonical_status is None:
                had_bonus_offer = (
                    saved_coverage != "NONE"
                    or (saved_out_seats is not None and saved_out_seats > 0)
                    or (saved_in_seats is not None and saved_in_seats > 0)
                    or bool(saved_out_bonus_id or saved_in_bonus_id or saved_out_flt or saved_in_flt)
                )
                canonical_status = (
                    "SOLD_OUT"
                    if (had_bonus_offer or has_any_live_row or self.repository.is_live_fetch_mode())
                    else "UNAVAILABLE"
                )
            ro_itin = self._build_readonly_unavailable_itinerary(
                profile=profile,
                origin_iata=origin_iata,
                dest_iata=dest_iata,
                return_origin_iata=return_origin_iata,
                dep_date=dep_date,
                ret_date=ret_date,
                trip_nights=trip_nights,
                city_he=city_he,
                city_en=city_en,
                saved_cabin=saved_cabin,
                snap_it=snap_it,
                saved_out_flt=saved_out_flt,
                saved_in_flt=saved_in_flt,
            )
            proposal = self.planner_service._make_proposal_from_itinerary(
                query=synth_query,
                window=window,
                itinerary=ro_itin,
                n_seated=n_seated,
                profile=profile,
            )
            live_proposal = _enforce_unavailable_iron_rule(
                proposal.to_dict(), canonical_status
            )
            live_out_seats = 0
            live_in_seats = 0
            live_coverage = "NONE"

        live_it = live_proposal.get("itinerary") if isinstance(live_proposal.get("itinerary"), dict) else {}
        live_min_pts = _parse_optional_int(live_it.get("min_points_per_bonus_ticket"))
        live_one_way_pts = _resolve_one_way_points(
            live_min_pts,
            live_it.get("min_points_one_way"),
            live_it.get("min_points_basis"),
            live_coverage,
        )
        saved_one_way_pts = _resolve_one_way_points(
            saved_min_pts,
            snap_it.get("min_points_one_way") or snap.get("min_points_one_way"),
            snap_it.get("min_points_basis") or snap.get("min_points_basis"),
            saved_coverage,
        )

        # Backfill missing baselines on brand-new minimal saves so subsequent syncs track deltas accurately
        if backfill_null_baselines and is_bookable:
            bf_cols: list[str] = []
            bf_params: list[Any] = []
            if dep_date is not None and row_dict.get("saved_outbound_seats") is None:
                saved_out_seats = live_out_seats
                bf_cols.append("saved_outbound_seats = ?")
                bf_params.append(_clamp_non_negative_seats(live_out_seats))
            if ret_date is not None and row_dict.get("saved_inbound_seats") is None:
                saved_in_seats = live_in_seats
                bf_cols.append("saved_inbound_seats = ?")
                bf_params.append(_clamp_non_negative_seats(live_in_seats))
            if row_dict.get("saved_min_points_per_bonus_ticket") is None and live_min_pts is not None:
                saved_min_pts = live_min_pts
                saved_one_way_pts = live_one_way_pts
                bf_cols.append("saved_min_points_per_bonus_ticket = ?")
                bf_params.append(live_min_pts)
                bf_cols.append("min_points_per_ticket = ?")
                bf_params.append(live_min_pts)
            if (
                dep_date is not None
                and row_dict.get("outbound_bonus_id") is None
                and live_it.get("outbound_bonus_id")
            ):
                bf_cols.append("outbound_bonus_id = ?")
                bf_params.append(str(live_it["outbound_bonus_id"]))
            if (
                ret_date is not None
                and row_dict.get("inbound_bonus_id") is None
                and live_it.get("inbound_bonus_id")
            ):
                bf_cols.append("inbound_bonus_id = ?")
                bf_params.append(str(live_it["inbound_bonus_id"]))
            if bf_cols:
                bf_params.extend([fav_id, user_id])
                conn.execute(
                    f"UPDATE saved_proposals SET {', '.join(bf_cols)} WHERE id = ? AND user_id = ?",
                    bf_params,
                )

        self._persist_live_recheck(
            conn,
            fav_id=fav_id,
            user_id=user_id,
            canonical_status=canonical_status,
            live_out_seats=live_out_seats,
            live_in_seats=live_in_seats,
            now_iso=now_iso,
        )

        live_changes = _compute_live_changes(
            is_bookable=is_bookable,
            canonical_status=canonical_status,
            saved_coverage=saved_coverage,
            live_coverage=live_coverage,
            saved_min_points=saved_min_pts,
            live_min_points=live_min_pts,
            saved_outbound_seats=saved_out_seats,
            live_outbound_seats=live_out_seats,
            saved_inbound_seats=saved_in_seats,
            live_inbound_seats=live_in_seats,
            saved_min_points_one_way=saved_one_way_pts,
            live_min_points_one_way=live_one_way_pts,
        )

        out_legs_live = live_it.get("outbound_legs") if isinstance(live_it.get("outbound_legs"), list) else []
        in_legs_live = live_it.get("inbound_legs") if isinstance(live_it.get("inbound_legs"), list) else []
        live_out_flt = (
            _normalize_flight_number(out_legs_live[0].get("flight_number"))
            if out_legs_live and isinstance(out_legs_live[0], dict)
            else None
        )
        live_in_flt = (
            _normalize_flight_number(in_legs_live[0].get("flight_number"))
            if in_legs_live and isinstance(in_legs_live[0], dict)
            else None
        )

        return {
            "id": fav_id,
            "proposal_fingerprint": str(row_dict["proposal_fingerprint"]),
            "source_proposal_id": row_dict.get("source_proposal_id"),
            "origin_iata": origin_iata,
            "destination_iata": dest_iata,
            "return_origin_iata": return_origin_iata,
            "destination_city_he": str(live_it.get("destination_city_he") or city_he),
            "destination_city_en": str(live_it.get("destination_city_en") or city_en),
            "departure_date": dep_str,
            "return_date": ret_str,
            "trip_nights": trip_nights,
            "is_one_way": saved_is_one_way,
            "one_way_direction": saved_one_way_dir,
            "flight_date": (
                saved_flight_date.isoformat() if saved_flight_date is not None else None
            ),
            "holiday_code": row_dict.get("holiday_code"),
            "outbound_flight_number": live_out_flt or saved_out_flt,
            "inbound_flight_number": live_in_flt or saved_in_flt,
            "primary_cabin": str(live_it.get("primary_cabin") or saved_cabin),
            "bonus_direction_coverage": live_coverage,
            "seated_passengers_count": int(live_it.get("seated_passengers_count") or n_seated),
            "min_points_per_bonus_ticket": live_min_pts,
            "min_points_per_ticket": int(live_min_pts) if live_min_pts is not None else 0,
            "workdays_off_required": live_proposal.get("workplace_vacation_days_cost"),
            "combined_trip_optimization_score": float(
                live_proposal.get("combined_trip_optimization_score") or 0.0
            ),
            "user_note": str(row_dict.get("user_note") or ""),
            "live_availability_status": canonical_status,
            "is_bookable": is_bookable,
            "live_outbound_seats": live_out_seats,
            "live_inbound_seats": live_in_seats,
            "last_rechecked_at": now_iso,
            "is_archived": bool(row_dict.get("is_archived")),
            "created_at": str(row_dict.get("created_at") or now_iso),
            "updated_at": str(row_dict.get("updated_at") or now_iso),
            "live_proposal": live_proposal,
            "live_changes": live_changes,
        }

    def list_favorites(
        self,
        *,
        user_id: str,
        include_archived: bool = False,
        recheck: bool = True,  # Kept for call compatibility; always live-rehydrates
    ) -> dict[str, Any]:
        del recheck
        profile = self._get_user_profile(user_id)
        today_il = _israel_today()
        now_iso = _now_iso()

        with self.repository.connection() as conn:
            if include_archived:
                rows = conn.execute(
                    """
                    SELECT * FROM saved_proposals
                    WHERE user_id = ?
                    ORDER BY is_archived ASC, updated_at DESC
                    """,
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM saved_proposals
                    WHERE user_id = ? AND is_archived = 0
                    ORDER BY updated_at DESC
                    """,
                    (user_id,),
                ).fetchall()

            has_any_live_row = self._has_any_live_row(conn, now_iso)
            active_tuesday_deal = self._resolve_active_tuesday_deal()
            items = [
                self._rehydrate_row(
                    conn,
                    r,
                    profile=profile,
                    today_il=today_il,
                    now_iso=now_iso,
                    has_any_live_row=has_any_live_row,
                    active_tuesday_deal=active_tuesday_deal,
                    tuesday_deal_resolved=True,
                )
                for r in rows
            ]

        # Order bookable items first, preserving updated_at DESC within each group
        items.sort(
            key=lambda it: (0 if it["is_bookable"] else 1, ""),
        )
        bookable_count = sum(1 for it in items if it["is_bookable"])
        unavailable_count = len(items) - bookable_count
        freshness = self.repository.get_public_inventory_freshness()
        last_bonus_sync_at = freshness.get("inventory_last_synced_at")

        return {
            "items": items,
            "total_count": len(items),
            "count": len(items),
            "bookable_count": bookable_count,
            "unavailable_count": unavailable_count,
            "max_active": _MAX_ACTIVE_FAVORITES,
            "last_bonus_sync_at": last_bonus_sync_at,
            "inventory_last_synced_at": freshness["inventory_last_synced_at"],
            "is_inventory_stale": freshness["is_inventory_stale"],
        }

    def _assert_active_favorites_quota(self, conn: Any, user_id: str) -> None:
        cnt_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM saved_proposals WHERE user_id = ? AND is_archived = 0",
            (user_id,),
        ).fetchone()
        if int(cnt_row["cnt"] or 0) >= _MAX_ACTIVE_FAVORITES:
            raise ShortlistError(
                409,
                f"Maximum of {_MAX_ACTIVE_FAVORITES} active saved vacations reached.",
                error_code="shortlist_limit_reached",
            )

    def save_favorite(
        self,
        *,
        user_id: str,
        body: Any,
        request_headers: Optional[dict[str, str]] = None,
        remote_addr: Optional[str] = None,
    ) -> tuple[int, dict[str, Any]]:
        if not isinstance(body, dict):
            raise ShortlistError(
                422, "Request body must be a JSON object.", error_code="invalid_snapshot"
            )
        raw_snap = body.get("proposal_snapshot")
        if raw_snap is None and isinstance(body.get("proposal"), dict):
            raw_snap = body.get("proposal")
        if raw_snap is None and isinstance(body.get("itinerary"), dict):
            raw_snap = body
        if not isinstance(raw_snap, dict):
            raise ShortlistError(
                422, "proposal_snapshot object is required.", error_code="invalid_snapshot"
            )

        snap_json = json.dumps(raw_snap, ensure_ascii=False, separators=(",", ":"))
        if len(snap_json.encode("utf-8")) > _MAX_SNAPSHOT_BYTES:
            raise ShortlistError(
                413,
                "proposal_snapshot exceeds maximum size of 32 KB.",
                error_code="snapshot_too_large",
            )

        user_note = _clean_multiline(body.get("user_note") or "", 300)
        source_pid = _clean_single_line(
            body.get("source_proposal_id") or raw_snap.get("id") or "", 128
        ) or None
        fields = _extract_snapshot_fields(raw_snap)
        now_iso = _now_iso()
        today_il = _israel_today()
        profile = self._get_user_profile(user_id)

        created_new = False
        with self.repository.connection() as conn:
            existing = conn.execute(
                """
                SELECT * FROM saved_proposals
                WHERE user_id = ? AND proposal_fingerprint = ?
                """,
                (user_id, fields["proposal_fingerprint"]),
            ).fetchone()

            if existing is not None:
                if int(existing["is_archived"] or 0) == 1:
                    self._assert_active_favorites_quota(conn, user_id)
                fav_id = str(existing["id"])
                note_to_save = (
                    user_note if "user_note" in body else str(existing["user_note"] or "")
                )
                ret_orig_save = (
                    fields["return_origin_iata"]
                    or str(existing["return_origin_iata"] or "")
                    or fields["destination_iata"]
                )
                out_bid_save = fields["outbound_bonus_id"] or existing["outbound_bonus_id"]
                in_bid_save = fields["inbound_bonus_id"] or existing["inbound_bonus_id"]
                min_pts_save = (
                    fields["saved_min_points_per_bonus_ticket"]
                    if fields["saved_min_points_per_bonus_ticket"] is not None
                    else existing["saved_min_points_per_bonus_ticket"]
                )
                out_seats_save = (
                    fields["saved_outbound_seats"]
                    if fields["saved_outbound_seats"] is not None
                    else existing["saved_outbound_seats"]
                )
                in_seats_save = (
                    fields["saved_inbound_seats"]
                    if fields["saved_inbound_seats"] is not None
                    else existing["saved_inbound_seats"]
                )
                conn.execute(
                    """
                    UPDATE saved_proposals
                    SET user_note = ?,
                        is_archived = 0,
                        proposal_snapshot_json = ?,
                        return_origin_iata = ?,
                        outbound_bonus_id = ?,
                        inbound_bonus_id = ?,
                        saved_min_points_per_bonus_ticket = ?,
                        saved_outbound_seats = ?,
                        saved_inbound_seats = ?,
                        min_points_per_ticket = ?,
                        updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        note_to_save,
                        snap_json,
                        ret_orig_save,
                        out_bid_save,
                        in_bid_save,
                        min_pts_save,
                        out_seats_save,
                        in_seats_save,
                        int(min_pts_save) if min_pts_save is not None else fields["min_points_per_ticket"],
                        now_iso,
                        fav_id,
                        user_id,
                    ),
                )
            else:
                self._assert_active_favorites_quota(conn, user_id)
                fav_id = str(uuid.uuid4())
                created_new = True
                conn.execute(
                    """
                    INSERT INTO saved_proposals (
                        id, user_id, proposal_fingerprint, source_proposal_id,
                        origin_iata, destination_iata, destination_city_he, destination_city_en,
                        departure_date, return_date, trip_nights, holiday_code,
                        outbound_flight_number, inbound_flight_number, primary_cabin,
                        bonus_direction_coverage, seated_passengers_count, min_points_per_ticket,
                        total_matmid_points, workdays_off_required, combined_trip_optimization_score,
                        user_note, proposal_snapshot_json, live_availability_status,
                        return_origin_iata, outbound_bonus_id, inbound_bonus_id,
                        saved_min_points_per_bonus_ticket, saved_outbound_seats, saved_inbound_seats,
                        created_at, updated_at
                    ) VALUES (
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, 'UNKNOWN',
                        ?, ?, ?,
                        ?, ?, ?,
                        ?, ?
                    )
                    """,
                    (
                        fav_id,
                        user_id,
                        fields["proposal_fingerprint"],
                        source_pid,
                        fields["origin_iata"],
                        fields["destination_iata"],
                        fields["destination_city_he"],
                        fields["destination_city_en"],
                        fields["departure_date"],
                        fields["return_date"],
                        fields["trip_nights"],
                        fields["holiday_code"],
                        fields["outbound_flight_number"],
                        fields["inbound_flight_number"],
                        fields["primary_cabin"],
                        fields["bonus_direction_coverage"],
                        fields["seated_passengers_count"],
                        fields["min_points_per_ticket"],
                        fields["total_matmid_points"],
                        fields["workdays_off_required"],
                        fields["combined_trip_optimization_score"],
                        user_note,
                        snap_json,
                        fields["return_origin_iata"],
                        fields["outbound_bonus_id"],
                        fields["inbound_bonus_id"],
                        fields["saved_min_points_per_bonus_ticket"],
                        fields["saved_outbound_seats"],
                        fields["saved_inbound_seats"],
                        now_iso,
                        now_iso,
                    ),
                )

            saved_row = conn.execute(
                "SELECT * FROM saved_proposals WHERE id = ? AND user_id = ?",
                (fav_id, user_id),
            ).fetchone()
            has_any_live_row = self._has_any_live_row(conn, now_iso)
            item = self._rehydrate_row(
                conn,
                saved_row,
                profile=profile,
                today_il=today_il,
                now_iso=now_iso,
                has_any_live_row=has_any_live_row,
                backfill_null_baselines=created_new,
            )

        if created_new and self.analytics_service is not None:
            flight_iso = item.get("departure_date") or item.get("return_date")
            travel_month = str(flight_iso)[:7] if flight_iso else None
            self.analytics_service.record_event(
                event_type="proposal_saved",
                remote_addr=remote_addr,
                request_headers=request_headers,
                user_id=user_id,
                is_authenticated=True,
                destination_iata=item["destination_iata"],
                travel_month=travel_month,
                holiday_code=item["holiday_code"],
                proposal_id=item["source_proposal_id"] or item["id"],
            )
        return (201 if created_new else 200), item

    def update_favorite(self, *, user_id: str, fav_id: str, body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ShortlistError(422, "Request body must be a JSON object.")
        updates: list[str] = []
        params: list[Any] = []
        if "user_note" in body:
            if body["user_note"] is not None and not isinstance(body["user_note"], str):
                raise ShortlistError(422, "user_note must be a string.")
            updates.append("user_note = ?")
            params.append(_clean_multiline(body["user_note"] or "", 300))
        if "is_archived" in body:
            if not isinstance(body["is_archived"], bool):
                raise ShortlistError(422, "is_archived must be a boolean.")
            updates.append("is_archived = ?")
            params.append(1 if body["is_archived"] else 0)
        if not updates:
            raise ShortlistError(
                422, "At least one updatable field (user_note, is_archived) is required."
            )

        now_iso = _now_iso()
        today_il = _israel_today()
        profile = self._get_user_profile(user_id)
        updates.append("updated_at = ?")
        params.append(now_iso)
        params.extend([fav_id, user_id])

        with self.repository.connection() as conn:
            if "is_archived" in body and body["is_archived"] is False:
                existing_row = conn.execute(
                    "SELECT is_archived FROM saved_proposals WHERE id = ? AND user_id = ?",
                    (fav_id, user_id),
                ).fetchone()
                if existing_row is None:
                    raise ShortlistError(404, "Saved vacation not found.", error_code="not_found")
                if int(existing_row["is_archived"] or 0) == 1:
                    self._assert_active_favorites_quota(conn, user_id)

            cur = conn.execute(
                f"UPDATE saved_proposals SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
                params,
            )
            if int(cur.rowcount or 0) == 0:
                raise ShortlistError(404, "Saved vacation not found.", error_code="not_found")
            row = conn.execute(
                "SELECT * FROM saved_proposals WHERE id = ? AND user_id = ?",
                (fav_id, user_id),
            ).fetchone()
            has_any_live_row = self._has_any_live_row(conn, now_iso)
            return self._rehydrate_row(
                conn,
                row,
                profile=profile,
                today_il=today_il,
                now_iso=now_iso,
                has_any_live_row=has_any_live_row,
            )

    def delete_favorite(self, *, user_id: str, fav_id: str) -> dict[str, Any]:
        with self.repository.connection() as conn:
            cur = conn.execute(
                "DELETE FROM saved_proposals WHERE id = ? AND user_id = ?",
                (fav_id, user_id),
            )
            if int(cur.rowcount or 0) == 0:
                raise ShortlistError(404, "Saved vacation not found.", error_code="not_found")
        return {"deleted": True, "id": fav_id}

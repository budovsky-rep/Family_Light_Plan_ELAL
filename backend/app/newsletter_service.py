"""Branded Newsletter Engine, Distance-Matched Ideal Vacation Selector & Onboarding Drip.

Pure Python 3.13 stdlib only (zero third-party runtime dependencies).
Provides:
- `resolve_ideal_nights_band()` & `IdealVacationSelector`: enforces realistic
  flight-duration-to-nights rules (`duration_minutes` from `DESTINATION_CATALOG`),
  excludes TLV Yom Kippur closure dates, ranks by seat depth, Israeli workday
  efficiency, midpoint fit, and Matmid points value / Tuesday 50% discounts.
- `NewsletterService`:
  - All 5 broadcast draft generators (`tuesday_deal`, `heatmap_hot_drop`,
    `holiday_radar`, `weekend_escape`, `opt_in_invite`) + 3-step automated
    onboarding drip (`onboarding_step_1`, `onboarding_step_2`, `onboarding_step_3`).
  - Stable HMAC-SHA256 signed tokens with strict purpose isolation (`unsub` vs
    `optin`), read-only GET confirmation pages, and mutating POST handlers
    (RFC 8058 One-Click) that NEVER disable Bonus Seat Alerts.
  - Locked daily Resend quota formula serialized under `threading.Lock`, atomic
    SQL CAS claim (`try_claim_campaign_for_sending`), crash recovery on startup,
    `PARTIAL` resume retrying only `SKIPPED_QUOTA`, weekly frequency cap, 7-day
    onboarding grace, and cross-campaign `opt_in_invite` dedupe.
  - Strict admin settings validation & persistence helper for `/api/v1/admin/settings`.
- `NewsletterOnboardingWorker`: hourly background daemon thread mirroring
  `AlertEvaluatorWorker`.
"""

from __future__ import annotations

import base64
from datetime import UTC, date, datetime, timedelta
import hashlib
import hmac
import os
import re
import threading
import time
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

from backend.app.calendar_engine.moe_calendar_service import (
    IsraeliWorkplaceCalendarService,
    MoECalendarService,
)
from backend.app.demand_heatmap_service import DemandHeatmapService
from backend.app.email_templates import (
    CAMPAIGN_UTM_MEDIUM,
    render_campaign_email,
    render_optin_page_html,
    render_unsubscribe_page_html,
)
from backend.app.providers.elal_rbd_client import METRO_IATA_EXPANSION
from backend.app.share_email_service import (
    ShareEmailError,
    ShareEmailService,
    _clean_single_line,
)
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import DESTINATION_CATALOG
from backend.app.tuesday_deal_service import (
    CANONICAL_TUESDAY_CABINS,
    TuesdayDealService,
    get_israel_clock_state,
)

ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,253}\.[A-Za-z]{2,24}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_AIRPORT_TO_UI_METRO: dict[str, str] = {
    "LHR": "LON",
    "LTN": "LON",
    "CDG": "PAR",
    "FCO": "ROM",
    "JFK": "NYC",
    "EWR": "NYC",
    "NRT": "TYO",
}

_METRO_CITY_NAMES: dict[str, tuple[str, str]] = {
    "LON": ("לונדון", "London"),
    "PAR": ("פריז", "Paris"),
    "ROM": ("רומא", "Rome"),
    "NYC": ("ניו יורק", "New York"),
    "TYO": ("טוקיו", "Tokyo"),
    "MIL": ("מילאנו", "Milan"),
    "MIA_AREA": ("מיאמי", "Miami"),
    "KIV": ("קישינב", "Chisinau"),
}

_CABIN_FIELD_BY_CODE: dict[str, str] = {
    "ECONOMY": "economy_destinations",
    "PREMIUM": "premium_destinations",
    "BUSINESS": "business_destinations",
}

_CABIN_PRIORITY: dict[str, int] = {
    "ECONOMY": 0,
    "PREMIUM": 1,
    "BUSINESS": 2,
}

BROADCAST_CAMPAIGN_TYPES: frozenset[str] = frozenset(
    {
        "tuesday_deal",
        "heatmap_hot_drop",
        "holiday_radar",
        "weekend_escape",
        "opt_in_invite",
    }
)

CAMPAIGN_TARGET_TOPIC: dict[str, str] = {
    "tuesday_deal": "tuesday_deals",
    "heatmap_hot_drop": "hot_drops",
    "holiday_radar": "holidays_weekends",
    "weekend_escape": "holidays_weekends",
    "opt_in_invite": "opt_in_invite",
    "onboarding_step_1": "onboarding",
    "onboarding_step_2": "onboarding",
    "onboarding_step_3": "onboarding",
}

_ONBOARDING_GRACE_CAMPAIGN_TYPES: frozenset[str] = frozenset(
    {"heatmap_hot_drop", "holiday_radar", "weekend_escape"}
)

_POPULAR_FALLBACK_DESTINATIONS: tuple[str, ...] = (
    "FCO",
    "ATH",
    "CDG",
    "LHR",
    "VIE",
    "BUD",
    "PRG",
    "AMS",
    "BCN",
    "MAD",
    "MXP",
    "LCA",
    "OTP",
    "BKK",
    "JFK",
    "NRT",
)

# Tier 1: Iconic European City-Break destinations prioritized first for `weekend_escape`
# (up to 355 min flight duration; 251..355 min routes enforce a 3-night minimum so
# Paris/London/Amsterdam/Barcelona never recommend a cramped 2-night weekend).
_WEEKEND_TIER1_EUROPEAN_CITY_BREAKS: frozenset[str] = frozenset(
    {
        "CDG",
        "PAR",
        "AMS",
        "BCN",
        "LHR",
        "LTN",
        "LON",
        "FCO",
        "ROM",
        "MAD",
        "LIS",
        "PRG",
        "MXP",
        "MIL",
        "VIE",
        "BUD",
        "BER",
        "NCE",
        "VCE",
        "ZRH",
        "MUC",
        "CPH",
        "OPO",
        "NAP",
    }
)

# Non-European distant / non-city-break routes excluded from `weekend_escape`
_WEEKEND_EXCLUDED_DESTS: frozenset[str] = frozenset({"SEZ", "RAK", "DME"})

# Tier 1 aspirational destinations prioritized for Tuesday Deal Spotlight
# (all iconic European city-breaks + bucket-list long-haul & resort routes).
_ASPIRATIONAL_SPOTLIGHT_DESTS: frozenset[str] = _WEEKEND_TIER1_EUROPEAN_CITY_BREAKS | frozenset(
    {
        "NRT",
        "TYO",
        "BKK",
        "HKT",
        "JFK",
        "EWR",
        "NYC",
        "MIA",
        "MIA_AREA",
        "LAX",
        "BOS",
        "FLL",
        "SEZ",
        "DXB",
        "JTR",
        "JMK",
    }
)

_HOLIDAY_SHORT_NAMES: dict[str, tuple[str, str]] = {
    "PESACH": ("פסח", "Passover"),
    "ROSH_HASHANAH": ("ראש השנה", "Rosh Hashanah"),
    "SHAVUOT": ("שבועות", "Shavuot"),
    "SUKKOT": ("סוכות", "Sukkot"),
    "YOM_HAATZMAUT": ("יום העצמאות", "Independence Day"),
    "YOM_KIPPUR_SUKKOT_BRIDGE": ("כיפור–סוכות", "Sukkot Bridge"),
    "CHANUKAH": ("חנוכה", "Chanukah"),
    "PURIM": ("פורים", "Purim"),
}


def _fit_subject_42(*candidates: str, max_len: int = 42) -> str:
    """Return the first non-empty candidate <= max_len; clamp only if every fallback exceeds."""
    cleaned = [str(c or "").strip() for c in candidates if str(c or "").strip()]
    for cand in cleaned:
        if len(cand) <= max_len:
            return cand
    if not cleaned:
        return ""
    last = cleaned[-1]
    return last[: max_len - 1].rstrip(" —-·:") + "…"


_ONBOARDING_STEPS: dict[int, dict[str, str]] = {
    1: {
        "campaign_id": "onboarding-drip-step-1",
        "campaign_type": "onboarding_step_1",
        "utm_medium": "email_onboarding",
        "utm_campaign": "onboarding_day0",
        "subject_he": "כך מוצאים מושבי בונוס ב-30 שניות",
        "subject_en": "Find open bonus seats in 30 seconds",
        "preview_he": "חיפוש מושבי בונוס, השוואת ימי חופש מהעבודה והתחלה בחינם.",
        "preview_en": "Search open award seats, compare workdays off, and get started free.",
        "intro_he": "שמחים שהצטרפת ל-bonusflights. הנה הדרך הכי קצרה להוציא מקסימום ערך כבר מהחיפוש הראשון (מתחילים בחינם):",
        "intro_en": "Glad to have you on bonusflights. Here is the quickest way to get value from your first search (start free):",
    },
    2: {
        "campaign_id": "onboarding-drip-step-2",
        "campaign_type": "onboarding_step_2",
        "utm_medium": "email_onboarding",
        "utm_campaign": "onboarding_day3_hunter",
        "subject_he": "היעד מלא? נעדכן כשיתפנה מושב בונוס",
        "subject_en": "Target dates full? Let us watch for you",
        "preview_he": "מגדירים פעם אחת את היעד והתאריכים — ואנחנו עוקבים אחרי הזמינות עבורך.",
        "preview_en": "Set your route and dates once — we watch every sync for open bonus seats.",
        "intro_he": "שמנו לב שעדיין לא הגדרת התראה על מושבי בונוס. מושבים נפתחים לעיתים בהתראה קצרה — במקום לרענן כל יום, אפשר לתת למערכת לעקוב בשבילך:",
        "intro_en": "We noticed you haven't set up a Bonus Seat Alert yet. Award seats open unpredictably — let bonusflights monitor your dates automatically:",
    },
    3: {
        "campaign_id": "onboarding-drip-step-3",
        "campaign_type": "onboarding_step_3",
        "utm_medium": "email_onboarding",
        "utm_campaign": "onboarding_day7_bridges",
        "subject_he": "להפוך 3 ימי חופש לשבוע בחו״ל",
        "subject_en": "Turn 3 workdays into a week abroad",
        "preview_he": "שילוב חכם של חגים ישראליים, סופי שבוע ומושבי בונוס פתוחים.",
        "preview_en": "Stack Israeli holidays, weekends, and open bonus seats across the year.",
        "intro_he": "עבר שבוע מאז שנרשמת — הנה כלי שחוסך הרבה ימי חופש: מאתר הגשרים שמצליב חגי ישראל עם זמינות בונוס אמיתית.",
        "intro_en": "One week in — here is a favorite time-saver: our bridge finder matches Israeli holidays with live bonus seats to stretch every vacation day.",
    },
}


class NewsletterError(Exception):
    """Structured HTTP-mapped error raised by `NewsletterService`."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        error_code: str = "newsletter_error",
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = str(detail)
        self.error_code = str(error_code)
        self.extra = dict(extra or {})


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _now_iso(now_dt: Optional[datetime] = None) -> str:
    dt = _utc_now() if now_dt is None else now_dt
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    else:
        dt = dt.astimezone(UTC)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso_datetime(raw: Optional[str]) -> Optional[datetime]:
    s = str(raw or "").strip()
    if not s:
        return None
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_bool_flag(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off", ""):
            return False
    return default


def _expand_airports_for_code(dest_code: str) -> list[str]:
    code = str(dest_code or "").strip().upper()
    if not code:
        return []
    expanded = METRO_IATA_EXPANSION.get(code)
    if expanded:
        return [str(ap).strip().upper() for ap in expanded if str(ap).strip()]
    return [code]


def _resolve_ui_code_and_names(dest_code: str) -> tuple[str, str, str]:
    code = str(dest_code or "").strip().upper()
    ui_code = _AIRPORT_TO_UI_METRO.get(code, code)
    if ui_code in _METRO_CITY_NAMES:
        city_he, city_en = _METRO_CITY_NAMES[ui_code]
        return ui_code, city_he, city_en
    cat = DESTINATION_CATALOG.get(code)
    if cat is None:
        airports = _expand_airports_for_code(code)
        if airports:
            cat = DESTINATION_CATALOG.get(airports[0])
    if cat is not None:
        city_he = re.sub(r"\s*\([^)]*\)", "", str(cat.get("city_he") or code)).strip()
        city_en = re.sub(r"\s*\([^)]*\)", "", str(cat.get("city_en") or code)).strip()
        return ui_code, city_he or code, city_en or code
    return ui_code, code, code


def _format_workdays_labels(workdays_cost: float) -> tuple[str, str]:
    cost = round(max(0.0, float(workdays_cost)), 1)
    if cost == 0.0:
        return ("0 ימי חופש מהעבודה", "0 workdays off")
    if cost == 1.0:
        return ("יום חופש 1 מהעבודה", "1 workday off")
    cost_s = f"{cost:g}"
    return (f"{cost_s} ימי חופש מהעבודה", f"{cost_s} workdays off")


# ---------------------------------------------------------------------------
# Distance-Matched Ideal Vacation Band & Selector (SPEC §4.2)
# ---------------------------------------------------------------------------


def resolve_ideal_nights_band(
    dest_iata: str,
    campaign_type: str = "general",
) -> Optional[dict[str, Any]]:
    """Resolve deterministic realistic vacation-nights band from flight duration.

    Rules (`DESTINATION_CATALOG[iata]["duration_minutes"]`):
    - Short-haul (`<= 210` min): hard min 2, ideal 3–5 nights, weekend 2–4 nights.
    - Mid-haul (`211..420` min): hard min 4, ideal 4–8 nights, weekend 3–4 nights ONLY if `<= 355` min
      and not in `_WEEKEND_EXCLUDED_DESTS` (`SEZ`, `RAK`, `DME`), ensuring Paris/London/Amsterdam/etc.
      always require >= 3 nights for a weekend getaway.
    - Long-haul (`>= 421` min): hard min 8 (NEVER < 8), ideal 9–16 nights, strictly excluded from `weekend_escape`.
    """
    code = str(dest_iata or "").strip().upper()
    if not code:
        return None
    airports = _expand_airports_for_code(code)
    resolved_ap = airports[0] if airports else code
    cat = DESTINATION_CATALOG.get(code) or DESTINATION_CATALOG.get(resolved_ap)
    duration_minutes = int(cat.get("duration_minutes") or 260) if isinstance(cat, dict) else 260
    is_weekend_excluded = (
        code in _WEEKEND_EXCLUDED_DESTS
        or resolved_ap in _WEEKEND_EXCLUDED_DESTS
    )

    if duration_minutes <= 210:
        wk_allowed = not is_weekend_excluded
        band: dict[str, Any] = {
            "dest_iata": code,
            "resolved_airport": resolved_ap,
            "duration_minutes": duration_minutes,
            "haul": "short",
            "min_nights": 2,
            "ideal_min": 3,
            "ideal_max": 5,
            "weekend_allowed": wk_allowed,
            "weekend_min": 2 if wk_allowed else None,
            "weekend_max": 4 if wk_allowed else None,
        }
    elif duration_minutes <= 420:
        wk_allowed = (duration_minutes <= 355) and (not is_weekend_excluded)
        band = {
            "dest_iata": code,
            "resolved_airport": resolved_ap,
            "duration_minutes": duration_minutes,
            "haul": "mid",
            "min_nights": 4,
            "ideal_min": 4,
            "ideal_max": 8,
            "weekend_allowed": wk_allowed,
            "weekend_min": 3 if wk_allowed else None,
            "weekend_max": 4 if wk_allowed else None,
        }
    else:
        band = {
            "dest_iata": code,
            "resolved_airport": resolved_ap,
            "duration_minutes": duration_minutes,
            "haul": "long",
            "min_nights": 8,
            "ideal_min": 9,
            "ideal_max": 16,
            "weekend_allowed": False,
            "weekend_min": None,
            "weekend_max": None,
        }

    if str(campaign_type or "general").strip().lower() == "weekend_escape":
        if not band["weekend_allowed"]:
            return None
    return band


class IdealVacationSelector:
    """Selects the highest-scoring realistic bonus round-trip for a destination."""

    def __init__(
        self,
        repository: SQLiteRepository,
        award_chart_service: Optional[Any] = None,
    ) -> None:
        self.repository = repository
        self.award_chart_service = award_chart_service

    def select_best_trip(
        self,
        dest_iata: str,
        *,
        campaign_type: str = "general",
        window_start: Optional[date] = None,
        window_end: Optional[date] = None,
        cabins: tuple[str, ...] = ("ECONOMY", "PREMIUM", "BUSINESS"),
        discount_pct: int = 0,
        as_of_date: Optional[date] = None,
    ) -> Optional[dict[str, Any]]:
        """Select the best available Classic Award round-trip obeying flight-distance nights rules."""
        norm_type = str(campaign_type or "general").strip().lower()
        band = resolve_ideal_nights_band(dest_iata, campaign_type=norm_type)
        if band is None:
            return None

        airports = _expand_airports_for_code(dest_iata)
        if not airports:
            return None

        norm_cabins = tuple(
            c
            for c in (str(x or "").strip().upper() for x in (cabins or ()))
            if c in ("ECONOMY", "PREMIUM", "BUSINESS")
        )
        if not norm_cabins:
            return None

        ref_date = as_of_date or _utc_now().date()
        is_weekend = norm_type == "weekend_escape"

        if is_weekend:
            w_start = window_start if window_start is not None else (ref_date + timedelta(days=2))
            w_end = window_end if window_end is not None else (ref_date + timedelta(days=30))
            eff_min = int(band["weekend_min"])
            eff_max = int(band["weekend_max"])
            relax_max = eff_max
            ideal_mid = (eff_min + eff_max) / 2.0
        else:
            w_start = window_start if window_start is not None else (ref_date + timedelta(days=14))
            w_end = window_end if window_end is not None else (ref_date + timedelta(days=180))
            eff_min = int(band["min_nights"])
            eff_max = int(band["ideal_max"])
            relax_max = eff_max + 2
            ideal_mid = (float(band["ideal_min"]) + float(band["ideal_max"])) / 2.0

        if w_start < ref_date:
            w_start = ref_date
        if w_end < w_start:
            return None

        clamp_return_to_window = norm_type == "tuesday_deal" and window_end is not None
        in_start_iso = (w_start + timedelta(days=eff_min)).isoformat()
        in_end_iso = (
            w_end.isoformat()
            if clamp_return_to_window
            else (w_end + timedelta(days=relax_max)).isoformat()
        )
        out_start_iso = w_start.isoformat()
        out_end_iso = w_end.isoformat()
        now_utc_iso = _now_iso()

        placeholders = ",".join("?" for _ in airports)
        with self.repository.connection() as conn:
            has_live = conn.execute(
                """
                SELECT 1
                FROM elal_bonus_availability
                WHERE flight_date >= ?
                  AND expires_at > ?
                  AND source_url LIKE '%#live%'
                LIMIT 1
                """,
                (ref_date.isoformat(), now_utc_iso),
            ).fetchone()
            live_clause = "AND source_url LIKE '%#live%'" if has_live is not None else ""

            out_rows = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT *
                    FROM elal_bonus_availability
                    WHERE origin_iata = 'TLV'
                      AND destination_iata IN ({placeholders})
                      AND direction = 'OUTBOUND'
                      AND flight_date >= ?
                      AND flight_date <= ?
                      AND expires_at > ?
                      AND (
                          economy_award_seats > 0
                          OR premium_award_seats > 0
                          OR business_award_seats > 0
                      )
                      {live_clause}
                    ORDER BY flight_date ASC, flight_number ASC
                    """,
                    (*airports, out_start_iso, out_end_iso, now_utc_iso),
                ).fetchall()
            ]
            if not out_rows:
                return None

            in_rows = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT *
                    FROM elal_bonus_availability
                    WHERE origin_iata IN ({placeholders})
                      AND destination_iata = 'TLV'
                      AND direction = 'INBOUND'
                      AND flight_date >= ?
                      AND flight_date <= ?
                      AND expires_at > ?
                      AND (
                          economy_award_seats > 0
                          OR premium_award_seats > 0
                          OR business_award_seats > 0
                      )
                      {live_clause}
                    ORDER BY flight_date ASC, flight_number ASC
                    """,
                    (*airports, in_start_iso, in_end_iso, now_utc_iso),
                ).fetchall()
            ]
            if not in_rows:
                return None

        # Index inbound rows by date for O(1) lookup per candidate night count
        inbound_by_date: dict[str, list[dict[str, Any]]] = {}
        for row in in_rows:
            d_str = str(row.get("flight_date") or "")[:10]
            if _ISO_DATE_RE.match(d_str):
                inbound_by_date.setdefault(d_str, []).append(row)

        primary_best: Optional[tuple[tuple[Any, ...], dict[str, Any]]] = None
        relaxed_best: Optional[tuple[tuple[Any, ...], dict[str, Any]]] = None

        disc = max(0, min(100, int(discount_pct or 0)))

        for out_row in out_rows:
            dep_str = str(out_row.get("flight_date") or "")[:10]
            if not _ISO_DATE_RE.match(dep_str):
                continue
            dep_d = date.fromisoformat(dep_str)
            if is_weekend and dep_d.weekday() not in (3, 4):  # Thu or Fri
                continue

            for nights in range(eff_min, relax_max + 1):
                ret_d = dep_d + timedelta(days=nights)
                if clamp_return_to_window and ret_d > w_end:
                    break
                if is_weekend and ret_d.weekday() not in (5, 6, 0):  # Sat, Sun, or Mon
                    continue
                ret_str = ret_d.isoformat()
                matching_inbounds = inbound_by_date.get(ret_str)
                if not matching_inbounds:
                    continue

                is_primary_band = nights <= eff_max
                if not is_primary_band and primary_best is not None:
                    continue

                wk_eval = IsraeliWorkplaceCalendarService.evaluate_trip_workdays_cost(dep_d, ret_d)
                workdays_cost = float(wk_eval["workplace_vacation_days_cost"])
                wk_label_he, wk_label_en = _format_workdays_labels(workdays_cost)
                efficiency = nights / max(0.5, workdays_cost)
                eff_score = min(35.0, efficiency * 10.0)
                mid_score = max(0.0, 20.0 - abs(float(nights) - ideal_mid) * 3.5)

                for in_row in matching_inbounds:
                    if IsraeliWorkplaceCalendarService.is_itinerary_blocked_by_tlv_yom_kippur(
                        dep_d,
                        ret_d,
                        outbound_legs=[out_row],
                        inbound_legs=[in_row],
                    ):
                        continue

                    out_ap = str(out_row.get("destination_iata") or airports[0]).upper()
                    cat_meta = DESTINATION_CATALOG.get(out_ap) or DESTINATION_CATALOG.get(airports[0]) or {}

                    for cabin in norm_cabins:
                        prefix = cabin.lower()
                        out_seats = int(out_row.get(f"{prefix}_award_seats") or 0)
                        in_seats = int(in_row.get(f"{prefix}_award_seats") or 0)
                        if out_seats <= 0 or in_seats <= 0:
                            continue

                        out_two_plus = bool(out_row.get(f"{prefix}_seats_is_two_plus")) or out_seats >= 2
                        in_two_plus = bool(in_row.get(f"{prefix}_seats_is_two_plus")) or in_seats >= 2
                        seat_score = 30.0 if (out_two_plus and in_two_plus) else 15.0

                        points_rt = 0
                        points_tier = "MATMID"
                        if self.award_chart_service is not None:
                            try:
                                chart_pricing = self.award_chart_service.price_itinerary(
                                    dest_iata=out_ap,
                                    return_origin_iata=out_ap,
                                    dep_date=dep_d,
                                    ret_date=ret_d,
                                    cabin=cabin,
                                    bonus_direction_coverage="BOTH_DIRECTIONS",
                                    has_flycard=True,
                                )
                            except Exception:
                                chart_pricing = None
                            if isinstance(chart_pricing, dict) and int(chart_pricing.get("flycard_points") or 0) > 0:
                                points_rt = int(chart_pricing["flycard_points"])
                                points_tier = "FLYCARD"

                        if points_rt <= 0:
                            out_pts_raw = out_row.get(f"{prefix}_points_per_pax")
                            in_pts_raw = in_row.get(f"{prefix}_points_per_pax")
                            cat_pts = int(cat_meta.get(f"{prefix}_points") or 0)
                            out_pts = int(out_pts_raw) if out_pts_raw is not None and int(out_pts_raw) > 0 else cat_pts
                            in_pts = int(in_pts_raw) if in_pts_raw is not None and int(in_pts_raw) > 0 else cat_pts
                            points_rt = out_pts + in_pts if (out_pts > 0 and in_pts > 0) else 0
                        disc_pts_rt = (
                            int(round(points_rt * (100 - disc) / 100.0))
                            if (disc > 0 and points_rt > 0)
                            else points_rt
                        )

                        if disc >= 50:
                            pts_score = 15.0
                        elif points_rt > 0:
                            pts_score = max(0.0, min(15.0, 15.0 * (1.0 - min(points_rt, 120000) / 140000.0)))
                        else:
                            pts_score = 7.5

                        total_score = round(min(100.0, seat_score + eff_score + mid_score + pts_score), 2)
                        out_fl = str(out_row.get("flight_number") or "")
                        in_fl = str(in_row.get("flight_number") or "")
                        rank_key = (
                            -total_score,
                            _CABIN_PRIORITY.get(cabin, 9),
                            dep_str,
                            ret_str,
                            out_fl,
                            in_fl,
                        )

                        ui_code, city_he, city_en = _resolve_ui_code_and_names(out_ap)
                        candidate = {
                            "dest_iata": out_ap,
                            "ui_dest_code": ui_code,
                            "city_he": city_he,
                            "city_en": city_en,
                            "dep_date": dep_str,
                            "ret_date": ret_str,
                            "nights": nights,
                            "cabin": cabin,
                            "outbound_flight": out_fl,
                            "inbound_flight": in_fl,
                            "outbound_seats": out_seats,
                            "inbound_seats": in_seats,
                            "points_per_ticket": points_rt,
                            "discounted_points_per_ticket": disc_pts_rt,
                            "points_tier": points_tier,
                            "discount_pct": disc,
                            "workdays_cost": workdays_cost,
                            "workdays_label_he": wk_label_he,
                            "workdays_label_en": wk_label_en,
                            "duration_minutes": int(band["duration_minutes"]),
                            "haul": str(band["haul"]),
                            "score": total_score,
                        }

                        if is_primary_band:
                            if primary_best is None or rank_key < primary_best[0]:
                                primary_best = (rank_key, candidate)
                        else:
                            if relaxed_best is None or rank_key < relaxed_best[0]:
                                relaxed_best = (rank_key, candidate)

        if primary_best is not None:
            return primary_best[1]
        if relaxed_best is not None:
            return relaxed_best[1]
        return None


# ---------------------------------------------------------------------------
# Newsletter Service & Onboarding Worker (SPEC §4.2)
# ---------------------------------------------------------------------------


class NewsletterService:
    """Orchestrates branded newsletter drafts, dispatch, HMAC opt-in/unsub, and onboarding drip."""

    def __init__(
        self,
        repository: SQLiteRepository,
        share_email_service: ShareEmailService,
        tuesday_deal_service: TuesdayDealService,
        demand_heatmap_service: DemandHeatmapService,
        calendar_service: MoECalendarService,
        *,
        award_chart_service: Optional[Any] = None,
        dispatch_delay_seconds: float = 0.85,
    ) -> None:
        self.repository = repository
        self.share_email_service = share_email_service
        self.tuesday_deal_service = tuesday_deal_service
        self.demand_heatmap_service = demand_heatmap_service
        self.calendar_service = calendar_service
        self.award_chart_service = award_chart_service
        self.dispatch_delay_seconds = max(0.0, float(dispatch_delay_seconds))
        self.selector = IdealVacationSelector(
            repository, award_chart_service=award_chart_service
        )
        self._dispatch_lock = threading.Lock()
        # Recover any interrupted SENDING campaigns left over from a prior crash
        try:
            self.repository.recover_interrupted_sending_campaigns()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # HMAC-SHA256 Signed Tokens (unsub vs optin strict purpose isolation)
    # ------------------------------------------------------------------

    def _get_token_hmac_secret(self) -> bytes:
        secret = (
            os.environ.get("MAILING_TOKEN_SECRET", "").strip()
            or os.environ.get("ALERT_UNSUBSCRIBE_SECRET", "").strip()
            or os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
            or os.environ.get("SMTP_PASSWORD", "").strip()
            or f"fvp-local-mailing-key:{self.repository.db_path}"
        )
        return secret.encode("utf-8")

    def generate_signed_token(self, purpose: str, user_id: str) -> str:
        """Generate a stable, constant-time verifiable HMAC-SHA256 token."""
        norm_purpose = str(purpose or "").strip().lower()
        if norm_purpose not in ("unsub", "optin"):
            raise ValueError(f"Unsupported token purpose: {purpose!r}")
        uid = str(user_id or "").strip()
        if not uid or "|" in uid:
            raise ValueError("Invalid user_id for signed token")
        msg = f"{norm_purpose}|{uid}".encode("utf-8")
        sig = hmac.new(self._get_token_hmac_secret(), msg, hashlib.sha256).hexdigest()[:32]
        raw_payload = f"{norm_purpose}|{uid}|{sig}".encode("utf-8")
        return base64.urlsafe_b64encode(raw_payload).decode("ascii").rstrip("=")

    def verify_signed_token(self, token: str, expected_purpose: str) -> Optional[str]:
        """Verify token signature & purpose in constant time; return `user_id` if user exists."""
        norm_purpose = str(expected_purpose or "").strip().lower()
        if norm_purpose not in ("unsub", "optin"):
            return None
        raw_tok = str(token or "").strip()
        if not raw_tok or len(raw_tok) > 512:
            return None
        try:
            padded = raw_tok + ("=" * ((4 - len(raw_tok) % 4) % 4))
            decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        except Exception:
            return None
        parts = decoded.split("|")
        if len(parts) != 3:
            return None
        purpose, uid, sig = parts
        if purpose != norm_purpose or not uid or len(sig) != 32:
            return None
        expected_sig = hmac.new(
            self._get_token_hmac_secret(),
            f"{norm_purpose}|{uid}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:32]
        if not hmac.compare_digest(sig, expected_sig):
            return None
        user = self.repository.get_user_by_id(uid)
        if user is None:
            return None
        return uid

    def _build_unsubscribe_url(self, base_url: str, user_id: str) -> str:
        tok = self.generate_signed_token("unsub", user_id)
        return f"{base_url.rstrip('/')}/api/v1/mailing/unsubscribe/{tok}"

    def _build_optin_url(self, base_url: str, user_id: str) -> str:
        tok = self.generate_signed_token("optin", user_id)
        return f"{base_url.rstrip('/')}/api/v1/mailing/opt-in/{tok}"

    def render_unsubscribe_get(self, token: str) -> tuple[int, str]:
        """Strictly READ-ONLY GET handler for `/api/v1/mailing/unsubscribe/<token>`."""
        uid = self.verify_signed_token(token, "unsub")
        if uid is None:
            return (
                404,
                render_unsubscribe_page_html(
                    locale="he",
                    token="",
                    mode="invalid",
                    topics={},
                    onboarding_opt_out=False,
                    marketing_opt_in=False,
                ),
            )
        user = self.repository.get_user_by_id(uid)
        assert user is not None
        prefs = user.get("notification_preferences") or {}
        locale = "en" if prefs.get("preferred_locale") == "en" else "he"
        return (
            200,
            render_unsubscribe_page_html(
                locale=locale,
                token=token,
                mode="confirm",
                topics=dict(prefs.get("marketing_topics") or {}),
                onboarding_opt_out=bool(prefs.get("onboarding_opt_out", False)),
                marketing_opt_in=bool(prefs.get("marketing_opt_in", False)),
            ),
        )

    def process_unsubscribe_post(
        self,
        token: str,
        *,
        form_or_json: Optional[dict[str, Any]] = None,
    ) -> tuple[int, str, dict[str, Any]]:
        """Mutating POST handler for `/api/v1/mailing/unsubscribe/<token>` (RFC 8058).

        NEVER modifies `users.notifications_enabled`, `award_seat_alerts`, or `saved_alerts`.
        """
        uid = self.verify_signed_token(token, "unsub")
        if uid is None:
            html_out = render_unsubscribe_page_html(
                locale="he",
                token="",
                mode="invalid",
                topics={},
                onboarding_opt_out=False,
                marketing_opt_in=False,
            )
            return 404, html_out, {"status": "error", "error_code": "invalid_token"}

        user = self.repository.get_user_by_id(uid)
        assert user is not None
        prefs = user.get("notification_preferences") or {}
        locale = "en" if prefs.get("preferred_locale") == "en" else "he"

        payload = dict(form_or_json or {})
        is_rfc8058_one_click = any(
            str(k).strip().lower() == "list-unsubscribe"
            and "one-click" in str(v).strip().lower()
            for k, v in payload.items()
        )
        action = str(payload.get("action") or "unsubscribe_all").strip().lower()
        if is_rfc8058_one_click:
            action = "unsubscribe_all"

        now_iso = _now_iso()
        if action == "update_topics":
            topics = {
                "tuesday_deals": _parse_bool_flag(payload.get("tuesday_deals"), False),
                "hot_drops": _parse_bool_flag(payload.get("hot_drops"), False),
                "holidays_weekends": _parse_bool_flag(payload.get("holidays_weekends"), False),
            }
            onb_opt_out = _parse_bool_flag(payload.get("onboarding_opt_out"), False)
            any_topic = any(topics.values())
            updated = self.repository.update_user_notifications(
                uid,
                notifications_enabled=None,  # NEVER touch Bonus Seat Alerts!
                preferences={
                    "marketing_opt_in": any_topic,
                    "marketing_banner_dismissed": True,
                    "marketing_topics": topics,
                    "onboarding_opt_out": onb_opt_out,
                },
            )
            if onb_opt_out:
                onb_state = self.repository.get_user_onboarding_state(uid)
                if onb_state is not None and onb_state.get("exited_at") is None:
                    self.repository.update_user_onboarding_state(
                        uid, {"exited_at": now_iso, "exit_reason": "unsubscribed"}
                    )
            msg = (
                "Your newsletter topic preferences have been saved."
                if locale == "en"
                else "העדפות נושאי הדיוור שלך נשמרו בהצלחה."
            )
        else:
            updated = self.repository.update_user_notifications(
                uid,
                notifications_enabled=None,  # NEVER touch Bonus Seat Alerts!
                preferences={
                    "marketing_opt_in": False,
                    "marketing_banner_dismissed": True,
                    "onboarding_opt_out": True,
                },
            )
            onb_state = self.repository.get_user_onboarding_state(uid)
            if onb_state is not None and onb_state.get("exited_at") is None:
                self.repository.update_user_onboarding_state(
                    uid, {"exited_at": now_iso, "exit_reason": "unsubscribed"}
                )
            msg = (
                "You have been unsubscribed from bonusflights marketing & onboarding emails."
                if locale == "en"
                else "הוסרת בהצלחה מרשימת הדיוור השיווקי ומיילי ההיכרות של bonusflights."
            )

        assert updated is not None
        new_prefs = updated.get("notification_preferences") or {}
        html_out = render_unsubscribe_page_html(
            locale=locale,
            token=token,
            mode="done",
            topics=dict(new_prefs.get("marketing_topics") or {}),
            onboarding_opt_out=bool(new_prefs.get("onboarding_opt_out", True)),
            marketing_opt_in=bool(new_prefs.get("marketing_opt_in", False)),
            message=msg,
        )
        return (
            200,
            html_out,
            {
                "status": "ok",
                "action": action,
                "user": updated,
            },
        )

    def render_optin_get(self, token: str) -> tuple[int, str]:
        """Strictly READ-ONLY GET handler for `/api/v1/mailing/opt-in/<token>`."""
        uid = self.verify_signed_token(token, "optin")
        if uid is None:
            return (
                404,
                render_optin_page_html(locale="he", token="", mode="invalid"),
            )
        user = self.repository.get_user_by_id(uid)
        assert user is not None
        prefs = user.get("notification_preferences") or {}
        locale = "en" if prefs.get("preferred_locale") == "en" else "he"
        return (
            200,
            render_optin_page_html(
                locale=locale,
                token=token,
                mode="confirm",
                already_opted_in=bool(prefs.get("marketing_opt_in", False)),
            ),
        )

    def process_optin_post(
        self,
        token: str,
        *,
        form_or_json: Optional[dict[str, Any]] = None,
    ) -> tuple[int, str, dict[str, Any]]:
        """Mutating POST handler for `/api/v1/mailing/opt-in/<token>` (1-click opt-in)."""
        uid = self.verify_signed_token(token, "optin")
        if uid is None:
            html_out = render_optin_page_html(locale="he", token="", mode="invalid")
            return 404, html_out, {"status": "error", "error_code": "invalid_token"}

        user = self.repository.get_user_by_id(uid)
        assert user is not None
        prefs = user.get("notification_preferences") or {}
        locale = "en" if prefs.get("preferred_locale") == "en" else "he"

        payload = dict(form_or_json or {})
        topic_keys = ("tuesday_deals", "hot_drops", "holidays_weekends")
        if any(k in payload for k in topic_keys):
            topics = {k: _parse_bool_flag(payload.get(k), False) for k in topic_keys}
            if not any(topics.values()):
                topics = {k: True for k in topic_keys}
        elif isinstance(payload.get("marketing_topics"), dict):
            raw_t = payload["marketing_topics"]
            topics = {k: _parse_bool_flag(raw_t.get(k), True) for k in topic_keys}
        else:
            topics = {k: True for k in topic_keys}

        updated = self.repository.update_user_notifications(
            uid,
            notifications_enabled=None,  # NEVER touch Bonus Seat Alerts!
            preferences={
                "marketing_opt_in": True,
                "marketing_banner_dismissed": True,
                "marketing_topics": topics,
            },
        )
        assert updated is not None
        html_out = render_optin_page_html(
            locale=locale,
            token=token,
            mode="done",
            already_opted_in=True,
        )
        return 200, html_out, {"status": "ok", "user": updated}

    # ------------------------------------------------------------------
    # Admin Settings Validation & Persistence (SPEC §3.1)
    # ------------------------------------------------------------------

    def validate_admin_settings_update(
        self,
        raw_updates: dict[str, Any],
    ) -> tuple[dict[str, Any], Optional[bool]]:
        """Validate `PUT /api/v1/admin/settings` payload strictly per SPEC §3.1."""
        if not isinstance(raw_updates, dict):
            raise NewsletterError(422, "Request body must be a JSON object.", error_code="invalid_settings")

        current = self.repository.get_admin_settings()
        validated: dict[str, Any] = {}
        tuesday_toggle: Optional[bool] = None

        bool_keys = (
            "analytics_default_exclude_admin",
            "mailing_enabled",
            "mailing_onboarding_enabled",
            "mailing_tuesday_auto_send",
        )
        for bk in bool_keys:
            if bk in raw_updates:
                val = raw_updates[bk]
                if not isinstance(val, bool):
                    raise NewsletterError(
                        422, f"{bk} must be a boolean.", error_code="invalid_settings"
                    )
                validated[bk] = val

        if "tuesday_deal_feature_enabled" in raw_updates:
            tv = raw_updates["tuesday_deal_feature_enabled"]
            if not isinstance(tv, bool):
                raise NewsletterError(
                    422,
                    "tuesday_deal_feature_enabled must be a boolean.",
                    error_code="invalid_settings",
                )
            tuesday_toggle = tv

        if "analytics_extra_excluded_emails" in raw_updates:
            raw_list = raw_updates["analytics_extra_excluded_emails"]
            if not isinstance(raw_list, list):
                raise NewsletterError(
                    422,
                    "analytics_extra_excluded_emails must be a list of email addresses.",
                    error_code="invalid_settings",
                )
            if len(raw_list) > 100:
                raise NewsletterError(
                    422,
                    "analytics_extra_excluded_emails cannot exceed 100 entries.",
                    error_code="invalid_settings",
                )
            cleaned_emails: list[str] = []
            seen: set[str] = set()
            for item in raw_list:
                if not isinstance(item, str):
                    raise NewsletterError(
                        422,
                        "Each excluded email must be a string.",
                        error_code="invalid_settings",
                    )
                norm = item.strip().lower()
                if not norm or len(norm) > 254 or not _EMAIL_RE.match(norm):
                    raise NewsletterError(
                        422,
                        f"Invalid email address in analytics_extra_excluded_emails: {item!r}",
                        error_code="invalid_email",
                    )
                if norm not in seen:
                    seen.add(norm)
                    cleaned_emails.append(norm)
            validated["analytics_extra_excluded_emails"] = cleaned_emails

        int_bounds: dict[str, tuple[int, int]] = {
            "mailing_daily_cap": (1, 10000),
            "mailing_alerts_reserve": (0, 5000),
            "mailing_weekly_user_cap": (1, 14),
        }
        for ik, (lo, hi) in int_bounds.items():
            if ik in raw_updates:
                val = raw_updates[ik]
                if isinstance(val, bool) or not isinstance(val, int):
                    raise NewsletterError(
                        422, f"{ik} must be an integer.", error_code="invalid_settings"
                    )
                if not (lo <= val <= hi):
                    raise NewsletterError(
                        422,
                        f"{ik} must be between {lo} and {hi}.",
                        error_code="invalid_settings",
                    )
                validated[ik] = val

        eff_daily_cap = int(validated.get("mailing_daily_cap", current.get("mailing_daily_cap", 100)))
        eff_alerts_reserve = int(
            validated.get("mailing_alerts_reserve", current.get("mailing_alerts_reserve", 20))
        )
        if eff_alerts_reserve > eff_daily_cap:
            raise NewsletterError(
                422,
                "mailing_alerts_reserve cannot exceed mailing_daily_cap.",
                error_code="invalid_settings",
            )

        return validated, tuesday_toggle

    def update_admin_settings(
        self,
        raw_updates: dict[str, Any],
        *,
        updated_by_user_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Validate, persist, invalidate heatmap cache, and return updated admin settings."""
        validated, tuesday_toggle = self.validate_admin_settings_update(raw_updates)
        if validated:
            self.repository.set_admin_settings(
                validated, updated_by_user_id=updated_by_user_id
            )
        if tuesday_toggle is not None:
            self.tuesday_deal_service.set_feature_enabled(tuesday_toggle)
        self.demand_heatmap_service.invalidate_cache()
        settings = self.repository.get_admin_settings()
        tuesday_state = self.tuesday_deal_service.get_feature_toggle_state()
        settings["tuesday_deal_feature_enabled"] = bool(tuesday_state["feature_enabled"])
        return {
            "settings": settings,
            "tuesday_deal_feature": tuesday_state,
        }

    # ------------------------------------------------------------------
    # Locked Daily Resend Quota Formula & Admin Overview
    # ------------------------------------------------------------------

    def compute_daily_quota_summary(
        self,
        now_dt: Optional[datetime] = None,
    ) -> dict[str, int]:
        """Compute locked daily Resend quota metrics shared across UI, broadcasts, and onboarding."""
        settings = self.repository.get_admin_settings()
        daily_cap = int(settings.get("mailing_daily_cap", 100))
        alerts_reserve = int(settings.get("mailing_alerts_reserve", 20))
        counts = self.repository.count_emails_sent_today_utc(now_dt=now_dt)
        alerts_sent_today = int(counts.get("alerts_sent_today", 0))
        campaigns_sent_today = int(counts.get("campaigns_sent_today", 0))
        total_sent_today = int(counts.get("total_sent_today", alerts_sent_today + campaigns_sent_today))

        effective_alerts_reserved = max(alerts_reserve, alerts_sent_today)
        campaign_budget_today = max(0, daily_cap - effective_alerts_reserved)
        available_for_campaigns = max(0, campaign_budget_today - campaigns_sent_today)

        return {
            "daily_cap": daily_cap,
            "alerts_reserve": alerts_reserve,
            "alerts_sent_today": alerts_sent_today,
            "campaigns_sent_today": campaigns_sent_today,
            "total_sent_today": total_sent_today,
            "effective_alerts_reserved": effective_alerts_reserved,
            "campaign_budget_today": campaign_budget_today,
            "available_for_campaigns": available_for_campaigns,
        }

    def get_admin_overview(
        self,
        *,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Return Admin Mailing tab overview payload (audience, quota, onboarding, campaigns)."""
        self.repository.prune_stale_email_drafts(older_than_days=14)
        settings = self.repository.get_admin_settings()
        audience = self.repository.get_mailing_audience_stats()
        quota = self.compute_daily_quota_summary()
        onboarding_stats = self.repository.get_onboarding_stats()
        recent_campaigns = self.repository.list_email_campaigns(
            limit=30, include_onboarding=False
        )
        return {
            "audience": audience,
            "audience_stats": audience,
            "quota": quota,
            "onboarding": {
                "enabled": bool(settings.get("mailing_onboarding_enabled", True)),
                "stats": onboarding_stats,
            },
            "settings": settings,
            "recent_campaigns": recent_campaigns,
            "email_configured": self.share_email_service.is_configured(request_headers),
        }

    def delete_draft(self, campaign_id: str) -> dict[str, Any]:
        """Delete an unsent `DRAFT` campaign (`404` if missing, `409` if already sent or has deliveries)."""
        camp = self.repository.get_email_campaign(campaign_id)
        if camp is None:
            raise NewsletterError(
                404, f"Campaign {campaign_id!r} not found.", error_code="campaign_not_found"
            )
        if str(camp.get("status") or "").upper() != "DRAFT":
            raise NewsletterError(
                409,
                "Only unsent draft campaigns can be deleted.",
                error_code="cannot_delete_non_draft",
            )
        deleted = self.repository.delete_email_campaign_draft(campaign_id)
        if not deleted:
            raise NewsletterError(
                409,
                "Draft cannot be deleted because deliveries were already recorded.",
                error_code="cannot_delete_non_draft",
            )
        return {"deleted": True, "campaign_id": str(campaign_id)}

    def get_campaign_detail(self, campaign_id: str) -> dict[str, Any]:
        """Return a campaign plus its recent delivery rows (`404` if not found)."""
        camp = self.repository.get_email_campaign(campaign_id)
        if camp is None:
            raise NewsletterError(
                404, f"Campaign {campaign_id!r} not found.", error_code="campaign_not_found"
            )
        deliveries = self.repository.list_campaign_deliveries(campaign_id, limit=200)
        return {
            "campaign": camp,
            "deliveries": deliveries,
        }

    # ------------------------------------------------------------------
    # Recipient Eligibility Estimator
    # ------------------------------------------------------------------

    def _estimate_eligible_recipients(self, campaign_type: str) -> int:
        users = self.repository.list_verified_users_for_mailing()
        topic = CAMPAIGN_TARGET_TOPIC.get(campaign_type, "")
        count = 0
        for u in users:
            prefs = u.get("notification_preferences") or {}
            if campaign_type == "opt_in_invite":
                if (
                    str(prefs.get("marketing_status") or "UNSET") == "UNSET"
                    and not bool(prefs.get("marketing_opt_in", False))
                    and not self.repository.has_user_received_campaign_type(
                        str(u["id"]), "opt_in_invite"
                    )
                ):
                    count += 1
            else:
                topics = prefs.get("marketing_topics") or {}
                if bool(prefs.get("marketing_opt_in", False)) and bool(
                    topics.get(topic, True)
                ):
                    count += 1
        return count

    # ------------------------------------------------------------------
    # Draft Generators for All 5 Broadcast Campaign Types
    # ------------------------------------------------------------------

    def _build_tuesday_payload(
        self,
        *,
        ref_date: date,
        override_dest: Optional[str] = None,
        deal_override: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        deal = deal_override
        if deal is None:
            status = self.tuesday_deal_service.get_tuesday_deal_status(
                as_of=ref_date.isoformat()
            )
            deal = status.get("deal")
            if deal is None:
                deal = self.repository.get_latest_elal_tuesday_deal()

        deal_date = (
            str(deal.get("deal_date") or ref_date.isoformat())
            if isinstance(deal, dict)
            else ref_date.isoformat()
        )
        discount_pct = (
            int(deal.get("discount_pct") or 50)
            if isinstance(deal, dict)
            else 50
        )
        periods = list(deal.get("periods") or []) if isinstance(deal, dict) else []

        norm_override = str(override_dest or "").strip().upper() or None
        candidates_by_code: dict[str, dict[str, Any]] = {}
        best_spotlight: Optional[dict[str, Any]] = None
        best_spotlight_rank: tuple[int, float] = (-1, -1.0)

        for period in periods:
            if not isinstance(period, dict):
                continue
            p_start_s = str(period.get("start_date") or "")[:10]
            p_end_s = str(period.get("end_date") or "")[:10]
            if not (_ISO_DATE_RE.match(p_start_s) and _ISO_DATE_RE.match(p_end_s)):
                continue
            p_start = date.fromisoformat(p_start_s)
            p_end = date.fromisoformat(p_end_s)

            # Map each destination in this period strictly to its eligible cabin(s)
            dest_cabins: dict[str, list[str]] = {}
            for cab in CANONICAL_TUESDAY_CABINS:
                field = _CABIN_FIELD_BY_CODE[cab]
                for d_item in period.get(field) or []:
                    if not isinstance(d_item, dict):
                        continue
                    code = str(d_item.get("search_code") or "").strip().upper()
                    if not code:
                        aps = d_item.get("airport_iatas") or []
                        code = str(aps[0]).strip().upper() if aps else ""
                    if not code:
                        continue
                    cabs_list = dest_cabins.setdefault(code, [])
                    if cab not in cabs_list:
                        cabs_list.append(cab)
                    if code not in candidates_by_code:
                        ui_c, c_he, c_en = _resolve_ui_code_and_names(code)
                        candidates_by_code[code] = {
                            "code": ui_c,
                            "city_he": str(d_item.get("city_he") or c_he),
                            "city_en": str(d_item.get("city_en") or c_en),
                            "cabins": list(cabs_list),
                        }
                    else:
                        for c_item in cabs_list:
                            if c_item not in candidates_by_code[code]["cabins"]:
                                candidates_by_code[code]["cabins"].append(c_item)

            for dest_code, eligible_cabins in dest_cabins.items():
                if norm_override:
                    ov_aps = set(_expand_airports_for_code(norm_override)) | {norm_override}
                    dc_aps = set(_expand_airports_for_code(dest_code)) | {dest_code}
                    if not (ov_aps & dc_aps):
                        continue
                trip = self.selector.select_best_trip(
                    dest_code,
                    campaign_type="tuesday_deal",
                    window_start=p_start,
                    window_end=p_end,
                    cabins=tuple(eligible_cabins),
                    discount_pct=discount_pct,
                    as_of_date=ref_date,
                )
                if trip is not None:
                    trip_dest = str(trip.get("dest_iata") or dest_code).strip().upper()
                    trip_ui = str(trip.get("ui_dest_code") or "").strip().upper()
                    is_tier1 = (
                        trip_dest in _ASPIRATIONAL_SPOTLIGHT_DESTS
                        or trip_ui in _ASPIRATIONAL_SPOTLIGHT_DESTS
                        or dest_code in _ASPIRATIONAL_SPOTLIGHT_DESTS
                    )
                    trip["spotlight_tier"] = 1 if is_tier1 else 2
                    rank_key = (1 if is_tier1 else 0, float(trip["score"]))
                    if best_spotlight is None or rank_key > best_spotlight_rank:
                        best_spotlight = trip
                        best_spotlight_rank = rank_key

        utm_campaign = f"tuesday_deal_{deal_date}"
        has_deal = bool(deal and periods)
        if best_spotlight is not None:
            spot_he = str(best_spotlight["city_he"])
            spot_en = str(best_spotlight["city_en"])
            other_count = len(
                {c["code"] for c in candidates_by_code.values()}
                - {str(best_spotlight["ui_dest_code"])}
            )
            if other_count > 1:
                subj_he = _fit_subject_42(
                    f"{spot_he} פנויה היום — ועוד {other_count} יעדים",
                    f"{spot_he} פנויה היום ({discount_pct}% נקודות)",
                    f"{discount_pct}% הנחה בנקודות על יעדי אל על",
                    f"{discount_pct}% הנחה בנקודות היום",
                )
                subj_en = _fit_subject_42(
                    f"{spot_en} is open today + {other_count} routes",
                    f"{spot_en} open today ({discount_pct}% off)",
                    f"{discount_pct}% off points on EL AL routes today",
                    f"{discount_pct}% off points today",
                )
            elif other_count == 1:
                subj_he = _fit_subject_42(
                    f"{spot_he} פנויה היום — ועוד יעד אחד",
                    f"{spot_he} פנויה היום ({discount_pct}% נקודות)",
                    f"{discount_pct}% הנחה בנקודות על יעדי אל על",
                    f"{discount_pct}% הנחה בנקודות היום",
                )
                subj_en = _fit_subject_42(
                    f"{spot_en} open today + 1 route",
                    f"{spot_en} open today ({discount_pct}% off)",
                    f"{discount_pct}% off points on EL AL routes today",
                    f"{discount_pct}% off points today",
                )
            else:
                subj_he = _fit_subject_42(
                    f"{spot_he} פנויה היום ב-{discount_pct}% נקודות",
                    f"{discount_pct}% הנחה בנקודות על יעדי אל על",
                    f"{discount_pct}% הנחה בנקודות היום",
                )
                subj_en = _fit_subject_42(
                    f"{spot_en} open today ({discount_pct}% off)",
                    f"{discount_pct}% off points on EL AL routes today",
                    f"{discount_pct}% off points today",
                )
            prev_he = f"בדקנו מול המלאי החי איפה נשארו מושבי בונוס היום, כולל {spot_he}."
            prev_en = f"Checked against live bonus availability today, including {spot_en}."
            intro_he = (
                f"מבצע {discount_pct}% הנקודות של אל על פתוח להיום בלבד. "
                f"הצלבנו את הרשימה מול זמינות הבונוס החיה — והנה אפשרות זמינה ל{spot_he}, לצד כל היעדים לפי תקופות ומחלקות:"
            )
            intro_en = (
                f"EL AL's {discount_pct}% points deal is open today only. "
                f"We matched the list against live award availability — here is an open option to {spot_en}, followed by every route by period and cabin:"
            )
        else:
            subj_he = _fit_subject_42(
                f"{discount_pct}% הנחה בנקודות על יעדי אל על",
                f"{discount_pct}% הנחה בנקודות היום",
            )
            subj_en = _fit_subject_42(
                f"{discount_pct}% off points on EL AL routes today",
                f"{discount_pct}% off points today",
            )
            prev_he = "כל יעדי המבצע מסודרים לפי תקופות ומחלקות לסריקה מהירה."
            prev_en = "Every participating route sorted by travel period and cabin."
            intro_he = (
                f"מבצע {discount_pct}% הנקודות של אל על פתוח להיום בלבד. "
                "ריכזנו את כל היעדים לפי תקופות ומחלקות כדי שתוכלו לבדוק זמינות בונוס תוך שניות:"
                if has_deal
                else "עדיין לא סונכרן מבצע יום שלישי עדכני — ניתן לסנכרן או לערוך את הטקסט לפני השליחה."
            )
            intro_en = (
                f"EL AL's {discount_pct}% points deal is open today only. "
                "Every participating route is organized below by period and cabin so you can check live availability in seconds:"
                if has_deal
                else "No Tuesday deal has been synced yet — sync today's deal or customize this draft before sending."
            )

        sorted_candidates = sorted(
            candidates_by_code.values(),
            key=lambda c: (
                0 if str(c.get("code") or "").upper() in _ASPIRATIONAL_SPOTLIGHT_DESTS else 1,
                str(c.get("city_he") or c.get("code") or ""),
            ),
        )
        return {
            "utm_medium": CAMPAIGN_UTM_MEDIUM["tuesday_deal"],
            "utm_campaign": utm_campaign,
            "subject_he": subj_he,
            "subject_en": subj_en,
            "preview_text_he": prev_he,
            "preview_text_en": prev_en,
            "intro_he": intro_he,
            "intro_en": intro_en,
            "deal": deal or {"deal_date": deal_date, "discount_pct": discount_pct, "periods": []},
            "deal_date": deal_date,
            "discount_pct": discount_pct,
            "spotlight": best_spotlight,
            "candidates": sorted_candidates,
        }

    def _build_heatmap_hot_drop_payload(
        self,
        *,
        ref_date: date,
        override_dest: Optional[str] = None,
    ) -> dict[str, Any]:
        hm_months = self.demand_heatmap_service.get_public_heatmap(
            mode="months", only_available=True, as_of_date=ref_date
        )
        hm_holidays = self.demand_heatmap_service.get_public_heatmap(
            mode="holidays", only_available=True, as_of_date=ref_date
        )

        tier_rank = {"HOT": 4, "HIGH": 3, "MODERATE": 2, "QUIET": 1, "INSUFFICIENT_DATA": 0}
        ranked_map: dict[str, dict[str, Any]] = {}

        for hm in (hm_months, hm_holidays):
            for row in hm.get("rows") or []:
                dest = str(row.get("destination_iata") or "").strip().upper()
                if not dest:
                    continue
                best_tier = "INSUFFICIENT_DATA"
                best_score = 0
                for cell in (row.get("cells") or {}).values():
                    if not isinstance(cell, dict):
                        continue
                    t = str(cell.get("heat_tier") or "INSUFFICIENT_DATA")
                    sc = int(cell.get("heat_score") or 0)
                    if (tier_rank.get(t, 0), sc) > (tier_rank.get(best_tier, 0), best_score):
                        best_tier = t
                        best_score = sc
                ui_c, c_he, c_en = _resolve_ui_code_and_names(dest)
                prev = ranked_map.get(ui_c)
                if prev is None or (tier_rank.get(best_tier, 0), best_score) > (
                    tier_rank.get(prev["heat_tier"], 0),
                    prev["heat_score"],
                ):
                    ranked_map[ui_c] = {
                        "code": ui_c,
                        "airport": dest,
                        "city_he": str(row.get("city_he") or c_he),
                        "city_en": str(row.get("city_en") or c_en),
                        "heat_tier": best_tier,
                        "heat_score": best_score,
                    }

        candidates = sorted(
            ranked_map.values(),
            key=lambda x: (-tier_rank.get(x["heat_tier"], 0), -int(x["heat_score"]), x["code"]),
        )
        if not candidates:
            for fb in _POPULAR_FALLBACK_DESTINATIONS:
                if fb in DESTINATION_CATALOG:
                    ui_c, c_he, c_en = _resolve_ui_code_and_names(fb)
                    if not any(c["code"] == ui_c for c in candidates):
                        candidates.append(
                            {
                                "code": ui_c,
                                "airport": fb,
                                "city_he": c_he,
                                "city_en": c_en,
                                "heat_tier": "HIGH",
                                "heat_score": 50,
                            }
                        )

        spotlight: Optional[dict[str, Any]] = None
        chosen_tier = "HOT"
        chosen_ui_code = ""

        norm_override = str(override_dest or "").strip().upper() or None
        if norm_override:
            spotlight = self.selector.select_best_trip(
                norm_override,
                campaign_type="heatmap_hot_drop",
                as_of_date=ref_date,
            )
            chosen_ui_code, _, _ = _resolve_ui_code_and_names(norm_override)
            matched_cand = next(
                (c for c in candidates if c["code"] == chosen_ui_code or c["airport"] == norm_override),
                None,
            )
            if matched_cand:
                chosen_tier = matched_cand["heat_tier"] if matched_cand["heat_tier"] != "INSUFFICIENT_DATA" else "HIGH"
        else:
            for cand in candidates:
                trip = self.selector.select_best_trip(
                    cand["airport"],
                    campaign_type="heatmap_hot_drop",
                    as_of_date=ref_date,
                )
                if trip is not None:
                    spotlight = trip
                    chosen_ui_code = str(trip["ui_dest_code"])
                    chosen_tier = cand["heat_tier"] if cand["heat_tier"] != "INSUFFICIENT_DATA" else "HIGH"
                    break

        if not chosen_ui_code:
            chosen_ui_code = candidates[0]["code"] if candidates else "ROM"

        _, city_he, city_en = _resolve_ui_code_and_names(chosen_ui_code)
        if spotlight is not None:
            city_he = str(spotlight["city_he"])
            city_en = str(spotlight["city_en"])
            nights = int(spotlight["nights"])
            wk_he = str(spotlight["workdays_label_he"])
            wk_en = str(spotlight["workdays_label_en"])
            subj_he = _fit_subject_42(
                f"נפתחו מושבי בונוס ל{city_he}",
                "נפתחו מושבי בונוס ביעד מבוקש",
            )
            subj_en = _fit_subject_42(
                f"Bonus seats open to {city_en}",
                "Bonus seats open on a hot route",
            )
            prev_he = f"חלון פנוי של {nights} לילות המתאים למרחק הטיסה ({wk_he})."
            prev_en = f"An open {nights}-night window matched to flight distance ({wk_en})."
            intro_he = (
                f"{city_he} נמצאת כרגע בצמרת החיפושים במפת הביקושים של bonusflights. "
                f"מצאנו בה חלון פנוי של {nights} לילות עם מושבי בונוס אמיתיים, באורך שמתאים למרחק הטיסה:"
            )
            intro_en = (
                f"{city_en} is near the top of the bonusflights Demand Map right now. "
                f"We spotted an open {nights}-night bonus window matched to the flight duration:"
            )
        else:
            subj_he = _fit_subject_42(
                f"ביקוש גבוה ל{city_he} ויעדים פנויים",
                "יעדים מבוקשים עם מושבי בונוס פנויים",
            )
            subj_en = _fit_subject_42(
                f"High demand: {city_en} & open seats",
                "High-demand routes with open seats",
            )
            prev_he = "הצצה למפת הביקושים ולתאריכים שעדיין פתוחים לבונוס."
            prev_en = "See which routes are in high demand and where bonus dates remain open."
            intro_he = (
                f"הביקוש ל{city_he} גבוה כרגע במפת הביקושים של bonusflights — "
                "שווה לבדוק באילו תאריכים עדיין נשארו מושבי בונוס פנויים:"
            )
            intro_en = (
                f"Demand for {city_en} is high on the bonusflights Demand Map — "
                "take a quick look at which dates still have open bonus seats:"
            )

        return {
            "utm_medium": CAMPAIGN_UTM_MEDIUM["heatmap_hot_drop"],
            "utm_campaign": f"heatmap_hot_drop_{chosen_ui_code}_{ref_date.isoformat()}",
            "subject_he": subj_he,
            "subject_en": subj_en,
            "preview_text_he": prev_he,
            "preview_text_en": prev_en,
            "intro_he": intro_he,
            "intro_en": intro_en,
            "heat_tier": chosen_tier,
            "spotlight": spotlight,
            "candidates": candidates[:20],
        }

    def _build_holiday_radar_payload(
        self,
        *,
        ref_date: date,
        holiday_code: Optional[str] = None,
    ) -> dict[str, Any]:
        upcoming = IsraeliWorkplaceCalendarService.get_upcoming_workplace_holidays_for_rolling_year(
            as_of_date=ref_date
        )
        candidates: list[dict[str, Any]] = []
        for item in upcoming:
            candidates.append(
                {
                    "code": str(item["holiday_code"]),
                    "name_he": str(item["name_he"]),
                    "name_en": str(item["name_en"]),
                    "label_he": str(item.get("label_he") or item["name_he"]),
                    "label_en": str(item.get("label_en") or item["name_en"]),
                    "start_date": str(item["start_date"]),
                    "end_date": str(item["end_date"]),
                    "recommended_window_start": str(item.get("recommended_window_start") or item["start_date"]),
                    "recommended_window_end": str(item.get("recommended_window_end") or item["end_date"]),
                    "target_year": int(item.get("target_year") or ref_date.year),
                }
            )

        selected: Optional[dict[str, Any]] = None
        norm_hol = str(holiday_code or "").strip().upper() or None
        if norm_hol:
            selected = next((c for c in candidates if c["code"] == norm_hol), None)
        if selected is None:
            # Prefer next holiday starting 30–100 days out
            for c in candidates:
                s_d = date.fromisoformat(c["start_date"])
                delta = (s_d - ref_date).days
                if 30 <= delta <= 100:
                    selected = c
                    break
        if selected is None and candidates:
            selected = candidates[0]

        if selected is not None:
            hol_code = selected["code"]
            hol_he = selected["name_he"]
            hol_en = selected["name_en"]
            hol_year = int(selected["target_year"])
            win_start = max(
                ref_date,
                date.fromisoformat(selected["recommended_window_start"]) - timedelta(days=2),
            )
            win_end = date.fromisoformat(selected["recommended_window_end"])
        else:
            hol_code = norm_hol or "PESACH"
            hol_he = "החג הקרוב"
            hol_en = "Upcoming Holiday"
            hol_year = ref_date.year
            win_start = ref_date + timedelta(days=30)
            win_end = ref_date + timedelta(days=75)

        scored_picks: list[dict[str, Any]] = []
        seen_ui: set[str] = set()
        scan_dests = list(_POPULAR_FALLBACK_DESTINATIONS) + [
            k for k in DESTINATION_CATALOG.keys() if k not in _POPULAR_FALLBACK_DESTINATIONS
        ]
        for code in scan_dests:
            ui_c, _, _ = _resolve_ui_code_and_names(code)
            if ui_c in seen_ui:
                continue
            trip = self.selector.select_best_trip(
                code,
                campaign_type="holiday_radar",
                window_start=win_start,
                window_end=win_end,
                as_of_date=ref_date,
            )
            if trip is not None:
                seen_ui.add(ui_c)
                scored_picks.append(trip)
            if len(scored_picks) >= 12:
                break

        scored_picks.sort(key=lambda t: (-float(t["score"]), str(t["dep_date"]), str(t["ui_dest_code"])))
        top_picks = scored_picks[:3]

        hol_short_he, hol_short_en = (
            _HOLIDAY_SHORT_NAMES.get(hol_code, (hol_he, hol_en))
            if (selected is not None or norm_hol is not None)
            else (hol_he, hol_en)
        )
        n = len(top_picks)
        top_city_he = str(top_picks[0]["city_he"]) if top_picks else ""
        top_city_en = str(top_picks[0]["city_en"]) if top_picks else ""
        if n >= 3:
            more = n - 1
            subj_he = _fit_subject_42(
                f"{hol_short_he}: {top_city_he} ועוד {more} יעדים פנויים",
                f"{hol_short_he}: {n} יעדים שעוד פנויים",
                f"{n} יעדים שעוד פנויים לחג",
                "יעדים פנויים לחג הקרוב",
            )
            subj_en = _fit_subject_42(
                f"{hol_short_en}: {top_city_en} & {more} more open",
                f"{hol_short_en}: {n} routes still open",
                f"{n} holiday routes open",
            )
        elif n == 2:
            subj_he = _fit_subject_42(
                f"{hol_short_he}: {top_city_he} ועוד יעד פנוי",
                f"{hol_short_he}: 2 יעדים שעוד פנויים",
                "2 יעדים שעוד פנויים לחג",
            )
            subj_en = _fit_subject_42(
                f"{hol_short_en}: {top_city_en} & 1 more open",
                f"{hol_short_en}: 2 routes still open",
                "2 holiday routes open",
            )
        elif n == 1:
            subj_he = _fit_subject_42(
                f"{hol_short_he}: {top_city_he} עוד פנויה",
                f"{hol_short_he}: יעד אחד שעוד פנוי",
                "יעד פנוי לחג הקרוב",
            )
            subj_en = _fit_subject_42(
                f"{hol_short_en}: {top_city_en} still open",
                f"{hol_short_en}: 1 route still open",
                "1 holiday route open",
            )
        else:
            subj_he = _fit_subject_42(
                f"{hol_short_he}: חלונות פנויים לחופשה",
                "חלונות פנויים לחג הקרוב",
            )
            subj_en = _fit_subject_42(
                f"{hol_short_en}: open holiday windows",
                "Open holiday windows",
            )

        prev_he = "מקסימום ימי חופשה על מינימום ימי עבודה — לפני שהמושבים נסגרים."
        prev_en = "Maximum time abroad on minimal workdays off — while seats remain open."
        intro_he = (
            f"{hol_short_he} ({hol_year}) מתקרב, ומושבי הבונוס לחגים נגמרים ראשונים. "
            "סיננו מהמלאי החי חלונות חופשה מאוזנים שמתאימים למרחק הטיסה:"
        )
        intro_en = (
            f"{hol_short_en} {hol_year} is coming up, and holiday bonus seats go first. "
            "We filtered live inventory for balanced, distance-matched windows:"
        )

        return {
            "utm_medium": CAMPAIGN_UTM_MEDIUM["holiday_radar"],
            "utm_campaign": f"holiday_radar_{hol_code}_{hol_year}",
            "subject_he": subj_he,
            "subject_en": subj_en,
            "preview_text_he": prev_he,
            "preview_text_en": prev_en,
            "intro_he": intro_he,
            "intro_en": intro_en,
            "holiday_code": hol_code,
            "holiday_he": hol_he,
            "holiday_en": hol_en,
            "holiday_year": hol_year,
            "picks": top_picks,
            "candidates": candidates,
        }

    def _build_weekend_escape_payload(self, *, ref_date: date) -> dict[str, Any]:
        eligible_dests: list[str] = []
        seen_ui: set[str] = set()
        for code in DESTINATION_CATALOG.keys():
            if resolve_ideal_nights_band(code, "weekend_escape") is None:
                continue
            ui_c, _, _ = _resolve_ui_code_and_names(code)
            if ui_c not in seen_ui:
                seen_ui.add(ui_c)
                eligible_dests.append(code)

        tier1_picks: list[dict[str, Any]] = []
        tier2_picks: list[dict[str, Any]] = []
        for code in eligible_dests:
            trip = self.selector.select_best_trip(
                code,
                campaign_type="weekend_escape",
                window_start=ref_date + timedelta(days=2),
                window_end=ref_date + timedelta(days=30),
                as_of_date=ref_date,
            )
            if trip is not None:
                trip_dest = str(trip.get("dest_iata") or code).strip().upper()
                trip_ui = str(trip.get("ui_dest_code") or "").strip().upper()
                if (
                    trip_dest in _WEEKEND_TIER1_EUROPEAN_CITY_BREAKS
                    or trip_ui in _WEEKEND_TIER1_EUROPEAN_CITY_BREAKS
                    or code in _WEEKEND_TIER1_EUROPEAN_CITY_BREAKS
                ):
                    trip["weekend_tier"] = 1
                    tier1_picks.append(trip)
                else:
                    trip["weekend_tier"] = 2
                    tier2_picks.append(trip)

        tier1_picks.sort(
            key=lambda t: (-float(t["score"]), str(t["dep_date"]), str(t["ui_dest_code"]))
        )
        tier2_picks.sort(
            key=lambda t: (-float(t["score"]), str(t["dep_date"]), str(t["ui_dest_code"]))
        )
        top_picks = (tier1_picks + tier2_picks)[:3]

        n = len(top_picks)
        top_city_he = str(top_picks[0]["city_he"]) if top_picks else ""
        top_city_en = str(top_picks[0]["city_en"]) if top_picks else ""
        if n >= 3:
            more = n - 1
            subj_he = _fit_subject_42(
                f"{top_city_he} ועוד {more} סופ״שים באירופה",
                f"{top_city_he} ועוד {more} סופ״שים קרובים",
                f"{n} סופ״שים קרובים באירופה",
            )
            subj_en = _fit_subject_42(
                f"{top_city_en} & {more} more European weekends",
                f"{top_city_en} & {more} more weekends",
                f"{n} European weekends",
            )
        elif n == 2:
            subj_he = _fit_subject_42(
                f"{top_city_he} ועוד סופ״ש באירופה",
                f"{top_city_he} ועוד סופ״ש קרוב",
                "2 סופ״שים קרובים באירופה",
            )
            subj_en = _fit_subject_42(
                f"{top_city_en} & 1 more European weekend",
                f"{top_city_en} & 1 more weekend",
                "2 European weekends",
            )
        elif n == 1:
            subj_he = _fit_subject_42(
                f"סופ״ש קרוב ב{top_city_he}",
                "סופ״ש קרוב באירופה",
            )
            subj_en = _fit_subject_42(
                f"Quick weekend in {top_city_en}",
                "Quick European weekend",
            )
        else:
            subj_he = "סופ״שים קרובים באירופה"
            subj_en = "Upcoming European weekends"

        prev_he = "חמישי עד ראשון/שני ב-30 הימים הקרובים, עם מינימום ימי חופש מהעבודה."
        prev_en = "Thu–Sun/Mon European escapes in the next 30 days with minimal workdays off."
        intro_he = (
            "מתחשק לכם סופ״ש קצר באירופה בלי לשרוף ימי חופש? "
            "ריכזנו יעדים מבוקשים עם מושבי בונוס פנויים ל-30 הימים הקרובים:"
        )
        intro_en = (
            "Want a quick European getaway without burning your leave balance? "
            "Here are popular city-breaks with open bonus seats in the next 30 days:"
        )

        return {
            "utm_medium": CAMPAIGN_UTM_MEDIUM["weekend_escape"],
            "utm_campaign": f"weekend_escape_{ref_date.isoformat()}",
            "subject_he": subj_he,
            "subject_en": subj_en,
            "preview_text_he": prev_he,
            "preview_text_en": prev_en,
            "intro_he": intro_he,
            "intro_en": intro_en,
            "picks": top_picks,
            "candidates": [],
        }

    def _build_optin_invite_payload(self, *, ref_date: date) -> dict[str, Any]:
        return {
            "utm_medium": CAMPAIGN_UTM_MEDIUM["opt_in_invite"],
            "utm_campaign": f"opt_in_invite_{ref_date.isoformat()}",
            "subject_he": "כשמתפנים מושבי בונוס — תדעו ראשונים",
            "subject_en": "Know first when bonus seats open",
            "preview_text_he": "מבצעי שלישי ב-50% נקודות ויעדים מבוקשים שנפתחו — עד 2 מיילים בשבוע.",
            "preview_text_en": "Tuesday 50% points deals and sought-after bonus routes — max 2 emails/week.",
            "intro_he": (
                "פעם–פעמיים בשבוע נשלח סיכום קצר של מבצעי שלישי ב-50% נקודות "
                "ויעדים מבוקשים שנפתחו בהם מושבי בונוס. בלי לרענן את אל על כל בוקר."
            ),
            "intro_en": (
                "Once or twice a week we send a concise summary of Tuesday 50% points deals "
                "and sought-after routes with fresh bonus seats. No more refreshing EL AL every morning."
            ),
            "candidates": [],
        }

    def create_or_refresh_draft(
        self,
        *,
        campaign_type: str,
        base_url: str,
        admin_user_id: Optional[str] = None,
        override_dest: Optional[str] = None,
        holiday_code: Optional[str] = None,
        subject_he: Optional[str] = None,
        subject_en: Optional[str] = None,
        intro_he: Optional[str] = None,
        intro_en: Optional[str] = None,
        as_of_date: Optional[date] = None,
        existing_draft_id: Optional[str] = None,
        deal_override: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Generate a live data-backed campaign draft, render HE/EN previews, and persist in SQLite."""
        c_type = str(campaign_type or "").strip().lower()
        if c_type not in BROADCAST_CAMPAIGN_TYPES:
            raise NewsletterError(
                422,
                f"Unsupported campaign_type: {campaign_type!r}. Allowed: {sorted(BROADCAST_CAMPAIGN_TYPES)}",
                error_code="invalid_campaign_type",
            )

        ref_date = as_of_date or date.fromisoformat(get_israel_clock_state()["israel_date"])

        if c_type == "tuesday_deal":
            built = self._build_tuesday_payload(
                ref_date=ref_date,
                override_dest=override_dest,
                deal_override=deal_override,
            )
        elif c_type == "heatmap_hot_drop":
            built = self._build_heatmap_hot_drop_payload(
                ref_date=ref_date, override_dest=override_dest
            )
        elif c_type == "holiday_radar":
            built = self._build_holiday_radar_payload(
                ref_date=ref_date, holiday_code=holiday_code
            )
        elif c_type == "weekend_escape":
            built = self._build_weekend_escape_payload(ref_date=ref_date)
        else:
            built = self._build_optin_invite_payload(ref_date=ref_date)

        final_subject_he = (
            _clean_single_line(subject_he, 200)
            if (subject_he is not None and str(subject_he).strip())
            else built["subject_he"]
        )
        final_subject_en = (
            _clean_single_line(subject_en, 200)
            if (subject_en is not None and str(subject_en).strip())
            else built["subject_en"]
        )
        final_intro_he = (
            str(intro_he).strip()[:1200]
            if (intro_he is not None and str(intro_he).strip())
            else built["intro_he"]
        )
        final_intro_en = (
            str(intro_en).strip()[:1200]
            if (intro_en is not None and str(intro_en).strip())
            else built["intro_en"]
        )
        preview_he = str(built.get("preview_text_he") or "")
        preview_en = str(built.get("preview_text_en") or "")

        candidates = list(built.get("candidates") or [])
        metadata = {
            k: v
            for k, v in built.items()
            if k
            not in (
                "subject_he",
                "subject_en",
                "preview_text_he",
                "preview_text_en",
                "intro_he",
                "intro_en",
            )
        }
        metadata["override_dest"] = str(override_dest or "").strip().upper() or None

        preview_unsub = f"{base_url.rstrip('/')}/api/v1/mailing/unsubscribe/preview"
        preview_optin = f"{base_url.rstrip('/')}/api/v1/mailing/opt-in/preview"

        plain_he, html_he = render_campaign_email(
            campaign_type=c_type,
            locale="he",
            subject=final_subject_he,
            preview_text=preview_he,
            intro=final_intro_he,
            payload=metadata,
            base_url=base_url,
            unsubscribe_url=preview_unsub,
            opt_in_url=preview_optin if c_type == "opt_in_invite" else "",
        )
        plain_en, html_en = render_campaign_email(
            campaign_type=c_type,
            locale="en",
            subject=final_subject_en,
            preview_text=preview_en,
            intro=final_intro_en,
            payload=metadata,
            base_url=base_url,
            unsubscribe_url=preview_unsub,
            opt_in_url=preview_optin if c_type == "opt_in_invite" else "",
        )

        estimated_recipients = self._estimate_eligible_recipients(c_type)
        campaign_fields = {
            "campaign_type": c_type,
            "status": "DRAFT",
            "subject_he": final_subject_he,
            "subject_en": final_subject_en,
            "preview_text_he": preview_he,
            "preview_text_en": preview_en,
            "intro_he": final_intro_he,
            "intro_en": final_intro_en,
            "html_snapshot_he": html_he,
            "html_snapshot_en": html_en,
            "plain_snapshot_he": plain_he,
            "plain_snapshot_en": plain_en,
            "metadata": metadata,
            "utm_medium": str(built["utm_medium"]),
            "utm_campaign": str(built["utm_campaign"]),
            "target_topic": CAMPAIGN_TARGET_TOPIC.get(c_type, ""),
            "estimated_recipients": estimated_recipients,
            "created_by_user_id": admin_user_id,
        }

        saved: Optional[dict[str, Any]] = None
        if existing_draft_id:
            existing = self.repository.get_email_campaign(existing_draft_id)
            if existing is not None and existing.get("status") == "DRAFT":
                saved = self.repository.update_email_campaign(
                    existing_draft_id, campaign_fields
                )

        # Keep a single active DRAFT per campaign_type instead of piling up duplicates on every preview
        if saved is None:
            latest_same_type = self.repository.find_latest_draft_by_type(c_type)
            if latest_same_type is not None and latest_same_type.get("id"):
                saved = self.repository.update_email_campaign(
                    str(latest_same_type["id"]), campaign_fields
                )

        if saved is None:
            saved = self.repository.create_email_campaign(campaign_fields)

        self.repository.prune_stale_email_drafts(older_than_days=14)

        return {
            "campaign": saved,
            "candidates": candidates,
            "quota": self.compute_daily_quota_summary(),
        }

    # ------------------------------------------------------------------
    # Test Email Send (Admin-Only, Zero DB Pollution)
    # ------------------------------------------------------------------

    def send_test_email(
        self,
        campaign_id: str,
        admin_email: str,
        *,
        locale: str = "he",
        base_url: str = "https://bonusflights.co.il",
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Send a single `[TEST]` preview email to `admin_email` without touching `email_deliveries` or campaign status."""
        camp = self.repository.get_email_campaign(campaign_id)
        if camp is None:
            raise NewsletterError(
                404, f"Campaign {campaign_id!r} not found.", error_code="campaign_not_found"
            )
        norm_email = str(admin_email or "").strip().lower()
        if not norm_email or len(norm_email) > 254 or not _EMAIL_RE.match(norm_email):
            raise NewsletterError(
                422, f"Invalid recipient email: {admin_email!r}", error_code="invalid_recipient"
            )
        if not self.share_email_service.is_configured(request_headers):
            raise NewsletterError(
                503,
                "Server SMTP email delivery is not configured yet.",
                error_code="email_not_configured",
            )

        norm_locale = "en" if str(locale or "he").strip().lower() == "en" else "he"
        raw_subject = camp["subject_en"] if norm_locale == "en" else camp["subject_he"]
        test_subject = f"[TEST] {raw_subject}"
        preview_text = camp["preview_text_en"] if norm_locale == "en" else camp["preview_text_he"]
        intro = camp["intro_en"] if norm_locale == "en" else camp["intro_he"]
        meta = dict(camp.get("metadata") or {})
        meta.setdefault("utm_medium", camp.get("utm_medium") or "")
        meta.setdefault("utm_campaign", camp.get("utm_campaign") or "")

        # Use real HMAC-signed tokens for the test recipient if they exist in users (so clicking
        # Opt-In / Unsubscribe in a [TEST] email exercises the real live flow instead of showing invalid token!)
        test_user = self.repository.get_user_by_email(norm_email)
        test_uid = str(test_user.get("id") or "") if isinstance(test_user, dict) else ""
        test_unsub_url = (
            self._build_unsubscribe_url(base_url, test_uid)
            if test_uid
            else f"{base_url.rstrip('/')}/api/v1/mailing/unsubscribe/preview"
        )
        test_optin_url = (
            self._build_optin_url(base_url, test_uid)
            if test_uid
            else f"{base_url.rstrip('/')}/api/v1/mailing/opt-in/preview"
        )
        plain_body, html_body = render_campaign_email(
            campaign_type=camp["campaign_type"],
            locale=norm_locale,
            subject=raw_subject,
            preview_text=preview_text,
            intro=intro,
            payload=meta,
            base_url=base_url,
            unsubscribe_url=test_unsub_url,
            opt_in_url=test_optin_url if camp["campaign_type"] == "opt_in_invite" else "",
        )

        try:
            send_res = self.share_email_service.send_raw_email(
                recipients=[norm_email],
                subject=test_subject,
                plain_body=plain_body,
                html_body=html_body,
                extra_headers={
                    "List-Unsubscribe": f"<{test_unsub_url}>",
                    "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                },
                request_headers=request_headers,
                outbox_meta={
                    "kind": "newsletter_test",
                    "campaign_id": camp["id"],
                    "campaign_type": camp["campaign_type"],
                    "locale": norm_locale,
                    "utm_medium": camp.get("utm_medium") or "",
                    "utm_campaign": camp.get("utm_campaign") or "",
                },
            )
        except ShareEmailError as exc:
            raise NewsletterError(
                exc.status_code, exc.detail, error_code=exc.error_code
            ) from exc

        return {
            "status": "ok",
            "delivery_mode": send_res.get("delivery_mode", "smtp"),
            "recipient": norm_email,
            "subject": test_subject,
            "locale": norm_locale,
            "campaign_id": camp["id"],
        }

    # ------------------------------------------------------------------
    # Campaign Dispatch (Atomic CAS, Quota Guard, PARTIAL Resume)
    # ------------------------------------------------------------------

    def dispatch_campaign(
        self,
        campaign_id: str,
        *,
        base_url: str = "https://bonusflights.co.il",
        request_headers: Optional[dict[str, str]] = None,
        async_dispatch: Optional[bool] = None,
        run_async: Optional[bool] = None,
        now_dt: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Atomically claim and dispatch a `DRAFT` or `PARTIAL` campaign 1-to-1."""
        camp = self.repository.get_email_campaign(campaign_id)
        if camp is None:
            raise NewsletterError(
                404, f"Campaign {campaign_id!r} not found.", error_code="campaign_not_found"
            )
        settings = self.repository.get_admin_settings()
        if not bool(settings.get("mailing_enabled", True)):
            raise NewsletterError(
                409,
                "Mailing is currently disabled in admin settings.",
                error_code="mailing_disabled",
            )
        if not self.share_email_service.is_configured(request_headers):
            raise NewsletterError(
                503,
                "Server SMTP email delivery is not configured yet.",
                error_code="email_not_configured",
            )

        started_iso = _now_iso(now_dt)
        claimed = self.repository.try_claim_campaign_for_sending(
            campaign_id, started_at=started_iso
        )
        if not claimed:
            raise NewsletterError(
                409,
                "Campaign is already sending or has already been completed.",
                error_code="campaign_conflict",
            )

        if async_dispatch is not None:
            should_run_async = bool(async_dispatch)
        elif run_async is not None:
            should_run_async = bool(run_async)
        else:
            should_run_async = True

        if should_run_async:
            t = threading.Thread(
                target=self._execute_campaign_dispatch,
                kwargs={
                    "campaign_id": campaign_id,
                    "base_url": base_url,
                    "request_headers": dict(request_headers) if request_headers else None,
                    "now_dt": now_dt,
                },
                name=f"bonusflights-campaign-{campaign_id[:8]}",
                daemon=True,
            )
            t.start()
            updated = self.repository.get_email_campaign(campaign_id)
            assert updated is not None
            return {
                "status": "accepted",
                "campaign": updated,
                "quota": self.compute_daily_quota_summary(now_dt=now_dt),
            }

        final_camp = self._execute_campaign_dispatch(
            campaign_id=campaign_id,
            base_url=base_url,
            request_headers=request_headers,
            now_dt=now_dt,
        )
        return {
            "status": "ok",
            "campaign": final_camp,
            "quota": self.compute_daily_quota_summary(now_dt=now_dt),
        }

    def _should_rate_limit_sleep(
        self, request_headers: Optional[dict[str, str]] = None
    ) -> bool:
        if self.dispatch_delay_seconds <= 0:
            return False
        if self.share_email_service.smtp_transport_override is not None:
            return False
        if self.share_email_service.is_test_mode_allowed(request_headers):
            return False
        return True

    def _execute_campaign_dispatch(
        self,
        *,
        campaign_id: str,
        base_url: str,
        request_headers: Optional[dict[str, str]] = None,
        now_dt: Optional[datetime] = None,
    ) -> dict[str, Any]:
        camp = self.repository.get_email_campaign(campaign_id)
        if camp is None:
            raise NewsletterError(404, f"Campaign {campaign_id!r} not found.")

        c_type = str(camp["campaign_type"])
        target_topic = str(camp.get("target_topic") or CAMPAIGN_TARGET_TOPIC.get(c_type, ""))
        utm_medium = str(camp.get("utm_medium") or CAMPAIGN_UTM_MEDIUM.get(c_type, ""))
        utm_campaign = str(camp.get("utm_campaign") or c_type)
        meta = dict(camp.get("metadata") or {})
        meta.setdefault("utm_medium", utm_medium)
        meta.setdefault("utm_campaign", utm_campaign)

        ref_now = _utc_now() if now_dt is None else (
            now_dt.replace(tzinfo=UTC) if now_dt.tzinfo is None else now_dt.astimezone(UTC)
        )
        ref_now_iso = _now_iso(ref_now)
        seven_days_ago_iso = _now_iso(ref_now - timedelta(days=7))

        settings = self.repository.get_admin_settings()
        weekly_user_cap = int(settings.get("mailing_weekly_user_cap", 2))
        do_sleep = self._should_rate_limit_sleep(request_headers)

        terminal_user_ids = self.repository.get_campaign_terminal_user_ids(campaign_id)
        users = self.repository.list_verified_users_for_mailing()

        try:
            for u in users:
                uid = str(u["id"])
                if uid in terminal_user_ids:
                    continue

                fresh_user = self.repository.get_user_by_id(uid)
                if (
                    fresh_user is None
                    or not fresh_user.get("email_verified")
                    or not str(fresh_user.get("email") or "").strip()
                ):
                    continue

                prefs = fresh_user.get("notification_preferences") or {}
                locale = "en" if prefs.get("preferred_locale") == "en" else "he"
                recipient = str(fresh_user["email"]).strip().lower()
                first_name = str(fresh_user.get("display_name") or "").strip().split(" ")[0]

                # 1. Eligibility & Opt-In check
                if c_type == "opt_in_invite":
                    if (
                        str(prefs.get("marketing_status") or "UNSET") != "UNSET"
                        or bool(prefs.get("marketing_opt_in", False))
                    ):
                        continue
                    if self.repository.has_user_received_campaign_type(uid, "opt_in_invite"):
                        continue
                else:
                    topics = prefs.get("marketing_topics") or {}
                    if not bool(prefs.get("marketing_opt_in", False)) or not bool(
                        topics.get(target_topic, True)
                    ):
                        self.repository.record_email_delivery(
                            {
                                "campaign_id": campaign_id,
                                "user_id": uid,
                                "campaign_type": c_type,
                                "delivery_status": "SKIPPED_OPT_OUT",
                                "utm_medium": utm_medium,
                                "utm_campaign": utm_campaign,
                                "locale": locale,
                                "sent_at": ref_now_iso,
                            }
                        )
                        continue

                # 2. Onboarding 7-day grace rule (non-Tuesday broadcasts)
                if c_type in _ONBOARDING_GRACE_CAMPAIGN_TYPES:
                    onb = self.repository.get_user_onboarding_state(uid)
                    if onb is not None and onb.get("exited_at") is None:
                        enrolled_dt = _parse_iso_datetime(onb.get("enrolled_at"))
                        if enrolled_dt is not None and (ref_now - enrolled_dt) < timedelta(days=7):
                            self.repository.record_email_delivery(
                                {
                                    "campaign_id": campaign_id,
                                    "user_id": uid,
                                    "campaign_type": c_type,
                                    "delivery_status": "SKIPPED_ONBOARDING_GRACE",
                                    "utm_medium": utm_medium,
                                    "utm_campaign": utm_campaign,
                                    "locale": locale,
                                    "sent_at": ref_now_iso,
                                }
                            )
                            continue

                # 3. Weekly frequency cap (broadcasts only; exempts opt_in_invite)
                if c_type != "opt_in_invite":
                    recent_cnt = self.repository.count_user_marketing_deliveries_since(
                        uid, seven_days_ago_iso
                    )
                    if recent_cnt >= weekly_user_cap:
                        self.repository.record_email_delivery(
                            {
                                "campaign_id": campaign_id,
                                "user_id": uid,
                                "campaign_type": c_type,
                                "delivery_status": "SKIPPED_FREQ_CAP",
                                "utm_medium": utm_medium,
                                "utm_campaign": utm_campaign,
                                "locale": locale,
                                "sent_at": ref_now_iso,
                            }
                        )
                        continue

                # 4. Serialized daily Resend quota check + 1-to-1 send under lock
                did_send = False
                with self._dispatch_lock:
                    quota = self.compute_daily_quota_summary(now_dt=ref_now)
                    if quota["available_for_campaigns"] <= 0:
                        self.repository.record_email_delivery(
                            {
                                "campaign_id": campaign_id,
                                "user_id": uid,
                                "campaign_type": c_type,
                                "delivery_status": "SKIPPED_QUOTA",
                                "utm_medium": utm_medium,
                                "utm_campaign": utm_campaign,
                                "locale": locale,
                                "sent_at": ref_now_iso,
                            }
                        )
                        continue

                    unsub_url = self._build_unsubscribe_url(base_url, uid)
                    optin_url = (
                        self._build_optin_url(base_url, uid)
                        if c_type == "opt_in_invite"
                        else ""
                    )
                    subj = camp["subject_en"] if locale == "en" else camp["subject_he"]
                    prev_txt = camp["preview_text_en"] if locale == "en" else camp["preview_text_he"]
                    intro_txt = camp["intro_en"] if locale == "en" else camp["intro_he"]

                    plain_body, html_body = render_campaign_email(
                        campaign_type=c_type,
                        locale=locale,
                        subject=subj,
                        preview_text=prev_txt,
                        intro=intro_txt,
                        payload=meta,
                        base_url=base_url,
                        unsubscribe_url=unsub_url,
                        opt_in_url=optin_url,
                        recipient_first_name=first_name,
                    )

                    try:
                        send_res = self.share_email_service.send_raw_email(
                            recipients=[recipient],
                            subject=subj,
                            plain_body=plain_body,
                            html_body=html_body,
                            extra_headers={
                                "List-Unsubscribe": f"<{unsub_url}>",
                                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                            },
                            request_headers=request_headers,
                            outbox_meta={
                                "kind": "newsletter_campaign",
                                "campaign_id": campaign_id,
                                "campaign_type": c_type,
                                "user_id": uid,
                                "locale": locale,
                                "utm_medium": utm_medium,
                                "utm_campaign": utm_campaign,
                                "unsubscribe_url": unsub_url,
                                "opt_in_url": optin_url,
                            },
                        )
                        deliv_status = (
                            "TEST_OUTBOX"
                            if send_res.get("delivery_mode") == "test_outbox"
                            else "SENT"
                        )
                        self.repository.record_email_delivery(
                            {
                                "campaign_id": campaign_id,
                                "user_id": uid,
                                "campaign_type": c_type,
                                "delivery_status": deliv_status,
                                "utm_medium": utm_medium,
                                "utm_campaign": utm_campaign,
                                "locale": locale,
                                "sent_at": ref_now_iso,
                            }
                        )
                        did_send = True
                    except ShareEmailError as exc:
                        self.repository.record_email_delivery(
                            {
                                "campaign_id": campaign_id,
                                "user_id": uid,
                                "campaign_type": c_type,
                                "delivery_status": "FAILED_SMTP",
                                "utm_medium": utm_medium,
                                "utm_campaign": utm_campaign,
                                "locale": locale,
                                "error_code": exc.error_code[:64],
                                "sent_at": ref_now_iso,
                            }
                        )

                if did_send and do_sleep:
                    time.sleep(self.dispatch_delay_seconds)
        finally:
            counts = self.repository.recompute_campaign_delivery_counts(campaign_id)
            sent_n = counts["sent_count"]
            skipped_n = counts["skipped_count"]
            failed_n = counts["failed_count"]
            quota_skipped_n = counts["quota_skipped_count"]

            if quota_skipped_n > 0 or (sent_n > 0 and failed_n > 0):
                final_status = "PARTIAL"
            elif sent_n == 0 and failed_n > 0 and quota_skipped_n == 0:
                final_status = "FAILED"
            else:
                final_status = "SENT"

            updated = self.repository.update_email_campaign(
                campaign_id,
                {
                    "status": final_status,
                    "sent_count": sent_n,
                    "skipped_count": skipped_n,
                    "failed_count": failed_n,
                    "completed_at": _now_iso(ref_now)
                    if final_status in ("SENT", "FAILED")
                    else None,
                },
            )
        assert updated is not None
        return updated

    # ------------------------------------------------------------------
    # Onboarding Drip (Strictly Async Enrollment + Quiet Hours + Quota)
    # ------------------------------------------------------------------

    def on_new_user_registered(
        self,
        user: dict[str, Any],
        *,
        worker: Optional[NewsletterOnboardingWorker] = None,
    ) -> Optional[dict[str, Any]]:
        """Enroll a newly registered user in onboarding state (DB-only; NEVER sends SMTP synchronously)."""
        if not isinstance(user, dict) or not user.get("id"):
            return None
        uid = str(user["id"]).strip()
        if not uid:
            return None
        state = self.repository.enroll_user_onboarding(uid)
        if worker is not None and bool(getattr(worker, "_started", False)):
            worker.trigger_soon()
        return state

    def _ensure_onboarding_campaign_row(self, step_num: int) -> dict[str, Any]:
        spec = _ONBOARDING_STEPS[step_num]
        cid = spec["campaign_id"]
        existing = self.repository.get_email_campaign(cid)
        if existing is not None:
            return existing
        return self.repository.create_email_campaign(
            {
                "id": cid,
                "campaign_type": spec["campaign_type"],
                "status": "SENT",
                "subject_he": spec["subject_he"],
                "subject_en": spec["subject_en"],
                "preview_text_he": spec["preview_he"],
                "preview_text_en": spec["preview_en"],
                "intro_he": spec["intro_he"],
                "intro_en": spec["intro_en"],
                "utm_medium": spec["utm_medium"],
                "utm_campaign": spec["utm_campaign"],
                "target_topic": "onboarding",
            }
        )

    def evaluate_and_send_onboarding_drip(
        self,
        *,
        base_url: str = "https://bonusflights.co.il",
        now_dt: Optional[datetime] = None,
        ignore_quiet_hours: bool = False,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Evaluate active onboarding states and dispatch due Day-0 / Day-3 / Day-7 emails."""
        settings = self.repository.get_admin_settings()
        if not bool(settings.get("mailing_enabled", True)) or not bool(
            settings.get("mailing_onboarding_enabled", True)
        ):
            return {
                "status": "disabled",
                "sent": 0,
                "skipped_alerts": 0,
                "exited": 0,
                "stopped_quota": False,
            }

        ref_now = _utc_now() if now_dt is None else (
            now_dt.replace(tzinfo=UTC) if now_dt.tzinfo is None else now_dt.astimezone(UTC)
        )
        ref_now_iso = _now_iso(ref_now)

        if not ignore_quiet_hours:
            il_hour = ref_now.astimezone(ISRAEL_TZ).hour
            if not (8 <= il_hour < 20):
                return {
                    "status": "quiet_hours",
                    "israel_hour": il_hour,
                    "sent": 0,
                    "skipped_alerts": 0,
                    "exited": 0,
                    "stopped_quota": False,
                }

        if not self.share_email_service.is_configured(request_headers):
            return {
                "status": "unconfigured",
                "sent": 0,
                "skipped_alerts": 0,
                "exited": 0,
                "stopped_quota": False,
            }

        sent_total = 0
        skipped_alerts = 0
        exited_total = 0
        stopped_quota = False
        do_sleep = self._should_rate_limit_sleep(request_headers)

        active_rows = self.repository.list_active_onboarding_states()
        for row in active_rows:
            uid = str(row["user_id"])
            user = self.repository.get_user_by_id(uid)
            if (
                user is None
                or not user.get("email_verified")
                or not str(user.get("email") or "").strip()
            ):
                self.repository.update_user_onboarding_state(
                    uid, {"exited_at": ref_now_iso, "exit_reason": "opt_out"}
                )
                exited_total += 1
                continue

            prefs = user.get("notification_preferences") or {}
            if bool(prefs.get("onboarding_opt_out", False)):
                self.repository.update_user_onboarding_state(
                    uid, {"exited_at": ref_now_iso, "exit_reason": "opt_out"}
                )
                exited_total += 1
                continue

            enrolled_dt = _parse_iso_datetime(row.get("enrolled_at")) or ref_now
            elapsed = ref_now - enrolled_dt

            step_1_sent = row.get("step_1_sent_at")
            step_2_sent = row.get("step_2_sent_at")
            step_2_skipped = row.get("step_2_skipped_reason")
            step_3_sent = row.get("step_3_sent_at")

            due_step: Optional[int] = None
            if step_1_sent is None:
                due_step = 1
            elif step_2_sent is None and step_2_skipped is None:
                if elapsed >= timedelta(hours=72):
                    if self.repository.count_user_saved_alerts(uid) > 0:
                        self.repository.update_user_onboarding_state(
                            uid, {"step_2_skipped_reason": "has_active_alert"}
                        )
                        skipped_alerts += 1
                        step_2_skipped = "has_active_alert"
                    else:
                        due_step = 2

            if due_step is None and step_1_sent is not None and (
                step_2_sent is not None or step_2_skipped is not None
            ) and step_3_sent is None:
                if elapsed >= timedelta(hours=168):
                    due_step = 3

            if due_step is None:
                continue

            spec = _ONBOARDING_STEPS[due_step]
            camp_row = self._ensure_onboarding_campaign_row(due_step)
            camp_id = str(camp_row["id"])
            c_type = spec["campaign_type"]

            terminal_uids = self.repository.get_campaign_terminal_user_ids(camp_id)
            if uid in terminal_uids:
                # Sync onboarding state timestamp if delivery already existed
                patch: dict[str, Any] = {f"step_{due_step}_sent_at": ref_now_iso}
                if due_step == 3:
                    patch["exited_at"] = ref_now_iso
                    patch["exit_reason"] = "completed"
                self.repository.update_user_onboarding_state(uid, patch)
                continue

            locale = "en" if prefs.get("preferred_locale") == "en" else "he"
            recipient = str(user["email"]).strip().lower()
            first_name = str(user.get("display_name") or "").strip().split(" ")[0]

            did_send = False
            with self._dispatch_lock:
                quota = self.compute_daily_quota_summary(now_dt=ref_now)
                if quota["available_for_campaigns"] <= 0:
                    stopped_quota = True
                    break

                unsub_url = self._build_unsubscribe_url(base_url, uid)
                subj = spec["subject_en"] if locale == "en" else spec["subject_he"]
                prev_txt = spec["preview_en"] if locale == "en" else spec["preview_he"]
                intro_txt = spec["intro_en"] if locale == "en" else spec["intro_he"]
                payload_meta = {
                    "utm_medium": spec["utm_medium"],
                    "utm_campaign": spec["utm_campaign"],
                }
                plain_body, html_body = render_campaign_email(
                    campaign_type=c_type,
                    locale=locale,
                    subject=subj,
                    preview_text=prev_txt,
                    intro=intro_txt,
                    payload=payload_meta,
                    base_url=base_url,
                    unsubscribe_url=unsub_url,
                    recipient_first_name=first_name,
                )

                try:
                    send_res = self.share_email_service.send_raw_email(
                        recipients=[recipient],
                        subject=subj,
                        plain_body=plain_body,
                        html_body=html_body,
                        extra_headers={
                            "List-Unsubscribe": f"<{unsub_url}>",
                            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                        },
                        request_headers=request_headers,
                        outbox_meta={
                            "kind": "newsletter_onboarding",
                            "step": due_step,
                            "campaign_id": camp_id,
                            "campaign_type": c_type,
                            "user_id": uid,
                            "locale": locale,
                            "utm_medium": spec["utm_medium"],
                            "utm_campaign": spec["utm_campaign"],
                            "unsubscribe_url": unsub_url,
                        },
                    )
                    deliv_status = (
                        "TEST_OUTBOX"
                        if send_res.get("delivery_mode") == "test_outbox"
                        else "SENT"
                    )
                    self.repository.record_email_delivery(
                        {
                            "campaign_id": camp_id,
                            "user_id": uid,
                            "campaign_type": c_type,
                            "delivery_status": deliv_status,
                            "utm_medium": spec["utm_medium"],
                            "utm_campaign": spec["utm_campaign"],
                            "locale": locale,
                            "sent_at": ref_now_iso,
                        }
                    )
                    state_patch: dict[str, Any] = {f"step_{due_step}_sent_at": ref_now_iso}
                    if due_step == 3:
                        state_patch["exited_at"] = ref_now_iso
                        state_patch["exit_reason"] = "completed"
                        exited_total += 1
                    self.repository.update_user_onboarding_state(uid, state_patch)
                    counts = self.repository.recompute_campaign_delivery_counts(camp_id)
                    self.repository.update_email_campaign(
                        camp_id,
                        {
                            "sent_count": counts["sent_count"],
                            "skipped_count": counts["skipped_count"],
                            "failed_count": counts["failed_count"],
                        },
                    )
                    sent_total += 1
                    did_send = True
                except ShareEmailError as exc:
                    self.repository.record_email_delivery(
                        {
                            "campaign_id": camp_id,
                            "user_id": uid,
                            "campaign_type": c_type,
                            "delivery_status": "FAILED_SMTP",
                            "utm_medium": spec["utm_medium"],
                            "utm_campaign": spec["utm_campaign"],
                            "locale": locale,
                            "error_code": exc.error_code[:64],
                            "sent_at": ref_now_iso,
                        }
                    )

            if did_send and do_sleep:
                time.sleep(self.dispatch_delay_seconds)

        return {
            "status": "ok",
            "sent": sent_total,
            "skipped_alerts": skipped_alerts,
            "exited": exited_total,
            "stopped_quota": stopped_quota,
        }

    # ------------------------------------------------------------------
    # Tuesday Deal Sync Hook (Idempotent Draft + Optional Auto-Send)
    # ------------------------------------------------------------------

    def on_tuesday_deal_synced(
        self,
        deal: dict[str, Any],
        *,
        base_url: str = "https://bonusflights.co.il",
        request_headers: Optional[dict[str, str]] = None,
    ) -> Optional[dict[str, Any]]:
        """Create/update a Tuesday Deal draft on sync; auto-dispatch ONLY if explicitly enabled."""
        if not isinstance(deal, dict):
            return None
        deal_date = str(deal.get("deal_date") or "").strip()
        if not _ISO_DATE_RE.match(deal_date):
            deal_date = get_israel_clock_state()["israel_date"]
        utm_campaign = f"tuesday_deal_{deal_date}"
        existing = self.repository.find_latest_campaign_by_type_and_utm(
            "tuesday_deal", utm_campaign
        )
        # Never overwrite or re-send a campaign already sent, partial, or currently sending for this Tuesday
        if existing is not None and existing.get("status") in ("SENDING", "SENT", "PARTIAL"):
            return existing

        existing_draft_id = (
            str(existing["id"])
            if (existing is not None and existing.get("status") == "DRAFT")
            else None
        )
        draft_res = self.create_or_refresh_draft(
            campaign_type="tuesday_deal",
            base_url=base_url,
            as_of_date=date.fromisoformat(deal_date),
            existing_draft_id=existing_draft_id,
            deal_override=deal,
        )
        camp = draft_res["campaign"]

        settings = self.repository.get_admin_settings()
        if (
            bool(settings.get("mailing_enabled", True))
            and bool(settings.get("mailing_tuesday_auto_send", False))
            and self.share_email_service.is_configured(request_headers)
        ):
            try:
                disp = self.dispatch_campaign(
                    camp["id"],
                    base_url=base_url,
                    request_headers=request_headers,
                    async_dispatch=True,
                )
                return disp["campaign"]
            except NewsletterError:
                return camp
        return camp


class NewsletterOnboardingWorker:
    """Hourly background daemon thread evaluating automated onboarding drips."""

    def __init__(
        self,
        newsletter_service: NewsletterService,
        base_url: str = "https://bonusflights.co.il",
        *,
        interval_seconds: float = 3600.0,
    ) -> None:
        self.newsletter_service = newsletter_service
        self.base_url = base_url
        self.interval_seconds = max(1.0, float(interval_seconds))
        self._thread: Optional[threading.Thread] = None
        self._started = False
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wakeup_event = threading.Event()

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._stop_event.clear()
            self._wakeup_event.clear()
            self._started = True
            self._thread = threading.Thread(
                target=self._run_loop,
                name="bonusflights-newsletter-onboarding",
                daemon=True,
            )
            self._thread.start()

    def trigger_soon(self) -> None:
        if not self._started:
            return
        self._wakeup_event.set()

    def stop(self) -> None:
        with self._lock:
            if not self._started:
                return
            self._started = False
            self._stop_event.set()
            self._wakeup_event.set()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.newsletter_service.evaluate_and_send_onboarding_drip(
                    base_url=self.base_url
                )
            except Exception:
                pass
            self._wakeup_event.wait(timeout=self.interval_seconds)
            self._wakeup_event.clear()

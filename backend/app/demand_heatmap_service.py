"""First-party Demand & Competition Heatmap Service (Phase 3).

Aggregates four deduplicated first-party community signals over a rolling window
(`saved_alerts`, `saved_proposals`, `outbound_booking_click`, `search_executed`)
against live El Al Classic Award supply (`elal_bonus_availability`) to compute
privacy-safe demand tiers (`HOT`, `HIGH`, `MODERATE`, `QUIET`, `INSUFFICIENT_DATA`).

Privacy & Fairness Guarantees:
- Admin accounts (`AnalyticsService._resolve_admin_user_ids`) and `autoload`
  search events (`_NON_AUTOLOAD_UE_SQL`) are excluded.
- Every signal is deduplicated per actor (`u:<user_id>` or `v:<visitor_day_hash>`)
  so a single heavy user cannot distort heat tiers or bypass `k_min`.
- Cells below `min_unique_actors` (`k_min`, default 3) return
  `heat_tier = "INSUFFICIENT_DATA"`, `heat_score = 0`, `top_signals = []`.
- Public JSON outputs NEVER include raw counts (`unique_actors_count`, `n_alerts`,
  `n_searches`, etc.) or PII (`user_id`, `email`, `visitor_day_hash`).
- Synthetic smart-search presets (`BEST_YEAR_MAXIMIZER`, `WEEKEND_GETAWAY`) are
  explicitly excluded from `mode="holidays"`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
import json
import math
import re
import threading
import time
from typing import Any, Callable, Iterable, Optional

from backend.app.analytics_service import (
    AnalyticsService,
    _NON_AUTOLOAD_UE_SQL,
)
from backend.app.calendar_engine.moe_calendar_service import (
    HebrewCalendarRuleProjector,
    MoECalendarService,
)
from backend.app.config_manager.settings import resolve_demand_heatmap_config
from backend.app.providers.elal_rbd_client import METRO_IATA_EXPANSION
from backend.app.schemas import domain as _domain
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import DESTINATION_CATALOG

# Safe parallel import so Phase 3 stays completely decoupled from Phase 2's domain additions.
_SMART_SEARCH_PRESET_CODES: frozenset[str] = frozenset(
    str(code).strip().upper()
    for code in getattr(
        _domain,
        "SMART_SEARCH_PRESET_CODES",
        ("BEST_YEAR_MAXIMIZER", "WEEKEND_GETAWAY"),
    )
    if str(code).strip()
) | frozenset({"BEST_YEAR_MAXIMIZER", "WEEKEND_GETAWAY"})

_IGNORED_DESTINATIONS: frozenset[str] = frozenset({"ANYWHERE", "ALL", "*", ""})
_IGNORED_HOLIDAY_CODES: frozenset[str] = _SMART_SEARCH_PRESET_CODES | frozenset(
    {"", "NONE", "NULL", "SPECIFIC_DATES", "UNSPECIFIED", "ALL"}
)
_HOLIDAY_CODE_ALIASES: dict[str, str] = {
    "YOM_KIPPUR_SUKKOT": "YOM_KIPPUR_SUKKOT_BRIDGE",
}

_ISO_MONTH_RE = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_WEIGHT_ALERTS: float = 5.0
_WEIGHT_FAVORITES: float = 3.0
_WEIGHT_CLICKS: float = 2.0
_WEIGHT_SEARCHES: float = 1.0

_SCORE_CALIBRATION_FLOOR: float = 20.0
_P80_MIN_QUALIFYING_CELLS: int = 5
_P80_MIN_COMPETITION_RAW: float = 12.0
_MAX_CACHE_ENTRIES: int = 16
_MAX_ALERT_MONTH_EXPANSION: int = 7

_TIER_RANK: dict[str, int] = {
    "HOT": 4,
    "HIGH": 3,
    "MODERATE": 2,
    "QUIET": 1,
    "INSUFFICIENT_DATA": 0,
}

# Note: Month 6 uses "יונ׳" (never the full word) to stay compliant with repo copy invariants.
_HE_MONTH_SHORT: dict[int, str] = {
    1: "ינו׳",
    2: "פבר׳",
    3: "מרץ",
    4: "אפר׳",
    5: "מאי",
    6: "יונ׳",
    7: "יול׳",
    8: "אוג׳",
    9: "ספט׳",
    10: "אוק׳",
    11: "נוב׳",
    12: "דצמ׳",
}
_EN_MONTH_SHORT: dict[int, str] = {
    1: "Jan",
    2: "Feb",
    3: "Mar",
    4: "Apr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Aug",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dec",
}

_CANONICAL_HEATMAP_HOLIDAYS: tuple[tuple[str, str, str], ...] = (
    ("PESACH", "פסח", "Passover"),
    ("SHAVUOT", "שבועות", "Shavuot"),
    ("ROSH_HASHANAH", "ראש השנה", "Rosh Hashanah"),
    ("SUKKOT", "סוכות", "Sukkot"),
    ("HANUKKAH", "חנוכה", "Hanukkah"),
    ("PURIM", "פורים", "Purim"),
    ("YOM_HAATZMAUT", "יום העצמאות", "Independence Day"),
    ("SUMMER_JULY", "יולי", "July"),
    ("SUMMER_AUGUST", "אוגוסט", "August"),
    ("YOM_KIPPUR_SUKKOT_BRIDGE", "גשר כיפור–סוכות", "Yom Kippur–Sukkot Bridge"),
)
_CANONICAL_HOLIDAY_LABELS: dict[str, tuple[str, str]] = {
    code: (he, en) for code, he, en in _CANONICAL_HEATMAP_HOLIDAYS
}

# Static popular El Al destinations used to keep Cold Start matrix populated without leaking < k_min searches.
_DEFAULT_COLD_START_DESTINATIONS: tuple[str, ...] = (
    "FCO",
    "ATH",
    "CDG",
    "LHR",
    "BKK",
    "BUD",
    "VIE",
    "PRG",
    "AMS",
    "BCN",
    "MAD",
    "JFK",
    "MXP",
    "LCA",
    "OTP",
)


@dataclass
class _RawCellSignals:
    """Internal per-cell signal accumulator (never serialized to public JSON)."""

    alerts_actors: set[str] = field(default_factory=set)
    favorites_actors: set[str] = field(default_factory=set)
    clicks_actors: set[str] = field(default_factory=set)
    searches_actors: set[str] = field(default_factory=set)
    total_searches: int = 0
    zero_bonus_searches: int = 0

    def unique_actors_count(self) -> int:
        return len(
            self.alerts_actors
            | self.favorites_actors
            | self.clicks_actors
            | self.searches_actors
        )

    def zero_bonus_rate(self) -> float:
        if self.total_searches <= 0:
            return 0.0
        return max(0.0, min(1.0, self.zero_bonus_searches / float(self.total_searches)))


@dataclass
class _HeatmapSnapshot:
    """Immutable computed snapshot stored in the bounded TTL cache."""

    anchor_date: date
    window_days: int
    min_unique_actors: int
    month_columns: list[dict[str, str]]
    holiday_columns: list[dict[str, str]]
    # Mapping (dest_iata, bucket_key) -> sanitized public cell dict
    month_cells: dict[tuple[str, str], dict[str, Any]]
    holiday_cells: dict[tuple[str, str], dict[str, Any]]
    # Destinations that have >=1 qualifying cell or live seats in each mode
    month_active_dests: set[str]
    holiday_active_dests: set[str]
    month_has_sufficient_data: bool
    holiday_has_sufficient_data: bool
    # Availability dates per (dest_iata, YYYY-MM)
    avail_days_by_dest_month: dict[tuple[str, str], int]
    avail_days_by_dest_holiday: dict[tuple[str, str], int]
    # Holiday date ranges by code
    holiday_spans: dict[str, tuple[str, str]]


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _coerce_date(raw: Optional[date | datetime | str]) -> date:
    if raw is None:
        return date.today()
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    if "T" in s:
        s = s.split("T", 1)[0]
    return date.fromisoformat(s[:10])


def _parse_optional_date(raw: Any) -> Optional[date]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    if not s:
        return None
    if "T" in s:
        s = s.split("T", 1)[0]
    if not _ISO_DATE_RE.match(s[:10]):
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _normalize_month(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip()
    if len(s) >= 7:
        cand = s[:7]
        if _ISO_MONTH_RE.match(cand):
            return cand
    return None


def _month_labels(ym: str) -> tuple[str, str]:
    try:
        year_s, month_s = ym.split("-")
        m_int = int(month_s)
        y_int = int(year_s)
        return (
            f"{_HE_MONTH_SHORT.get(m_int, month_s)} {y_int}",
            f"{_EN_MONTH_SHORT.get(m_int, month_s)} {y_int}",
        )
    except (ValueError, TypeError):
        return (ym, ym)


def _upcoming_months(anchor_date: date, count: int = 12) -> list[dict[str, str]]:
    cols: list[dict[str, str]] = []
    year = anchor_date.year
    month = anchor_date.month
    for _ in range(max(1, count)):
        ym = f"{year:04d}-{month:02d}"
        label_he, label_en = _month_labels(ym)
        cols.append({"key": ym, "label_he": label_he, "label_en": label_en})
        month += 1
        if month > 12:
            month = 1
            year += 1
    return cols


def _expand_month_range(
    start_raw: Any,
    end_raw: Any,
    *,
    max_months: int = _MAX_ALERT_MONTH_EXPANSION,
) -> list[str]:
    s_d = _parse_optional_date(start_raw)
    e_d = _parse_optional_date(end_raw)
    if s_d is None and e_d is None:
        return []
    if s_d is None:
        s_d = e_d
    if e_d is None:
        e_d = s_d
    assert s_d is not None and e_d is not None
    if e_d < s_d:
        s_d, e_d = e_d, s_d

    months: list[str] = []
    y, m = s_d.year, s_d.month
    end_ym = (e_d.year, e_d.month)
    while (y, m) <= end_ym and len(months) < max_months:
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months


def _normalize_holiday_code(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    code = str(raw).strip().upper()
    if not code or code in _IGNORED_HOLIDAY_CODES:
        return None
    code = _HOLIDAY_CODE_ALIASES.get(code, code)
    if code in _IGNORED_HOLIDAY_CODES:
        return None
    return code


def _expand_destination_codes(raw_codes: Iterable[Any]) -> list[str]:
    """Expand metro/airport codes into deduplicated canonical 3-letter airport IATAs."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_codes:
        if raw is None:
            continue
        code = str(raw).strip().upper()
        if not code or code in _IGNORED_DESTINATIONS:
            continue
        expanded = METRO_IATA_EXPANSION.get(code)
        candidates = expanded if expanded is not None else [code]
        for cand in candidates:
            c_up = str(cand or "").strip().upper()
            if not c_up or c_up in _IGNORED_DESTINATIONS:
                continue
            if c_up in DESTINATION_CATALOG or (len(c_up) == 3 and c_up.isalpha()):
                if c_up not in seen:
                    seen.add(c_up)
                    out.append(c_up)
    return out


def _parse_json_str_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if x is not None and str(x).strip()]
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            parsed = json.loads(s)
        except (ValueError, TypeError):
            return []
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if x is not None and str(x).strip()]
    return []


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return {}
        try:
            parsed = json.loads(s)
        except (ValueError, TypeError):
            return {}
        if isinstance(parsed, dict):
            return parsed
    return {}


def _city_labels(iata: str) -> tuple[str, str]:
    meta = DESTINATION_CATALOG.get(iata, {})
    return (
        str(meta.get("city_he") or iata),
        str(meta.get("city_en") or iata),
    )


def _available_days_bucket(avail_days: int) -> str:
    if avail_days <= 0:
        return "NONE"
    if avail_days <= 4:
        return "FEW"
    return "MANY"


def _compute_scarcity_multiplier(avail_days: int, zero_bonus_rate: float) -> float:
    supply_scarcity = 0.30 if avail_days <= 0 else (0.15 if avail_days <= 4 else 0.0)
    zbr = max(0.0, min(1.0, float(zero_bonus_rate)))
    return round(min(1.5, 1.0 + supply_scarcity + 0.20 * zbr), 3)


def _compute_top_signals(sig: _RawCellSignals) -> list[str]:
    contributions: list[tuple[str, float, int]] = []
    if sig.alerts_actors:
        contributions.append(("alerts", _WEIGHT_ALERTS * len(sig.alerts_actors), 4))
    if sig.favorites_actors:
        contributions.append(("favorites", _WEIGHT_FAVORITES * len(sig.favorites_actors), 3))
    if sig.clicks_actors:
        contributions.append(("booking_clicks", _WEIGHT_CLICKS * len(sig.clicks_actors), 2))
    if sig.searches_actors:
        contributions.append(("searches", _WEIGHT_SEARCHES * len(sig.searches_actors), 1))
    contributions.sort(key=lambda item: (-item[1], -item[2]))
    return [name for name, _, _ in contributions[:3]]


def _make_empty_public_cell(avail_days: int) -> dict[str, Any]:
    return {
        "heat_tier": "INSUFFICIENT_DATA",
        "heat_score": 0,
        "has_live_seats": avail_days > 0,
        "available_days_bucket": _available_days_bucket(avail_days),
        "top_signals": [],
    }


def _score_and_classify_cells(
    raw_signals: dict[tuple[str, str], _RawCellSignals],
    avail_days_map: dict[tuple[str, str], int],
    *,
    min_unique_actors: int,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Compute privacy-thresholded competition scores and tiers for a mode's cell space."""
    all_keys = set(raw_signals.keys()) | set(avail_days_map.keys())
    qualifying_raw: dict[tuple[str, str], float] = {}
    qualifying_signals: dict[tuple[str, str], _RawCellSignals] = {}

    for key in all_keys:
        sig = raw_signals.get(key)
        if sig is None:
            continue
        if sig.unique_actors_count() < min_unique_actors:
            continue
        avail_days = int(avail_days_map.get(key, 0))
        weighted_demand = (
            _WEIGHT_ALERTS * len(sig.alerts_actors)
            + _WEIGHT_FAVORITES * len(sig.favorites_actors)
            + _WEIGHT_CLICKS * len(sig.clicks_actors)
            + _WEIGHT_SEARCHES * len(sig.searches_actors)
        )
        scarcity = _compute_scarcity_multiplier(avail_days, sig.zero_bonus_rate())
        comp_raw = weighted_demand * scarcity
        qualifying_raw[key] = comp_raw
        qualifying_signals[key] = sig

    max_raw = max(qualifying_raw.values()) if qualifying_raw else 0.0
    denom = max(max_raw, _SCORE_CALIBRATION_FLOOR)

    p80_threshold: Optional[float] = None
    if len(qualifying_raw) >= _P80_MIN_QUALIFYING_CELLS:
        sorted_raws = sorted(qualifying_raw.values())
        idx_80 = min(len(sorted_raws) - 1, int(math.floor(0.80 * len(sorted_raws))))
        p80_threshold = sorted_raws[idx_80]

    public_cells: dict[tuple[str, str], dict[str, Any]] = {}
    for key in all_keys:
        avail_days = int(avail_days_map.get(key, 0))
        comp_raw = qualifying_raw.get(key)
        if comp_raw is None:
            public_cells[key] = _make_empty_public_cell(avail_days)
            continue

        heat_score = max(1, min(100, int(round(100.0 * comp_raw / denom))))
        is_hot_by_p80 = (
            p80_threshold is not None
            and comp_raw >= p80_threshold
            and comp_raw >= _P80_MIN_COMPETITION_RAW
        )
        if heat_score >= 75 or is_hot_by_p80:
            heat_tier = "HOT"
        elif heat_score >= 50:
            heat_tier = "HIGH"
        elif heat_score >= 25:
            heat_tier = "MODERATE"
        else:
            heat_tier = "QUIET"

        public_cells[key] = {
            "heat_tier": heat_tier,
            "heat_score": heat_score,
            "has_live_seats": avail_days > 0,
            "available_days_bucket": _available_days_bucket(avail_days),
            "top_signals": _compute_top_signals(qualifying_signals[key]),
        }

    return public_cells


class DemandHeatmapService:
    """Computes and caches privacy-preserving demand & competition heatmaps."""

    def __init__(
        self,
        repository: SQLiteRepository,
        calendar_service: Optional[MoECalendarService] = None,
        *,
        clock_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self.repository = repository
        self.calendar_service = calendar_service
        self._clock_fn: Callable[[], float] = clock_fn or time.monotonic
        self._lock = threading.RLock()
        self._cache: dict[tuple[int, int, str], tuple[float, _HeatmapSnapshot]] = {}
        self._cache_version: int = 0

    def invalidate_cache(self) -> None:
        """Clear all cached heatmap snapshots and bump version to prevent stale write-backs."""
        with self._lock:
            self._cache_version += 1
            self._cache.clear()

    def _resolve_upcoming_holiday_columns(
        self, anchor_date: date
    ) -> tuple[list[dict[str, str]], dict[str, tuple[str, str]]]:
        """Resolve upcoming real Israeli holidays chronologically (excluding synthetic presets)."""
        by_code: dict[str, dict[str, Any]] = {}

        if self.calendar_service is not None:
            try:
                upcoming = self.calendar_service.get_upcoming_holidays_for_rolling_year(
                    as_of_date=anchor_date
                )
                for item in upcoming:
                    code = _normalize_holiday_code(item.get("holiday_code"))
                    if code is None or code not in _CANONICAL_HOLIDAY_LABELS:
                        continue
                    s_iso = str(item.get("start_date") or "")[:10]
                    e_iso = str(item.get("end_date") or "")[:10]
                    if not (_ISO_DATE_RE.match(s_iso) and _ISO_DATE_RE.match(e_iso)):
                        continue
                    by_code[code] = {
                        "code": code,
                        "start_date": s_iso,
                        "end_date": e_iso,
                        "target_year": int(item.get("target_year") or int(s_iso[:4])),
                    }
            except Exception:
                by_code = {}

        # Fallback / fill any missing canonical holidays purely via HebrewCalendarRuleProjector
        if len(by_code) < len(_CANONICAL_HEATMAP_HOLIDAYS):
            y1 = anchor_date.year if anchor_date.month >= 9 else anchor_date.year - 1
            projected_docs = [
                HebrewCalendarRuleProjector.project_school_year_calendar_doc(
                    f"{y1 + i}-{y1 + i + 1}"
                )
                for i in range(3)
            ]
            for canon_code, _, _ in _CANONICAL_HEATMAP_HOLIDAYS:
                if canon_code in by_code:
                    continue
                src_code = (
                    "YOM_KIPPUR_SUKKOT"
                    if canon_code in ("YOM_KIPPUR_SUKKOT_BRIDGE", "SUKKOT")
                    else canon_code
                )
                for doc in projected_docs:
                    periods = doc.get("periods") or []
                    match = next(
                        (
                            p
                            for p in periods
                            if str(p.get("holiday_code") or "").strip().upper() == src_code
                        ),
                        None,
                    )
                    if match is None:
                        continue
                    s_d = _parse_optional_date(match.get("start_date"))
                    e_d = _parse_optional_date(match.get("end_date"))
                    if s_d is None or e_d is None:
                        continue
                    if canon_code == "SUKKOT" and src_code == "YOM_KIPPUR_SUKKOT":
                        s_d = min(e_d, s_d + timedelta(days=5))
                    if e_d >= anchor_date:
                        by_code[canon_code] = {
                            "code": canon_code,
                            "start_date": s_d.isoformat(),
                            "end_date": e_d.isoformat(),
                            "target_year": s_d.year,
                        }
                        break

        entries = list(by_code.values())
        entries.sort(
            key=lambda item: (
                str(item["start_date"]),
                str(item["end_date"]),
                str(item["code"]),
            )
        )

        columns: list[dict[str, str]] = []
        spans: dict[str, tuple[str, str]] = {}
        for item in entries:
            code = str(item["code"])
            if code in _SMART_SEARCH_PRESET_CODES:
                continue
            name_he, name_en = _CANONICAL_HOLIDAY_LABELS.get(code, (code, code))
            yr = int(item["target_year"])
            s_iso = str(item["start_date"])
            e_iso = str(item["end_date"])
            columns.append(
                {
                    "key": code,
                    "label_he": f"{name_he} {yr}",
                    "label_en": f"{name_en} {yr}",
                    "start_date": s_iso,
                    "end_date": e_iso,
                }
            )
            spans[code] = (s_iso, e_iso)

        return columns, spans

    def _build_snapshot(
        self,
        *,
        anchor_date: date,
        window_days: int,
        min_unique_actors: int,
    ) -> _HeatmapSnapshot:
        anchor_iso = anchor_date.isoformat()
        cutoff_iso = (anchor_date - timedelta(days=window_days)).isoformat()
        now_utc_iso = _utc_now_iso()

        month_columns = _upcoming_months(anchor_date, count=12)
        holiday_columns, holiday_spans = self._resolve_upcoming_holiday_columns(anchor_date)

        month_signals: dict[tuple[str, str], _RawCellSignals] = {}
        holiday_signals: dict[tuple[str, str], _RawCellSignals] = {}

        def _get_month_sig(dest: str, ym: str) -> _RawCellSignals:
            key = (dest, ym)
            sig = month_signals.get(key)
            if sig is None:
                sig = _RawCellSignals()
                month_signals[key] = sig
            return sig

        def _get_holiday_sig(dest: str, hol: str) -> _RawCellSignals:
            key = (dest, hol)
            sig = holiday_signals.get(key)
            if sig is None:
                sig = _RawCellSignals()
                holiday_signals[key] = sig
            return sig

        avail_dates_by_dest_month: dict[tuple[str, str], set[str]] = {}
        avail_dates_by_dest: dict[str, set[str]] = {}

        with self.repository.connection() as conn:
            admin_ids = AnalyticsService._resolve_admin_user_ids(conn)
            admin_id_set = set(admin_ids)
            adm_sql_ue, adm_params = AnalyticsService._build_admin_exclusion_sql(
                admin_ids, table_alias="ue"
            )

            # 1. Signal: saved_alerts (weight 5.0) — ACTIVE / TRIGGERED
            alert_rows = conn.execute(
                """
                SELECT user_id, destination_iatas_json, expanded_airport_iatas_json,
                       holiday_code, window_start_date, window_end_date
                FROM saved_alerts
                WHERE status IN ('ACTIVE', 'TRIGGERED')
                """
            ).fetchall()
            for row in alert_rows:
                uid = str(row["user_id"] or "").strip()
                if not uid or uid in admin_id_set:
                    continue
                actor_key = f"u:{uid}"
                raw_dests = _parse_json_str_list(row["expanded_airport_iatas_json"])
                if not raw_dests:
                    raw_dests = _parse_json_str_list(row["destination_iatas_json"])
                dests = _expand_destination_codes(raw_dests)
                if not dests:
                    continue

                months = _expand_month_range(
                    row["window_start_date"],
                    row["window_end_date"],
                    max_months=_MAX_ALERT_MONTH_EXPANSION,
                )
                hol = _normalize_holiday_code(row["holiday_code"])

                for dest in dests:
                    for ym in months:
                        _get_month_sig(dest, ym).alerts_actors.add(actor_key)
                    if hol is not None:
                        _get_holiday_sig(dest, hol).alerts_actors.add(actor_key)

            # 2. Signal: saved_proposals (weight 3.0) — active non-archived favorites
            proposal_rows = conn.execute(
                """
                SELECT user_id, destination_iata, departure_date, return_date,
                       holiday_code, created_at
                FROM saved_proposals
                WHERE is_archived = 0
                  AND (
                      substr(created_at, 1, 10) >= :cutoff_date
                      OR COALESCE(departure_date, return_date, '') >= :anchor_date
                  )
                """,
                {"cutoff_date": cutoff_iso, "anchor_date": anchor_iso},
            ).fetchall()
            for row in proposal_rows:
                uid = str(row["user_id"] or "").strip()
                if not uid or uid in admin_id_set:
                    continue
                actor_key = f"u:{uid}"
                dests = _expand_destination_codes([row["destination_iata"]])
                if not dests:
                    continue

                ym = _normalize_month(row["departure_date"]) or _normalize_month(
                    row["return_date"]
                )
                hol = _normalize_holiday_code(row["holiday_code"])

                for dest in dests:
                    if ym is not None:
                        _get_month_sig(dest, ym).favorites_actors.add(actor_key)
                    if hol is not None:
                        _get_holiday_sig(dest, hol).favorites_actors.add(actor_key)

            # 3 & 4. Signals: outbound_booking_click (weight 2.0) & search_executed (weight 1.0)
            ue_params: dict[str, Any] = {"cutoff_date": cutoff_iso, **adm_params}
            ue_rows = conn.execute(
                f"""
                SELECT ue.event_type, ue.user_id, ue.visitor_day_hash,
                       ue.destination_iata, ue.destinations_json,
                       ue.travel_month, ue.holiday_code,
                       ue.is_zero_result, ue.is_zero_bonus_seats,
                       ue.metadata_json
                FROM usage_events ue
                WHERE ue.event_type IN ('search_executed', 'outbound_booking_click')
                  AND ue.event_date >= :cutoff_date
                  AND {_NON_AUTOLOAD_UE_SQL}
                  {adm_sql_ue}
                """,
                ue_params,
            ).fetchall()
            for row in ue_rows:
                uid = str(row["user_id"] or "").strip()
                if uid and uid in admin_id_set:
                    continue
                vdh = str(row["visitor_day_hash"] or "").strip()
                actor_key = f"u:{uid}" if uid else (f"v:{vdh}" if vdh else "")
                if not actor_key:
                    continue

                raw_dests = _parse_json_str_list(row["destinations_json"])
                if not raw_dests and row["destination_iata"]:
                    raw_dests = [str(row["destination_iata"])]
                dests = _expand_destination_codes(raw_dests)
                if not dests:
                    continue

                meta = _parse_json_dict(row["metadata_json"])
                months: list[str] = []
                raw_flex_months = meta.get("flex_window_months")
                if isinstance(raw_flex_months, list) and raw_flex_months:
                    seen_m: set[str] = set()
                    for item_m in raw_flex_months:
                        norm_m = _normalize_month(item_m)
                        if norm_m is not None and norm_m not in seen_m:
                            seen_m.add(norm_m)
                            months.append(norm_m)
                if not months:
                    single_m = _normalize_month(row["travel_month"])
                    if single_m is not None:
                        months.append(single_m)

                hol = _normalize_holiday_code(row["holiday_code"])
                ev_type = str(row["event_type"])

                if ev_type == "outbound_booking_click":
                    for dest in dests:
                        for ym in months:
                            _get_month_sig(dest, ym).clicks_actors.add(actor_key)
                        if hol is not None:
                            _get_holiday_sig(dest, hol).clicks_actors.add(actor_key)
                else:
                    is_zero = bool(row["is_zero_bonus_seats"]) or bool(
                        row["is_zero_result"]
                    )
                    for dest in dests:
                        for ym in months:
                            sig = _get_month_sig(dest, ym)
                            sig.searches_actors.add(actor_key)
                            sig.total_searches += 1
                            if is_zero:
                                sig.zero_bonus_searches += 1
                        if hol is not None:
                            sig_h = _get_holiday_sig(dest, hol)
                            sig_h.searches_actors.add(actor_key)
                            sig_h.total_searches += 1
                            if is_zero:
                                sig_h.zero_bonus_searches += 1

            # 5. Live supply from elal_bonus_availability (preferring #live rows when present)
            has_live_row = conn.execute(
                """
                SELECT 1
                FROM elal_bonus_availability
                WHERE flight_date >= :anchor_date
                  AND expires_at > :now_iso
                  AND source_url LIKE '%#live%'
                LIMIT 1
                """,
                {"anchor_date": anchor_iso, "now_iso": now_utc_iso},
            ).fetchone()
            live_only_clause = (
                "AND source_url LIKE '%#live%'" if has_live_row is not None else ""
            )

            supply_rows = conn.execute(
                f"""
                SELECT origin_iata, destination_iata, direction, flight_date
                FROM elal_bonus_availability
                WHERE flight_date >= :anchor_date
                  AND expires_at > :now_iso
                  AND (
                      economy_award_seats > 0
                      OR premium_award_seats > 0
                      OR business_award_seats > 0
                  )
                  {live_only_clause}
                """,
                {"anchor_date": anchor_iso, "now_iso": now_utc_iso},
            ).fetchall()
            for row in supply_rows:
                direction = str(row["direction"] or "OUTBOUND").strip().upper()
                raw_airport = (
                    row["origin_iata"]
                    if direction == "INBOUND"
                    else row["destination_iata"]
                )
                dests = _expand_destination_codes([raw_airport])
                if not dests:
                    continue
                f_date = str(row["flight_date"] or "")[:10]
                if not _ISO_DATE_RE.match(f_date):
                    continue
                f_ym = f_date[:7]
                for dest in dests:
                    avail_dates_by_dest_month.setdefault((dest, f_ym), set()).add(f_date)
                    avail_dates_by_dest.setdefault(dest, set()).add(f_date)

        avail_days_by_dest_month: dict[tuple[str, str], int] = {
            k: len(v) for k, v in avail_dates_by_dest_month.items()
        }

        avail_days_by_dest_holiday: dict[tuple[str, str], int] = {}
        for dest, dates_set in avail_dates_by_dest.items():
            for hol_code, (h_start, h_end) in holiday_spans.items():
                cnt = sum(1 for d_iso in dates_set if h_start <= d_iso <= h_end)
                if cnt > 0:
                    avail_days_by_dest_holiday[(dest, hol_code)] = cnt

        month_cells = _score_and_classify_cells(
            month_signals,
            avail_days_by_dest_month,
            min_unique_actors=min_unique_actors,
        )
        holiday_cells = _score_and_classify_cells(
            holiday_signals,
            avail_days_by_dest_holiday,
            min_unique_actors=min_unique_actors,
        )

        month_col_keys = {c["key"] for c in month_columns}
        holiday_col_keys = {c["key"] for c in holiday_columns}

        month_active_dests: set[str] = set()
        month_has_sufficient = False
        for (dest, ym), cell in month_cells.items():
            if ym not in month_col_keys:
                continue
            if cell["heat_tier"] != "INSUFFICIENT_DATA":
                month_has_sufficient = True
                month_active_dests.add(dest)
            elif cell["has_live_seats"]:
                month_active_dests.add(dest)

        holiday_active_dests: set[str] = set()
        holiday_has_sufficient = False
        for (dest, hol), cell in holiday_cells.items():
            if hol not in holiday_col_keys:
                continue
            if cell["heat_tier"] != "INSUFFICIENT_DATA":
                holiday_has_sufficient = True
                holiday_active_dests.add(dest)
            elif cell["has_live_seats"]:
                holiday_active_dests.add(dest)

        return _HeatmapSnapshot(
            anchor_date=anchor_date,
            window_days=window_days,
            min_unique_actors=min_unique_actors,
            month_columns=month_columns,
            holiday_columns=holiday_columns,
            month_cells=month_cells,
            holiday_cells=holiday_cells,
            month_active_dests=month_active_dests,
            holiday_active_dests=holiday_active_dests,
            month_has_sufficient_data=month_has_sufficient,
            holiday_has_sufficient_data=holiday_has_sufficient,
            avail_days_by_dest_month=avail_days_by_dest_month,
            avail_days_by_dest_holiday=avail_days_by_dest_holiday,
            holiday_spans=holiday_spans,
        )

    def _get_or_build_snapshot(
        self,
        *,
        cfg: dict[str, Any],
        as_of_date: Optional[date] = None,
    ) -> _HeatmapSnapshot:
        anchor_date = _coerce_date(as_of_date)
        window_days = int(cfg["window_days"])
        min_unique_actors = int(cfg["min_unique_actors"])
        cache_ttl_sec = int(cfg["cache_ttl_sec"])
        cache_key = (window_days, min_unique_actors, anchor_date.isoformat())

        now_mono = float(self._clock_fn())
        build_version: int = 0
        if cache_ttl_sec > 0:
            with self._lock:
                cached = self._cache.get(cache_key)
                if cached is not None:
                    cached_at, snap = cached
                    if (now_mono - cached_at) < cache_ttl_sec:
                        return snap
                build_version = self._cache_version

        snap = self._build_snapshot(
            anchor_date=anchor_date,
            window_days=window_days,
            min_unique_actors=min_unique_actors,
        )

        if cache_ttl_sec > 0:
            with self._lock:
                if self._cache_version == build_version:
                    # Evict expired entries and bound cache size
                    expired_keys = [
                        k
                        for k, (ts, _) in self._cache.items()
                        if (now_mono - ts) >= cache_ttl_sec
                    ]
                    for k in expired_keys:
                        self._cache.pop(k, None)
                    while len(self._cache) >= _MAX_CACHE_ENTRIES:
                        oldest_key = min(
                            self._cache.items(), key=lambda kv: kv[1][0]
                        )[0]
                        self._cache.pop(oldest_key, None)
                    self._cache[cache_key] = (now_mono, snap)

        return snap

    def get_public_heatmap(
        self,
        mode: str = "months",
        only_available: bool = False,
        as_of_date: Optional[date] = None,
    ) -> dict[str, Any]:
        """Return the privacy-safe public demand heatmap matrix (`months` or `holidays`)."""
        norm_mode = str(mode or "months").strip().lower()
        if norm_mode not in ("months", "holidays"):
            raise ValueError(
                f"Invalid heatmap mode: {mode!r}. Allowed: 'months', 'holidays'."
            )

        cfg = resolve_demand_heatmap_config()
        only_avail_flag = bool(only_available)
        window_days = int(cfg["window_days"])
        if not cfg["enabled"]:
            return {
                "enabled": False,
                "mode": norm_mode,
                "only_available": only_avail_flag,
                "window_days": window_days,
                "has_sufficient_data": False,
                "columns": [],
                "rows": [],
            }

        snap = self._get_or_build_snapshot(cfg=cfg, as_of_date=as_of_date)
        if norm_mode == "months":
            columns = [dict(c) for c in snap.month_columns]
            cells_map = snap.month_cells
            avail_map = snap.avail_days_by_dest_month
            active_dests = set(snap.month_active_dests)
            has_sufficient = snap.month_has_sufficient_data
        else:
            columns = [dict(c) for c in snap.holiday_columns]
            cells_map = snap.holiday_cells
            avail_map = snap.avail_days_by_dest_holiday
            active_dests = set(snap.holiday_active_dests)
            has_sufficient = snap.holiday_has_sufficient_data

        dest_set = set(active_dests)
        if not only_avail_flag and len(dest_set) < 12:
            for default_dest in _DEFAULT_COLD_START_DESTINATIONS:
                if default_dest in DESTINATION_CATALOG:
                    dest_set.add(default_dest)

        col_keys = [c["key"] for c in columns]
        rows_with_sort: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []

        for dest in dest_set:
            row_cells: dict[str, dict[str, Any]] = {}
            max_score = 0
            qualifying_cnt = 0
            avail_cnt = 0
            for col_key in col_keys:
                cell = cells_map.get((dest, col_key))
                if cell is None:
                    cell = _make_empty_public_cell(
                        int(avail_map.get((dest, col_key), 0))
                    )
                else:
                    cell = {
                        "heat_tier": str(cell["heat_tier"]),
                        "heat_score": int(cell["heat_score"]),
                        "has_live_seats": bool(cell["has_live_seats"]),
                        "available_days_bucket": str(cell["available_days_bucket"]),
                        "top_signals": list(cell["top_signals"]),
                    }

                if only_avail_flag and not cell["has_live_seats"]:
                    continue

                row_cells[col_key] = cell
                if cell["heat_score"] > max_score:
                    max_score = cell["heat_score"]
                if cell["heat_tier"] != "INSUFFICIENT_DATA":
                    qualifying_cnt += 1
                if cell["has_live_seats"]:
                    avail_cnt += 1

            if only_avail_flag and not row_cells:
                continue

            city_he, city_en = _city_labels(dest)
            sort_key = (-max_score, -qualifying_cnt, -avail_cnt, dest)
            rows_with_sort.append(
                (
                    sort_key,
                    {
                        "destination_iata": dest,
                        "city_he": city_he,
                        "city_en": city_en,
                        "cells": row_cells,
                    },
                )
            )

        rows_with_sort.sort(key=lambda item: item[0])

        return {
            "enabled": True,
            "mode": norm_mode,
            "only_available": only_avail_flag,
            "window_days": window_days,
            "has_sufficient_data": has_sufficient,
            "columns": columns,
            "rows": [row for _, row in rows_with_sort],
        }

    def lookup_cell_heat(
        self,
        destination_iata: str,
        travel_month: Optional[str],
        holiday_code: Optional[str] = None,
        as_of_date: Optional[date] = None,
    ) -> Optional[dict[str, Any]]:
        """O(1) cached heat lookup for a proposal card. Returns dict only for `HOT`/`HIGH`."""
        cfg = resolve_demand_heatmap_config()
        if not cfg["enabled"]:
            return None

        dests = _expand_destination_codes([destination_iata])
        if not dests:
            return None

        norm_month = _normalize_month(travel_month)
        norm_holiday = _normalize_holiday_code(holiday_code)
        if norm_month is None and norm_holiday is None:
            return None

        snap = self._get_or_build_snapshot(cfg=cfg, as_of_date=as_of_date)

        best_tier: Optional[str] = None
        best_rank = 0
        best_score = -1
        best_from_holiday = False

        for dest in dests:
            if norm_holiday is not None:
                h_cell = snap.holiday_cells.get((dest, norm_holiday))
                if h_cell is not None:
                    h_tier = str(h_cell["heat_tier"])
                    h_rank = _TIER_RANK.get(h_tier, 0)
                    h_score = int(h_cell["heat_score"])
                    if (h_rank, h_score, 1) > (
                        best_rank,
                        best_score,
                        1 if best_from_holiday else 0,
                    ):
                        best_tier = h_tier
                        best_rank = h_rank
                        best_score = h_score
                        best_from_holiday = True

            if norm_month is not None:
                m_cell = snap.month_cells.get((dest, norm_month))
                if m_cell is not None:
                    m_tier = str(m_cell["heat_tier"])
                    m_rank = _TIER_RANK.get(m_tier, 0)
                    m_score = int(m_cell["heat_score"])
                    if (m_rank, m_score, 0) > (
                        best_rank,
                        best_score,
                        1 if best_from_holiday else 0,
                    ):
                        best_tier = m_tier
                        best_rank = m_rank
                        best_score = m_score
                        best_from_holiday = False

        if best_tier not in ("HOT", "HIGH"):
            return None

        return {
            "tier": best_tier,
            "month": norm_month,
            "holiday_code": norm_holiday if best_from_holiday else None,
        }

    def get_heat_context_for_query(
        self,
        destination_iatas: list[str],
        travel_month: Optional[str],
        holiday_code: Optional[str] = None,
        flex_window_months: Optional[list[str]] = None,
        as_of_date: Optional[date] = None,
    ) -> Optional[dict[str, Any]]:
        """Return demand heat context + up to 3 calm available alternatives for a hot query."""
        cfg = resolve_demand_heatmap_config()
        if not cfg["enabled"]:
            return None

        dests = _expand_destination_codes(destination_iatas or [])
        if not dests:
            return None

        candidate_months: list[str] = []
        seen_months: set[str] = set()
        for raw_m in list(flex_window_months or []) + ([travel_month] if travel_month else []):
            nm = _normalize_month(raw_m)
            if nm is not None and nm not in seen_months:
                seen_months.add(nm)
                candidate_months.append(nm)

        norm_holiday = _normalize_holiday_code(holiday_code)
        snap = self._get_or_build_snapshot(cfg=cfg, as_of_date=as_of_date)

        # If holiday was provided without travel_month, also inspect the holiday's calendar month(s)
        holiday_months: list[str] = []
        if norm_holiday is not None and norm_holiday in snap.holiday_spans:
            h_start, h_end = snap.holiday_spans[norm_holiday]
            holiday_months = _expand_month_range(h_start, h_end, max_months=3)
            for hm in holiday_months:
                if hm not in seen_months:
                    seen_months.add(hm)
                    candidate_months.append(hm)

        best_match: Optional[tuple[tuple[int, int, int], str, str, Optional[str], Optional[str]]] = None

        for dest in dests:
            if norm_holiday is not None:
                h_cell = snap.holiday_cells.get((dest, norm_holiday))
                if h_cell is not None:
                    h_tier = str(h_cell["heat_tier"])
                    if h_tier in ("HOT", "HIGH"):
                        rank_key = (_TIER_RANK[h_tier], int(h_cell["heat_score"]), 1)
                        ref_month = (
                            candidate_months[0] if candidate_months else None
                        )
                        if best_match is None or rank_key > best_match[0]:
                            best_match = (rank_key, dest, h_tier, ref_month, norm_holiday)

            for ym in candidate_months:
                m_cell = snap.month_cells.get((dest, ym))
                if m_cell is not None:
                    m_tier = str(m_cell["heat_tier"])
                    if m_tier in ("HOT", "HIGH"):
                        rank_key = (_TIER_RANK[m_tier], int(m_cell["heat_score"]), 0)
                        if best_match is None or rank_key > best_match[0]:
                            best_match = (rank_key, dest, m_tier, ym, None)

        if best_match is None:
            return None

        _, hot_dest, hot_tier, hot_month, hot_holiday = best_match
        dest_he, dest_en = _city_labels(hot_dest)

        requested_set = set(dests)
        primary_months = set(candidate_months)
        if hot_month:
            primary_months.add(hot_month)
        upcoming_month_keys = [c["key"] for c in snap.month_columns]
        upcoming_month_set = set(upcoming_month_keys)

        alt_candidates: list[tuple[tuple[int, int, int, str, str], dict[str, Any]]] = []
        for (alt_dest, alt_ym), cell in snap.month_cells.items():
            if alt_ym not in upcoming_month_set:
                continue
            if not cell.get("has_live_seats"):
                continue
            alt_bucket = str(cell.get("available_days_bucket") or "NONE")
            if alt_bucket not in ("FEW", "MANY"):
                continue
            alt_tier = str(cell.get("heat_tier") or "INSUFFICIENT_DATA")
            if alt_tier not in ("QUIET", "MODERATE", "INSUFFICIENT_DATA"):
                continue
            if alt_dest in requested_set and alt_ym == hot_month:
                continue

            is_other_dest = alt_dest not in requested_set
            in_primary_month = alt_ym in primary_months

            if is_other_dest and in_primary_month and alt_tier == "QUIET":
                band = 0
            elif is_other_dest and in_primary_month and alt_tier == "MODERATE":
                band = 1
            elif is_other_dest and in_primary_month and alt_tier == "INSUFFICIENT_DATA":
                band = 2
            elif is_other_dest and alt_tier == "QUIET":
                band = 3
            elif is_other_dest and alt_tier == "MODERATE":
                band = 4
            elif is_other_dest and alt_tier == "INSUFFICIENT_DATA":
                band = 5
            else:
                # Same destination in a different, calmer month
                band = 6

            bucket_prio = 0 if alt_bucket == "MANY" else 1
            score_sort = int(cell.get("heat_score") or 0)
            sort_key = (band, bucket_prio, score_sort, alt_ym, alt_dest)

            alt_city_he, alt_city_en = _city_labels(alt_dest)
            m_label_he, m_label_en = _month_labels(alt_ym)
            alt_candidates.append(
                (
                    sort_key,
                    {
                        "destination_iata": alt_dest,
                        "city_he": alt_city_he,
                        "city_en": alt_city_en,
                        "travel_month": alt_ym,
                        "month_label_he": m_label_he,
                        "month_label_en": m_label_en,
                        "heat_tier": alt_tier,
                        "available_days_bucket": alt_bucket,
                    },
                )
            )

        alt_candidates.sort(key=lambda item: item[0])

        calm_alternatives: list[dict[str, Any]] = []
        seen_dests: set[str] = set()
        seen_pairs: set[tuple[str, str]] = set()

        # Pass 1: distinct destinations first
        for _, item in alt_candidates:
            d_code = str(item["destination_iata"])
            ym_code = str(item["travel_month"])
            if d_code in seen_dests:
                continue
            seen_dests.add(d_code)
            seen_pairs.add((d_code, ym_code))
            calm_alternatives.append(item)
            if len(calm_alternatives) >= 3:
                break

        # Pass 2: fill up to 3 if fewer than 3 distinct destinations exist
        if len(calm_alternatives) < 3:
            for _, item in alt_candidates:
                pair = (str(item["destination_iata"]), str(item["travel_month"]))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                calm_alternatives.append(item)
                if len(calm_alternatives) >= 3:
                    break

        return {
            "tier": hot_tier,
            "destination_iata": hot_dest,
            "destination_he": dest_he,
            "destination_en": dest_en,
            "travel_month": hot_month,
            "holiday_code": hot_holiday,
            "calm_alternatives": calm_alternatives,
        }

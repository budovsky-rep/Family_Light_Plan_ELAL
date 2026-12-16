"""Black-box acceptance tests for Phase 2: Smart Search & Weekend Getaways (`WEEKEND_GETAWAY`).

Covers SPEC.md §3 & ORIGINAL_REQUEST.md R2:
1. Domain constants (`WEEKEND_GETAWAY_CODE`, `SMART_SEARCH_PRESET_CODES`,
   `WORKPLACE_EXTENDED_HOLIDAY_CODES`), `CandidateVacationWindow.weekend_shift_days` roundtrip,
   and `MoECalendarService` `smart_presets` catalog without breaking legacy keys.
2. Weekday validity rules for `flex=0/1/2` (`compute_weekend_shift_days`), strict ZERO Friday
   returns, strict ZERO midweek leakage, and `dep_d >= ref_date` boundary enforcement.
3. Exact rating order with identical flights:
   `CTOS(ה׳–ש׳) > CTOS(ו׳–א׳)` AND `CTOS(ה׳–ש׳) > CTOS(ה׳–א׳) > CTOS(ד׳–א׳)`
   (verified on both `WORKPLACE` and `MOE` profiles), plus `ctos_breakdown` label
   `"התאמה לסופ״ש ויעילות"` / `"Weekend fit & efficiency"`.
4. Full 12-month `Award-First` scan (month 11 weekend discovered without early 120-window cutoff).
5. ZERO weekday leakage in Layer 2 one-way fallback even when `flex=2`.
6. HTTP API default mapping (`flex=1`, nights by flex) and `alert_service` 90–120d suggestion.
"""

from __future__ import annotations

import os
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest

os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
os.environ["ELAL_ALLOW_DIRECT_HTTP_EGRESS"] = "0"

from backend.app.calendar_engine.moe_calendar_service import (
    RECOMMENDED_NIGHTS_BY_CODE,
    MoECalendarService,
)
from backend.app.main import VacationPlannerTestClient
from backend.app.planner_synthesizer.bonus_planner_service import (
    BonusVacationPlannerService,
)
from backend.app.providers.commercial_flights import AllAirlinesSearchAdapter
from backend.app.providers.elal_rbd_client import ElAlRbdDataClientAdapter
from backend.app.schemas.domain import (
    SMART_SEARCH_PRESET_CODES,
    WEEKEND_GETAWAY_CODE,
    WORKPLACE_EXTENDED_HOLIDAY_CODES,
    CandidateVacationWindow,
    FamilyProfile,
    FlightSearchQuery,
)
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.vacation_optimizer.maximizer_engine import (
    VacationMaximizerEngine,
    compute_weekend_shift_days,
)


def _flight_row(
    dest: str,
    flight_date: str,
    direction: str,
    *,
    flight_number: str | None = None,
    dep_time: str | None = None,
    arr_time: str | None = None,
    econ: int | str = "2+",
    prem: int | str = 0,
    biz: int | str = 0,
) -> dict:
    is_out = direction == "OUTBOUND"
    flt = flight_number or ("LY381" if is_out else "LY382")
    is_sat = date.fromisoformat(flight_date).weekday() == 5
    resolved_dep = dep_time if dep_time is not None else ("22:00" if is_sat else "08:00")
    resolved_arr = arr_time if arr_time is not None else ("02:00" if is_sat else "11:00")
    return {
        "origin_iata": "TLV" if is_out else dest,
        "destination_iata": dest,
        "direction": direction,
        "flight_date": flight_date,
        "flight_number": flt,
        "operating_carrier": "LY",
        "departure_time_local": resolved_dep,
        "arrival_time_local": resolved_arr,
        "economy_seats": econ,
        "premium_seats": prem,
        "business_seats": biz,
        "economy_points_per_pax": 550,
        "source_url": "https://www.elal.com/rbddataclients/#live",
    }


def _couple_profile() -> FamilyProfile:
    return FamilyProfile.from_dict(
        {
            "id": "wknd-workplace-couple",
            "profile_name": "זוג סופ״ש",
            "adults_count": 2,
            "matmid_points_balance": 0,
            "children": [],
        }
    )


def _moe_family_profile() -> FamilyProfile:
    return FamilyProfile.from_dict(
        {
            "id": "wknd-moe-family",
            "profile_name": "משפחת סופ״ש",
            "adults_count": 2,
            "matmid_points_balance": 0,
            "children": [
                {"child_name": "ילד 1", "child_age_years": 9, "framework_type": "ELEMENTARY_1_3"},
            ],
        }
    )


def _make_live_stack(
    rows: list[dict],
) -> tuple[
    SQLiteRepository,
    MoECalendarService,
    VacationMaximizerEngine,
    BonusVacationPlannerService,
]:
    repo = SQLiteRepository(":memory:", auto_seed=False)
    cal = MoECalendarService(repo)
    maximizer = VacationMaximizerEngine(cal)
    adapter = ElAlRbdDataClientAdapter(repo)
    if rows:
        adapter.parse_and_import_external_rbd_payload(rows)
    planner = BonusVacationPlannerService(
        repository=repo,
        calendar_service=cal,
        maximizer=maximizer,
        elal_adapter=adapter,
        commercial_adapter=AllAirlinesSearchAdapter(repo),
    )
    return repo, cal, maximizer, planner


def _clear_bonus_rows(client: VacationPlannerTestClient) -> None:
    with client.router.repository.connection() as conn:
        conn.execute("DELETE FROM vacation_option_proposals")
        conn.execute("DELETE FROM flight_itineraries")
        conn.execute("DELETE FROM elal_bonus_availability")


# ---------------------------------------------------------------------------
# 1. Domain Constants, Smart Presets Catalog & CandidateVacationWindow Roundtrip
# ---------------------------------------------------------------------------
def test_weekend_domain_constants_and_calendar_smart_presets() -> None:
    assert WEEKEND_GETAWAY_CODE == "WEEKEND_GETAWAY"
    assert SMART_SEARCH_PRESET_CODES == ("BEST_YEAR_MAXIMIZER", "WEEKEND_GETAWAY")
    assert WEEKEND_GETAWAY_CODE in WORKPLACE_EXTENDED_HOLIDAY_CODES
    assert RECOMMENDED_NIGHTS_BY_CODE["WEEKEND_GETAWAY"] == (2, 4)

    # CandidateVacationWindow.weekend_shift_days roundtrip
    win = CandidateVacationWindow(
        start_date=date(2027, 5, 6),
        end_date=date(2027, 5, 8),
        trip_nights=2,
        window_set_type="SPECIFIC_USER_WINDOW",
        associated_holiday_codes=["WEEKEND_GETAWAY"],
        weekend_shift_days=0,
    )
    d = win.to_dict()
    assert d["weekend_shift_days"] == 0
    w2 = CandidateVacationWindow.from_dict(d)
    assert w2.weekend_shift_days == 0

    # Calendar catalog includes smart_presets while preserving legacy keys
    repo = SQLiteRepository(":memory:", auto_seed=False)
    try:
        cal = MoECalendarService(repo)
        catalog = cal.get_workplace_holiday_catalog_for_rolling_year(
            as_of_date=date(2027, 1, 10)
        )
        assert "best_year_option" in catalog
        assert "holiday_groups" in catalog
        assert "catalog_items" in catalog
        assert "catalog_count" in catalog
        assert "smart_presets" in catalog
        preset_codes = [p["holiday_code"] for p in catalog["smart_presets"]]
        assert preset_codes == ["BEST_YEAR_MAXIMIZER", "WEEKEND_GETAWAY"]
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 2. Weekday Rules for flex=0/1/2, ZERO Friday Returns & dep_d >= ref_date
# ---------------------------------------------------------------------------
def test_weekend_weekday_rules_no_friday_return_and_ref_date_guard() -> None:
    # Week of May 2027:
    # Mon=2027-05-03 (0), Tue=04 (1), Wed=05 (2), Thu=06 (3), Fri=07 (4), Sat=08 (5), Sun=09 (6), Mon=10 (0)
    mon1 = date(2027, 5, 3)
    tue = date(2027, 5, 4)
    wed = date(2027, 5, 5)
    thu = date(2027, 5, 6)
    fri = date(2027, 5, 7)
    sat = date(2027, 5, 8)
    sun = date(2027, 5, 9)
    mon2 = date(2027, 5, 10)

    # flex=0: ONLY Thu->Sat
    assert compute_weekend_shift_days(thu, sat, 0) == 0
    assert compute_weekend_shift_days(thu, sun, 0) is None
    assert compute_weekend_shift_days(wed, sat, 0) is None
    assert compute_weekend_shift_days(fri, sun, 0) is None

    # flex=1: Wed/Thu/Fri -> Sat/Sun (2..4 nights), ZERO Friday return
    assert compute_weekend_shift_days(thu, sat, 1) == 0
    assert compute_weekend_shift_days(thu, sun, 1) == 1
    assert compute_weekend_shift_days(wed, sat, 1) == 1
    assert compute_weekend_shift_days(fri, sun, 1) == 2
    assert compute_weekend_shift_days(wed, sun, 1) == 2
    # Rejected under flex=1:
    assert compute_weekend_shift_days(thu, fri, 1) is None  # NO Friday return
    assert compute_weekend_shift_days(wed, fri, 1) is None  # NO Friday return
    assert compute_weekend_shift_days(tue, sat, 1) is None
    assert compute_weekend_shift_days(thu, mon2, 1) is None

    # flex=2: Tue/Wed/Thu/Fri -> Sat/Sun/Mon (2..5 nights), ZERO Friday return, ZERO midweek-only
    assert compute_weekend_shift_days(tue, sat, 2) == 2
    assert compute_weekend_shift_days(thu, mon2, 2) == 2
    assert compute_weekend_shift_days(wed, mon2, 2) == 3  # 5 nights
    assert compute_weekend_shift_days(tue, mon2, 2) is None  # 6 nights > max 5!
    # Strict zero midweek & zero Friday return traps
    assert compute_weekend_shift_days(mon1, wed, 2) is None
    assert compute_weekend_shift_days(tue, thu, 2) is None
    assert compute_weekend_shift_days(tue, fri, 2) is None
    assert compute_weekend_shift_days(wed, fri, 2) is None
    assert compute_weekend_shift_days(thu, fri, 2) is None

    # Generator ref_date boundary: when as_of_date is Friday 2027-05-07, Thu 2027-05-06 MUST NOT appear
    repo = SQLiteRepository(":memory:", auto_seed=False)
    try:
        cal = MoECalendarService(repo)
        maximizer = VacationMaximizerEngine(cal)
        ref_fri = date(2027, 5, 7)
        for profile in (_couple_profile(), _moe_family_profile()):
            q = FlightSearchQuery.from_dict(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "direct_holiday_code": "WEEKEND_GETAWAY",
                    "flex_days_plus_minus": 1,
                    "min_trip_nights": 2,
                    "max_trip_nights": 4,
                    "as_of_date": ref_fri.isoformat(),
                }
            )
            wins = maximizer.generate_candidate_windows(q, profile)
            assert len(wins) >= 100, f"Expected full 12-month weekend generation, got {len(wins)}"
            for w in wins:
                assert w.start_date >= ref_fri, f"Window starts before ref_date: {w}"
                assert w.end_date <= ref_fri + timedelta(days=365)
                assert w.end_date.weekday() != 4, f"Forbidden Friday return generated: {w}"
                assert w.start_date.weekday() in (2, 3, 4)
                assert w.end_date.weekday() in (5, 6)
                assert "WEEKEND_GETAWAY" in w.associated_holiday_codes
                assert w.weekend_shift_days is not None
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 3. Exact Rating Order: CTOS(ה׳–ש׳) > CTOS(ו׳–א׳) & CTOS(ה׳–ש׳) > CTOS(ה׳–א׳) > CTOS(ד׳–א׳)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("profile_kind", ["WORKPLACE", "MOE"])
def test_weekend_exact_ctos_rating_order_and_breakdown_label(profile_kind: str) -> None:
    """Identical flights across the same non-holiday May 2027 week MUST produce strict rating order:
    CTOS(Thu-Sat) > CTOS(Fri-Sun) AND CTOS(Thu-Sat) > CTOS(Thu-Sun) > CTOS(Wed-Sun),
    with ctos_breakdown calendar label 'התאמה לסופ״ש ויעילות' / 'Weekend fit & efficiency'.
    """
    rows = [
        _flight_row("FCO", "2027-05-05", "OUTBOUND", flight_number="LY381"),  # Wed
        _flight_row("FCO", "2027-05-06", "OUTBOUND", flight_number="LY381"),  # Thu
        _flight_row("FCO", "2027-05-07", "OUTBOUND", flight_number="LY381"),  # Fri
        _flight_row("FCO", "2027-05-08", "INBOUND", flight_number="LY382"),   # Sat
        _flight_row("FCO", "2027-05-09", "INBOUND", flight_number="LY382"),   # Sun
    ]
    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        profile = _couple_profile() if profile_kind == "WORKPLACE" else _moe_family_profile()
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
                "flex_days_plus_minus": 1,
                "min_trip_nights": 2,
                "max_trip_nights": 4,
                "as_of_date": "2027-04-01",
            },
            profile=profile,
            persist_results=False,
        )
        by_pair = {
            (p.itinerary.departure_date.isoformat(), p.itinerary.return_date.isoformat()): p
            for p in proposals
            if p.itinerary.bonus_direction_coverage == "BOTH_DIRECTIONS"
            and p.itinerary.departure_date is not None
            and p.itinerary.return_date is not None
        }
        thu_sat = by_pair.get(("2027-05-06", "2027-05-08"))
        thu_sun = by_pair.get(("2027-05-06", "2027-05-09"))
        fri_sun = by_pair.get(("2027-05-07", "2027-05-09"))
        wed_sun = by_pair.get(("2027-05-05", "2027-05-09"))
        assert all(x is not None for x in (thu_sat, thu_sun, fri_sun, wed_sun)), (
            f"[{profile_kind}] Missing expected weekend pairs; got {sorted(by_pair.keys())}"
        )
        assert thu_sat is not None and thu_sun is not None and fri_sun is not None and wed_sun is not None

        assert thu_sat.combined_trip_optimization_score > fri_sun.combined_trip_optimization_score, (
            f"[{profile_kind}] Expected CTOS(ה׳–ש׳) > CTOS(ו׳–א׳), got "
            f"{thu_sat.combined_trip_optimization_score} vs {fri_sun.combined_trip_optimization_score}"
        )
        assert (
            thu_sat.combined_trip_optimization_score
            > thu_sun.combined_trip_optimization_score
            > wed_sun.combined_trip_optimization_score
        ), (
            f"[{profile_kind}] Expected CTOS(ה׳–ש׳) > CTOS(ה׳–א׳) > CTOS(ד׳–א׳), got "
            f"{thu_sat.combined_trip_optimization_score}, "
            f"{thu_sun.combined_trip_optimization_score}, "
            f"{wed_sun.combined_trip_optimization_score}"
        )

        # Verify ctos_breakdown calendar label (top-level keys per SPEC.md §3.3)
        bd = thu_sat.ctos_breakdown or {}
        assert isinstance(bd, dict), bd
        assert bd.get("calendar_label_he") == "התאמה לסופ״ש ויעילות", bd
        assert bd.get("calendar_label_en") == "Weekend fit & efficiency", bd
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 4. 12-Month Award-First Scan (Month 11 Weekend Found Without Early Cutoff)
# ---------------------------------------------------------------------------
def test_weekend_award_first_12_month_scan_finds_month_11_weekend() -> None:
    # as_of_date = 2027-01-10 -> 12 months extends through 2028-01-10.
    # Seed ONLY a weekend in November 2027 (month 11): Thu 2027-11-18 -> Sat 2027-11-20.
    rows = [
        _flight_row("ATH", "2027-11-18", "OUTBOUND", flight_number="LY541"),
        _flight_row("ATH", "2027-11-20", "INBOUND", flight_number="LY542"),
    ]
    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["ATH"],
                "flex_days_plus_minus": 1,
                "min_trip_nights": 2,
                "max_trip_nights": 4,
                "as_of_date": "2027-01-10",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        rt = [p for p in proposals if p.itinerary.bonus_direction_coverage == "BOTH_DIRECTIONS"]
        assert len(rt) == 1, f"Expected month-11 weekend to be discovered, got {len(rt)}"
        assert rt[0].itinerary.departure_date == date(2027, 11, 18)
        assert rt[0].itinerary.return_date == date(2027, 11, 20)
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 5. ZERO Weekday Leakage in Layer 2 Even at flex=2
# ---------------------------------------------------------------------------
def test_weekend_layer2_zero_weekday_leakage_at_flex_2() -> None:
    # Under flex=2:
    # - Allowed OUTBOUND weekdays: {1=Tue, 2=Wed, 3=Thu, 4=Fri}
    # - Allowed INBOUND weekdays:  {5=Sat, 6=Sun, 0=Mon}
    # Seed INVALID weekdays alongside 1 valid Thu outbound (no Sat/Sun/Mon inbound so Layer 2 triggers):
    rows = [
        # Invalid OUTBOUND weekdays: Mon (0), Sat (5), Sun (6)
        _flight_row("FCO", "2027-05-03", "OUTBOUND", flight_number="LY381"),  # Mon (invalid out)
        _flight_row("FCO", "2027-05-08", "OUTBOUND", flight_number="LY383"),  # Sat (invalid out)
        _flight_row("FCO", "2027-05-09", "OUTBOUND", flight_number="LY385"),  # Sun (invalid out)
        # Invalid INBOUND weekdays: Tue (1), Wed (2), Thu (3), Fri (4)
        _flight_row("FCO", "2027-05-04", "INBOUND", flight_number="LY382"),   # Tue (invalid in)
        _flight_row("FCO", "2027-05-05", "INBOUND", flight_number="LY384"),   # Wed (invalid in)
        _flight_row("FCO", "2027-05-06", "INBOUND", flight_number="LY386"),   # Thu (invalid in)
        _flight_row("FCO", "2027-05-07", "INBOUND", flight_number="LY388"),   # Fri (invalid in!)
        # 1 VALID Thu outbound so Layer 2 has a legitimate weekend leg
        _flight_row("FCO", "2027-05-13", "OUTBOUND", flight_number="LY389"),  # Thu (valid out)
    ]
    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
                "flex_days_plus_minus": 2,
                "min_trip_nights": 2,
                "max_trip_nights": 5,
                "as_of_date": "2027-04-01",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        assert len(proposals) >= 1, "Expected valid Thu outbound in Layer 2"
        for p in proposals:
            cov = p.itinerary.bonus_direction_coverage
            assert cov != "BOTH_DIRECTIONS", f"Unexpected RT formed from invalid weekdays: {p.itinerary}"
            if cov == "OUTBOUND_ONLY":
                assert p.itinerary.departure_date is not None
                assert p.itinerary.departure_date.weekday() in (1, 2, 3, 4), (
                    f"Midweek/weekend-return weekday leaked into Layer 2 OUTBOUND: {p.itinerary.departure_date}"
                )
            elif cov == "INBOUND_ONLY":
                assert p.itinerary.return_date is not None
                assert p.itinerary.return_date.weekday() in (5, 6, 0), (
                    f"Weekday leaked into Layer 2 INBOUND: {p.itinerary.return_date}"
                )
        out_dates = [
            p.itinerary.departure_date.isoformat()
            for p in proposals
            if p.itinerary.departure_date is not None
        ]
        assert "2027-05-13" in out_dates
        assert "2027-05-03" not in out_dates
        assert "2027-05-08" not in out_dates
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 6. HTTP API Defaults & alert_service 90-120d Suggestion
# ---------------------------------------------------------------------------
def test_weekend_http_api_defaults_and_alert_suggestion() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        client = VacationPlannerTestClient(db_path=Path(tmpdir) / "wknd_api.db")
        try:
            _clear_bonus_rows(client)
            # Keep live_fetch_mode=True with an unrelated destination so FCO has honest 0 bonus seats
            sync_r = client.post(
                "/api/v1/elal-bonus/sync",
                json={
                    "origin": "TLV",
                    "destinations": ["MAD"],
                    "start_date": "2027-06-01",
                    "end_date": "2027-06-30",
                    "force_refresh": True,
                    "rbd_payload": [
                        _flight_row("MAD", "2027-06-10", "OUTBOUND", flight_number="LY395"),
                    ],
                },
            )
            assert sync_r.status_code == 200, sync_r.text

            # Default flex=1 -> (2, 4) nights + zero-bonus suggestion 90-120 days
            r1 = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "direct_holiday_code": "WEEKEND_GETAWAY",
                    "destination_iatas": ["FCO"],
                },
            )
            assert r1.status_code == 200, r1.text
            d1 = r1.json()
            assert d1["query"]["direct_holiday_code"] == "WEEKEND_GETAWAY"
            assert d1["query"]["flex_days_plus_minus"] == 1
            assert d1["query"]["min_trip_nights"] == 2
            assert d1["query"]["max_trip_nights"] == 4

            sug = d1.get("zero_bonus_alert_suggestion")
            assert isinstance(sug, dict), f"Missing zero_bonus_alert_suggestion: {d1}"
            assert sug.get("target_year") is None
            assert sug["min_trip_nights"] == 2
            assert sug["max_trip_nights"] == 4
            s_start = date.fromisoformat(sug["window_start_date"])
            s_end = date.fromisoformat(sug["window_end_date"])
            span = (s_end - s_start).days
            assert 85 <= span <= 125, f"Expected ~90-120d window span, got {span} ({s_start}..{s_end})"

            # flex=0 -> (2, 2)
            r0 = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "direct_holiday_code": "WEEKEND_GETAWAY",
                    "destination_iatas": ["FCO"],
                    "flex_days_plus_minus": 0,
                },
            )
            assert r0.status_code == 200, r0.text
            assert r0.json()["query"]["min_trip_nights"] == 2
            assert r0.json()["query"]["max_trip_nights"] == 2

            # flex=2 -> (2, 5)
            r2 = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "direct_holiday_code": "WEEKEND_GETAWAY",
                    "destination_iatas": ["FCO"],
                    "flex_days_plus_minus": 2,
                },
            )
            assert r2.status_code == 200, r2.text
            assert r2.json()["query"]["min_trip_nights"] == 2
            assert r2.json()["query"]["max_trip_nights"] == 5
        finally:
            client.router.repository.close()


# ---------------------------------------------------------------------------
# 7. Regression: ALL_AIRLINES in WEEKEND_GETAWAY returns valid weekend windows
# ---------------------------------------------------------------------------
def test_weekend_all_airlines_mode_returns_valid_weekends() -> None:
    repo, _cal, _max, planner = _make_live_stack([])
    try:
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "airline_selection_mode": "ALL_AIRLINES",
                "destination_iatas": ["FCO"],
                "flex_days_plus_minus": 1,
                "min_trip_nights": 2,
                "max_trip_nights": 4,
                "as_of_date": "2027-04-01",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        assert len(proposals) >= 1, "ALL_AIRLINES WEEKEND_GETAWAY must return weekend proposals"
        for p in proposals:
            dep = p.itinerary.departure_date
            ret = p.itinerary.return_date
            assert dep is not None and ret is not None
            assert dep >= date(2027, 4, 1)
            assert dep.weekday() in (2, 3, 4)
            assert ret.weekday() in (5, 6)
            assert ret.weekday() != 4
            assert 2 <= int(p.itinerary.trip_nights or 0) <= 4
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 8. Regression: 30+ Saturday-daytime (12:00) rows must NOT crowd out Motzaei Shabbat RT pairs
# ---------------------------------------------------------------------------
def test_weekend_shabbat_daytime_rows_do_not_crowd_out_motzaei_shabbat_pairs() -> None:
    """30+ Saturday-daytime (12:00) inbound rows across the year must be filtered out before
    pairing/capping so valid Thursday->Motzaei-Shabbat (21:45) pairs in `flex=0` are never crowded out.
    """
    rows: list[dict] = []
    # Seed 35 weeks of Thursday outbound + Shabbat-blocked Saturday 12:00 inbound
    first_thu = date(2027, 1, 14)
    for w in range(35):
        thu = first_thu + timedelta(days=7 * w)
        sat = thu + timedelta(days=2)
        rows.append(
            _flight_row(
                "FCO",
                thu.isoformat(),
                "OUTBOUND",
                flight_number="LY381",
                dep_time="08:00",
                arr_time="11:00",
            )
        )
        rows.append(
            _flight_row(
                "FCO",
                sat.isoformat(),
                "INBOUND",
                flight_number="LY382",
                dep_time="12:00",  # Shabbat daytime -> blocked!
                arr_time="16:30",
            )
        )
    # Seed 2 valid late-year Thu -> Motzaei Shabbat (21:45) pairs
    valid_pairs = [
        ("2027-10-28", "2027-10-30"),  # Thu -> Sat
        ("2027-11-18", "2027-11-20"),  # Thu -> Sat
    ]
    for dep_iso, ret_iso in valid_pairs:
        rows.append(
            _flight_row(
                "FCO",
                dep_iso,
                "OUTBOUND",
                flight_number="LY385",
                dep_time="07:30",
                arr_time="10:30",
            )
        )
        rows.append(
            _flight_row(
                "FCO",
                ret_iso,
                "INBOUND",
                flight_number="LY386",
                dep_time="21:45",  # Motzaei Shabbat -> valid!
                arr_time="02:10",
            )
        )

    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
                "flex_days_plus_minus": 0,
                "min_trip_nights": 2,
                "max_trip_nights": 2,
                "as_of_date": "2027-01-10",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        rt_pairs = {
            (p.itinerary.departure_date.isoformat(), p.itinerary.return_date.isoformat())
            for p in proposals
            if p.itinerary.bonus_direction_coverage == "BOTH_DIRECTIONS"
            and p.itinerary.departure_date is not None
            and p.itinerary.return_date is not None
        }
        assert ("2027-10-28", "2027-10-30") in rt_pairs, rt_pairs
        assert ("2027-11-18", "2027-11-20") in rt_pairs, rt_pairs
        assert rt_pairs == {("2027-10-28", "2027-10-30"), ("2027-11-18", "2027-11-20")}, (
            f"Shabbat-daytime flights leaked into RT pairs: {rt_pairs}"
        )
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 9. DATE_ASC sorting & weekend_timeframe filtering (NEXT_30_DAYS / YYYY-MM)
# ---------------------------------------------------------------------------


def test_weekend_sort_by_date_asc_beats_live_cap_and_orders_chronologically() -> None:
    """With >24 later higher-scoring exact weekends, sort_by='DATE_ASC' MUST still surface
    the soonest upcoming weekend (even with ±1 shift) first, strictly chronological.
    """
    rows: list[dict] = []
    # Soonest upcoming weekend: Wed 2027-01-13 -> Sun 2027-01-17 (shift=2 -> lower score than Thu-Sat)
    rows.append(_flight_row("ATH", "2027-01-13", "OUTBOUND", flight_number="LY541", dep_time="08:00", arr_time="10:15"))
    rows.append(_flight_row("ATH", "2027-01-17", "INBOUND", flight_number="LY542", dep_time="18:00", arr_time="20:15"))
    # Seed 28 later exact Thu -> Motzaei Shabbat weekends (exceeding live_cap_wk=24)
    start_thu = date(2027, 2, 4)  # Thursday
    for w_idx in range(28):
        thu = start_thu + timedelta(days=7 * w_idx)
        sat = thu + timedelta(days=2)
        rows.append(_flight_row("FCO", thu.isoformat(), "OUTBOUND", flight_number="LY385", dep_time="07:30", arr_time="10:30"))
        rows.append(_flight_row("FCO", sat.isoformat(), "INBOUND", flight_number="LY386", dep_time="21:45", arr_time="02:10"))

    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["ATH", "FCO"],
                "flex_days_plus_minus": 1,
                "sort_by": "DATE_ASC",
                "as_of_date": "2027-01-10",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        assert len(proposals) >= 5
        dep_dates = [
            (p.itinerary.departure_date.isoformat(), p.itinerary.return_date.isoformat())
            for p in proposals
            if p.itinerary is not None and p.itinerary.departure_date is not None and p.itinerary.return_date is not None
        ]
        # Soonest Wed-Sun weekend MUST be #1 despite 28 later Thu-Sat weekends
        assert dep_dates[0] == ("2027-01-13", "2027-01-17"), f"Expected soonest weekend first, got {dep_dates[:5]}"
        # Strictly non-decreasing chronological order
        assert dep_dates == sorted(dep_dates), f"Not sorted chronologically: {dep_dates[:8]}"
    finally:
        repo.close()


def test_weekend_timeframe_next_30_days_and_specific_month_and_api_validation() -> None:
    """Verify weekend_timeframe='NEXT_30_DAYS' and 'YYYY-MM' (including cross-month weekend)
    and HTTP 400 validation on invalid values.
    """
    rows: list[dict] = []
    # Jan 14-16 (within 30 days of 2027-01-10)
    # Feb 18-20 (outside 30 days)
    # Apr 29 - May 1 (Thu Apr 29 -> Sat May 1: cross-month boundary anchored in April)
    # May 13-15 (May)
    seeded_pairs = [
        ("ATH", "2027-01-14", "2027-01-16"),
        ("FCO", "2027-02-18", "2027-02-20"),
        ("ATH", "2027-04-29", "2027-05-01"),
        ("FCO", "2027-05-13", "2027-05-15"),
    ]
    for dest, dep_iso, ret_iso in seeded_pairs:
        rows.append(_flight_row(dest, dep_iso, "OUTBOUND", flight_number="LY541", dep_time="08:00", arr_time="10:30"))
        rows.append(_flight_row(dest, ret_iso, "INBOUND", flight_number="LY542", dep_time="21:45", arr_time="01:15"))

    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        # NEXT_30_DAYS
        p_30 = planner.search_vacations(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["ATH", "FCO"],
                "flex_days_plus_minus": 0,
                "weekend_timeframe": "NEXT_30_DAYS",
                "as_of_date": "2027-01-10",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        pairs_30 = {
            (p.itinerary.departure_date.isoformat(), p.itinerary.return_date.isoformat())
            for p in p_30
            if p.itinerary and p.itinerary.departure_date and p.itinerary.return_date
        }
        assert pairs_30 == {("2027-01-14", "2027-01-16")}, pairs_30

        # Specific month 2027-05 -> only May 13-15
        p_may = planner.search_vacations(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["ATH", "FCO"],
                "flex_days_plus_minus": 0,
                "weekend_timeframe": "2027-05",
                "as_of_date": "2027-01-10",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        pairs_may = {
            (p.itinerary.departure_date.isoformat(), p.itinerary.return_date.isoformat())
            for p in p_may
            if p.itinerary and p.itinerary.departure_date and p.itinerary.return_date
        }
        assert pairs_may == {("2027-05-13", "2027-05-15")}, pairs_may

        # Cross-month boundary 2027-04 -> includes Thu Apr 29 - Sat May 1
        p_apr = planner.search_vacations(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["ATH", "FCO"],
                "flex_days_plus_minus": 0,
                "weekend_timeframe": "2027-04",
                "as_of_date": "2027-01-10",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        pairs_apr = {
            (p.itinerary.departure_date.isoformat(), p.itinerary.return_date.isoformat())
            for p in p_apr
            if p.itinerary and p.itinerary.departure_date and p.itinerary.return_date
        }
        assert pairs_apr == {("2027-04-29", "2027-05-01")}, pairs_apr

        # Invalid weekend_timeframe raises ValueError
        with pytest.raises(ValueError, match="weekend_timeframe"):
            FlightSearchQuery(weekend_timeframe="2027-13")
        with pytest.raises(ValueError, match="weekend_timeframe"):
            FlightSearchQuery(weekend_timeframe="NEXT_WEEK")
    finally:
        repo.close()

    # HTTP API check: DATE_ASC + weekend_timeframe echo + 400 on invalid value
    with tempfile.TemporaryDirectory() as tmp:
        client = VacationPlannerTestClient(db_path=Path(tmp) / "api_tf.db")
        r_ok = client.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "destination_iatas": ["ATH"],
                "sort_by": "DATE_ASC",
                "weekend_timeframe": "2027-05",
                "as_of_date": "2027-01-10",
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        body = r_ok.json()
        assert body["sort_by"] == "DATE_ASC"
        assert body["weekend_timeframe"] == "2027-05"

        r_bad = client.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "WEEKEND_GETAWAY",
                "destination_iatas": ["ATH"],
                "weekend_timeframe": "INVALID_MONTH",
            },
        )
        assert r_bad.status_code == 400, r_bad.text


def test_flexible_range_and_one_way_sort_by_date_asc() -> None:
    """Verify DATE_ASC chronological ordering works on FLEXIBLE_RANGE and one-way searches too."""
    rows = [
        # Flexible range pairs across Feb and May
        _flight_row("ATH", "2027-02-10", "OUTBOUND", flight_number="LY541", dep_time="08:00", arr_time="10:15"),
        _flight_row("ATH", "2027-02-14", "INBOUND", flight_number="LY542", dep_time="18:00", arr_time="20:15"),
        _flight_row("FCO", "2027-05-05", "OUTBOUND", flight_number="LY385", dep_time="07:30", arr_time="10:30"),
        _flight_row("FCO", "2027-05-09", "INBOUND", flight_number="LY386", dep_time="19:00", arr_time="23:30"),
        # Extra outbound for one-way test
        _flight_row("ATH", "2027-02-08", "OUTBOUND", flight_number="LY543", dep_time="09:00", arr_time="11:15"),
    ]
    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        p_flex = planner.search_vacations(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "specific_departure_date": "2027-02-01",
                "specific_return_date": "2027-05-31",
                "min_trip_nights": 4,
                "max_trip_nights": 4,
                "destination_iatas": ["ATH", "FCO"],
                "sort_by": "DATE_ASC",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        flex_deps = [
            p.itinerary.departure_date.isoformat()
            for p in p_flex
            if p.itinerary and p.itinerary.departure_date
        ]
        assert len(flex_deps) >= 2
        assert flex_deps == sorted(flex_deps), flex_deps
        assert flex_deps[0] == "2027-02-08"
        assert "2027-02-10" in flex_deps and "2027-05-05" in flex_deps

        p_ow = planner.search_vacations(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "OUTBOUND_ONLY",
                "specific_departure_date": "2027-02-01",
                "specific_return_date": "2027-02-28",
                "destination_iatas": ["ATH"],
                "sort_by": "DATE_ASC",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        ow_dates = [
            (p.itinerary.flight_date or p.itinerary.departure_date).isoformat()
            for p in p_ow
            if p.itinerary and (p.itinerary.flight_date or p.itinerary.departure_date)
        ]
        assert ow_dates == ["2027-02-08", "2027-02-10"], ow_dates
    finally:
        repo.close()


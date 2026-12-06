"""Black-box acceptance tests for Phase 1: Flexible Date Range (`FLEXIBLE_RANGE`) & `Award-First` engine.

Covers SPEC.md §2 & ORIGINAL_REQUEST.md R1:
1. Domain validation (`DATE_WINDOW_MODE_VALUES`, `MAX_FLEXIBLE_RANGE_DAYS = 185`, full containment,
   disallowed combinations, forced `flex_days_plus_minus = 0`, `to_dict`/`from_dict` roundtrip).
2. HTTP API strict validation & symmetric `min_trip_nights`/`max_trip_nights` omission defaults.
3. Flagship scenario: `BKK`/`HKT`, 12–16 nights across Aug–Oct 2027 without `step=2` skipping
   and with strict full containment (`window_start <= dep` and `ret <= window_end`).
4. Round-Robin month diversity across multi-month flexible ranges (no starvation by first month).
5. Layer 2 honest one-way flights strictly inside `[window_start, window_end]` (excluding out-of-window).
6. Telemetry: `usage_events.metadata_json` records `date_window_mode="FLEXIBLE_RANGE"` and
   `flex_window_months` covering every month in the window.
7. `build_zero_bonus_alert_suggestion` exact 1:1 mapping for `FLEXIBLE_RANGE`.
8. `WORKPLACE` `max_workdays_off` filtering + Yom Kippur TLV airport closure exclusion + offline
   `VacationMaximizerEngine` window generation.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest

os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
os.environ["ELAL_ALLOW_DIRECT_HTTP_EGRESS"] = "0"

from backend.app.calendar_engine.moe_calendar_service import MoECalendarService
from backend.app.main import VacationPlannerTestClient
from backend.app.planner_synthesizer.bonus_planner_service import (
    BonusVacationPlannerService,
)
from backend.app.providers.commercial_flights import AllAirlinesSearchAdapter
from backend.app.providers.elal_rbd_client import ElAlRbdDataClientAdapter
from backend.app.schemas.domain import (
    DATE_WINDOW_MODE_VALUES,
    MAX_FLEXIBLE_RANGE_DAYS,
    DateSelectionMode,
    FamilyProfile,
    FlightSearchQuery,
)
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.vacation_optimizer.maximizer_engine import VacationMaximizerEngine

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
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
    carrier: str = "LY",
) -> dict:
    is_out = direction == "OUTBOUND"
    flt = flight_number or ("LY081" if is_out else "LY082")
    is_sat = date.fromisoformat(flight_date).weekday() == 5
    resolved_dep = dep_time if dep_time is not None else ("22:00" if is_sat else "08:00")
    resolved_arr = arr_time if arr_time is not None else ("02:00" if is_sat else "12:00")
    return {
        "origin_iata": "TLV" if is_out else dest,
        "destination_iata": dest,
        "direction": direction,
        "flight_date": flight_date,
        "flight_number": flt,
        "operating_carrier": carrier,
        "departure_time_local": resolved_dep,
        "arrival_time_local": resolved_arr,
        "economy_seats": econ,
        "premium_seats": prem,
        "business_seats": biz,
        "source_url": "https://www.elal.com/rbddataclients/#live",
    }


def _couple_profile() -> FamilyProfile:
    return FamilyProfile.from_dict(
        {
            "id": "flex-workplace-couple",
            "profile_name": "זוג בדיקה",
            "adults_count": 2,
            "matmid_points_balance": 0,
            "children": [],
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


def _sync_rows(
    client: VacationPlannerTestClient,
    rows: list[dict],
    *,
    start_date: str,
    end_date: str,
) -> None:
    dests = sorted(
        {
            str(
                r["destination_iata"] if r["direction"] == "OUTBOUND" else r["origin_iata"]
            ).upper()
            for r in rows
        }
    )
    resp = client.post(
        "/api/v1/elal-bonus/sync",
        json={
            "origin": "TLV",
            "destinations": dests,
            "start_date": start_date,
            "end_date": end_date,
            "force_refresh": True,
            "rbd_payload": rows,
        },
    )
    assert resp.status_code == 200, f"Sync failed: {resp.status_code} {resp.text}"


# ---------------------------------------------------------------------------
# 1. Domain Validation & Constants
# ---------------------------------------------------------------------------
def test_flex_domain_constants_normalization_and_roundtrip() -> None:
    assert DATE_WINDOW_MODE_VALUES == ("EXACT", "FLEXIBLE_RANGE")
    assert MAX_FLEXIBLE_RANGE_DAYS == 185

    # Default & blank normalization -> EXACT
    q_default = FlightSearchQuery.from_dict(
        {
            "date_selection_mode": "SPECIFIC_DATES",
            "specific_departure_date": "2027-08-01",
            "specific_return_date": "2027-08-08",
        }
    )
    assert q_default.date_window_mode == "EXACT"

    q_empty = FlightSearchQuery.from_dict(
        {
            "date_selection_mode": "SPECIFIC_DATES",
            "date_window_mode": "",
            "specific_departure_date": "2027-08-01",
            "specific_return_date": "2027-08-08",
        }
    )
    assert q_empty.date_window_mode == "EXACT"

    # Case-insensitive normalization + forced flex_days_plus_minus = 0 + roundtrip
    q_flex = FlightSearchQuery.from_dict(
        {
            "date_selection_mode": "SPECIFIC_DATES",
            "date_window_mode": "flexible_range",
            "destination_iatas": ["BKK", "HKT"],
            "specific_departure_date": "2027-08-01",
            "specific_return_date": "2027-10-31",
            "min_trip_nights": 12,
            "max_trip_nights": 16,
            "flex_days_plus_minus": 4,
        }
    )
    assert q_flex.date_window_mode == "FLEXIBLE_RANGE"
    assert q_flex.flex_days_plus_minus == 0
    assert q_flex.min_trip_nights == 12
    assert q_flex.max_trip_nights == 16

    serialized = q_flex.to_dict()
    assert serialized["date_window_mode"] == "FLEXIBLE_RANGE"
    q_round = FlightSearchQuery.from_dict(serialized)
    assert q_round.date_window_mode == "FLEXIBLE_RANGE"
    assert q_round.min_trip_nights == 12
    assert q_round.max_trip_nights == 16


def test_flex_domain_validation_boundaries_and_disallowed_combos() -> None:
    # Exact 185 inclusive days (delta == 184) MUST succeed
    start = date(2027, 5, 1)
    end_185 = start + timedelta(days=184)
    q_ok = FlightSearchQuery.from_dict(
        {
            "date_selection_mode": "SPECIFIC_DATES",
            "date_window_mode": "FLEXIBLE_RANGE",
            "specific_departure_date": start.isoformat(),
            "specific_return_date": end_185.isoformat(),
            "min_trip_nights": 6,
            "max_trip_nights": 8,
        }
    )
    assert (q_ok.specific_return_date - q_ok.specific_departure_date).days + 1 == 185

    # 186 inclusive days (delta == 185) MUST fail
    end_186 = start + timedelta(days=185)
    with pytest.raises(ValueError):
        FlightSearchQuery.from_dict(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "specific_departure_date": start.isoformat(),
                "specific_return_date": end_186.isoformat(),
                "min_trip_nights": 6,
                "max_trip_nights": 8,
            }
        )

    # Invalid mode value
    with pytest.raises(ValueError):
        FlightSearchQuery.from_dict(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "WINDOW_ANY",
                "specific_departure_date": "2027-08-01",
                "specific_return_date": "2027-08-15",
            }
        )

    # Disallowed with HOLIDAY_DIRECT_INTENT
    with pytest.raises(ValueError):
        FlightSearchQuery.from_dict(
            {
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "date_window_mode": "FLEXIBLE_RANGE",
                "direct_holiday_code": "PESACH",
                "specific_departure_date": "2027-04-01",
                "specific_return_date": "2027-04-30",
            }
        )

    # Disallowed with OUTBOUND_ONLY / INBOUND_ONLY
    for direction in ("OUTBOUND_ONLY", "INBOUND_ONLY"):
        with pytest.raises(ValueError):
            FlightSearchQuery.from_dict(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "search_direction": direction,
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-08-20",
                }
            )

    # Same-day or inverted dates
    for dep, ret in (("2027-08-10", "2027-08-10"), ("2027-08-15", "2027-08-10")):
        with pytest.raises(ValueError):
            FlightSearchQuery.from_dict(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "specific_departure_date": dep,
                    "specific_return_date": ret,
                    "min_trip_nights": 2,
                    "max_trip_nights": 4,
                }
            )

    # Window shorter than min_trip_nights
    with pytest.raises(ValueError):
        FlightSearchQuery.from_dict(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "specific_departure_date": "2027-08-01",
                "specific_return_date": "2027-08-05",  # 4 nights span
                "min_trip_nights": 6,
                "max_trip_nights": 8,
            }
        )


# ---------------------------------------------------------------------------
# 2. HTTP API Validation & Symmetric Omission Defaults
# ---------------------------------------------------------------------------
def test_flex_http_api_validation_and_symmetric_night_defaults() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        client = VacationPlannerTestClient(db_path=Path(tmpdir) / "flex_api.db")
        try:
            _clear_bonus_rows(client)

            # Reject invalid mode, >185d, one-way combo, holiday combo, span < min_nights
            bad_payloads = [
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "NOT_A_MODE",
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-08-20",
                },
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "specific_departure_date": "2027-05-01",
                    "specific_return_date": (date(2027, 5, 1) + timedelta(days=185)).isoformat(),
                    "min_trip_nights": 6,
                    "max_trip_nights": 8,
                },
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "search_direction": "OUTBOUND_ONLY",
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-08-20",
                },
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "direct_holiday_code": "PESACH",
                    "specific_departure_date": "2027-04-01",
                    "specific_return_date": "2027-04-30",
                },
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-08-05",
                    "min_trip_nights": 7,
                    "max_trip_nights": 10,
                },
            ]
            for payload in bad_payloads:
                r = client.post("/api/v1/vacations/search", json=payload)
                assert r.status_code == 422, f"Expected 422 for {payload}, got {r.status_code}: {r.text}"

            # Symmetric defaults when both min/max omitted on a short 4-night span (must NOT 422!)
            r_short = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-08-05",
                    "flex_days_plus_minus": 3,
                },
            )
            assert r_short.status_code == 200, r_short.text
            q_short = r_short.json()["query"]
            assert q_short["date_window_mode"] == "FLEXIBLE_RANGE"
            assert q_short["flex_days_plus_minus"] == 0
            assert 1 <= q_short["min_trip_nights"] <= q_short["max_trip_nights"] <= 4

            # Preserves explicit min/max (never overwritten by span = 91 nights!)
            r_explicit = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "destination_iatas": ["BKK", "HKT"],
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-10-31",
                    "min_trip_nights": 12,
                    "max_trip_nights": 16,
                },
            )
            assert r_explicit.status_code == 200, r_explicit.text
            q_exp = r_explicit.json()["query"]
            assert q_exp["min_trip_nights"] == 12
            assert q_exp["max_trip_nights"] == 16

            # Only min provided (12) on 91-night span -> max auto-clamped >= 12
            r_min_only = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "destination_iatas": ["BKK"],
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-10-31",
                    "min_trip_nights": 12,
                },
            )
            assert r_min_only.status_code == 200, r_min_only.text
            assert r_min_only.json()["query"]["min_trip_nights"] == 12
            assert r_min_only.json()["query"]["max_trip_nights"] >= 12

            # Only max provided (5) -> min auto-clamped <= 5 (no 422)
            r_max_only = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-08-31",
                    "max_trip_nights": 5,
                },
            )
            assert r_max_only.status_code == 200, r_max_only.text
            assert r_max_only.json()["query"]["max_trip_nights"] == 5
            assert r_max_only.json()["query"]["min_trip_nights"] <= 5
        finally:
            client.router.repository.close()


# ---------------------------------------------------------------------------
# 3. Flagship Scenario: BKK/HKT 12-16 Nights Aug-Oct 2027 (No step=2 Skip!)
# ---------------------------------------------------------------------------
def test_flex_flagship_bkk_hkt_12_to_16_nights_aug_oct_no_step2_skip_and_full_containment() -> None:
    """Flagship Gate 1 scenario:
    - BKK & HKT over 2027-08-01..2027-10-31 (92 inclusive days), 12-16 nights.
    - Odd-day departures/returns (which step=2 would miss) MUST all be discovered.
    - Return after 2027-10-31 MUST NOT be paired (strict full containment).
    - Pairs outside 12..16 nights MUST NOT be returned as round-trips.
    """
    rows = [
        # Valid odd-day BKK pair in August: 2027-08-03 -> 2027-08-17 (14 nights)
        _flight_row("BKK", "2027-08-03", "OUTBOUND", flight_number="LY081"),
        _flight_row("BKK", "2027-08-17", "INBOUND", flight_number="LY082"),
        # Valid odd-day HKT pair in September: 2027-09-05 -> 2027-09-18 (13 nights)
        _flight_row("HKT", "2027-09-05", "OUTBOUND", flight_number="LY087"),
        _flight_row("HKT", "2027-09-18", "INBOUND", flight_number="LY088"),
        # Valid BKK pair in October: 2027-10-14 -> 2027-10-29 (15 nights, post Yom Kippur)
        _flight_row("BKK", "2027-10-14", "OUTBOUND", flight_number="LY081"),
        _flight_row("BKK", "2027-10-29", "INBOUND", flight_number="LY082"),
        # Out-of-window containment trap: dep Oct 20 + ret Nov 03 (14 nights, ret > Oct 31!)
        _flight_row("HKT", "2027-10-20", "OUTBOUND", flight_number="LY087"),
        _flight_row("HKT", "2027-11-03", "INBOUND", flight_number="LY088"),
        # Too-short trap: Aug 21 -> Aug 29 (8 nights < 12)
        _flight_row("BKK", "2027-08-21", "OUTBOUND", flight_number="LY083"),
        _flight_row("BKK", "2027-08-29", "INBOUND", flight_number="LY084"),
    ]
    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["BKK", "HKT"],
                "specific_departure_date": "2027-08-01",
                "specific_return_date": "2027-10-31",
                "min_trip_nights": 12,
                "max_trip_nights": 16,
                "as_of_date": "2027-05-01",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        rt_proposals = [
            p for p in proposals if p.itinerary.bonus_direction_coverage == "BOTH_DIRECTIONS"
        ]
        found_keys = {
            (
                p.itinerary.destination_iata,
                p.itinerary.departure_date.isoformat(),
                p.itinerary.return_date.isoformat(),
                p.itinerary.trip_nights,
            )
            for p in rt_proposals
            if p.itinerary.departure_date and p.itinerary.return_date
        }

        assert ("BKK", "2027-08-03", "2027-08-17", 14) in found_keys, found_keys
        assert ("HKT", "2027-09-05", "2027-09-18", 13) in found_keys, found_keys
        assert ("BKK", "2027-10-14", "2027-10-29", 15) in found_keys, found_keys

        # Strict full containment and night bounds on every returned RT proposal
        for p in rt_proposals:
            assert p.itinerary.departure_date is not None and p.itinerary.return_date is not None
            assert date(2027, 8, 1) <= p.itinerary.departure_date
            assert p.itinerary.return_date <= date(2027, 10, 31)
            assert 12 <= int(p.itinerary.trip_nights or 0) <= 16
            assert p.itinerary.return_date != date(2027, 11, 3)
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 4. Round-Robin Month Diversity Across Multi-Month Window
# ---------------------------------------------------------------------------
def test_flex_round_robin_month_diversity_prevents_first_month_starvation() -> None:
    rows: list[dict] = []
    # Flood August 2027 with 22 consecutive days of FCO outbound & inbound (dozens of 6-8n pairs)
    for day in range(1, 23):
        iso = date(2027, 8, day).isoformat()
        rows.append(_flight_row("FCO", iso, "OUTBOUND", flight_number="LY381"))
        rows.append(_flight_row("FCO", iso, "INBOUND", flight_number="LY382"))
    # Add 1 valid pair in September and 1 valid pair in October
    rows.extend(
        [
            _flight_row("FCO", "2027-09-06", "OUTBOUND", flight_number="LY381"),
            _flight_row("FCO", "2027-09-13", "INBOUND", flight_number="LY382"),
            _flight_row("FCO", "2027-10-18", "OUTBOUND", flight_number="LY381"),
            _flight_row("FCO", "2027-10-25", "INBOUND", flight_number="LY382"),
        ]
    )
    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-08-01",
                "specific_return_date": "2027-10-31",
                "min_trip_nights": 6,
                "max_trip_nights": 8,
                "as_of_date": "2027-05-01",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        dep_months = {
            p.itinerary.departure_date.strftime("%Y-%m")
            for p in proposals
            if p.itinerary.bonus_direction_coverage == "BOTH_DIRECTIONS"
            and p.itinerary.departure_date is not None
        }
        assert {"2027-08", "2027-09", "2027-10"}.issubset(dep_months), (
            f"Expected Round-Robin representation of all 3 months, got {dep_months}"
        )
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 5. Layer 2 Honest One-Way Within Window (Zero Leakage Outside Window)
# ---------------------------------------------------------------------------
def test_flex_layer2_one_way_within_window_and_excludes_outside_window() -> None:
    rows = [
        # Mid-window outbound ONLY (no inbound at all)
        _flight_row("ATH", "2027-09-15", "OUTBOUND", flight_number="LY541"),
        # Outside window outbound (MUST NOT appear)
        _flight_row("ATH", "2027-11-05", "OUTBOUND", flight_number="LY541"),
    ]
    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["ATH"],
                "specific_departure_date": "2027-08-01",
                "specific_return_date": "2027-10-31",
                "min_trip_nights": 6,
                "max_trip_nights": 8,
                "as_of_date": "2027-05-01",
            },
            profile=_couple_profile(),
            persist_results=False,
        )
        ow_dates = [
            p.itinerary.departure_date.isoformat()
            for p in proposals
            if p.itinerary.bonus_direction_coverage == "OUTBOUND_ONLY"
            and p.itinerary.departure_date is not None
        ]
        assert "2027-09-15" in ow_dates, f"Expected mid-window Layer 2 one-way, got {ow_dates}"
        assert "2027-11-05" not in ow_dates, f"Out-of-window flight leaked into Layer 2: {ow_dates}"
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 6. Telemetry (`flex_window_months`) & Zero-Bonus Alert Suggestion 1:1
# ---------------------------------------------------------------------------
def test_flex_usage_events_metadata_and_zero_bonus_alert_suggestion() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        client = VacationPlannerTestClient(db_path=Path(tmpdir) / "flex_meta.db")
        try:
            _clear_bonus_rows(client)
            # Keep live_fetch_mode=True with an unrelated destination so BKK/HKT have honest 0 bonus seats
            _sync_rows(
                client,
                [_flight_row("MAD", "2027-06-10", "OUTBOUND", flight_number="LY395")],
                start_date="2027-06-01",
                end_date="2027-06-30",
            )
            resp = client.post(
                "/api/v1/vacations/search",
                headers={"User-Agent": BROWSER_UA},
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "destination_iatas": ["BKK", "HKT"],
                    "specific_departure_date": "2027-08-10",
                    "specific_return_date": "2027-10-20",
                    "min_trip_nights": 12,
                    "max_trip_nights": 16,
                },
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()

            # Zero-bonus alert suggestion maps 1:1 to exact flexible window & nights
            sug = body.get("zero_bonus_alert_suggestion")
            assert isinstance(sug, dict), f"Missing zero_bonus_alert_suggestion: {body}"
            assert sug["window_start_date"] == "2027-08-10"
            assert sug["window_end_date"] == "2027-10-20"
            assert sug["min_trip_nights"] == 12
            assert sug["max_trip_nights"] == 16
            assert sug.get("date_window_mode") == "FLEXIBLE_RANGE"

            # Inspect usage_events.metadata_json in SQLite
            with client.router.repository.connection() as conn:
                row = conn.execute(
                    """
                    SELECT metadata_json, destinations_json
                    FROM usage_events
                    WHERE event_type = 'search_executed'
                    ORDER BY id DESC
                    LIMIT 1
                    """
                ).fetchone()
            assert row is not None, "Expected search_executed row in usage_events"
            meta = json.loads(row["metadata_json"])
            assert meta.get("date_window_mode") == "FLEXIBLE_RANGE", meta
            assert meta.get("flex_window_months") == ["2027-08", "2027-09", "2027-10"], meta
            dests = json.loads(row["destinations_json"] or "[]")
            assert set(dests) == {"BKK", "HKT"}
        finally:
            client.router.repository.close()


# ---------------------------------------------------------------------------
# 7. WORKPLACE max_workdays_off, Yom Kippur Closure & Offline Maximizer
# ---------------------------------------------------------------------------
def test_flex_workplace_budget_yom_kippur_exclusion_and_offline_maximizer() -> None:
    # Yom Kippur 2027: Eve = 2027-10-10 (Sun), Day = 2027-10-11 (Mon)
    # Regular heavy workweek: 2027-10-03 (Sun) -> 2027-10-09 (Sat) = 6 nights, ~5 workdays off
    # Sukkot week (holidays!): 2027-10-17 (Sun) -> 2027-10-23 (Sat) = 6 nights, fewer workdays off
    rows = [
        # Yom Kippur endpoint trap (MUST be excluded)
        _flight_row("FCO", "2027-10-10", "OUTBOUND", flight_number="LY381"),
        _flight_row("FCO", "2027-10-16", "INBOUND", flight_number="LY382"),
        _flight_row("FCO", "2027-10-05", "OUTBOUND", flight_number="LY383"),
        _flight_row("FCO", "2027-10-11", "INBOUND", flight_number="LY384"),
        # Regular heavy workweek (5 workdays off)
        _flight_row("FCO", "2027-10-03", "OUTBOUND", flight_number="LY385"),
        _flight_row("FCO", "2027-10-09", "INBOUND", flight_number="LY386"),
        # Sukkot low-workday window
        _flight_row("FCO", "2027-10-15", "OUTBOUND", flight_number="LY387"),
        _flight_row("FCO", "2027-10-21", "INBOUND", flight_number="LY388"),
    ]
    repo, _cal, maximizer, planner = _make_live_stack(rows)
    try:
        profile = _couple_profile()

        # Offline maximizer check: full containment + zero Yom Kippur endpoints + budget
        q_off = FlightSearchQuery.from_dict(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-10-01",
                "specific_return_date": "2027-10-31",
                "min_trip_nights": 5,
                "max_trip_nights": 7,
                "max_workdays_off": 3.0,
            }
        )
        off_windows = maximizer.generate_candidate_windows(q_off, profile)
        assert len(off_windows) >= 1
        for w in off_windows:
            assert date(2027, 10, 1) <= w.start_date < w.end_date <= date(2027, 10, 31)
            assert 5 <= w.trip_nights <= 7
            assert w.start_date not in (date(2027, 10, 10), date(2027, 10, 11))
            assert w.end_date not in (date(2027, 10, 10), date(2027, 10, 11))
            assert float(w.workplace_vacation_days_cost or 0.0) <= 3.0 + 1e-9

        # Live Award-First search with budget=3.0: Sukkot (2.5 workdays) passes; heavy week (4.0 workdays) excluded & must NOT leak to Layer 2
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-10-01",
                "specific_return_date": "2027-10-31",
                "min_trip_nights": 6,
                "max_trip_nights": 6,
                "max_workdays_off": 3.0,
                "as_of_date": "2027-05-01",
            },
            profile=profile,
            persist_results=False,
        )
        assert len(proposals) >= 1, "Expected Sukkot pair (2.5 workdays <= 3.0) to be returned"
        rt_pairs = {
            (p.itinerary.departure_date.isoformat(), p.itinerary.return_date.isoformat())
            for p in proposals
            if p.itinerary.bonus_direction_coverage == "BOTH_DIRECTIONS"
            and p.itinerary.departure_date is not None
            and p.itinerary.return_date is not None
        }
        assert ("2027-10-15", "2027-10-21") in rt_pairs, rt_pairs
        for p in proposals:
            dep = p.itinerary.departure_date
            ret = p.itinerary.return_date
            if dep is not None:
                assert dep not in (date(2027, 10, 10), date(2027, 10, 11))
                # Over-budget pair's outbound (2027-10-03) must NEVER leak into RT or Layer 2 one-way
                assert dep != date(2027, 10, 3), f"Over-budget outbound leaked into proposals: {p.itinerary}"
            if ret is not None:
                assert ret not in (date(2027, 10, 10), date(2027, 10, 11))
                # Over-budget pair's inbound (2027-10-09) must NEVER leak into RT or Layer 2 one-way
                assert ret != date(2027, 10, 9), f"Over-budget inbound leaked into proposals: {p.itinerary}"
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 8. Regression: ALL_AIRLINES & search_elal_bonus_tickets=False not restricted to bonus dates
# ---------------------------------------------------------------------------
def test_flex_all_airlines_and_non_bonus_not_restricted_to_elal_bonus_dates() -> None:
    """ALL_AIRLINES or search_elal_bonus_tickets=False must use offline candidate windows,
    never silently collapsing to 0 or restricting to the 1 El Al bonus date in SQLite.
    """
    rows = [
        # Single isolated El Al bonus outbound only (no El Al RT pair at all!)
        _flight_row("FCO", "2027-08-20", "OUTBOUND", flight_number="LY381"),
    ]
    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        profile = _couple_profile()
        for mode_kwargs in (
            {"airline_selection_mode": "ALL_AIRLINES", "search_elal_bonus_tickets": True},
            {"airline_selection_mode": "EL_AL_ONLY", "search_elal_bonus_tickets": False},
        ):
            proposals = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-08-31",
                    "min_trip_nights": 5,
                    "max_trip_nights": 7,
                    "as_of_date": "2027-05-01",
                    **mode_kwargs,
                },
                profile=profile,
                persist_results=False,
            )
            assert len(proposals) >= 1, f"Expected non-empty proposals for {mode_kwargs}"
            dep_dates = {
                p.itinerary.departure_date
                for p in proposals
                if p.itinerary.departure_date is not None
            }
            assert any(d != date(2027, 8, 20) for d in dep_dates), (
                f"Proposals for {mode_kwargs} were wrongly restricted to El Al bonus date: {dep_dates}"
            )
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 9. Regression: 30+ Shabbat-blocked rows must NOT crowd out valid weekday RT pairs
# ---------------------------------------------------------------------------
def test_flex_shabbat_blocked_rows_do_not_crowd_out_valid_weekday_pairs() -> None:
    """30+ Saturday-daytime (12:00) and Friday-late (16:00) rows must be filtered before
    pairing/capping in `_discover_live_award_pairs` so valid weekday pairs are never crowded out.
    """
    rows: list[dict] = []
    # Seed 18 weeks of Shabbat-blocked Friday-16:00 outbound + Saturday-12:00 inbound (36 blocked rows!)
    first_fri = date(2027, 5, 7)
    for w in range(18):
        fri = first_fri + timedelta(days=7 * w)
        sat = fri + timedelta(days=8)  # next week's Saturday (8 nights, right inside 6..9!)
        if sat <= date(2027, 10, 31):
            rows.append(
                _flight_row(
                    "FCO",
                    fri.isoformat(),
                    "OUTBOUND",
                    flight_number=f"LY38{w % 9}",
                    dep_time="16:00",
                    arr_time="19:30",
                )
            )
            rows.append(
                _flight_row(
                    "FCO",
                    sat.isoformat(),
                    "INBOUND",
                    flight_number=f"LY39{w % 9}",
                    dep_time="12:00",
                    arr_time="15:30",
                )
            )
    # Add 2 valid weekday RT pairs (Aug & Sep)
    rows.extend(
        [
            _flight_row("FCO", "2027-08-03", "OUTBOUND", flight_number="LY381", dep_time="08:00", arr_time="11:30"),
            _flight_row("FCO", "2027-08-10", "INBOUND", flight_number="LY382", dep_time="13:00", arr_time="17:30"),
            _flight_row("FCO", "2027-09-07", "OUTBOUND", flight_number="LY381", dep_time="08:00", arr_time="11:30"),
            _flight_row("FCO", "2027-09-14", "INBOUND", flight_number="LY382", dep_time="13:00", arr_time="17:30"),
        ]
    )
    repo, _cal, _max, planner = _make_live_stack(rows)
    try:
        proposals = planner.search_vacations(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-05-01",
                "specific_return_date": "2027-10-31",
                "min_trip_nights": 6,
                "max_trip_nights": 9,
                "as_of_date": "2027-04-01",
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
        assert ("2027-08-03", "2027-08-10") in rt_pairs, rt_pairs
        assert ("2027-09-07", "2027-09-14") in rt_pairs, rt_pairs
        # Verify ZERO Shabbat-blocked flights appeared
        for dep_iso, ret_iso in rt_pairs:
            assert date.fromisoformat(dep_iso).weekday() != 4
            assert date.fromisoformat(ret_iso).weekday() != 5
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 10. Regression: Stale direct_holiday_code="WEEKEND_GETAWAY" in FLEXIBLE_RANGE must NOT label weekday trip as weekend
# ---------------------------------------------------------------------------
def test_flex_stale_weekend_getaway_holiday_code_does_not_label_weekday_trip_as_weekend() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        client = VacationPlannerTestClient(db_path=Path(tmpdir) / "flex_stale_wknd.db")
        try:
            _clear_bonus_rows(client)
            # Mon 2027-08-02 -> Mon 2027-08-09 (7-night weekday trip)
            _sync_rows(
                client,
                [
                    _flight_row("FCO", "2027-08-02", "OUTBOUND", flight_number="LY381"),
                    _flight_row("FCO", "2027-08-09", "INBOUND", flight_number="LY382"),
                ],
                start_date="2027-08-01",
                end_date="2027-08-31",
            )
            resp = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "direct_holiday_code": "WEEKEND_GETAWAY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-08-31",
                    "min_trip_nights": 6,
                    "max_trip_nights": 8,
                    "as_of_date": "2027-05-01",
                },
            )
            assert resp.status_code == 200, resp.text
            proposals = resp.json().get("proposals") or []
            assert len(proposals) >= 1, resp.json()
            bd = proposals[0].get("ctos_breakdown") or {}
            assert bd.get("calendar_label_he") != "התאמה לסופ״ש ויעילות", bd
            assert "Weekend fit" not in str(bd.get("calendar_label_en") or ""), bd
        finally:
            client.router.repository.close()


# ---------------------------------------------------------------------------
# 11. Regression: Stale direct_holiday_code="PESACH" + direct_target_year=2027 in FLEXIBLE_RANGE zero-bonus alert suggestion
# ---------------------------------------------------------------------------
def test_flex_zero_bonus_alert_suggestion_clears_stale_holiday_code_and_target_year() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        client = VacationPlannerTestClient(db_path=Path(tmpdir) / "flex_stale_alert.db")
        try:
            _clear_bonus_rows(client)
            # Keep live_fetch_mode=True with unrelated MAD row so BKK has honest zero bonus seats
            _sync_rows(
                client,
                [_flight_row("MAD", "2027-06-10", "OUTBOUND", flight_number="LY395")],
                start_date="2027-06-01",
                end_date="2027-06-30",
            )
            resp = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "direct_holiday_code": "PESACH",
                    "direct_target_year": 2027,
                    "destination_iatas": ["BKK"],
                    "specific_departure_date": "2027-08-10",
                    "specific_return_date": "2027-10-20",
                    "min_trip_nights": 12,
                    "max_trip_nights": 16,
                    "as_of_date": "2027-05-01",
                },
            )
            assert resp.status_code == 200, resp.text
            sug = resp.json().get("zero_bonus_alert_suggestion")
            assert isinstance(sug, dict), resp.json()
            assert sug.get("holiday_code") is None, sug
            assert sug.get("target_year") is None, sug
            assert sug.get("date_window_mode") == "FLEXIBLE_RANGE", sug
        finally:
            client.router.repository.close()

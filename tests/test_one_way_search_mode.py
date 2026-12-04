"""Comprehensive unit & API tests for Stage 4 (Feature 3B: One-Way Search Mode).

Covers:
1. Domain & HTTP API validation (valid/invalid `search_direction`, 31-day inclusive boundary,
   single-day `dep == ret`, holiday conflict, flex=0 / max_workdays_off clearing, RT regression).
2. Search engine behavior (`OUTBOUND_ONLY`, `INBOUND_ONLY`, single-day with `persist_results=True`,
   multiple flights per day, zero RT/Open-Jaw leakage, Yom Kippur exclusion, `preferred_cabins`).
3. v3 ranking strictly WITHOUT points (`-flight_bonus_value_score` -> chronological flight date),
   explicitly testing workplace (0-child) profile against the `price_tie` trap AND MOE family profile.
4. 36-proposal cap & exact `total_proposals_before_cap` across single-destination, `ANYWHERE` (>36
   destinations), small result sets, zero results, and `ROUND_TRIP`.
5. Zero-bonus alert suggestion direction/window, favorites save + live recheck, and `search_executed`
   analytics metadata (`search_direction` + `preferred_cabins` + `trigger`, KPI exclusion).
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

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
    DateSelectionMode,
    FamilyProfile,
    FlightSearchQuery,
    MAX_ONE_WAY_WINDOW_DAYS,
    SEARCH_DIRECTION_VALUES,
)
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import DESTINATION_CATALOG
from backend.app.vacation_optimizer.maximizer_engine import VacationMaximizerEngine

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


class _EnvCtx:
    def __init__(self, updates: dict[str, str | None]) -> None:
        self._updates = updates
        self._prev: dict[str, str | None] = {}

    def __enter__(self) -> "_EnvCtx":
        for key, value in self._updates.items():
            self._prev[key] = os.environ.get(key)
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return self

    def __exit__(self, *args: object) -> None:
        for key, prev in self._prev.items():
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev


def _clear_bonus_rows(client: VacationPlannerTestClient) -> None:
    with client.router.repository.connection() as conn:
        conn.execute("DELETE FROM vacation_option_proposals")
        conn.execute("DELETE FROM flight_itineraries")
        conn.execute("DELETE FROM elal_bonus_availability")


def _flight_row(
    dest: str,
    flight_date: str,
    direction: str,
    *,
    flight_number: str | None = None,
    dep_time: str = "08:00",
    arr_time: str = "11:00",
    econ: int | str = 0,
    prem: int | str = 0,
    biz: int | str = 0,
    econ_pts: int | None = None,
    prem_pts: int | None = None,
    biz_pts: int | None = None,
) -> dict:
    is_out = direction == "OUTBOUND"
    flt = flight_number or ("LY385" if is_out else "LY386")
    row: dict = {
        "origin_iata": "TLV" if is_out else dest,
        "destination_iata": dest,
        "direction": direction,
        "flight_date": flight_date,
        "flight_number": flt,
        "operating_carrier": "LY",
        "departure_time_local": dep_time,
        "arrival_time_local": arr_time,
        "economy_seats": econ,
        "premium_seats": prem,
        "business_seats": biz,
        "source_url": "https://www.elal.com/rbddataclients/#live",
    }
    if econ_pts is not None:
        row["economy_points_per_pax"] = econ_pts
    if prem_pts is not None:
        row["premium_points_per_pax"] = prem_pts
    if biz_pts is not None:
        row["business_points_per_pax"] = biz_pts
    return row


def _sync_rows(
    client: VacationPlannerTestClient,
    rows: list[dict],
    *,
    start_date: str = "2027-04-01",
    end_date: str = "2027-05-31",
) -> None:
    dests = sorted(
        {
            str(
                r["destination_iata"]
                if r["direction"] == "OUTBOUND"
                else r["origin_iata"]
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


def _make_live_stack(
    rows: list[dict],
) -> tuple[
    SQLiteRepository,
    MoECalendarService,
    ElAlRbdDataClientAdapter,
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
    return repo, cal, adapter, planner


def _couple_profile() -> FamilyProfile:
    return FamilyProfile.from_dict(
        {
            "id": "workplace-couple",
            "profile_name": "זוג בדיקה",
            "adults_count": 2,
            "matmid_points_balance": 0,
            "children": [],
        }
    )


def _family_profile() -> FamilyProfile:
    return FamilyProfile.from_dict(
        {
            "id": "moe-family",
            "profile_name": "משפחת בדיקה",
            "adults_count": 2,
            "matmid_points_balance": 0,
            "children": [
                {"child_name": "ילד 1", "child_age_years": 9, "framework_type": "ELEMENTARY_1_3"},
                {"child_name": "ילד 2", "child_age_years": 5, "framework_type": "MUNICIPAL_GAN"},
            ],
        }
    )


class TestOneWayValidationAndDomain(unittest.TestCase):
    def test_constants_and_date_selection_mode_unchanged(self) -> None:
        self.assertEqual(
            SEARCH_DIRECTION_VALUES,
            ("ROUND_TRIP", "OUTBOUND_ONLY", "INBOUND_ONLY"),
        )
        self.assertEqual(MAX_ONE_WAY_WINDOW_DAYS, 31)
        self.assertEqual(
            {e.value for e in DateSelectionMode},
            {"SPECIFIC_DATES", "HOLIDAY_DIRECT_INTENT"},
        )

    def test_domain_from_dict_to_dict_round_trip_and_invalid_values(self) -> None:
        q = FlightSearchQuery.from_dict(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "outbound_only",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-04-10",
                "specific_return_date": "2027-04-10",
                "flex_days_plus_minus": 3,
                "max_workdays_off": 2.0,
            }
        )
        self.assertEqual(q.search_direction, "OUTBOUND_ONLY")
        self.assertEqual(q.flex_days_plus_minus, 0)
        self.assertIsNone(q.max_workdays_off)
        d = q.to_dict()
        self.assertEqual(d["search_direction"], "OUTBOUND_ONLY")
        q2 = FlightSearchQuery.from_dict(d)
        self.assertEqual(q2.search_direction, "OUTBOUND_ONLY")
        self.assertEqual(q2.specific_departure_date, date(2027, 4, 10))
        self.assertEqual(q2.specific_return_date, date(2027, 4, 10))

        # Empty string must be rejected (never silently defaulted via `or`)
        for bad in ("", "INVALID", "BOTH_DIRECTIONS", 123):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad!r}"):
                FlightSearchQuery.from_dict(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "search_direction": bad,
                        "specific_departure_date": "2027-04-10",
                        "specific_return_date": "2027-04-15",
                    }
                )

        # Missing date in OW mode rejected; partial date in ROUND_TRIP still allowed (shortlist_service compat)
        with self.assertRaises(ValueError):
            FlightSearchQuery.from_dict(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "specific_departure_date": "2027-04-10",
                }
            )
        rt_partial = FlightSearchQuery.from_dict(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "specific_departure_date": "2027-04-10",
                "specific_return_date": None,
            }
        )
        self.assertEqual(rt_partial.search_direction, "ROUND_TRIP")

    def test_api_validation_boundaries_and_rt_regression(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            {"ELAL_LIVE_FETCH_ENABLED": "0"}
        ):
            client = VacationPlannerTestClient(db_path=str(Path(tmpdir) / "t.db"))
            _clear_bonus_rows(client)
            _sync_rows(
                client,
                [
                    _flight_row("FCO", "2027-04-11", "OUTBOUND", econ="2+"),
                    _flight_row("FCO", "2027-04-15", "INBOUND", econ="2+"),
                ],
            )

            # Invalid search_direction -> 422
            for bad in ("INVALID", "", 123):
                r = client.post(
                    "/api/v1/vacations/search",
                    json={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "search_direction": bad,
                        "destination_iatas": ["FCO"],
                        "specific_departure_date": "2027-04-11",
                        "specific_return_date": "2027-04-15",
                    },
                )
                self.assertEqual(r.status_code, 422, f"Expected 422 for {bad!r}, got {r.status_code}")

            # Conflict with HOLIDAY_DIRECT_INTENT (explicit & default omitted) -> 422
            for payload in (
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "search_direction": "OUTBOUND_ONLY",
                    "direct_holiday_code": "PESACH",
                    "destination_iatas": ["FCO"],
                },
                {
                    "search_direction": "INBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-11",
                    "specific_return_date": "2027-04-15",
                },
            ):
                r = client.post("/api/v1/vacations/search", json=payload)
                self.assertEqual(r.status_code, 422, r.text)

            # Missing one date in OW mode -> 422
            r_miss = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-11",
                },
            )
            self.assertEqual(r_miss.status_code, 422)

            # ret < dep -> 422
            r_rev = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-15",
                    "specific_return_date": "2027-04-11",
                },
            )
            self.assertEqual(r_rev.status_code, 422)

            # Single-day dep == ret -> 200 (never hits maximizer_engine.py:579-585)
            r_one = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-11",
                    "specific_return_date": "2027-04-11",
                    "flex_days_plus_minus": 4,
                    "max_workdays_off": 0,
                },
            )
            self.assertEqual(r_one.status_code, 200, r_one.text)
            body_one = r_one.json()
            self.assertEqual(body_one["query"]["search_direction"], "OUTBOUND_ONLY")
            self.assertEqual(body_one["query"]["flex_days_plus_minus"], 0)
            self.assertIsNone(body_one["query"]["max_workdays_off"])
            self.assertEqual(body_one["count"], 1)

            # 31 inclusive days (Apr 1..May 1) -> 200
            r_31 = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-01",
                    "specific_return_date": "2027-05-01",
                },
            )
            self.assertEqual(r_31.status_code, 200, r_31.text)
            self.assertEqual(r_31.json()["count"], 1)

            # 32 inclusive days (Apr 1..May 2) -> 422
            r_32 = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-01",
                    "specific_return_date": "2027-05-02",
                },
            )
            self.assertEqual(r_32.status_code, 422, r_32.text)

            # RT regression: dep == ret still rejected (422); omitted search_direction defaults to ROUND_TRIP
            r_rt_eq = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-11",
                    "specific_return_date": "2027-04-11",
                },
            )
            self.assertEqual(r_rt_eq.status_code, 422)

            r_rt_ok = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-11",
                    "specific_return_date": "2027-04-15",
                    "flex_days_plus_minus": 0,
                },
            )
            self.assertEqual(r_rt_ok.status_code, 200, r_rt_ok.text)
            self.assertEqual(r_rt_ok.json()["query"]["search_direction"], "ROUND_TRIP")
            self.assertEqual(r_rt_ok.json()["proposals"][0]["itinerary"]["bonus_direction_coverage"], "BOTH_DIRECTIONS")


class TestOneWaySearchEngineBehavior(unittest.TestCase):
    def test_outbound_and_inbound_isolation_no_rt_leakage_multi_flights_yom_kippur_and_cabins(self) -> None:
        # 2027-10-11 is Yom Kippur (TLV airport closed); seed rows around it AND April 2027
        rows = [
            # In-window April rows (Sun Apr 11..Thu Apr 15 — non-Shabbat weekdays; both directions exist -> must NEVER leak BOTH_DIRECTIONS in OW search!)
            _flight_row("FCO", "2027-04-11", "OUTBOUND", flight_number="LY381", dep_time="07:00", econ="2+", biz=0),
            _flight_row("FCO", "2027-04-11", "OUTBOUND", flight_number="LY385", dep_time="17:00", econ=0, biz="2+"),
            _flight_row("FCO", "2027-04-12", "INBOUND", flight_number="LY386", dep_time="12:00", econ="2+", prem="2+"),
            _flight_row("FCO", "2027-04-15", "INBOUND", flight_number="LY388", dep_time="20:00", biz="2+"),
            # Out-of-window rows
            _flight_row("FCO", "2027-04-08", "OUTBOUND", flight_number="LY381", econ="2+"),
            _flight_row("FCO", "2027-04-18", "OUTBOUND", flight_number="LY381", econ="2+"),
            # Yom Kippur 2027-10-11 (must be excluded) + open day 2027-10-13
            _flight_row("FCO", "2027-10-11", "OUTBOUND", flight_number="LY385", econ="2+"),
            _flight_row("FCO", "2027-10-13", "OUTBOUND", flight_number="LY385", econ="2+"),
        ]
        _repo, _cal, _adapter, planner = _make_live_stack(rows)
        prof = _couple_profile()

        # 1. OUTBOUND_ONLY across Apr 11..15 -> returns BOTH Apr 11 outbound flights, ZERO inbound, ZERO RT
        out_props = planner.search_vacations(
            query_data={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "OUTBOUND_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-04-11",
                "specific_return_date": "2027-04-15",
            },
            profile=prof,
            persist_results=True,
        )
        self.assertEqual(len(out_props), 2)
        flts = sorted(p.itinerary.outbound_legs[0].flight_number for p in out_props)
        self.assertEqual(flts, ["LY381", "LY385"])
        for p in out_props:
            self.assertEqual(p.itinerary.bonus_direction_coverage, "OUTBOUND_ONLY")
            self.assertTrue(p.itinerary.is_one_way)
            self.assertEqual(p.itinerary.one_way_direction, "OUTBOUND")
            self.assertEqual(p.itinerary.departure_date, date(2027, 4, 11))
            self.assertIsNone(p.itinerary.return_date)
            self.assertEqual(p.itinerary.inbound_legs, [])

        # 2. INBOUND_ONLY single day (Apr 12 == Apr 12) with persist_results=True
        in_props = planner.search_vacations(
            query_data={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "INBOUND_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-04-12",
                "specific_return_date": "2027-04-12",
            },
            profile=prof,
            persist_results=True,
        )
        self.assertEqual(len(in_props), 1)
        it_in = in_props[0].itinerary
        self.assertEqual(it_in.bonus_direction_coverage, "INBOUND_ONLY")
        self.assertTrue(it_in.is_one_way)
        self.assertEqual(it_in.one_way_direction, "INBOUND")
        self.assertIsNone(it_in.departure_date)
        self.assertEqual(it_in.return_date, date(2027, 4, 12))
        self.assertEqual(it_in.destination_iata, "FCO")
        self.assertEqual(it_in.outbound_legs, [])
        self.assertEqual(len(it_in.inbound_legs), 1)

        # 3. preferred_cabins=["BUSINESS"] filters to LY385 only (outbound) and LY388 only (inbound)
        biz_out = planner.search_vacations(
            query_data={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "OUTBOUND_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-04-10",
                "specific_return_date": "2027-04-15",
                "preferred_cabins": ["BUSINESS"],
            },
            profile=prof,
        )
        self.assertEqual(len(biz_out), 1)
        self.assertEqual(biz_out[0].itinerary.outbound_legs[0].flight_number, "LY385")
        self.assertEqual(biz_out[0].itinerary.primary_cabin, "BUSINESS")

        biz_in = planner.search_vacations(
            query_data={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "INBOUND_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-04-10",
                "specific_return_date": "2027-04-15",
                "preferred_cabins": ["BUSINESS"],
            },
            profile=prof,
        )
        self.assertEqual(len(biz_in), 1)
        self.assertEqual(biz_in[0].itinerary.inbound_legs[0].flight_number, "LY388")
        self.assertEqual(biz_in[0].itinerary.primary_cabin, "BUSINESS")

        # 4. Yom Kippur (2027-10-11) excluded, 2027-10-13 returned
        yk_props = planner.search_vacations(
            query_data={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "OUTBOUND_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-10-10",
                "specific_return_date": "2027-10-14",
            },
            profile=prof,
        )
        self.assertEqual(
            [p.itinerary.departure_date.isoformat() for p in yk_props],
            ["2027-10-13"],
        )


class TestOneWayV3RankingWithoutPoints(unittest.TestCase):
    def test_v3_sort_order_seats_then_date_no_points_workplace_and_family(self) -> None:
        # Specifically designed to catch any points leakage (including workplace `price_tie`!):
        # - Flight B: Apr 12 (Mon), 2+ seats (full coverage), HIGH points (Business 55,000)
        # - Flight A: Apr 15 (Thu), 2+ seats (full coverage), LOW points (Economy 15,000)
        # - Flight C: Apr 11 (Sun), 1 seat (partial coverage), LOW points (Economy 15,000)
        # v3 expected strict order: B (full, Apr 12) -> A (full, Apr 15) -> C (partial, Apr 11)
        rows = [
            _flight_row("FCO", "2027-04-11", "OUTBOUND", flight_number="LY381", econ=1, econ_pts=15000),
            _flight_row("FCO", "2027-04-12", "OUTBOUND", flight_number="LY385", biz="2+", biz_pts=55000),
            _flight_row("FCO", "2027-04-15", "OUTBOUND", flight_number="LY387", econ="2+", econ_pts=15000),
            _flight_row("FCO", "2027-04-11", "INBOUND", flight_number="LY382", econ=1, econ_pts=15000),
            _flight_row("FCO", "2027-04-12", "INBOUND", flight_number="LY386", biz="2+", biz_pts=55000),
            _flight_row("FCO", "2027-04-15", "INBOUND", flight_number="LY388", econ="2+", econ_pts=15000),
        ]
        _repo, _cal, _adapter, planner = _make_live_stack(rows)

        for prof_name, prof in (("workplace_couple", _couple_profile()), ("moe_family", _family_profile())):
            for sdir, exp_flts in (
                ("OUTBOUND_ONLY", ["LY385", "LY387", "LY381"]),
                ("INBOUND_ONLY", ["LY386", "LY388", "LY382"]),
            ):
                props = planner.search_vacations(
                    query_data={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "search_direction": sdir,
                        "destination_iatas": ["FCO"],
                        "specific_departure_date": "2027-04-11",
                        "specific_return_date": "2027-04-16",
                    },
                    profile=prof,
                )
                got_flts = [
                    (
                        p.itinerary.outbound_legs[0].flight_number
                        if sdir == "OUTBOUND_ONLY"
                        else p.itinerary.inbound_legs[0].flight_number
                    )
                    for p in props
                ]
                self.assertEqual(
                    got_flts,
                    exp_flts,
                    f"v3 points-free ranking failed for {prof_name}/{sdir}: got {got_flts}",
                )


class TestOneWayCapAndTotalProposalsBeforeCap(unittest.TestCase):
    def test_single_dest_42_proposals_capped_at_36_with_total_before_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            {"ELAL_LIVE_FETCH_ENABLED": "0"}
        ):
            client = VacationPlannerTestClient(db_path=str(Path(tmpdir) / "t.db"))
            _clear_bonus_rows(client)
            start = date(2027, 4, 1)
            rows: list[dict] = []
            # Pick 21 non-Shabbat (Sun..Thu) dates in Apr 1..May 1 * 2 flights/day = 42 outbound flights
            non_shabbat_dates: list[str] = []
            for offset in range(31):
                cand = start + timedelta(days=offset)
                if cand.weekday() in (4, 5):  # skip Fri/Sat
                    continue
                non_shabbat_dates.append(cand.isoformat())
                if len(non_shabbat_dates) == 21:
                    break
            self.assertEqual(len(non_shabbat_dates), 21)
            for d_iso in non_shabbat_dates:
                rows.append(
                    _flight_row("FCO", d_iso, "OUTBOUND", flight_number="LY381", dep_time="08:00", econ="2+")
                )
                rows.append(
                    _flight_row("FCO", d_iso, "OUTBOUND", flight_number="LY385", dep_time="17:00", econ="2+")
                )
            _sync_rows(client, rows)

            r = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-01",
                    "specific_return_date": "2027-05-01",
                },
            )
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(data["count"], 36)
            self.assertEqual(len(data["proposals"]), 36)
            self.assertEqual(data["total_proposals_before_cap"], 42)
            # Returned 36 are strictly the earliest 18 seeded days, 2 flights/day
            dates = [p["itinerary"]["departure_date"] for p in data["proposals"]]
            self.assertEqual(dates, sorted(dates))
            self.assertEqual(dates[0], non_shabbat_dates[0])
            self.assertEqual(dates[-1], non_shabbat_dates[17])

            # Small window (first 3 seeded days -> 6 flights) -> total_proposals_before_cap == 6 == count
            r_small = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": non_shabbat_dates[0],
                    "specific_return_date": non_shabbat_dates[2],
                },
            )
            self.assertEqual(r_small.status_code, 200)
            self.assertEqual(r_small.json()["count"], 6)
            self.assertEqual(r_small.json()["total_proposals_before_cap"], 6)

            # Zero results -> total_proposals_before_cap == 0
            r_zero = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "INBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-01",
                    "specific_return_date": "2027-04-05",
                },
            )
            self.assertEqual(r_zero.status_code, 200)
            self.assertEqual(r_zero.json()["count"], 0)
            self.assertEqual(r_zero.json()["total_proposals_before_cap"], 0)

    def test_anywhere_40_distinct_destinations_capped_at_36_distinct(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            {"ELAL_LIVE_FETCH_ENABLED": "0"}
        ):
            client = VacationPlannerTestClient(db_path=str(Path(tmpdir) / "t.db"))
            _clear_bonus_rows(client)
            all_dests = [d for d in sorted(DESTINATION_CATALOG.keys()) if len(d) == 3][:40]
            self.assertEqual(len(all_dests), 40)
            rows = [
                _flight_row(dest, "2027-04-12", "OUTBOUND", flight_number=f"LY{100 + idx}", econ="2+")
                for idx, dest in enumerate(all_dests)
            ]
            _sync_rows(client, rows)

            r = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["ANYWHERE"],
                    "specific_departure_date": "2027-04-10",
                    "specific_return_date": "2027-04-15",
                },
            )
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(data["count"], 36)
            self.assertEqual(data["total_proposals_before_cap"], 40)
            returned_dests = {p["itinerary"]["destination_iata"] for p in data["proposals"]}
            self.assertEqual(len(returned_dests), 36)


class TestOneWayZeroBonusAlertFavoritesAndAnalytics(unittest.TestCase):
    def test_zero_bonus_alert_suggestion_favorites_and_analytics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            {
                "ELAL_LIVE_FETCH_ENABLED": "0",
                "VACATION_PLANNER_AUTH_TEST_MODE": "1",
                "VACATION_PLANNER_ADMIN_EMAILS": "admin@gmail.com",
            }
        ):
            client = VacationPlannerTestClient(db_path=str(Path(tmpdir) / "t.db"))
            _clear_bonus_rows(client)
            _sync_rows(
                client,
                [
                    _flight_row("FCO", "2027-04-12", "OUTBOUND", flight_number="LY385", econ="2+", biz="2+"),
                    _flight_row("ATH", "2027-04-14", "INBOUND", flight_number="LY542", prem="2+"),
                ],
            )

            # Authenticate as regular traveler user for searches, alerts, and favorites
            r_login = client.post(
                "/api/v1/auth/test-login",
                json={"email": "traveler@gmail.com", "name": "Traveler Tester"},
            )
            self.assertEqual(r_login.status_code, 200)
            csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
            auth_hdrs = {
                "X-CSRF-Token": csrf,
                "User-Agent": BROWSER_UA,
                "X-Forwarded-For": "203.0.113.44",
            }

            # 1. Zero-result OUTBOUND_ONLY single-day with BUSINESS cabin -> suggestion carries direction, single-day window, cabin
            r_z_out = client.post(
                "/api/v1/vacations/search",
                headers=auth_hdrs,
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["LHR"],
                    "specific_departure_date": "2027-04-20",
                    "specific_return_date": "2027-04-20",
                    "preferred_cabins": ["BUSINESS"],
                },
            )
            self.assertEqual(r_z_out.status_code, 200, r_z_out.text)
            sug_out = r_z_out.json()["zero_bonus_alert_suggestion"]
            self.assertEqual(sug_out["match_direction"], "OUTBOUND_ONLY")
            self.assertEqual(sug_out["window_start_date"], "2027-04-20")
            self.assertEqual(sug_out["window_end_date"], "2027-04-20")
            self.assertEqual(sug_out["preferred_cabins"], ["BUSINESS"])

            # Creating an alert directly from the suggestion succeeds
            r_al = client.post(
                "/api/v1/alerts",
                headers=auth_hdrs,
                json={
                    "destination_iatas": sug_out["destination_iatas"],
                    "date_selection_mode": sug_out["date_selection_mode"],
                    "window_start_date": sug_out["window_start_date"],
                    "window_end_date": sug_out["window_end_date"],
                    "required_seats": sug_out["required_seats"],
                    "match_direction": sug_out["match_direction"],
                    "preferred_cabins": sug_out["preferred_cabins"],
                    "notify_email": False,
                },
            )
            self.assertIn(r_al.status_code, (200, 201), r_al.text)

            # 2. Zero-result INBOUND_ONLY multi-day -> suggestion carries INBOUND_ONLY
            r_z_in = client.post(
                "/api/v1/vacations/search",
                headers=auth_hdrs,
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "INBOUND_ONLY",
                    "destination_iatas": ["LHR"],
                    "specific_departure_date": "2027-04-20",
                    "specific_return_date": "2027-04-24",
                },
            )
            self.assertEqual(r_z_in.status_code, 200)
            sug_in = r_z_in.json()["zero_bonus_alert_suggestion"]
            self.assertEqual(sug_in["match_direction"], "INBOUND_ONLY")
            self.assertEqual(sug_in["window_start_date"], "2027-04-20")
            self.assertEqual(sug_in["window_end_date"], "2027-04-24")

            # 3. Favorites round-trip for OUTBOUND_ONLY (BUSINESS) and INBOUND_ONLY (PREMIUM)
            r_ow_out = client.post(
                "/api/v1/vacations/search",
                headers={**auth_hdrs, "X-Search-Trigger": "autoload"},
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-12",
                    "specific_return_date": "2027-04-12",
                    "preferred_cabins": ["BUSINESS"],
                },
            )
            self.assertEqual(r_ow_out.status_code, 200)
            p_out = r_ow_out.json()["proposals"][0]
            r_fav_out = client.post(
                "/api/v1/favorites",
                headers=auth_hdrs,
                json={"proposal_snapshot": p_out, "search_query": r_ow_out.json()["query"]},
            )
            self.assertIn(r_fav_out.status_code, (200, 201), r_fav_out.text)

            r_ow_in = client.post(
                "/api/v1/vacations/search",
                headers=auth_hdrs,
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "INBOUND_ONLY",
                    "destination_iatas": ["ATH"],
                    "specific_departure_date": "2027-04-14",
                    "specific_return_date": "2027-04-14",
                    "preferred_cabins": ["PREMIUM"],
                },
            )
            self.assertEqual(r_ow_in.status_code, 200)
            p_in = r_ow_in.json()["proposals"][0]
            r_fav_in = client.post(
                "/api/v1/favorites",
                headers=auth_hdrs,
                json={"proposal_snapshot": p_in, "search_query": r_ow_in.json()["query"]},
            )
            self.assertIn(r_fav_in.status_code, (200, 201), r_fav_in.text)

            r_favs = client.get("/api/v1/favorites", headers=auth_hdrs)
            self.assertEqual(r_favs.status_code, 200, r_favs.text)
            favs = r_favs.json()["items"]
            self.assertEqual(len(favs), 2)
            by_dest = {f["destination_iata"]: f for f in favs}
            self.assertTrue(by_dest["FCO"]["is_bookable"])
            self.assertEqual(by_dest["FCO"]["primary_cabin"], "BUSINESS")
            self.assertEqual(by_dest["FCO"]["live_proposal"]["itinerary"]["bonus_direction_coverage"], "OUTBOUND_ONLY")
            self.assertTrue(by_dest["ATH"]["is_bookable"])
            self.assertEqual(by_dest["ATH"]["primary_cabin"], "PREMIUM")
            self.assertEqual(by_dest["ATH"]["live_proposal"]["itinerary"]["bonus_direction_coverage"], "INBOUND_ONLY")

            # 4. ROUND_TRIP unfiltered search for metadata baseline
            r_rt = client.post(
                "/api/v1/vacations/search",
                headers=auth_hdrs,
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-04-12",
                    "specific_return_date": "2027-04-16",
                },
            )
            self.assertEqual(r_rt.status_code, 200)

            # Verify usage_events rows + autoload exclusion in admin KPI
            with client.router.repository.connection() as conn:
                ev_rows = conn.execute(
                    "SELECT date_selection_mode, metadata_json FROM usage_events "
                    "WHERE event_type = 'search_executed' ORDER BY id ASC"
                ).fetchall()
            self.assertEqual(len(ev_rows), 5)
            for row in ev_rows:
                self.assertEqual(row["date_selection_mode"], "SPECIFIC_DATES")
            metas = [json.loads(r["metadata_json"] or "{}") for r in ev_rows]
            # 1st: OUTBOUND_ONLY + BUSINESS
            self.assertEqual(metas[0], {"preferred_cabins": ["BUSINESS"], "search_direction": "OUTBOUND_ONLY"})
            # 2nd: INBOUND_ONLY
            self.assertEqual(metas[1], {"search_direction": "INBOUND_ONLY"})
            # 3rd: autoload + OUTBOUND_ONLY + BUSINESS
            self.assertEqual(
                metas[2],
                {"trigger": "autoload", "preferred_cabins": ["BUSINESS"], "search_direction": "OUTBOUND_ONLY"},
            )
            # 4th: INBOUND_ONLY + PREMIUM
            self.assertEqual(metas[3], {"preferred_cabins": ["PREMIUM"], "search_direction": "INBOUND_ONLY"})
            # 5th: ROUND_TRIP unfiltered -> {}
            self.assertEqual(metas[4], {})

            # Switch to admin session to query analytics summary KPI
            r_adm_login = client.post(
                "/api/v1/auth/test-login",
                json={"email": "admin@gmail.com", "name": "Admin Tester"},
            )
            self.assertEqual(r_adm_login.status_code, 200)
            r_adm = client.get("/api/v1/admin/analytics/summary?range=30d")
            self.assertEqual(r_adm.status_code, 200, r_adm.text)
            # 4 non-autoload searches (autoload excluded!)
            self.assertEqual(r_adm.json()["kpis"]["total_searches"], 4)


if __name__ == "__main__":
    unittest.main()

"""Unit & API tests for Stage 2 (Feature 2: Bonus Cabin Filter & primary_cabin fix).

Covers:
1. Business-only and Premium-only filtering (seats, points, coverage, primary_cabin).
2. Exhaustive 7 non-empty cabin subsets x all 6 bonus strategies + Layer 2 one-way sweep
   + COMMERCIAL_CASH_ONLY invariant + exact Google Flights URL cabin phrases on BOTH
   elal_google_flights_url and elal_google_flights_single_adult_url.
3. Canonical family hybrid Business favorite save + live recheck staying Business.
4. `search_executed` analytics `metadata_json` (`preferred_cabins` + preserved `trigger`
   + exclusion from `total_searches` KPI + `_sanitize_metadata` list PII protection).
"""

from __future__ import annotations

import itertools
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from backend.app.analytics_service import AnalyticsError, AnalyticsService
from backend.app.main import VacationPlannerTestClient
from backend.app.planner_synthesizer.bonus_planner_service import (
    MultiClubWalletAllocationEngine,
)
from backend.app.schemas.domain import (
    ChildFramework,
    ElAlBonusAvailability,
    FamilyProfile,
)

DEP = "2027-04-14"
RET = "2027-04-20"
ALL_CABINS = ("ECONOMY", "PREMIUM", "BUSINESS")
BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _clear_bonus_rows(client: VacationPlannerTestClient) -> None:
    with client.router.repository.connection() as conn:
        conn.execute("DELETE FROM vacation_option_proposals")
        conn.execute("DELETE FROM flight_itineraries")
        conn.execute("DELETE FROM elal_bonus_availability")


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


def _award(
    *,
    direction: str,
    airport: str = "FCO",
    flight_number: str | None = None,
    flight_date: str | None = None,
    economy_seats: int = 0,
    economy_points: int | None = None,
    premium_seats: int = 0,
    premium_points: int | None = None,
    business_seats: int = 0,
    business_points: int | None = None,
    live: bool = True,
) -> ElAlBonusAvailability:
    is_out = direction == "OUTBOUND"
    flt = flight_number or ("LY385" if is_out else "LY386")
    day = flight_date or (DEP if is_out else RET)
    return ElAlBonusAvailability(
        id=f"{flt}_{day}_{airport}",
        flight_number=flt,
        operating_carrier="LY",
        origin_iata="TLV" if is_out else airport,
        destination_iata=airport if is_out else "TLV",
        direction=direction,
        flight_date=day,
        departure_time_local="08:00" if is_out else "14:00",
        arrival_time_local="10:45" if is_out else "18:30",
        economy_award_seats=economy_seats,
        economy_seats_is_two_plus=economy_seats >= 2,
        economy_points_per_pax=economy_points if economy_points is not None else (15000 if economy_seats > 0 else None),
        premium_award_seats=premium_seats,
        premium_seats_is_two_plus=premium_seats >= 2,
        premium_points_per_pax=premium_points if premium_points is not None else (32000 if premium_seats > 0 else None),
        business_award_seats=business_seats,
        business_seats_is_two_plus=business_seats >= 2,
        business_points_per_pax=business_points if business_points is not None else (55000 if business_seats > 0 else None),
        source_url=(
            "https://www.elal.com/rbddataclients/#live"
            if live
            else "https://www.elal.com/rbddataclients/"
        ),
        fetched_at="2026-11-28T10:00:00Z",
        expires_at="2029-12-31T00:00:00Z",
    )


def _sync_rows(client: VacationPlannerTestClient, rows: list[dict]) -> None:
    dests = sorted({str(r["destination_iata"]).upper() for r in rows})
    resp = client.post(
        "/api/v1/elal-bonus/sync",
        json={
            "origin": "TLV",
            "destinations": dests,
            "start_date": "2027-04-01",
            "end_date": "2027-05-31",
            "force_refresh": True,
            "rbd_payload": rows,
        },
    )
    assert resp.status_code == 200, f"Sync failed: {resp.status_code} {resp.text}"


def _flight_row(
    dest: str,
    flight_date: str,
    direction: str,
    *,
    econ: int | str = 0,
    prem: int | str = 0,
    biz: int | str = 0,
    flight_number: str | None = None,
) -> dict:
    is_out = direction == "OUTBOUND"
    flt = flight_number or ("LY385" if is_out else "LY386")
    return {
        "flight_number": flt,
        "operating_carrier": "LY",
        "origin_iata": "TLV" if is_out else dest,
        "destination_iata": dest,
        "direction": direction,
        "flight_date": flight_date,
        "departure_time_local": "08:00" if is_out else "14:00",
        "arrival_time_local": "10:45" if is_out else "18:30",
        "economy_seats": econ,
        "premium_seats": prem,
        "business_seats": biz,
        "source_url": "https://www.elal.com/rbddataclients/#live",
    }


def _family_profile(adults: int = 2, children_ages: tuple[int, ...] = (8, 5)) -> FamilyProfile:
    return FamilyProfile(
        adults_count=adults,
        matmid_points_balance=0,
        children=[
            ChildFramework(
                child_name=f"Child {i + 1}",
                child_age_years=age,
                framework_type="ELEMENTARY_1_3",
            )
            for i, age in enumerate(children_ages)
        ],
    )


class TestCabinFilterBusinessAndPremiumOnly(unittest.TestCase):
    def test_business_only_and_premium_only_filtering_via_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}):
            db_path = str(Path(tmpdir) / "cabin_filter.db")
            client = VacationPlannerTestClient(db_path=db_path)
            _clear_bonus_rows(client)
            _sync_rows(
                client,
                [
                    # FCO has 2+ Economy, 1 Premium out (0 in), and 1 Business out + 1 Business in
                    _flight_row("FCO", DEP, "OUTBOUND", econ="2+", prem=1, biz=1, flight_number="LY385"),
                    _flight_row("FCO", RET, "INBOUND", econ="2+", prem=0, biz=1, flight_number="LY386"),
                ],
            )

            base_payload = {
                "date_selection_mode": "SPECIFIC_DATES",
                "airline_selection_mode": "EL_AL_ONLY",
                "enabled_loyalty_programs": ["ELAL_MATMID"],
                "matmid_points_balance": 0,
                "inline_profile": {
                    "adults_count": 2,
                    "matmid_points_balance": 0,
                    "children": [{"child_age_years": 8, "framework_type": "ELEMENTARY_1_3"}],
                },
                "destination_iatas": ["ROM"],
                "specific_departure_date": DEP,
                "specific_return_date": RET,
                "flex_days_plus_minus": 0,
            }

            # 1. Business-only search (3 seated pax, 1 biz seat each way -> HYBRID_BONUS_PLUS_CASH)
            r_biz = client.post(
                "/api/v1/vacations/search",
                json={**base_payload, "preferred_cabins": ["BUSINESS"]},
            )
            self.assertEqual(r_biz.status_code, 200)
            biz_props = r_biz.json()["proposals"]
            self.assertGreaterEqual(len(biz_props), 1)
            it_biz = biz_props[0]["itinerary"]
            self.assertEqual(it_biz["primary_cabin"], "BUSINESS")
            self.assertEqual(it_biz["bonus_direction_coverage"], "BOTH_DIRECTIONS")
            self.assertEqual(it_biz["outbound_bonus_seats"], 1)
            self.assertEqual(it_biz["inbound_bonus_seats"], 1)
            self.assertIn("business+class", it_biz["elal_google_flights_url"])
            self.assertIn("business+class", it_biz["elal_google_flights_single_adult_url"])
            self.assertNotIn("premium+economy", it_biz["elal_google_flights_url"])

            # 2. Premium-only search (1 prem out, 0 prem in -> OUTBOUND_ONLY; ignores Economy & Business)
            r_prem = client.post(
                "/api/v1/vacations/search",
                json={**base_payload, "preferred_cabins": ["PREMIUM"]},
            )
            self.assertEqual(r_prem.status_code, 200)
            prem_props = r_prem.json()["proposals"]
            self.assertGreaterEqual(len(prem_props), 1)
            it_prem = prem_props[0]["itinerary"]
            self.assertEqual(it_prem["primary_cabin"], "PREMIUM")
            self.assertEqual(it_prem["bonus_direction_coverage"], "OUTBOUND_ONLY")
            self.assertEqual(it_prem["outbound_bonus_seats"], 1)
            self.assertIn(it_prem["inbound_bonus_seats"], (0, None))
            self.assertIn("premium+economy", it_prem["elal_google_flights_url"])
            self.assertIn("premium+economy", it_prem["elal_google_flights_single_adult_url"])
            self.assertNotIn("business+class", it_prem["elal_google_flights_url"])

            # 3. Default omitted preferred_cabins matches explicit all-3 cabins identically
            r_default = client.post("/api/v1/vacations/search", json=base_payload)
            r_all3 = client.post(
                "/api/v1/vacations/search",
                json={**base_payload, "preferred_cabins": ["ECONOMY", "PREMIUM", "BUSINESS"]},
            )
            self.assertEqual(r_default.status_code, 200)
            self.assertEqual(r_all3.status_code, 200)
            d_props = r_default.json()["proposals"]
            a_props = r_all3.json()["proposals"]
            self.assertEqual(len(d_props), len(a_props))
            for dp, ap in zip(d_props, a_props):
                self.assertEqual(dp["itinerary"]["primary_cabin"], ap["itinerary"]["primary_cabin"])
                self.assertEqual(dp["itinerary"]["outbound_bonus_seats"], ap["itinerary"]["outbound_bonus_seats"])
                self.assertEqual(dp["itinerary"]["inbound_bonus_seats"], ap["itinerary"]["inbound_bonus_seats"])


class TestPrimaryCabinExhaustiveMatrix(unittest.TestCase):
    def _assert_google_flights_cabin_url(self, itin_dict: dict) -> None:
        cab = itin_dict["primary_cabin"]
        for url_key in ("elal_google_flights_url", "elal_google_flights_single_adult_url"):
            url = str(itin_dict.get(url_key) or "")
            self.assertTrue(url, f"Expected non-empty {url_key}")
            if cab == "BUSINESS":
                self.assertIn("business+class", url, f"{url_key} missing business+class for BUSINESS: {url}")
                self.assertNotIn("premium+economy", url)
            elif cab == "PREMIUM":
                self.assertIn("premium+economy", url, f"{url_key} missing premium+economy for PREMIUM: {url}")
                self.assertNotIn("business+class", url)
            else:
                self.assertNotIn("business+class", url, f"{url_key} leaked business+class for ECONOMY: {url}")
                self.assertNotIn("premium+economy", url, f"{url_key} leaked premium+economy for ECONOMY: {url}")

    def test_exhaustive_7_subsets_all_strategies_and_seat_matrices(self) -> None:
        engine = MultiClubWalletAllocationEngine()
        profile = _family_profile(adults=2, children_ages=(9, 6))  # 4 seated pax

        all_subsets = [
            list(combo)
            for r in (1, 2, 3)
            for combo in itertools.combinations(ALL_CABINS, r)
        ]
        self.assertEqual(len(all_subsets), 7)

        bonus_strategies = (
            "FULL_BONUS_SAME_CABIN",
            "SPLIT_CABIN_BONUS",
            "HYBRID_BONUS_PLUS_CASH",
            "ONE_WAY_BONUS_ONE_WAY_CASH",
            "CASH_AND_POINTS",
            "MULTI_CLUB_PER_PASSENGER_SPLIT",
        )

        # Compact but thorough seat matrices covering 0/1/2 seats across cabins & directions
        seat_cases = [
            ((2, 0, 0), (2, 0, 0)),
            ((0, 2, 0), (0, 2, 0)),
            ((0, 0, 2), (0, 0, 2)),
            ((2, 1, 1), (2, 1, 1)),
            ((0, 1, 1), (0, 1, 1)),
            ((2, 0, 1), (2, 0, 1)),
            ((2, 1, 0), (2, 0, 1)),
            ((0, 0, 1), (0, 0, 0)),
            ((0, 0, 0), (0, 1, 0)),
            ((0, 2, 2), (0, 0, 1)),
            ((1, 1, 1), (0, 0, 1)),
        ]

        checked_results = 0
        for subset in all_subsets:
            for (oe, op, ob), (ie, ip, ib) in seat_cases:
                out_aw = (
                    _award(direction="OUTBOUND", airport="FCO", economy_seats=oe, premium_seats=op, business_seats=ob)
                    if (oe or op or ob)
                    else None
                )
                in_aw = (
                    _award(direction="INBOUND", airport="FCO", economy_seats=ie, premium_seats=ip, business_seats=ib)
                    if (ie or ip or ib)
                    else None
                )
                for strat in bonus_strategies:
                    res = engine.allocate_family_tickets(
                        profile=profile,
                        outbound_award=out_aw,
                        inbound_award=in_aw,
                        cash_benchmark_per_pax=450.0,
                        strategy=strat,
                        preferred_cabins=subset,
                        enabled_programs=["ELAL_MATMID", "OTHER_CLUB"],
                        fallback_departure_date=date.fromisoformat(DEP),
                        fallback_return_date=date.fromisoformat(RET),
                    )
                    if res is None:
                        continue
                    checked_results += 1
                    if res["utilizes_elal_bonus"]:
                        self.assertIn(
                            res["primary_cabin"],
                            subset,
                            f"primary_cabin={res['primary_cabin']} leaked outside subset={subset} "
                            f"for strat={strat} seats={(oe, op, ob)}/{(ie, ip, ib)}",
                        )
                    self._assert_google_flights_cabin_url(res)

                # Open-Jaw variant for ONE_WAY_BONUS_ONE_WAY_CASH (return_origin_iata != dest_iata)
                oj_in_aw = (
                    _award(
                        direction="INBOUND",
                        airport="MXP",
                        flight_number="LY382",
                        economy_seats=ie,
                        premium_seats=ip,
                        business_seats=ib,
                    )
                    if (ie or ip or ib)
                    else None
                )
                oj_res = engine.allocate_family_tickets(
                    profile=profile,
                    outbound_award=out_aw,
                    inbound_award=oj_in_aw,
                    cash_benchmark_per_pax=450.0,
                    strategy="ONE_WAY_BONUS_ONE_WAY_CASH",
                    preferred_cabins=subset,
                    enabled_programs=["ELAL_MATMID"],
                    fallback_departure_date=date.fromisoformat(DEP),
                    fallback_return_date=date.fromisoformat(RET),
                )
                if oj_res is not None:
                    checked_results += 1
                    if oj_res["utilizes_elal_bonus"]:
                        self.assertIn(oj_res["primary_cabin"], subset)
                    self._assert_google_flights_cabin_url(oj_res)

            # COMMERCIAL_CASH_ONLY must stay ECONOMY even when ECONOMY not in subset
            cash_res = engine.allocate_family_tickets(
                profile=profile,
                outbound_award=_award(direction="OUTBOUND", airport="FCO", economy_seats=0, business_seats=0),
                inbound_award=_award(direction="INBOUND", airport="FCO", economy_seats=0, business_seats=0),
                cash_benchmark_per_pax=450.0,
                strategy="COMMERCIAL_CASH_ONLY",
                preferred_cabins=subset,
                enabled_programs=["ELAL_MATMID"],
                fallback_departure_date=date.fromisoformat(DEP),
                fallback_return_date=date.fromisoformat(RET),
            )
            self.assertIsNotNone(cash_res)
            self.assertFalse(cash_res["utilizes_elal_bonus"])
            self.assertEqual(cash_res["primary_cabin"], "ECONOMY")
            self._assert_google_flights_cabin_url(cash_res)

        self.assertGreater(checked_results, 100)

    def test_layer2_one_way_sweep_respects_preferred_cabins_and_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}):
            db_path = str(Path(tmpdir) / "layer2_cabin.db")
            client = VacationPlannerTestClient(db_path=db_path)
            _clear_bonus_rows(client)
            # ATH has outbound-only 1 Business seat + 2+ Economy seats; no inbound at all
            _sync_rows(
                client,
                [
                    _flight_row("ATH", DEP, "OUTBOUND", econ="2+", prem=0, biz=1, flight_number="LY541"),
                ],
            )
            for subset, expected_cabin in (
                (["BUSINESS"], "BUSINESS"),
                (["PREMIUM", "BUSINESS"], "BUSINESS"),
            ):
                resp = client.post(
                    "/api/v1/vacations/search",
                    json={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "enabled_loyalty_programs": ["ELAL_MATMID"],
                        "matmid_points_balance": 0,
                        "inline_profile": {
                            "adults_count": 2,
                            "matmid_points_balance": 0,
                            "children": [],
                        },
                        "destination_iatas": ["ATH"],
                        "specific_departure_date": DEP,
                        "specific_return_date": RET,
                        "flex_days_plus_minus": 0,
                        "preferred_cabins": subset,
                    },
                )
                self.assertEqual(resp.status_code, 200)
                props = resp.json()["proposals"]
                self.assertGreaterEqual(len(props), 1)
                for p in props:
                    it = p["itinerary"]
                    self.assertEqual(it["bonus_direction_coverage"], "OUTBOUND_ONLY")
                    self.assertEqual(it["primary_cabin"], expected_cabin)
                    self._assert_google_flights_cabin_url(it)


class TestHybridBusinessFavoriteLiveRecheck(unittest.TestCase):
    def test_hybrid_business_family_favorite_stays_business_on_live_recheck(self) -> None:
        env = {
            "VACATION_PLANNER_AUTH_TEST_MODE": "1",
            "ELAL_LIVE_FETCH_ENABLED": "0",
        }
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(env):
            db_path = str(Path(tmpdir) / "fav_biz.db")
            client = VacationPlannerTestClient(db_path=db_path)
            _clear_bonus_rows(client)

            # Seed FCO with 2+ Economy AND 1 Business seat each way
            _sync_rows(
                client,
                [
                    _flight_row("FCO", DEP, "OUTBOUND", econ="2+", prem=0, biz=1, flight_number="LY385"),
                    _flight_row("FCO", RET, "INBOUND", econ="2+", prem=0, biz=1, flight_number="LY386"),
                ],
            )

            # Sign in and save family profile (2 adults + 1 child = 3 seated pax)
            r_login = client.post(
                "/api/v1/auth/test-login",
                json={"email": "bizfamily@gmail.com", "display_name": "Biz Family"},
            )
            self.assertEqual(r_login.status_code, 200, r_login.text)
            csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
            hdrs = {"X-CSRF-Token": csrf}

            r_prof = client.put(
                "/api/v1/profile",
                json={
                    "adults_count": 2,
                    "matmid_points_balance": 0,
                    "children": [{"child_age_years": 8, "framework_type": "ELEMENTARY_1_3"}],
                },
                headers=hdrs,
            )
            self.assertEqual(r_prof.status_code, 200)

            # Search with Business only -> hybrid Business proposal
            r_search = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "enabled_loyalty_programs": ["ELAL_MATMID"],
                    "matmid_points_balance": 0,
                    "destination_iatas": ["ROM"],
                    "specific_departure_date": DEP,
                    "specific_return_date": RET,
                    "flex_days_plus_minus": 0,
                    "preferred_cabins": ["BUSINESS"],
                },
            )
            self.assertEqual(r_search.status_code, 200)
            props = r_search.json()["proposals"]
            self.assertGreaterEqual(len(props), 1)
            prop = props[0]
            self.assertEqual(prop["itinerary"]["primary_cabin"], "BUSINESS")
            self.assertEqual(prop["itinerary"]["fulfillment_strategy"], "HYBRID_BONUS_PLUS_CASH")
            self.assertEqual(prop["itinerary"]["outbound_bonus_seats"], 1)
            self.assertEqual(prop["itinerary"]["inbound_bonus_seats"], 1)

            # Save favorite with preferred_cabins attached on snapshot (mirroring m6_features.js)
            snap = dict(prop)
            snap["preferred_cabins"] = ["BUSINESS"]
            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": snap, "user_note": "Business trip"},
                headers=hdrs,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)

            # Live recheck via GET /api/v1/favorites
            r_favs = client.get("/api/v1/favorites")
            self.assertEqual(r_favs.status_code, 200)
            favs = r_favs.json()["items"]
            self.assertEqual(len(favs), 1)
            fav = favs[0]
            self.assertEqual(fav["primary_cabin"], "BUSINESS")
            self.assertEqual(fav["live_availability_status"], "AVAILABLE")
            self.assertTrue(fav["is_bookable"])
            self.assertEqual(fav["live_outbound_seats"], 1)
            self.assertEqual(fav["live_inbound_seats"], 1)
            live_it = fav["live_proposal"]["itinerary"]
            self.assertEqual(live_it["primary_cabin"], "BUSINESS")
            self.assertIn("business+class", live_it["elal_google_flights_url"])
            self.assertIn("business+class", live_it["elal_google_flights_single_adult_url"])

            # Now remove Business seats while leaving Economy 2+ intact -> favorite MUST NOT fall back to Economy!
            _clear_bonus_rows(client)
            _sync_rows(
                client,
                [
                    _flight_row("FCO", DEP, "OUTBOUND", econ="2+", prem=0, biz=0, flight_number="LY385"),
                    _flight_row("FCO", RET, "INBOUND", econ="2+", prem=0, biz=0, flight_number="LY386"),
                ],
            )
            r_favs_after = client.get("/api/v1/favorites")
            self.assertEqual(r_favs_after.status_code, 200)
            fav_after = r_favs_after.json()["items"][0]
            self.assertEqual(fav_after["primary_cabin"], "BUSINESS")
            self.assertFalse(fav_after["is_bookable"])
            self.assertEqual(fav_after["live_outbound_seats"], 0)
            self.assertEqual(fav_after["live_inbound_seats"], 0)


class TestSearchExecutedAnalyticsMetadata(unittest.TestCase):
    def test_search_executed_metadata_and_autoload_kpi_exclusion(self) -> None:
        env = {
            "VACATION_PLANNER_AUTH_TEST_MODE": "1",
            "VACATION_PLANNER_ADMIN_EMAILS": "admin@gmail.com",
            "ELAL_LIVE_FETCH_ENABLED": "0",
        }
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(env):
            db_path = str(Path(tmpdir) / "analytics_cabin.db")
            client = VacationPlannerTestClient(db_path=db_path)
            _clear_bonus_rows(client)
            _sync_rows(
                client,
                [
                    _flight_row("FCO", DEP, "OUTBOUND", econ="2+", prem=1, biz=1, flight_number="LY385"),
                    _flight_row("FCO", RET, "INBOUND", econ="2+", prem=1, biz=1, flight_number="LY386"),
                ],
            )

            base_payload = {
                "date_selection_mode": "SPECIFIC_DATES",
                "airline_selection_mode": "EL_AL_ONLY",
                "enabled_loyalty_programs": ["ELAL_MATMID"],
                "matmid_points_balance": 0,
                "inline_profile": {"adults_count": 2, "matmid_points_balance": 0, "children": []},
                "destination_iatas": ["ROM"],
                "specific_departure_date": DEP,
                "specific_return_date": RET,
                "flex_days_plus_minus": 0,
            }
            browser_hdrs = {"User-Agent": BROWSER_UA, "X-Forwarded-For": "198.51.100.77"}

            # 1. Unfiltered search -> metadata_json == "{}"
            self.assertEqual(
                client.post(
                    "/api/v1/vacations/search",
                    json=base_payload,
                    headers=browser_hdrs,
                    remote_addr="127.0.0.1",
                ).status_code,
                200,
            )
            # 2. Filtered search (user-initiated) -> {"preferred_cabins":["BUSINESS"]}
            self.assertEqual(
                client.post(
                    "/api/v1/vacations/search",
                    json={**base_payload, "preferred_cabins": ["BUSINESS"]},
                    headers=browser_hdrs,
                    remote_addr="127.0.0.1",
                ).status_code,
                200,
            )
            # 3. Filtered search with X-Search-Trigger: autoload -> {"trigger":"autoload","preferred_cabins":["BUSINESS"]}
            self.assertEqual(
                client.post(
                    "/api/v1/vacations/search",
                    json={**base_payload, "preferred_cabins": ["BUSINESS"]},
                    headers={**browser_hdrs, "X-Search-Trigger": "autoload"},
                    remote_addr="127.0.0.1",
                ).status_code,
                200,
            )

            with sqlite3.connect(db_path) as conn:
                rows = conn.execute(
                    "SELECT metadata_json FROM usage_events WHERE event_type = 'search_executed' ORDER BY id ASC"
                ).fetchall()
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0][0], "{}")
            self.assertEqual(json.loads(rows[1][0]), {"preferred_cabins": ["BUSINESS"]})
            self.assertEqual(
                json.loads(rows[2][0]),
                {"trigger": "autoload", "preferred_cabins": ["BUSINESS"]},
            )

            # Verify admin total_searches KPI still excludes the autoload search (should be 2, not 3)
            admin_client = VacationPlannerTestClient(db_path=db_path)
            r_login = admin_client.post(
                "/api/v1/auth/test-login",
                json={"email": "admin@gmail.com", "display_name": "Admin"},
            )
            self.assertEqual(r_login.status_code, 200, r_login.text)
            r_summary = admin_client.get("/api/v1/admin/analytics/summary?range=30d")
            self.assertEqual(r_summary.status_code, 200, r_summary.text)
            kpis = r_summary.json()["kpis"]
            self.assertEqual(kpis["total_searches"], 2)

    def test_sanitize_metadata_list_pii_guard(self) -> None:
        encoded = AnalyticsService._sanitize_metadata(
            {"preferred_cabins": ["BUSINESS", "PREMIUM"], "trigger": "autoload"},
            strict_reject_pii=True,
        )
        self.assertEqual(
            json.loads(encoded),
            {"preferred_cabins": ["BUSINESS", "PREMIUM"], "trigger": "autoload"},
        )
        with self.assertRaises(AnalyticsError) as ctx:
            AnalyticsService._sanitize_metadata(
                {"tags": ["BUSINESS", "leak@example.com"]},
                strict_reject_pii=True,
            )
        self.assertEqual(ctx.exception.error_code, "pii_forbidden")

        stripped = json.loads(
            AnalyticsService._sanitize_metadata(
                {"tags": ["BUSINESS", "leak@example.com"]},
                strict_reject_pii=False,
            )
        )
        self.assertEqual(stripped, {"tags": ["BUSINESS"]})


if __name__ == "__main__":
    unittest.main()

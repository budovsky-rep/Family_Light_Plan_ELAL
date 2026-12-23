"""Comprehensive Milestone M2 tests for:
- D1: Honest one-way Favorites (`backend/app/shortlist_service.py`)
- D2: Honest one-way Email Sharing (`backend/app/share_email_service.py`)
- D3: Full `INBOUND_ONLY` Seat Hunter (`backend/app/alert_service.py`)
- R5: Repo invariants (0 `LY_CASH` in `backend/`, `schema.sql` parity, untouched `data/vacation_planner.db`).

All tests run strictly against isolated temporary SQLite databases with zero live HTTP
traffic to `elal.com` and never touch `data/vacation_planner.db`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from urllib.parse import parse_qs, unquote_plus, urlparse

os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
os.environ["ELAL_ALLOW_DIRECT_HTTP_EGRESS"] = "0"

from backend.app.calendar_engine.moe_calendar_service import (
    IsraeliWorkplaceCalendarService,
)
from backend.app.main import VacationPlannerTestClient
from backend.app.schemas.domain import ElAlBonusAvailability
from backend.app.share_email_service import ShareEmailService, ShareEmailError
from backend.app.shortlist_service import ShortlistError, _extract_snapshot_fields

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_PROD_DB_SHA256 = (
    "7ab3b5022820df872453b562db6214493d2b61c68d8f1c4e2d16a0005b85f00b"
)


class _EnvCtx:
    def __init__(self, updates: dict[str, str | None]) -> None:
        self._updates = updates
        self._prev: dict[str, str | None] = {}

    def __enter__(self) -> "_EnvCtx":
        for k, v in self._updates.items():
            self._prev[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *args: object) -> None:
        for k, prev in self._prev.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


def _live_award(
    *,
    flight_number: str,
    origin_iata: str,
    destination_iata: str,
    direction: str,
    flight_date: str,
    dep_time: str = "08:00",
    arr_time: str = "12:30",
    economy_seats: int = 2,
    economy_two_plus: bool = True,
    economy_points: int = 40000,
    premium_seats: int = 0,
    business_seats: int = 0,
    premium_points: int | None = None,
    business_points: int | None = None,
    row_id: str | None = None,
    operating_carrier: str = "LY",
    fetched_at: str | None = None,
) -> ElAlBonusAvailability:
    return ElAlBonusAvailability(
        id=row_id or f"{flight_number}_{flight_date}",
        flight_number=flight_number,
        operating_carrier=operating_carrier,
        origin_iata=origin_iata,
        destination_iata=destination_iata,
        direction=direction,
        flight_date=flight_date,
        departure_time_local=dep_time,
        arrival_time_local=arr_time,
        economy_award_seats=economy_seats,
        economy_seats_is_two_plus=economy_two_plus,
        economy_points_per_pax=economy_points,
        premium_award_seats=premium_seats,
        premium_seats_is_two_plus=premium_seats >= 2,
        premium_points_per_pax=premium_points,
        business_award_seats=business_seats,
        business_seats_is_two_plus=business_seats >= 2,
        business_points_per_pax=business_points,
        source_url="https://www.elal.com/rbddataclients/#live",
        fetched_at=fetched_at or "2026-11-28T10:00:00Z",
        expires_at="2029-12-31T00:00:00Z",
    )


def _login(client: VacationPlannerTestClient, email: str) -> dict:
    with _EnvCtx({"VACATION_PLANNER_AUTH_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
        r = client.post("/api/v1/auth/test-login", json={"email": email})
        assert r.status_code == 200, r.text
        return client.get("/api/v1/auth/session").json()


def _one_way_snapshot(
    *,
    direction: str = "OUTBOUND",
    dest: str = "BKK",
    return_origin: str | None = None,
    flight_date: str = "2027-04-22",
    flight_number: str = "LY081",
    carrier: str = "LY",
    seats: int = 2,
    min_pts: int = 40000,
    city_he: str = "בנגקוק",
    city_en: str = "Bangkok",
) -> dict:
    is_ob = direction == "OUTBOUND"
    ret_orig = return_origin or dest
    leg = {
        "flight_number": flight_number,
        "operating_carrier": carrier,
        "origin_iata": "TLV" if is_ob else ret_orig,
        "destination_iata": dest if is_ob else "TLV",
        "flight_date": flight_date,
        "departure_time_local": "22:30" if is_ob else "23:55",
        "arrival_time_local": "13:15" if is_ob else "06:30",
    }
    return {
        "id": f"prop-ow-{direction.lower()}-{dest.lower()}-{flight_date}",
        "is_one_way": True,
        "one_way_direction": direction,
        "flight_date": flight_date,
        "associated_holiday_codes": [],
        "workplace_vacation_days_cost": None,
        "combined_trip_optimization_score": 82.0,
        "itinerary": {
            "origin_iata": "TLV",
            "destination_iata": dest,
            "return_origin_iata": ret_orig,
            "destination_city_he": city_he,
            "destination_city_en": city_en,
            "departure_date": flight_date if is_ob else None,
            "return_date": None if is_ob else flight_date,
            "trip_nights": None,
            "is_one_way": True,
            "one_way_direction": direction,
            "flight_date": flight_date,
            "primary_cabin": "ECONOMY",
            "bonus_direction_coverage": "OUTBOUND_ONLY" if is_ob else "INBOUND_ONLY",
            "fulfillment_strategy": "ONE_WAY_BONUS_ONE_WAY_CASH",
            "seated_passengers_count": 2,
            "outbound_bonus_id": f"{flight_number}_{flight_date}" if is_ob else None,
            "inbound_bonus_id": None if is_ob else f"{flight_number}_{flight_date}",
            "outbound_bonus_seats": seats if is_ob else None,
            "inbound_bonus_seats": None if is_ob else seats,
            "outbound_bonus_seats_is_two_plus": (seats >= 2) if is_ob else False,
            "inbound_bonus_seats_is_two_plus": False if is_ob else (seats >= 2),
            "min_points_per_bonus_ticket": min_pts,
            "min_points_one_way": min_pts,
            "min_points_basis": "ONE_WAY",
            "outbound_legs": [leg] if is_ob else [],
            "inbound_legs": [] if is_ob else [leg],
        },
    }


def _assert_no_forbidden_tokens(text: str) -> None:
    lowered = text.lower()
    for bad in ("בוגרים", "צייד", "ציד", "yoni", "budovsky"):
        assert bad not in lowered, f"Forbidden token {bad!r} found in text"
    assert re.search(r"(?<![א-ת])יוני(?![א-ת])", text) is None, "Standalone 'יוני' found in text"


class TestOneWayFavorites(unittest.TestCase):
    """D1 — Honest One-Way Favorites (`backend/app/shortlist_service.py`)."""

    def _assert_iron_rule(self, live_proposal: dict) -> None:
        it = live_proposal["itinerary"]
        self.assertEqual(it["outbound_bonus_seats"], 0)
        self.assertEqual(it["inbound_bonus_seats"], 0)
        self.assertFalse(it["outbound_bonus_seats_is_two_plus"])
        self.assertFalse(it["inbound_bonus_seats_is_two_plus"])
        self.assertEqual(it["bonus_direction_coverage"], "NONE")
        self.assertIsNone(it["min_points_per_bonus_ticket"])
        self.assertIsNone(it["min_points_basis"])
        self.assertIsNone(it["booking_deep_link_url"])
        self.assertIsNone(it["elal_google_flights_url"])
        self.assertIsNone(it["elal_google_flights_single_adult_url"])
        self.assertIsNone(it["rbddataclients_verify_url"])
        self.assertFalse(it["utilizes_elal_bonus"])
        self.assertEqual(live_proposal["flight_bonus_value_score"], 0.0)

    def test_save_and_get_outbound_only_favorite_full_contract_workplace_and_moe(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_ow_out.db"
            client = VacationPlannerTestClient(db_path=db_path)
            # 2027-04-22 is Pesach Seder / Pesach holiday in 2027
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY081",
                        origin_iata="TLV",
                        destination_iata="BKK",
                        direction="OUTBOUND",
                        flight_date="2027-04-22",
                        dep_time="22:30",
                        arr_time="13:15",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=40000,
                    )
                ]
            )
            sess = _login(client, "ow.outbound@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            snap = _one_way_snapshot(
                direction="OUTBOUND",
                dest="BKK",
                flight_date="2027-04-22",
                flight_number="LY081",
                seats=2,
                min_pts=40000,
            )
            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": snap, "user_note": "טיסת הלוך לפסח"},
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)

            # Check WORKPLACE mode first (default clean profile has 0 children)
            r_get = client.get("/api/v1/favorites")
            self.assertEqual(r_get.status_code, 200, r_get.text)
            item = r_get.json()["items"][0]
            self.assertTrue(item["is_bookable"])
            self.assertEqual(item["live_availability_status"], "AVAILABLE")
            self.assertTrue(item["is_one_way"])
            self.assertEqual(item["one_way_direction"], "OUTBOUND")
            self.assertEqual(item["departure_date"], "2027-04-22")
            self.assertIsNone(item["return_date"])
            self.assertIsNone(item["trip_nights"])
            self.assertEqual(item["flight_date"], "2027-04-22")
            self.assertIsNone(item["workdays_off_required"])

            lp = item["live_proposal"]
            self.assertTrue(lp["is_one_way"])
            self.assertEqual(lp["one_way_direction"], "OUTBOUND")
            self.assertEqual(lp["flight_date"], "2027-04-22")
            self.assertTrue(lp["flight_date_holiday_he"])
            self.assertTrue(lp["flight_date_holiday_en"])
            self.assertIsNone(lp["workplace_vacation_days_cost"])
            self.assertIsNone(lp["trip_calendar_days"])
            self.assertIsNone(lp["regular_workdays_count"])
            self.assertEqual(lp["per_child_impact"], [])
            self.assertEqual(lp["holiday_alignment_score"], 0.0)
            self.assertTrue(str(lp["ctos_breakdown"]["mode"]).startswith("ONE_WAY_"))
            self.assertEqual(lp["ctos_breakdown"]["calendar_weight"], 0.0)
            self.assertIsNone(lp["ctos_breakdown"]["calendar_score"])

            it = lp["itinerary"]
            self.assertTrue(it["is_one_way"])
            self.assertEqual(it["one_way_direction"], "OUTBOUND")
            self.assertEqual(it["departure_date"], "2027-04-22")
            self.assertIsNone(it["return_date"])
            self.assertIsNone(it["trip_nights"])
            self.assertEqual(it["bonus_direction_coverage"], "OUTBOUND_ONLY")
            self.assertEqual(len(it["outbound_legs"]), 1)
            self.assertEqual(it["outbound_legs"][0]["flight_number"], "LY081")
            self.assertEqual(it["inbound_legs"], [])
            self.assertEqual(it["outbound_bonus_seats"], 2)
            self.assertIsNone(it["inbound_bonus_seats"])
            self.assertEqual(it["min_points_basis"], "ONE_WAY")
            self.assertEqual(it["min_points_per_bonus_ticket"], 40000)
            gf_q = parse_qs(urlparse(it["elal_google_flights_url"] or "").query)["q"][0]
            self.assertIn("One way flights to Bangkok from Tel Aviv on 2027-04-22", gf_q)

            raw_json = json.dumps(item, ensure_ascii=False)
            self.assertNotIn("LY_CASH", raw_json)
            self.assertNotIn("טיסה רגילה", raw_json)

            # Switch user profile to MOE mode (with elementary child) and re-check holiday context
            prof = client.get("/api/v1/profile").json()
            prof["children"] = [
                {
                    "id": "child-1",
                    "name": "Noam",
                    "age": 8,
                    "education_framework": "ELEMENTARY_1_6",
                    "is_infant_on_lap": False,
                }
            ]
            r_prof = client.put("/api/v1/profile", json=prof, headers=hdr)
            self.assertEqual(r_prof.status_code, 200, r_prof.text)
            r_get_moe = client.get("/api/v1/favorites")
            self.assertEqual(r_get_moe.status_code, 200)
            lp_moe = r_get_moe.json()["items"][0]["live_proposal"]
            self.assertEqual(lp_moe["calendar_mode"], "MOE")
            self.assertTrue(lp_moe["is_one_way"])
            self.assertTrue(lp_moe["flight_date_holiday_he"])
            self.assertTrue(lp_moe["flight_date_holiday_en"])
            self.assertIsNone(lp_moe["workplace_vacation_days_cost"])
            self.assertEqual(lp_moe["per_child_impact"], [])

    def test_save_and_get_inbound_only_favorite_sundor_and_analytics(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_ow_in.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="2U542",
                        operating_carrier="2U",
                        origin_iata="ATH",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-07-15",
                        dep_time="15:30",
                        arr_time="17:45",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=12000,
                    )
                ]
            )
            sess = _login(client, "ow.inbound@gmail.com")
            hdr = {
                "X-CSRF-Token": sess["csrf_token"],
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
            }

            # Minimal INBOUND_ONLY snapshot omitting destination_iata to test IATA fallback
            minimal_in_snap = {
                "is_one_way": True,
                "one_way_direction": "INBOUND",
                "return_origin_iata": "ATH",
                "departure_date": None,
                "return_date": "2027-07-15",
                "trip_nights": None,
                "itinerary": {
                    "origin_iata": "TLV",
                    "return_origin_iata": "ATH",
                    "departure_date": None,
                    "return_date": "2027-07-15",
                    "trip_nights": None,
                    "inbound_legs": [
                        {
                            "flight_number": "2U542",
                            "operating_carrier": "2U",
                            "origin_iata": "ATH",
                            "destination_iata": "TLV",
                            "flight_date": "2027-07-15",
                        }
                    ],
                },
            }
            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": minimal_in_snap},
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)
            item = r_save.json()
            self.assertTrue(item["is_bookable"])
            self.assertEqual(item["live_availability_status"], "AVAILABLE")
            self.assertTrue(item["is_one_way"])
            self.assertEqual(item["one_way_direction"], "INBOUND")
            self.assertIsNone(item["departure_date"])
            self.assertEqual(item["return_date"], "2027-07-15")
            self.assertIsNone(item["trip_nights"])
            self.assertEqual(item["destination_iata"], "ATH")
            self.assertEqual(item["return_origin_iata"], "ATH")

            it = item["live_proposal"]["itinerary"]
            self.assertEqual(it["outbound_legs"], [])
            self.assertEqual(len(it["inbound_legs"]), 1)
            self.assertEqual(it["inbound_legs"][0]["flight_number"], "2U542")
            self.assertEqual(it["primary_carrier_iata"], "2U")
            self.assertIsNone(it["outbound_bonus_seats"])
            self.assertEqual(it["inbound_bonus_seats"], 2)
            gf_q = parse_qs(urlparse(it["elal_google_flights_url"] or "").query)["q"][0]
            self.assertIn("One way flights to Tel Aviv from Athens on 2027-07-15", gf_q)

            # Confirm analytics event recorded travel_month from return_date without crashing
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                ev = conn.execute(
                    "SELECT event_type, destination_iata, travel_month FROM usage_events WHERE event_type = 'proposal_saved'"
                ).fetchone()
                self.assertIsNotNone(ev)
                self.assertEqual(ev["destination_iata"], "ATH")
                self.assertEqual(ev["travel_month"], "2027-07")

    def test_real_search_to_favorites_parity_outbound_and_inbound_one_way(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_ow_search_parity.db"
            client = VacationPlannerTestClient(db_path=db_path)
            # Clear offline seeded bonus rows so ONLY our exact one-way live rows exist
            with client.router.repository.connection() as conn:
                conn.execute("DELETE FROM elal_bonus_availability")
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY081",
                        origin_iata="TLV",
                        destination_iata="BKK",
                        direction="OUTBOUND",
                        flight_date="2027-05-10",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=37500,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-05-18",
                        dep_time="14:00",
                        arr_time="18:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=15000,
                    ),
                ]
            )
            sess = _login(client, "ow.parity@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            for dest, dep, ret, expected_dir in (
                ("BKK", "2027-05-10", "2027-05-16", "OUTBOUND"),
                ("FCO", "2027-05-12", "2027-05-18", "INBOUND"),
            ):
                r_search = client.post(
                    "/api/v1/vacations/search",
                    json={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "specific_departure_date": dep,
                        "specific_return_date": ret,
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": [dest],
                    },
                    headers=hdr,
                )
                self.assertEqual(r_search.status_code, 200, r_search.text)
                proposals = r_search.json()["proposals"]
                ow_cards = [
                    p
                    for p in proposals
                    if p.get("is_one_way") and p.get("one_way_direction") == expected_dir
                ]
                self.assertGreater(len(ow_cards), 0, f"Expected {expected_dir} card for {dest}")
                search_card = ow_cards[0]

                r_save = client.post(
                    "/api/v1/favorites",
                    json={"proposal_snapshot": search_card},
                    headers=hdr,
                )
                self.assertEqual(r_save.status_code, 201, r_save.text)
                saved = r_save.json()
                self.assertTrue(saved["is_bookable"])
                self.assertEqual(saved["live_availability_status"], "AVAILABLE")
                live_card = saved["live_proposal"]
                self.assertEqual(set(live_card.keys()), set(search_card.keys()))
                self.assertEqual(
                    set(live_card["itinerary"].keys()),
                    set(search_card["itinerary"].keys()),
                )
                self.assertEqual(
                    live_card["combined_trip_optimization_score"],
                    search_card["combined_trip_optimization_score"],
                )
                self.assertEqual(
                    live_card["itinerary"]["min_points_per_bonus_ticket"],
                    search_card["itinerary"]["min_points_per_bonus_ticket"],
                )

    def test_rehydration_checks_only_saved_direction_and_sold_out_iron_rule_no_ly_cash(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_ow_dir_iso.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY081",
                        origin_iata="TLV",
                        destination_iata="BKK",
                        direction="OUTBOUND",
                        flight_date="2027-06-10",
                        economy_seats=2,
                        economy_points=40000,
                    ),
                    _live_award(
                        flight_number="LY082",
                        origin_iata="BKK",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-06-10",
                        economy_seats=2,
                        economy_points=40000,
                    ),
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-06-15",
                        economy_seats=2,
                        economy_points=15000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-06-15",
                        economy_seats=2,
                        economy_points=15000,
                    ),
                ]
            )
            sess = _login(client, "ow.isolation@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            r_ob = client.post(
                "/api/v1/favorites",
                json={
                    "proposal_snapshot": _one_way_snapshot(
                        direction="OUTBOUND", dest="BKK", flight_date="2027-06-10", flight_number="LY081"
                    )
                },
                headers=hdr,
            )
            r_ib = client.post(
                "/api/v1/favorites",
                json={
                    "proposal_snapshot": _one_way_snapshot(
                        direction="INBOUND",
                        dest="FCO",
                        flight_date="2027-06-15",
                        flight_number="LY386",
                        min_pts=15000,
                        city_he="רומא",
                        city_en="Rome",
                    )
                },
                headers=hdr,
            )
            self.assertEqual(r_ob.status_code, 201)
            self.assertEqual(r_ib.status_code, 201)
            ob_id = r_ob.json()["id"]
            ib_id = r_ib.json()["id"]

            # Neither favorite pulls in the opposite direction even though live rows exist on the same date!
            items = {it["id"]: it for it in client.get("/api/v1/favorites").json()["items"]}
            self.assertEqual(items[ob_id]["bonus_direction_coverage"], "OUTBOUND_ONLY")
            self.assertEqual(items[ob_id]["live_availability_status"], "AVAILABLE")
            self.assertEqual(items[ob_id]["live_proposal"]["itinerary"]["inbound_legs"], [])
            self.assertIsNone(items[ob_id]["live_proposal"]["itinerary"]["inbound_bonus_seats"])

            self.assertEqual(items[ib_id]["bonus_direction_coverage"], "INBOUND_ONLY")
            self.assertEqual(items[ib_id]["live_availability_status"], "AVAILABLE")
            self.assertEqual(items[ib_id]["live_proposal"]["itinerary"]["outbound_legs"], [])
            self.assertIsNone(items[ib_id]["live_proposal"]["itinerary"]["outbound_bonus_seats"])

            # Delete ONLY the saved direction rows (leaving the opposite directions alive!)
            with client.router.repository.connection() as conn:
                conn.execute("DELETE FROM elal_bonus_availability WHERE id IN ('LY081_2027-06-10', 'LY386_2027-06-15')")

            after = {it["id"]: it for it in client.get("/api/v1/favorites").json()["items"]}
            for fid, empty_side in ((ob_id, "inbound_legs"), (ib_id, "outbound_legs")):
                row = after[fid]
                self.assertEqual(row["live_availability_status"], "SOLD_OUT")
                self.assertFalse(row["is_bookable"])
                self._assert_iron_rule(row["live_proposal"])
                self.assertEqual(row["live_proposal"]["itinerary"][empty_side], [])
                self.assertNotIn("LY_CASH", json.dumps(row, ensure_ascii=False))

    def test_inbound_only_date_passed_and_yom_kippur_unavailable(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_ow_past_yk.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "ow.past@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            r_past = client.post(
                "/api/v1/favorites",
                json={
                    "proposal_snapshot": _one_way_snapshot(
                        direction="INBOUND",
                        dest="BKK",
                        flight_date="2024-02-10",
                        flight_number="LY082",
                    )
                },
                headers=hdr,
            )
            self.assertEqual(r_past.status_code, 201, r_past.text)
            past_item = r_past.json()
            self.assertEqual(past_item["live_availability_status"], "DATE_PASSED")
            self.assertFalse(past_item["is_bookable"])
            self.assertIn("תאריך הטיסה כבר חלף", past_item["live_changes"]["summary_he"])
            self._assert_iron_rule(past_item["live_proposal"])
            self.assertEqual(past_item["live_proposal"]["itinerary"]["outbound_legs"], [])
            self.assertNotIn("LY_CASH", json.dumps(past_item, ensure_ascii=False))

            # Yom Kippur 2027 (2027-10-11) — TLV closed
            r_yk = client.post(
                "/api/v1/favorites",
                json={
                    "proposal_snapshot": _one_way_snapshot(
                        direction="OUTBOUND",
                        dest="FCO",
                        flight_date="2027-10-11",
                        flight_number="LY385",
                        city_he="רומא",
                        city_en="Rome",
                    )
                },
                headers=hdr,
            )
            self.assertEqual(r_yk.status_code, 201, r_yk.text)
            yk_item = r_yk.json()
            self.assertEqual(yk_item["live_availability_status"], "UNAVAILABLE")
            self.assertFalse(yk_item["is_bookable"])
            self._assert_iron_rule(yk_item["live_proposal"])
            self.assertEqual(yk_item["live_proposal"]["itinerary"]["inbound_legs"], [])
            self.assertNotIn("LY_CASH", json.dumps(yk_item, ensure_ascii=False))

    def test_one_way_fingerprint_dedup_collision_isolation_patch_and_delete(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_ow_fp.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "ow.fp@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            ob1 = _one_way_snapshot(
                direction="OUTBOUND", dest="BKK", flight_date="2027-05-10", flight_number="LY081"
            )
            ob2 = _one_way_snapshot(
                direction="OUTBOUND", dest="BKK", flight_date="2027-05-10", flight_number="LY083"
            )
            ib1 = _one_way_snapshot(
                direction="INBOUND", dest="BKK", flight_date="2027-05-10", flight_number="LY082"
            )
            rt1 = {
                "itinerary": {
                    "origin_iata": "TLV",
                    "destination_iata": "BKK",
                    "return_origin_iata": "BKK",
                    "departure_date": "2027-05-10",
                    "return_date": "2027-05-17",
                    "trip_nights": 7,
                    "primary_cabin": "ECONOMY",
                    "fulfillment_strategy": "ONE_WAY_BONUS_ONE_WAY_CASH",
                    "outbound_legs": [{"flight_number": "LY081", "origin_iata": "TLV", "destination_iata": "BKK", "flight_date": "2027-05-10"}],
                    "inbound_legs": [{"flight_number": "LY082", "origin_iata": "BKK", "destination_iata": "TLV", "flight_date": "2027-05-17"}],
                }
            }

            r_ob1 = client.post("/api/v1/favorites", json={"proposal_snapshot": ob1, "user_note": "v1"}, headers=hdr)
            r_ob1_dup = client.post("/api/v1/favorites", json={"proposal_snapshot": ob1, "user_note": "v2"}, headers=hdr)
            r_ob2 = client.post("/api/v1/favorites", json={"proposal_snapshot": ob2}, headers=hdr)
            r_ib1 = client.post("/api/v1/favorites", json={"proposal_snapshot": ib1}, headers=hdr)
            r_rt1 = client.post("/api/v1/favorites", json={"proposal_snapshot": rt1}, headers=hdr)

            self.assertEqual(r_ob1.status_code, 201)
            self.assertEqual(r_ob1_dup.status_code, 200)
            self.assertEqual(r_ob1_dup.json()["id"], r_ob1.json()["id"])
            self.assertEqual(r_ob1_dup.json()["user_note"], "v2")

            self.assertEqual(r_ob2.status_code, 201)
            self.assertEqual(r_ib1.status_code, 201)
            self.assertEqual(r_rt1.status_code, 201)
            fps = {
                r_ob1.json()["proposal_fingerprint"],
                r_ob2.json()["proposal_fingerprint"],
                r_ib1.json()["proposal_fingerprint"],
                r_rt1.json()["proposal_fingerprint"],
            }
            self.assertEqual(len(fps), 4)

            # PATCH note & archive + DELETE
            fid = r_ob1.json()["id"]
            r_patch = client.patch(
                f"/api/v1/favorites/{fid}",
                json={"user_note": "עודכן", "is_archived": True},
                headers=hdr,
            )
            self.assertEqual(r_patch.status_code, 200, r_patch.text)
            self.assertEqual(r_patch.json()["user_note"], "עודכן")
            self.assertTrue(r_patch.json()["is_archived"])
            self.assertTrue(r_patch.json()["is_one_way"])

            r_del = client.delete(f"/api/v1/favorites/{fid}", headers=hdr)
            self.assertEqual(r_del.status_code, 200, r_del.text)
            self.assertTrue(r_del.json()["deleted"])

    def test_one_way_live_changes_delta_tracking_without_false_absent_side_delta(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_ow_delta.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY081",
                        origin_iata="TLV",
                        destination_iata="BKK",
                        direction="OUTBOUND",
                        flight_date="2027-06-10",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=40000,
                    )
                ]
            )
            sess = _login(client, "ow.delta@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # Minimal save without explicit seats/points -> triggers backfill_null_baselines
            r_save = client.post(
                "/api/v1/favorites",
                json={
                    "proposal_snapshot": {
                        "destination_iata": "BKK",
                        "departure_date": "2027-06-10",
                        "return_date": None,
                        "outbound_flight_number": "LY081",
                    }
                },
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)
            saved = r_save.json()
            self.assertFalse(saved["live_changes"]["has_changes"])
            self.assertEqual(saved["live_changes"]["saved_outbound_seats"], 2)
            self.assertIsNone(saved["live_changes"]["saved_inbound_seats"])

            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                db_row = conn.execute(
                    "SELECT saved_outbound_seats, saved_inbound_seats FROM saved_proposals WHERE id = ?",
                    (saved["id"],),
                ).fetchone()
                self.assertEqual(db_row["saved_outbound_seats"], 2)
                self.assertIsNone(db_row["saved_inbound_seats"])

            # Mutate live inventory: seats 2 -> 1, points 40000 -> 45000
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY081",
                        origin_iata="TLV",
                        destination_iata="BKK",
                        direction="OUTBOUND",
                        flight_date="2027-06-10",
                        economy_seats=1,
                        economy_two_plus=False,
                        economy_points=45000,
                    )
                ]
            )
            after = client.get("/api/v1/favorites").json()["items"][0]
            ch = after["live_changes"]
            self.assertTrue(ch["has_changes"])
            self.assertTrue(ch["seats_changed"])
            self.assertTrue(ch["points_changed"])
            self.assertFalse(ch["coverage_changed"])
            self.assertIn("מושבי הלוך", ch["summary_he"])
            self.assertNotIn("מושבי חזור", ch["summary_he"])
            self.assertIn("45,000", ch["summary_he"])

    def test_invalid_one_way_snapshots_rejected_422_and_flight_date_fallback(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_ow_422.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "ow.422@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            bad_snapshots = [
                {"destination_iata": "BKK", "departure_date": None, "return_date": ""},
                {"destination_iata": "BKK", "departure_date": "not-a-date", "return_date": "2027-05-10"},
                {"destination_iata": "BKK", "departure_date": "2027-02-30", "return_date": None},
                {"destination_iata": "BKK", "departure_date": "2027-05-20", "return_date": "2027-05-10"},
            ]
            for bad in bad_snapshots:
                r = client.post("/api/v1/favorites", json={"proposal_snapshot": bad}, headers=hdr)
                self.assertEqual(r.status_code, 422, f"Expected 422 for {bad}: got {r.status_code} {r.text}")

            # flight_date + one_way_direction fallback when both date fields omitted
            r_fb = client.post(
                "/api/v1/favorites",
                json={
                    "proposal_snapshot": {
                        "destination_iata": "BKK",
                        "flight_date": "2027-05-18",
                        "one_way_direction": "INBOUND",
                    }
                },
                headers=hdr,
            )
            self.assertEqual(r_fb.status_code, 201, r_fb.text)
            fb = r_fb.json()
            self.assertTrue(fb["is_one_way"])
            self.assertEqual(fb["one_way_direction"], "INBOUND")
            self.assertIsNone(fb["departure_date"])
            self.assertEqual(fb["return_date"], "2027-05-18")
            self.assertIsNone(fb["trip_nights"])

    def test_degraded_open_jaw_inbound_only_google_flights_url_targets_surviving_leg(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_oj_in_url.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY387",
                        origin_iata="TLV",
                        destination_iata="MXP",
                        direction="OUTBOUND",
                        flight_date="2027-05-10",
                        economy_seats=2,
                        economy_points=15000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-05-16",
                        economy_seats=2,
                        economy_points=15000,
                    ),
                ]
            )
            sess = _login(client, "oj.in.url@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            oj_snap = {
                "itinerary": {
                    "origin_iata": "TLV",
                    "destination_iata": "MXP",
                    "return_origin_iata": "FCO",
                    "departure_date": "2027-05-10",
                    "return_date": "2027-05-16",
                    "trip_nights": 6,
                    "primary_cabin": "ECONOMY",
                    "bonus_direction_coverage": "BOTH_DIRECTIONS",
                    "fulfillment_strategy": "FULL_BONUS_SAME_CABIN",
                    "outbound_bonus_id": "LY387_2027-05-10",
                    "inbound_bonus_id": "LY386_2027-05-16",
                    "outbound_bonus_seats": 2,
                    "inbound_bonus_seats": 2,
                    "min_points_per_bonus_ticket": 30000,
                    "outbound_legs": [{"flight_number": "LY387", "origin_iata": "TLV", "destination_iata": "MXP", "flight_date": "2027-05-10"}],
                    "inbound_legs": [{"flight_number": "LY386", "origin_iata": "FCO", "destination_iata": "TLV", "flight_date": "2027-05-16"}],
                }
            }
            r_save = client.post("/api/v1/favorites", json={"proposal_snapshot": oj_snap}, headers=hdr)
            self.assertEqual(r_save.status_code, 201, r_save.text)

            # Wipe ONLY MXP outbound -> Open-Jaw degrades to INBOUND_ONLY (FCO -> TLV)
            client.router.repository.reconcile_live_bonus_slices(
                [{"destinations": ["MXP"], "start_date": "2027-05-01", "end_date": "2027-05-31", "cabins": ["E", "A", "I"]}]
            )
            item = client.get("/api/v1/favorites").json()["items"][0]
            self.assertEqual(item["live_availability_status"], "PARTIAL_AVAILABLE")
            self.assertTrue(item["is_bookable"])
            it = item["live_proposal"]["itinerary"]
            self.assertEqual(it["bonus_direction_coverage"], "INBOUND_ONLY")
            self.assertEqual(it["destination_iata"], "MXP")
            self.assertEqual(it["return_origin_iata"], "FCO")
            self.assertEqual(it["outbound_legs"], [])
            self.assertEqual(len(it["inbound_legs"]), 1)
            self.assertEqual(it["inbound_legs"][0]["origin_iata"], "FCO")
            for url_key in ("elal_google_flights_url", "elal_google_flights_single_adult_url"):
                gf_q = parse_qs(urlparse(it[url_key] or "").query)["q"][0]
                self.assertIn("One way flights to Tel Aviv from Rome on 2027-05-16", gf_q)
                self.assertNotIn("Milan", gf_q)
                self.assertNotIn("2027-05-10", gf_q)


class TestOneWayShareEmail(unittest.TestCase):
    """D2 — Honest One-Way Email Sharing (`backend/app/share_email_service.py`)."""

    def test_share_email_outbound_only_hebrew_rtl_and_english_ltr(self) -> None:
        with _EnvCtx(
            {"ELAL_LIVE_FETCH_ENABLED": "0", "SMTP_TEST_MODE": "1"}
        ), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "share_ow_out.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "share.ow@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            payload_base = {
                "recipients": ["family@example.com"],
                "personal_note": "שימו לב <script>alert(1)</script> לחג!",
                "plan": {
                    "destination_name": "בנגקוק",
                    "origin_iata": "TLV",
                    "destination_iata": "BKK",
                    "return_origin_iata": "BKK",
                    "is_one_way": True,
                    "one_way_direction": "OUTBOUND",
                    "bonus_direction_coverage": "OUTBOUND_ONLY",
                    "flight_date": "2027-04-22",
                    "flight_date_holiday_he": "ערב פסח <b>חג</b>",
                    "flight_date_holiday_en": "Passover Eve <b>Holiday</b>",
                    "departure_date": "2027-04-22",
                    "return_date": "",
                    "trip_nights": None,
                    "outbound_flight": "LY081 · 22:30 → 13:15",
                    "return_flight": "",
                    "bonus_summary": "2+ מושבי בונוס בהלוך",
                    "min_points_text": "החל מ-40,000 נק׳ לכיוון אחד",
                    "workdays_summary": "",
                    "school_fit_summary": "",
                    "climate_summary": "32°C · טרופי",
                    "merged_holidays_text": "",
                    "party_summary": "2 נוסעים",
                    "booking_url": "https://www.google.com/travel/flights?q=One+way+flights+to+Bangkok",
                    "single_adult_booking_url": "https://www.google.com/travel/flights?q=One+way+flights+to+Bangkok+1",
                    "app_url": "https://bonusflights.co.il",
                },
            }

            r_he = client.post(
                "/api/v1/share/email",
                json={**payload_base, "locale": "he"},
                headers=hdr,
            )
            self.assertEqual(r_he.status_code, 200, r_he.text)
            msg_he = client.router.share_email_service.get_test_outbox()[-1]
            self.assertIn("TLV → BKK", msg_he["subject"])
            self.assertIn("2027-04-22", msg_he["subject"])
            self.assertIn("הלוך בלבד", msg_he["subject"])
            self.assertIn('dir="rtl"', msg_he["html_body"])
            self.assertIn("TLV → BKK", msg_he["plain_body"])
            self.assertIn("אורך חופשה גמיש", msg_he["plain_body"])
            self.assertIn("אורך חופשה גמיש", msg_he["html_body"])
            self.assertIn("ערב פסח", msg_he["plain_body"])
            self.assertIn("LY081", msg_he["plain_body"])
            self.assertNotIn("<script>", msg_he["html_body"])
            self.assertNotIn("<b>", msg_he["html_body"])
            for text in (msg_he["subject"], msg_he["plain_body"], msg_he["html_body"]):
                self.assertNotIn("⇄", text)
                self.assertNotIn("לילות", text)
                self.assertNotIn("טיסת חזור", text)
                self.assertNotIn("חופשת עבודה", text)
                self.assertNotIn("התאמה לבי", text)
                _assert_no_forbidden_tokens(text)

            r_en = client.post(
                "/api/v1/share/email",
                json={**payload_base, "locale": "en", "plan": {**payload_base["plan"], "destination_name": "Bangkok"}},
                headers=hdr,
            )
            self.assertEqual(r_en.status_code, 200, r_en.text)
            msg_en = client.router.share_email_service.get_test_outbox()[-1]
            self.assertIn("One-Way Outbound Bonus Flight to Bangkok", msg_en["subject"])
            self.assertIn("TLV → BKK", msg_en["subject"])
            self.assertIn('dir="ltr"', msg_en["html_body"])
            self.assertIn("Flexible trip length", msg_en["plain_body"])
            self.assertIn("Flexible trip length", msg_en["html_body"])
            self.assertIn("Passover Eve", msg_en["plain_body"])
            for text in (msg_en["subject"], msg_en["plain_body"], msg_en["html_body"]):
                self.assertNotIn("⇄", text)
                self.assertNotIn("nights", text.lower())
                self.assertNotIn("Return Flight", text)
                self.assertNotIn("Workdays Off", text)
                self.assertNotIn("School Fit", text)
                _assert_no_forbidden_tokens(text)

    def test_share_email_inbound_only_with_return_origin_iata_he_and_en(self) -> None:
        with _EnvCtx(
            {"ELAL_LIVE_FETCH_ENABLED": "0", "SMTP_TEST_MODE": "1"}
        ), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "share_ow_in.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "share.in@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            plan_in = {
                "destination_name": "לונדון",
                "origin_iata": "TLV",
                "destination_iata": "LHR",
                "return_origin_iata": "LTN",
                "is_one_way": True,
                "one_way_direction": "INBOUND",
                "bonus_direction_coverage": "INBOUND_ONLY",
                "flight_date": "2027-05-16",
                "departure_date": "",
                "return_date": "2027-05-16",
                "trip_nights": None,
                "outbound_flight": "",
                "return_flight": "LY312 · 21:00 → 03:45",
                "bonus_summary": "2+ מושבי בונוס בחזור",
                "min_points_text": "החל מ-20,000 נק׳ לכיוון אחד",
            }
            for loc, expected_dir_sub, expected_flex in (
                ("he", "חזור בלבד", "אורך חופשה גמיש"),
                ("en", "One-Way Return Bonus Flight from", "Flexible trip length"),
            ):
                r = client.post(
                    "/api/v1/share/email",
                    json={"recipients": ["partner@example.com"], "locale": loc, "plan": plan_in},
                    headers=hdr,
                )
                self.assertEqual(r.status_code, 200, r.text)
                msg = client.router.share_email_service.get_test_outbox()[-1]
                self.assertIn(expected_dir_sub, msg["subject"])
                self.assertIn("LTN → TLV", msg["subject"])
                self.assertIn("LTN → TLV", msg["plain_body"])
                self.assertIn("LTN → TLV", msg["html_body"])
                self.assertIn("2027-05-16", msg["plain_body"])
                self.assertIn(expected_flex, msg["html_body"])
                self.assertIn("LY312", msg["plain_body"])
                self.assertNotIn("⇄", msg["html_body"])
                self.assertNotIn("לילות", msg["plain_body"])
                self.assertNotIn("nights", msg["plain_body"].lower())
                self.assertNotIn("טיסת הלוך", msg["plain_body"])
                self.assertNotIn("Outbound Flight", msg["html_body"])

    def test_sanitize_plan_edge_cases_direct_compose_and_503_gmail_fallback(self) -> None:
        # Missing both dates -> 422
        with self.assertRaises(ShareEmailError) as ctx1:
            ShareEmailService.sanitize_plan(
                {"destination_name": "Bangkok", "destination_iata": "BKK", "departure_date": "", "return_date": ""}
            )
        self.assertEqual(ctx1.exception.status_code, 422)
        self.assertEqual(ctx1.exception.error_code, "invalid_plan")

        # Whitespace-only dates -> 422
        with self.assertRaises(ShareEmailError) as ctx2:
            ShareEmailService.sanitize_plan(
                {"destination_name": "Bangkok", "destination_iata": "BKK", "departure_date": "   ", "return_date": "  "}
            )
        self.assertEqual(ctx2.exception.status_code, 422)

        # Conflicting inputs with is_one_way=True strip opposite date, trip_nights, opposite leg, workdays/school/merged_holidays
        clean = ShareEmailService.sanitize_plan(
            {
                "destination_name": "Bangkok",
                "destination_iata": "BKK",
                "is_one_way": True,
                "bonus_direction_coverage": "OUTBOUND_ONLY",
                "departure_date": "2027-05-10",
                "return_date": "2027-05-17",
                "trip_nights": 7,
                "outbound_flight": "LY081",
                "return_flight": "LY082",
                "workdays_summary": "5 workdays",
                "school_fit_summary": "3 school days",
                "merged_holidays_text": "Pesach",
            }
        )
        self.assertTrue(clean["is_one_way"])
        self.assertEqual(clean["one_way_direction"], "OUTBOUND")
        self.assertEqual(clean["departure_date"], "2027-05-10")
        self.assertIsNone(clean["return_date"])
        self.assertIsNone(clean["trip_nights"])
        self.assertEqual(clean["outbound_flight"], "LY081")
        self.assertEqual(clean["return_flight"], "")
        self.assertEqual(clean["workdays_summary"], "")
        self.assertEqual(clean["school_fit_summary"], "")
        self.assertEqual(clean["merged_holidays_text"], "")

        # Direct compose_email_content call without sanitize_plan works defensively
        subj, plain, html_b, gmail_url = ShareEmailService.compose_email_content(
            plan={
                "destination_name": "Bangkok",
                "destination_iata": "BKK",
                "return_date": "2027-05-17",
            },
            sender_name="Alice",
            sender_email="alice@example.com",
            locale="en",
        )
        self.assertIn("BKK → TLV", subj)
        self.assertIn("Flexible trip length", plain)
        self.assertIn("BKK → TLV", html_b)
        qs = parse_qs(urlparse(gmail_url).query)
        self.assertIn("BKK → TLV", qs["su"][0])
        self.assertIn("Flexible trip length", qs["body"][0])

        # 503 email_not_configured returns honest one-way fallback_gmail_compose_url
        with _EnvCtx(
            {
                "ELAL_LIVE_FETCH_ENABLED": "0",
                "SMTP_TEST_MODE": "0",
                "SMTP_HOST": None,
                "SMTP_USERNAME": None,
                "SMTP_PASSWORD": None,
            }
        ), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "share_503.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "share.503@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            r_503 = client.post(
                "/api/v1/share/email",
                json={
                    "recipients": ["friend@example.com"],
                    "locale": "he",
                    "plan": {
                        "destination_name": "בנגקוק",
                        "destination_iata": "BKK",
                        "departure_date": "2027-05-10",
                        "return_date": "",
                        "trip_nights": None,
                    },
                },
                headers=hdr,
            )
            self.assertEqual(r_503.status_code, 503, r_503.text)
            fb_url = r_503.json().get("fallback_gmail_compose_url", "")
            fb_qs = parse_qs(urlparse(fb_url).query)
            self.assertIn("TLV → BKK", fb_qs["su"][0])
            self.assertIn("אורך חופשה גמיש", fb_qs["body"][0])
            self.assertNotIn("לילות", fb_qs["body"][0])

        # Round-trip plan remains 100% intact
        rt_clean = ShareEmailService.sanitize_plan(
            {
                "destination_name": "רומא",
                "destination_iata": "FCO",
                "departure_date": "2027-04-14",
                "return_date": "2027-04-20",
                "trip_nights": 6,
                "outbound_flight": "LY385",
                "return_flight": "LY386",
            }
        )
        self.assertFalse(rt_clean["is_one_way"])
        self.assertEqual(rt_clean["trip_nights"], 6)
        rt_subj, rt_plain, rt_html, _ = ShareEmailService.compose_email_content(
            plan=rt_clean, sender_name="Dan", sender_email="dan@example.com", locale="he"
        )
        self.assertIn("6 לילות", rt_subj)
        self.assertIn("TLV ⇄ FCO", rt_plain)
        self.assertIn("TLV ⇄ FCO", rt_html)


class TestInboundOnlySeatHunter(unittest.TestCase):
    """D3 — Full `INBOUND_ONLY` Seat Hunter (`backend/app/alert_service.py`)."""

    def test_inbound_only_alert_range_and_single_date_matches_only_inbound(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alert_in_basic.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY081",
                        origin_iata="TLV",
                        destination_iata="BKK",
                        direction="OUTBOUND",
                        flight_date="2027-05-10",
                        economy_seats=2,
                        economy_points=40000,
                    ),
                    _live_award(
                        flight_number="LY082",
                        origin_iata="BKK",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-05-12",
                        dep_time="23:50",
                        arr_time="06:30",
                        economy_seats=2,
                        economy_points=40000,
                    ),
                ]
            )
            sess = _login(client, "hunter.in@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # 1) Range window containing BOTH outbound (05-10) and inbound (05-12) -> matches ONLY inbound
            r_rng = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["BKK"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-08",
                    "window_end_date": "2027-05-15",
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "match_direction": "INBOUND_ONLY",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_rng.status_code, 201, r_rng.text)
            rng_data = r_rng.json()
            self.assertEqual(rng_data["match_direction"], "INBOUND_ONLY")
            self.assertEqual(rng_data["status"], "TRIGGERED")
            self.assertEqual(len(rng_data["live_matches"]), 1)
            m = rng_data["live_matches"][0]
            self.assertEqual(m["match_type"], "ONE_WAY")
            self.assertIsNone(m["departure_date"])
            self.assertEqual(m["return_date"], "2027-05-12")
            self.assertIsNone(m["trip_nights"])
            self.assertIsNone(m["outbound_flight"])
            self.assertEqual(m["inbound_flight"]["flight_number"], "LY082")
            self.assertIsNone(m["outbound_seats"])
            self.assertEqual(m["inbound_seats"], 2)
            self.assertEqual(m["min_points_basis"], "ONE_WAY")
            self.assertIn(
                "One way flights to Tel Aviv from Bangkok on 2027-05-12",
                unquote_plus(m["google_flights_url"]),
            )

            # 2) Exact single-date window (start == end == 2027-05-12) -> clean auto-name + matches LY082
            r_single = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["BKK"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-12",
                    "window_end_date": "2027-05-12",
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "match_direction": "INBOUND_ONLY",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_single.status_code, 201, r_single.text)
            single_data = r_single.json()
            self.assertIn("2027-05-12", single_data["alert_name"])
            self.assertNotIn("2027-05-12–2027-05-12", single_data["alert_name"])
            self.assertEqual(single_data["status"], "TRIGGERED")
            self.assertEqual(len(single_data["live_matches"]), 1)
            self.assertEqual(single_data["live_matches"][0]["inbound_flight"]["flight_number"], "LY082")

            # 3) Window with ONLY OUTBOUND (2027-05-10) -> INBOUND_ONLY MUST stay ACTIVE with 0 matches
            r_ob_only_date = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["BKK"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-10",
                    "window_end_date": "2027-05-10",
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "match_direction": "INBOUND_ONLY",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_ob_only_date.status_code, 201, r_ob_only_date.text)
            self.assertEqual(r_ob_only_date.json()["status"], "ACTIVE")
            self.assertEqual(r_ob_only_date.json()["live_matches"], [])

    def test_inbound_only_canonical_key_separation_and_duplicate_409(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alert_in_dup.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "hunter.dup@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            base = {
                "destination_iatas": ["ROM"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-06-01",
                "window_end_date": "2027-06-15",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            }
            r_ob = client.post("/api/v1/alerts", json={**base, "match_direction": "OUTBOUND_ONLY"}, headers=hdr)
            r_ib = client.post("/api/v1/alerts", json={**base, "match_direction": "INBOUND_ONLY"}, headers=hdr)
            self.assertEqual(r_ob.status_code, 201, r_ob.text)
            self.assertEqual(r_ib.status_code, 201, r_ib.text)
            self.assertNotEqual(r_ob.json()["id"], r_ib.json()["id"])

            # Duplicate INBOUND_ONLY with FCO (same metro expansion as ROM) -> 409 duplicate_alert
            r_dup = client.post(
                "/api/v1/alerts",
                json={**base, "destination_iatas": ["FCO"], "match_direction": "INBOUND_ONLY"},
                headers=hdr,
            )
            self.assertEqual(r_dup.status_code, 409, r_dup.text)
            self.assertEqual(r_dup.json()["error_code"], "duplicate_alert")
            self.assertEqual(r_dup.json()["existing_alert_id"], r_ib.json()["id"])

    def test_patch_alert_direction_to_inbound_only_re_evaluates_and_rejects_invalid(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alert_in_patch.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY081",
                        origin_iata="TLV",
                        destination_iata="BKK",
                        direction="OUTBOUND",
                        flight_date="2027-06-10",
                        economy_seats=2,
                        economy_points=40000,
                    )
                ]
            )
            sess = _login(client, "hunter.patch@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            r_create = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["BKK"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-06-08",
                    "window_end_date": "2027-06-14",
                    "required_seats": 2,
                    "match_direction": "OUTBOUND_ONLY",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_create.status_code, 201)
            aid = r_create.json()["id"]
            self.assertEqual(r_create.json()["status"], "TRIGGERED")

            # Switch OUTBOUND_ONLY -> INBOUND_ONLY -> re-evaluates immediately to ACTIVE with 0 matches
            r_patch = client.patch(
                f"/api/v1/alerts/{aid}",
                json={"match_direction": "INBOUND_ONLY"},
                headers=hdr,
            )
            self.assertEqual(r_patch.status_code, 200, r_patch.text)
            self.assertEqual(r_patch.json()["match_direction"], "INBOUND_ONLY")
            self.assertEqual(r_patch.json()["status"], "ACTIVE")
            self.assertEqual(r_patch.json()["live_matches"], [])

            # Now seed an INBOUND flight and run single-alert check + bulk check
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY082",
                        origin_iata="BKK",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-06-12",
                        economy_seats=2,
                        economy_points=40000,
                    )
                ]
            )
            r_chk = client.post(f"/api/v1/alerts/{aid}/check", json={}, headers=hdr)
            self.assertEqual(r_chk.status_code, 200, r_chk.text)
            chk_alert = r_chk.json()["alert"]
            self.assertEqual(chk_alert["status"], "TRIGGERED")
            self.assertEqual(chk_alert["live_matches"][0]["inbound_flight"]["flight_number"], "LY082")

            r_list = client.get("/api/v1/alerts")
            self.assertEqual(r_list.status_code, 200)
            self.assertEqual(r_list.json()["alerts"][0]["match_direction"], "INBOUND_ONLY")

            r_bulk = client.post("/api/v1/alerts/check", json={}, headers=hdr)
            self.assertEqual(r_bulk.status_code, 200, r_bulk.text)
            self.assertGreaterEqual(r_bulk.json()["matched_count"], 1)

            # Invalid match_direction -> 422
            r_bad = client.patch(
                f"/api/v1/alerts/{aid}",
                json={"match_direction": "INVALID_DIR"},
                headers=hdr,
            )
            self.assertEqual(r_bad.status_code, 422)

    def test_inbound_only_guest_401_csrf_403_and_consent_matrix(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alert_in_auth.db"
            client = VacationPlannerTestClient(db_path=db_path)

            payload = {
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-07-01",
                "window_end_date": "2027-07-10",
                "required_seats": 2,
                "match_direction": "INBOUND_ONLY",
                "notify_email": False,
            }
            # Guest -> 401
            self.assertEqual(client.post("/api/v1/alerts", json=payload).status_code, 401)

            sess = _login(client, "hunter.auth@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # Bad CSRF -> 403
            self.assertEqual(
                client.post("/api/v1/alerts", json=payload, headers={"X-CSRF-Token": "bad"}).status_code,
                403,
            )

            # Consent matrix:
            # 1) notify_email=True without opt-in -> 409
            r_no_opt = client.post(
                "/api/v1/alerts",
                json={**payload, "notify_email": True},
                headers=hdr,
            )
            self.assertEqual(r_no_opt.status_code, 409, r_no_opt.text)

            # 2) notify_email=False without opt-in -> 201
            r_inapp = client.post("/api/v1/alerts", json=payload, headers=hdr)
            self.assertEqual(r_inapp.status_code, 201, r_inapp.text)

            # 3) notify_email=True + enable_notifications=True -> atomic opt-in -> 201
            r_opt = client.post(
                "/api/v1/alerts",
                json={
                    **payload,
                    "destination_iatas": ["ATH"],
                    "notify_email": True,
                    "enable_notifications": True,
                },
                headers=hdr,
            )
            self.assertEqual(r_opt.status_code, 201, r_opt.text)
            self.assertTrue(r_opt.json()["notify_email"])

    def test_inbound_only_metro_multi_dest_points_cap_yom_kippur_and_shabbat(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alert_in_filters.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    # LON metro inbound from both LHR & LTN
                    _live_award(
                        flight_number="LY316",
                        origin_iata="LHR",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-05-13",
                        economy_seats=2,
                        economy_points=20000,
                    ),
                    _live_award(
                        flight_number="LY312",
                        origin_iata="LTN",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-05-14",
                        dep_time="08:00",
                        arr_time="14:45",
                        economy_seats=2,
                        economy_points=35000,
                    ),
                    # Shabbat inbound flight (2027-05-15 is Saturday)
                    _live_award(
                        flight_number="LY318",
                        origin_iata="LHR",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-05-15",
                        dep_time="10:00",
                        arr_time="16:45",
                        economy_seats=2,
                        economy_points=18000,
                    ),
                    # Yom Kippur 2027 arrival into TLV (2027-10-11) — MUST ALWAYS be blocked
                    _live_award(
                        flight_number="LY082",
                        origin_iata="BKK",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-10-11",
                        dep_time="09:00",
                        arr_time="15:30",
                        economy_seats=2,
                        economy_points=40000,
                    ),
                ]
            )
            sess = _login(client, "hunter.filters@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # Metro LON + max_points_per_ticket=25000 + avoid_shabbat=True -> matches ONLY LY316 (LHR, 20000, Thursday)
            r_lon = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["LON"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-12",
                    "window_end_date": "2027-05-16",
                    "required_seats": 2,
                    "match_direction": "INBOUND_ONLY",
                    "max_points_per_ticket": 25000,
                    "avoid_shabbat_and_yom_kippur": True,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_lon.status_code, 201, r_lon.text)
            flts = [m["inbound_flight"]["flight_number"] for m in r_lon.json()["live_matches"]]
            self.assertEqual(flts, ["LY316"])

            # Without points cap & avoid_shabbat=False -> matches all 3 (LHR + LTN + Saturday)
            r_lon_all = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["LON"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-12",
                    "window_end_date": "2027-05-16",
                    "required_seats": 1,
                    "match_direction": "INBOUND_ONLY",
                    "avoid_shabbat_and_yom_kippur": False,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_lon_all.status_code, 201, r_lon_all.text)
            flts_all = {m["inbound_flight"]["flight_number"] for m in r_lon_all.json()["live_matches"]}
            self.assertEqual(flts_all, {"LY316", "LY312", "LY318"})

            # Yom Kippur arrival into TLV ALWAYS blocked even with avoid_shabbat=False
            r_yk = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["BKK"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-10-11",
                    "window_end_date": "2027-10-11",
                    "required_seats": 2,
                    "match_direction": "INBOUND_ONLY",
                    "avoid_shabbat_and_yom_kippur": False,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_yk.status_code, 201, r_yk.text)
            self.assertEqual(r_yk.json()["status"], "ACTIVE")
            self.assertEqual(r_yk.json()["live_matches"], [])

    def test_inbound_only_evaluate_alerts_email_he_en_single_date_and_upgrade_override(self) -> None:
        with _EnvCtx(
            {"ELAL_LIVE_FETCH_ENABLED": "0", "SMTP_TEST_MODE": "1"}
        ), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alert_in_email.db"
            client = VacationPlannerTestClient(db_path=db_path)
            fresh_ts = (
                datetime.now(timezone.utc)
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z")
            )

            sess = _login(client, "hunter.mail@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # Create alert BEFORE seeding LY082 so the fresh sync represents a new seat opening
            r_create = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["BKK"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-12",
                    "window_end_date": "2027-05-12",
                    "required_seats": 1,
                    "match_direction": "INBOUND_ONLY",
                    "notify_email": True,
                    "enable_notifications": True,
                    "cooldown_hours": 24,
                },
                headers=hdr,
            )
            self.assertEqual(r_create.status_code, 201, r_create.text)
            alert_id = r_create.json()["id"]

            # Seed fresh 1-seat INBOUND flight on 2027-05-12
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY082",
                        origin_iata="BKK",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-05-12",
                        dep_time="23:50",
                        arr_time="06:30",
                        economy_seats=1,
                        economy_two_plus=False,
                        economy_points=40000,
                        fetched_at=fresh_ts,
                    )
                ]
            )

            # Evaluate alerts in Hebrew (default user locale) -> sends 1 email with honest INBOUND_ONLY subject & single-date label
            eval_he = client.router.alert_service.evaluate_alerts(
                base_url="https://bonusflights.co.il",
            )
            self.assertEqual(eval_he["sent_alerts"], 1)
            outbox = client.router.share_email_service.get_test_outbox()
            msg_he = outbox[-1]
            self.assertIn("🎯 נפתחו מושבי בונוס חזור מבנגקוק (2027-05-12)", msg_he["subject"])
            self.assertNotIn("2027-05-12–2027-05-12", msg_he["subject"])
            self.assertIn("חזור", msg_he["plain_body"])
            self.assertIn("BKK→TLV", msg_he["plain_body"])
            self.assertNotIn("לילות", msg_he["plain_body"])
            self.assertIn("List-Unsubscribe", msg_he["headers"])

            # Switch user preferred_locale to EN and upgrade seats 1 -> 2+ during cooldown -> Upgrade Override fires second email
            with client.router.repository.connection() as conn:
                conn.execute(
                    "UPDATE users SET notification_preferences_json = ? WHERE email = ?",
                    (json.dumps({"preferred_locale": "en"}), "hunter.mail@gmail.com"),
                )
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY082",
                        origin_iata="BKK",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-05-12",
                        dep_time="23:50",
                        arr_time="06:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=40000,
                        fetched_at=fresh_ts,
                    )
                ]
            )
            eval_en = client.router.alert_service.evaluate_alerts(
                base_url="https://bonusflights.co.il",
            )
            self.assertEqual(eval_en["sent_alerts"], 1)
            msg_en = client.router.share_email_service.get_test_outbox()[-1]
            self.assertIn("🎯 EL AL Return Bonus Seats Opened from Bangkok (2027-05-12)", msg_en["subject"])
            self.assertNotIn("2027-05-12–2027-05-12", msg_en["subject"])
            self.assertIn("Return", msg_en["plain_body"])
            self.assertIn("BKK→TLV", msg_en["plain_body"])
            self.assertNotIn("nights", msg_en["plain_body"].lower())
            self.assertEqual(alert_id, r_create.json()["id"])


class TestM2Iteration2Regressions(unittest.TestCase):
    """Regression suite for M2 Iteration 2 fixes (Challenger Bugs 1–5 + Reviewer Minor Finding 1)."""

    def test_bug1_overnight_yom_kippur_tlv_arrival_blocked_while_early_arrival_allowed(self) -> None:
        yk_eve, _yk_day = IsraeliWorkplaceCalendarService.yom_kippur_closure_window(2027)
        self.assertEqual(yk_eve.isoformat(), "2027-10-10")
        prev_day = "2027-10-09"

        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "yk_overnight.db"
            client = VacationPlannerTestClient(db_path=db_path)

            # Seed two overnight INBOUND BKK->TLV flights departing 2027-10-09 23:00:
            # - LY082 arrives 14:30 on yk_eve (after 13:00 Ben Gurion closure -> MUST be UNAVAILABLE)
            # - LY084 arrives 07:00 on yk_eve (before 13:00 closure -> MUST remain AVAILABLE)
            # Also seed a valid outbound flight on 2027-10-05 for the RT overnight check.
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY082",
                        origin_iata="BKK",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date=prev_day,
                        dep_time="23:00",
                        arr_time="14:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=37500,
                    ),
                    _live_award(
                        flight_number="LY084",
                        origin_iata="BKK",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date=prev_day,
                        dep_time="23:00",
                        arr_time="07:00",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=37500,
                    ),
                    _live_award(
                        flight_number="LY081",
                        origin_iata="TLV",
                        destination_iata="BKK",
                        direction="OUTBOUND",
                        flight_date="2027-10-05",
                        dep_time="22:00",
                        arr_time="13:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=37500,
                    ),
                ]
            )
            sess = _login(client, "yk.overnight@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # 1) Overnight arrival at 14:30 on yk_eve -> UNAVAILABLE + Iron Rule scrub
            snap_blocked = _one_way_snapshot(
                direction="INBOUND",
                dest="BKK",
                flight_date=prev_day,
                flight_number="LY082",
                seats=2,
                min_pts=37500,
            )
            snap_blocked["itinerary"]["inbound_legs"][0]["departure_time_local"] = "23:00"
            snap_blocked["itinerary"]["inbound_legs"][0]["arrival_time_local"] = "14:30"
            r_blocked = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": snap_blocked},
                headers=hdr,
            )
            self.assertEqual(r_blocked.status_code, 201, r_blocked.text)
            item_blocked = r_blocked.json()
            self.assertEqual(item_blocked["live_availability_status"], "UNAVAILABLE")
            self.assertFalse(item_blocked["is_bookable"])
            it_blocked = item_blocked["live_proposal"]["itinerary"]
            self.assertIsNone(it_blocked["elal_google_flights_url"])
            self.assertIsNone(it_blocked["elal_google_flights_single_adult_url"])
            self.assertIsNone(it_blocked["booking_deep_link_url"])
            self.assertIsNone(it_blocked["rbddataclients_verify_url"])
            self.assertEqual(it_blocked["bonus_direction_coverage"], "NONE")
            self.assertNotIn("LY_CASH", json.dumps(item_blocked))

            # 2) Overnight arrival at 07:00 on yk_eve (before 13:00 shutdown) -> AVAILABLE + bookable
            snap_allowed = _one_way_snapshot(
                direction="INBOUND",
                dest="BKK",
                flight_date=prev_day,
                flight_number="LY084",
                seats=2,
                min_pts=37500,
            )
            snap_allowed["itinerary"]["inbound_legs"][0]["departure_time_local"] = "23:00"
            snap_allowed["itinerary"]["inbound_legs"][0]["arrival_time_local"] = "07:00"
            r_allowed = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": snap_allowed},
                headers=hdr,
            )
            self.assertEqual(r_allowed.status_code, 201, r_allowed.text)
            item_allowed = r_allowed.json()
            self.assertEqual(item_allowed["live_availability_status"], "AVAILABLE")
            self.assertTrue(item_allowed["is_bookable"])
            self.assertTrue(item_allowed["live_proposal"]["itinerary"]["elal_google_flights_url"])

            # 3) Round-trip favorite with overnight inbound landing 14:30 on yk_eve -> UNAVAILABLE
            r_rt_blocked = client.post(
                "/api/v1/favorites",
                json={
                    "proposal_snapshot": {
                        "origin_iata": "TLV",
                        "destination_iata": "BKK",
                        "departure_date": "2027-10-05",
                        "return_date": prev_day,
                        "trip_nights": 4,
                        "outbound_flight_number": "LY081",
                        "inbound_flight_number": "LY082",
                        "bonus_direction_coverage": "BOTH_DIRECTIONS",
                    }
                },
                headers=hdr,
            )
            self.assertEqual(r_rt_blocked.status_code, 201, r_rt_blocked.text)
            rt_item = r_rt_blocked.json()
            self.assertEqual(rt_item["live_availability_status"], "UNAVAILABLE")
            self.assertFalse(rt_item["is_bookable"])
            self.assertIsNone(rt_item["live_proposal"]["itinerary"]["elal_google_flights_url"])

    def test_bug2_share_email_string_false_preserves_round_trip(self) -> None:
        base_rt = {
            "destination_name": "רומא",
            "destination_iata": "FCO",
            "departure_date": "2027-05-10",
            "return_date": "2027-05-15",
            "trip_nights": 5,
            "bonus_direction_coverage": "BOTH_DIRECTIONS",
            "outbound_flight": "LY385",
            "return_flight": "LY386",
            "workdays_summary": "2 ימי חופש",
            "school_fit_summary": "0 ימי חיסור",
        }
        for falsy_val in ("false", "False", "0", "no", "off", "", 0, False):
            raw = dict(base_rt, is_one_way=falsy_val)
            san = ShareEmailService.sanitize_plan(raw)
            self.assertFalse(san["is_one_way"], f"Expected False for is_one_way={falsy_val!r}")
            self.assertEqual(san["departure_date"], "2027-05-10")
            self.assertEqual(san["return_date"], "2027-05-15")
            self.assertEqual(san["trip_nights"], 5)
            self.assertEqual(san["return_flight"], "LY386")
            self.assertEqual(san["workdays_summary"], "2 ימי חופש")
            self.assertEqual(san["school_fit_summary"], "0 ימי חיסור")

            # Direct compose_email_content must also preserve round-trip rendering
            subj, plain, html_body, _gmail = ShareEmailService.compose_email_content(
                plan=raw,
                sender_name="דנה",
                sender_email="dana@example.com",
                locale="he",
            )
            self.assertIn("2027-05-10–2027-05-15", subj)
            self.assertIn("5 לילות", subj)
            self.assertIn("LY386", plain)
            self.assertIn("2 ימי חופש", html_body)

        # Truthy string values still coerce to True
        for truthy_val in ("true", "TRUE", "1", "yes", "on", 1, True):
            san_ow = ShareEmailService.sanitize_plan(dict(base_rt, is_one_way=truthy_val))
            self.assertTrue(san_ow["is_one_way"], f"Expected True for is_one_way={truthy_val!r}")
            self.assertIsNone(san_ow["trip_nights"])

    def test_bug3_direct_compose_direction_precedence_and_url_sanitization(self) -> None:
        subj, plain, html_body, gmail_url = ShareEmailService.compose_email_content(
            plan={
                "destination_name": "בנגקוק",
                "destination_iata": "BKK",
                "departure_date": "2027-05-10",
                "return_date": "",
                "bonus_direction_coverage": "INBOUND_ONLY",
                "booking_url": "javascript:alert(1)",
                "single_adult_booking_url": "data:text/html,<script>alert(2)</script>",
                "app_url": "javascript:void(0)",
            },
            sender_name="דנה",
            sender_email="dana@example.com",
            locale="he",
        )
        # Present departure_date MUST win over conflicting INBOUND_ONLY hint (never empty date!)
        self.assertIn("2027-05-10", subj)
        self.assertIn("TLV → BKK", subj)
        self.assertNotIn("( ·", subj)
        self.assertIn("תאריך טיסה: 2027-05-10", plain)
        self.assertIn("2027-05-10", html_body)

        # Unsafe URLs MUST be stripped in direct compose_email_content
        self.assertNotIn("javascript:", html_body.lower())
        self.assertNotIn("javascript:", plain.lower())
        self.assertNotIn("data:text/html", html_body.lower())
        self.assertNotIn("data:text/html", plain.lower())
        self.assertIn("https://bonusflights.co.il", html_body)
        self.assertIn("https://mail.google.com/mail/?", gmail_url)

    def test_bug4_explicit_is_one_way_true_strips_stale_opposite_date_while_legacy_rt_stays_rt(self) -> None:
        # 1) Explicit is_one_way=True + INBOUND with stale departure_date -> strips outbound fields
        ex_in = _extract_snapshot_fields(
            {
                "destination_iata": "BKK",
                "departure_date": "2027-05-10",
                "return_date": "2027-05-17",
                "trip_nights": 7,
                "workplace_vacation_days_cost": 3,
                "outbound_flight_number": "LY081",
                "inbound_flight_number": "LY082",
                "saved_outbound_seats": 2,
                "saved_inbound_seats": 2,
                "is_one_way": True,
                "one_way_direction": "INBOUND",
                "bonus_direction_coverage": "INBOUND_ONLY",
            }
        )
        self.assertTrue(ex_in["is_one_way"])
        self.assertEqual(ex_in["one_way_direction"], "INBOUND")
        self.assertIsNone(ex_in["departure_date"])
        self.assertEqual(ex_in["return_date"], "2027-05-17")
        self.assertIsNone(ex_in["trip_nights"])
        self.assertIsNone(ex_in["workdays_off_required"])
        self.assertIsNone(ex_in["outbound_flight_number"])
        self.assertIsNone(ex_in["saved_outbound_seats"])
        self.assertEqual(ex_in["inbound_flight_number"], "LY082")

        # 2) Explicit is_one_way=True + OUTBOUND with stale return_date -> strips inbound fields
        ex_out = _extract_snapshot_fields(
            {
                "destination_iata": "BKK",
                "departure_date": "2027-05-10",
                "return_date": "2027-05-17",
                "trip_nights": 7,
                "workplace_vacation_days_cost": 3,
                "outbound_flight_number": "LY081",
                "inbound_flight_number": "LY082",
                "is_one_way": True,
                "one_way_direction": "OUTBOUND",
                "bonus_direction_coverage": "OUTBOUND_ONLY",
            }
        )
        self.assertTrue(ex_out["is_one_way"])
        self.assertEqual(ex_out["one_way_direction"], "OUTBOUND")
        self.assertEqual(ex_out["departure_date"], "2027-05-10")
        self.assertIsNone(ex_out["return_date"])
        self.assertIsNone(ex_out["trip_nights"])
        self.assertIsNone(ex_out["workdays_off_required"])
        self.assertIsNone(ex_out["inbound_flight_number"])

        # 3) Legacy degraded RT favorite (is_one_way omitted / False / "false", bare INBOUND_ONLY coverage) stays RT
        for non_true in (None, False, "false"):
            snap_rt = {
                "destination_iata": "BKK",
                "departure_date": "2027-05-10",
                "return_date": "2027-05-17",
                "trip_nights": 7,
                "workplace_vacation_days_cost": 3,
                "bonus_direction_coverage": "INBOUND_ONLY",
            }
            if non_true is not None:
                snap_rt["is_one_way"] = non_true
            ex_rt = _extract_snapshot_fields(snap_rt)
            self.assertFalse(ex_rt["is_one_way"], f"Legacy RT must stay RT for is_one_way={non_true!r}")
            self.assertEqual(ex_rt["departure_date"], "2027-05-10")
            self.assertEqual(ex_rt["return_date"], "2027-05-17")
            self.assertEqual(ex_rt["trip_nights"], 7)

    def test_bug5_and_minor1_strict_iso_date_validation_and_sundor_2u_minimal_sold_out(self) -> None:
        # 1) Reject trailing garbage, impossible calendar dates, and non-string types (0, False, 123, [], {})
        bad_dates = [
            "2027-04-20 garbage",
            "2027-04-20Tgarbage",
            "2027-02-30",
            0,
            False,
            12345,
            [],
            {},
        ]
        for bad in bad_dates:
            with self.assertRaises(ShortlistError, msg=f"Expected 422 for departure_date={bad!r}") as ctx:
                _extract_snapshot_fields(
                    {
                        "destination_iata": "BKK",
                        "departure_date": bad,
                        "return_date": "2027-05-10",
                    }
                )
            self.assertEqual(ctx.exception.status_code, 422)
            self.assertEqual(ctx.exception.error_code, "invalid_snapshot")

        # Valid ISO datetime timestamps still normalize cleanly to YYYY-MM-DD
        ok_ts = _extract_snapshot_fields(
            {
                "destination_iata": "BKK",
                "departure_date": "2027-04-20T12:30:00Z",
            }
        )
        self.assertEqual(ok_ts["departure_date"], "2027-04-20")
        self.assertTrue(ok_ts["is_one_way"])

        # 2) Minimal SOLD_OUT 2U451 snapshot on non-Sun-d'Or-default city FCO preserves primary_carrier_iata == "2U"
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "sundor_minimal_sold_out.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "sundor.soldout@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            r_save = client.post(
                "/api/v1/favorites",
                json={
                    "proposal_snapshot": {
                        "destination_iata": "FCO",
                        "return_date": "2027-06-16",
                        "inbound_flight_number": "2U451",
                        "saved_inbound_seats": 2,
                    }
                },
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)
            item = r_save.json()
            self.assertEqual(item["live_availability_status"], "SOLD_OUT")
            self.assertFalse(item["is_bookable"])
            live_it = item["live_proposal"]["itinerary"]
            self.assertEqual(live_it["primary_carrier_iata"], "2U")
            self.assertTrue(live_it["is_elal_flight"])
            self.assertEqual(len(live_it["inbound_legs"]), 1)
            self.assertEqual(live_it["inbound_legs"][0]["flight_number"], "2U451")
            self.assertEqual(live_it["inbound_legs"][0]["operating_carrier"], "2U")
            self.assertEqual(live_it["outbound_legs"], [])
            self.assertNotIn("LY_CASH", json.dumps(item))


class TestM4Tier3PairwiseRegressions(unittest.TestCase):
    """Regression suite for M4.3 cross-feature pairwise bug fixes (Bug #2: one-way alert canonical key)."""

    def test_one_way_alert_duplicate_ignores_trip_nights_on_post_and_patch(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alert_ow_dup_nights.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "ow.dup.nights@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            for direction in ("INBOUND_ONLY", "OUTBOUND_ONLY"):
                other_dir = "OUTBOUND_ONLY" if direction == "INBOUND_ONLY" else "INBOUND_ONLY"
                win_start = "2027-10-15" if direction == "INBOUND_ONLY" else "2027-11-01"
                win_end = "2027-10-22" if direction == "INBOUND_ONLY" else "2027-11-08"

                # Compact card modal sends min=1, max=14
                r_first = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["BKK"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": win_start,
                        "window_end_date": win_end,
                        "min_trip_nights": 1,
                        "max_trip_nights": 14,
                        "required_seats": 2,
                        "preferred_cabins": ["ECONOMY"],
                        "match_direction": direction,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_first.status_code, 201, r_first.text)
                first_id = r_first.json()["id"]

                # Full alert form sends min=4, max=10 for the identical one-way alert -> MUST return 409 duplicate_alert
                r_dup_post = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["BKK"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": win_start,
                        "window_end_date": win_end,
                        "min_trip_nights": 4,
                        "max_trip_nights": 10,
                        "required_seats": 2,
                        "preferred_cabins": ["ECONOMY"],
                        "match_direction": direction,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_dup_post.status_code, 409, r_dup_post.text)
                self.assertEqual(r_dup_post.json().get("error_code"), "duplicate_alert")
                self.assertEqual(r_dup_post.json().get("existing_alert_id"), first_id)

                # Self-PATCH changing min/max nights on the same alert still succeeds (excluded by alert_id)
                r_self_patch = client.patch(
                    f"/api/v1/alerts/{first_id}",
                    json={"min_trip_nights": 2, "max_trip_nights": 12},
                    headers=hdr,
                )
                self.assertEqual(r_self_patch.status_code, 200, r_self_patch.text)

                # Create a non-duplicate alert with opposite direction and min=4, max=10, then PATCH its direction to collide -> 409
                r_other = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["BKK"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": win_start,
                        "window_end_date": win_end,
                        "min_trip_nights": 4,
                        "max_trip_nights": 10,
                        "required_seats": 2,
                        "preferred_cabins": ["ECONOMY"],
                        "match_direction": other_dir,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_other.status_code, 201, r_other.text)
                other_id = r_other.json()["id"]

                r_dup_patch = client.patch(
                    f"/api/v1/alerts/{other_id}",
                    json={"match_direction": direction},
                    headers=hdr,
                )
                self.assertEqual(r_dup_patch.status_code, 409, r_dup_patch.text)
                self.assertEqual(r_dup_patch.json().get("error_code"), "duplicate_alert")
                self.assertEqual(r_dup_patch.json().get("existing_alert_id"), first_id)

                # Clean up the opposite-direction alert so next loop iteration stays clean
                r_del_other = client.delete(f"/api/v1/alerts/{other_id}", headers=hdr)
                self.assertEqual(r_del_other.status_code, 200, r_del_other.text)

    def test_both_and_any_direction_alerts_preserve_trip_nights_distinction(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alert_rt_nights_distinct.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = _login(client, "rt.nights.distinct@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            for direction in ("BOTH_DIRECTIONS", "ANY_DIRECTION"):
                r_a = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["FCO"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": "2027-06-01",
                        "window_end_date": "2027-06-20",
                        "min_trip_nights": 1,
                        "max_trip_nights": 14,
                        "required_seats": 2,
                        "preferred_cabins": ["ECONOMY"],
                        "match_direction": direction,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_a.status_code, 201, r_a.text)

                # Different (min_trip_nights, max_trip_nights) MUST remain distinct for BOTH_DIRECTIONS and ANY_DIRECTION
                r_b = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["FCO"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": "2027-06-01",
                        "window_end_date": "2027-06-20",
                        "min_trip_nights": 4,
                        "max_trip_nights": 10,
                        "required_seats": 2,
                        "preferred_cabins": ["ECONOMY"],
                        "match_direction": direction,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_b.status_code, 201, r_b.text)
                self.assertNotEqual(r_a.json()["id"], r_b.json()["id"])

                # Exact same nights on BOTH_DIRECTIONS / ANY_DIRECTION still returns 409 duplicate_alert
                r_dup = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["FCO"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": "2027-06-01",
                        "window_end_date": "2027-06-20",
                        "min_trip_nights": 4,
                        "max_trip_nights": 10,
                        "required_seats": 2,
                        "preferred_cabins": ["ECONOMY"],
                        "match_direction": direction,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_dup.status_code, 409, r_dup.text)
                self.assertEqual(r_dup.json().get("error_code"), "duplicate_alert")
                self.assertEqual(r_dup.json().get("existing_alert_id"), r_b.json()["id"])


class TestM2RepoInvariants(unittest.TestCase):
    """R5 invariants: 0 `LY_CASH` in `backend/`, `schema.sql` parity, untouched production DB."""

    def test_zero_ly_cash_in_backend_schema_parity_and_db_unchanged(self) -> None:
        backend_dir = REPO_ROOT / "backend"
        hits: list[str] = []
        for py_file in sorted(backend_dir.rglob("*.py")):
            text = py_file.read_text(encoding="utf-8")
            if "LY_CASH" in text:
                hits.append(str(py_file.relative_to(REPO_ROOT)))
        self.assertEqual(hits, [], f"LY_CASH still found in backend files: {hits}")

        s1 = (REPO_ROOT / "backend/app/db/schema.sql").read_bytes()
        s2 = (REPO_ROOT / "backend/app/storage_cache/schema.sql").read_bytes()
        self.assertEqual(s1, s2, "schema.sql copies must be byte-for-byte identical")

        prod_db = REPO_ROOT / "data/vacation_planner.db"
        digest = hashlib.sha256(prod_db.read_bytes()).hexdigest()
        self.assertEqual(digest, EXPECTED_PROD_DB_SHA256, "data/vacation_planner.db must never be mutated")


if __name__ == "__main__":
    unittest.main()

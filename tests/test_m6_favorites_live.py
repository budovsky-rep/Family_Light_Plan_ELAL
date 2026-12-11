"""M3 R2 Tests: Always-Live Full-Card Favorites Rehydration, Iron Rule, Open-Jaw & Schema 17->16."""

from __future__ import annotations

from datetime import date, timedelta
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from backend.app.main import VacationPlannerTestClient
from backend.app.schemas.domain import ElAlBonusAvailability
from backend.app.storage_cache.repository import SQLiteRepository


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
    arr_time: str = "10:45",
    economy_seats: int = 2,
    economy_two_plus: bool = True,
    economy_points: int = 14000,
    premium_seats: int = 0,
    business_seats: int = 0,
    premium_points: int | None = None,
    business_points: int | None = None,
    row_id: str | None = None,
    operating_carrier: str = "LY",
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
        fetched_at="2026-11-28T10:00:00Z",
        expires_at="2029-12-31T00:00:00Z",
    )


def _canonical_card_payload(
    *,
    dest: str = "FCO",
    return_origin: str | None = None,
    dep: str = "2027-04-14",
    ret: str = "2027-04-20",
    out_flt: str = "LY385",
    in_flt: str = "LY386",
    out_seats: int = 2,
    in_seats: int = 2,
    min_pts: int = 48000,
    coverage: str = "BOTH_DIRECTIONS",
    strategy: str = "FULL_BONUS_SAME_CABIN",
) -> dict:
    ret_orig = return_origin or dest
    return {
        "id": f"prop-{dest.lower()}-{ret_orig.lower()}-{dep}",
        "associated_holiday_codes": ["PESACH"],
        "workplace_vacation_days_cost": 2.0,
        "combined_trip_optimization_score": 88.5,
        "itinerary": {
            "origin_iata": "TLV",
            "destination_iata": dest,
            "return_origin_iata": ret_orig,
            "destination_city_he": "רומא" if dest == "FCO" else "מילאנו",
            "destination_city_en": "Rome" if dest == "FCO" else "Milan",
            "departure_date": dep,
            "return_date": ret,
            "trip_nights": 6,
            "primary_cabin": "ECONOMY",
            "bonus_direction_coverage": coverage,
            "fulfillment_strategy": strategy,
            "seated_passengers_count": 2,
            "outbound_bonus_id": f"{out_flt}_{dep}" if out_flt else None,
            "inbound_bonus_id": f"{in_flt}_{ret}" if in_flt else None,
            "outbound_bonus_seats": out_seats,
            "inbound_bonus_seats": in_seats,
            "outbound_bonus_seats_is_two_plus": out_seats >= 2,
            "inbound_bonus_seats_is_two_plus": in_seats >= 2,
            "min_points_per_bonus_ticket": min_pts,
            "min_points_basis": "ROUND_TRIP" if coverage == "BOTH_DIRECTIONS" else "ONE_WAY",
            "outbound_legs": [
                {
                    "flight_number": out_flt,
                    "operating_carrier": "LY",
                    "origin_iata": "TLV",
                    "destination_iata": dest,
                    "flight_date": dep,
                    "departure_time_local": "08:00",
                    "arrival_time_local": "10:45",
                }
            ],
            "inbound_legs": [
                {
                    "flight_number": in_flt,
                    "operating_carrier": "LY",
                    "origin_iata": ret_orig,
                    "destination_iata": "TLV",
                    "flight_date": ret,
                    "departure_time_local": "14:00",
                    "arrival_time_local": "18:30",
                }
            ],
            "booking_deep_link_url": "https://www.elal.com/heb/israel",
            "elal_google_flights_url": "https://www.google.com/travel/flights?q=Rome",
            "elal_google_flights_single_adult_url": "https://www.google.com/travel/flights?q=Rome+1+adult",
            "rbddataclients_verify_url": "https://www.elal.com/rbddataclients/",
        },
    }


class TestM6FavoritesLiveRehydration(unittest.TestCase):
    def _login(self, client: VacationPlannerTestClient, email: str) -> dict:
        with _EnvCtx({"VACATION_PLANNER_AUTH_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
            r = client.post("/api/v1/auth/test-login", json={"email": email})
            self.assertEqual(r.status_code, 200, r.text)
            return client.get("/api/v1/auth/session").json()

    def _assert_iron_rule(self, live_proposal: dict) -> None:
        it = live_proposal["itinerary"]
        self.assertEqual(it["outbound_bonus_seats"], 0)
        self.assertEqual(it["inbound_bonus_seats"], 0)
        self.assertFalse(it["outbound_bonus_seats_is_two_plus"])
        self.assertFalse(it["inbound_bonus_seats_is_two_plus"])
        self.assertEqual(it["bonus_direction_coverage"], "NONE")
        self.assertIsNone(it["min_points_per_bonus_ticket"])
        self.assertIsNone(it["min_points_basis"])
        self.assertIsNone(it.get("elal_award_pricing"))
        self.assertIsNone(it["booking_deep_link_url"])
        self.assertIsNone(it["elal_google_flights_url"])
        self.assertIsNone(it["elal_google_flights_single_adult_url"])
        self.assertIsNone(it["rbddataclients_verify_url"])
        self.assertFalse(it["utilizes_elal_bonus"])
        self.assertEqual(it["bonus_tickets_count"], 0)
        self.assertEqual(it["cash_tickets_count"], 0)
        self.assertFalse(it["requires_two_plus_seat_verification"])
        self.assertIsNone(it["outbound_bonus_id"])
        self.assertIsNone(it["inbound_bonus_id"])
        self.assertEqual(live_proposal["flight_bonus_value_score"], 0.0)
        self.assertNotIn("בונוס בשני הכיוונים", live_proposal["explanation_summary_he"])

    def test_save_and_get_favorites_returns_full_live_card_schema(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_live_schema.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=14000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        dep_time="14:00",
                        arr_time="18:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=14000,
                    ),
                ]
            )
            sess = self._login(client, "live.card@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _canonical_card_payload(), "user_note": "מלון ליד הפנתיאון"},
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)
            saved = r_save.json()
            self.assertEqual(saved["live_availability_status"], "AVAILABLE")
            self.assertTrue(saved["is_bookable"])
            self.assertIn("live_proposal", saved)
            self.assertNotIn("proposal_snapshot", saved)

            # Default GET /api/v1/favorites (NO ?recheck=1) must live-rehydrate full card
            r_get = client.get("/api/v1/favorites")
            self.assertEqual(r_get.status_code, 200, r_get.text)
            body = r_get.json()
            self.assertEqual(body["total_count"], 1)
            self.assertEqual(body["count"], 1)
            self.assertEqual(body["bookable_count"], 1)
            self.assertEqual(body["unavailable_count"], 0)
            self.assertTrue(body["last_bonus_sync_at"])
            self.assertNotIn("active_share_links", body)

            item = body["items"][0]
            self.assertNotIn("proposal_snapshot", item)
            self.assertEqual(item["live_availability_status"], "AVAILABLE")
            self.assertTrue(item["is_bookable"])
            self.assertEqual(item["user_note"], "מלון ליד הפנתיאון")

            changes = item["live_changes"]
            self.assertFalse(changes["has_changes"])
            self.assertFalse(changes["seats_changed"])
            self.assertFalse(changes["points_changed"])
            self.assertFalse(changes["coverage_changed"])
            self.assertEqual(changes["saved_min_points"], 48000)
            self.assertEqual(changes["live_min_points"], 48000)
            self.assertEqual(changes["saved_outbound_seats"], 2)
            self.assertEqual(changes["live_outbound_seats"], 2)
            self.assertEqual(changes["saved_inbound_seats"], 2)
            self.assertEqual(changes["live_inbound_seats"], 2)
            self.assertEqual(changes["summary_he"], "")

            lp = item["live_proposal"]
            for req_key in (
                "weather_metrics",
                "workplace_vacation_days_cost",
                "combined_trip_optimization_score",
                "holiday_alignment_score",
                "flight_bonus_value_score",
                "explanation_summary_he",
                "itinerary",
            ):
                self.assertIn(req_key, lp)

            it = lp["itinerary"]
            self.assertEqual(len(it["outbound_legs"]), 1)
            self.assertEqual(len(it["inbound_legs"]), 1)
            self.assertEqual(it["outbound_bonus_seats"], 2)
            self.assertEqual(it["inbound_bonus_seats"], 2)
            self.assertTrue(it["outbound_bonus_seats_is_two_plus"])
            self.assertTrue(it["inbound_bonus_seats_is_two_plus"])
            self.assertEqual(it["bonus_direction_coverage"], "BOTH_DIRECTIONS")
            self.assertEqual(it["min_points_per_bonus_ticket"], 48000)
            self.assertEqual(it["min_points_basis"], "ROUND_TRIP")
            self.assertTrue(it["booking_deep_link_url"])
            self.assertTrue(it["elal_google_flights_url"])
            self.assertTrue(it["elal_google_flights_single_adult_url"])
            self.assertTrue(it["rbddataclients_verify_url"])

    def test_live_sync_updates_seats_and_points_with_live_changes(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_live_delta.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=14000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        dep_time="14:00",
                        arr_time="18:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=14000,
                    ),
                ]
            )
            sess = self._login(client, "delta.sync@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _canonical_card_payload()},
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)

            # Subsequent sync drops outbound to 1 seat (not 2+) and user enables FLY CARD (-20% official FCO Summer: 48,000 -> 38,400 RT / 24,000 -> 19,200 OW)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_seats=1,
                        economy_two_plus=False,
                        economy_points=24000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        dep_time="14:00",
                        arr_time="18:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=24000,
                    ),
                ]
            )
            r_fc = client.put(
                "/api/v1/profile",
                json={"has_flycard": True, "flycard_tier": "FLY_CARD"},
                headers=hdr,
            )
            self.assertEqual(r_fc.status_code, 200, r_fc.text)

            r_get = client.get("/api/v1/favorites")
            self.assertEqual(r_get.status_code, 200)
            item = r_get.json()["items"][0]
            self.assertEqual(item["live_availability_status"], "AVAILABLE")
            self.assertTrue(item["is_bookable"])

            it = item["live_proposal"]["itinerary"]
            self.assertEqual(it["outbound_bonus_seats"], 1)
            self.assertFalse(it["outbound_bonus_seats_is_two_plus"])
            self.assertEqual(it["inbound_bonus_seats"], 2)
            self.assertTrue(it["inbound_bonus_seats_is_two_plus"])
            self.assertEqual(it["min_points_per_bonus_ticket"], 38400)

            ch = item["live_changes"]
            self.assertTrue(ch["has_changes"])
            self.assertTrue(ch["seats_changed"])
            self.assertTrue(ch["points_changed"])
            self.assertFalse(ch["coverage_changed"])
            self.assertEqual(ch["saved_outbound_seats"], 2)
            self.assertEqual(ch["live_outbound_seats"], 1)
            self.assertEqual(ch["saved_min_points"], 48000)
            self.assertEqual(ch["live_min_points"], 38400)
            self.assertEqual(ch["saved_min_points_one_way"], 24000)
            self.assertEqual(ch["live_min_points_one_way"], 19200)
            self.assertTrue(ch["summary_he"])
            self.assertIn("24,000", ch["summary_he"])
            self.assertIn("19,200", ch["summary_he"])
            self.assertNotIn("38,400", ch["summary_he"])

    def test_sync_removal_marks_sold_out_and_enforces_iron_rule(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_sold_out.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                    ),
                ]
            )
            sess = self._login(client, "soldout.sync@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _canonical_card_payload(), "user_note": "טיול פסח"},
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201)

            client.router.repository.reconcile_live_bonus_slices(
                [{"destinations": ["FCO"], "start_date": "2027-04-01", "end_date": "2027-04-30", "cabins": ["E", "A", "I"]}]
            )

            r_get = client.get("/api/v1/favorites")
            self.assertEqual(r_get.status_code, 200)
            body = r_get.json()
            self.assertEqual(body["total_count"], 1)
            self.assertEqual(body["bookable_count"], 0)
            self.assertEqual(body["unavailable_count"], 1)

            item = body["items"][0]
            self.assertEqual(item["live_availability_status"], "SOLD_OUT")
            self.assertFalse(item["is_bookable"])
            self._assert_iron_rule(item["live_proposal"])

            # Read-only metadata preserved
            it = item["live_proposal"]["itinerary"]
            self.assertEqual(it["destination_iata"], "FCO")
            self.assertEqual(it["departure_date"], "2027-04-14")
            self.assertEqual(it["return_date"], "2027-04-20")
            self.assertEqual(it["trip_nights"], 6)
            self.assertEqual(item["user_note"], "טיול פסח")
            self.assertTrue(item["live_changes"]["has_changes"])
            self.assertTrue(item["live_changes"]["coverage_changed"])

    def test_partial_availability_both_directions_to_outbound_only_and_legacy_check_safety(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_partial.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=14000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        dep_time="14:00",
                        arr_time="18:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=14000,
                    ),
                ]
            )
            sess = self._login(client, "partial.sync@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _canonical_card_payload()},
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201)

            # Reconcile ONLY the inbound date (2027-04-20), leaving outbound (2027-04-14) intact
            client.router.repository.reconcile_live_bonus_slices(
                [{"destinations": ["FCO"], "start_date": "2027-04-20", "end_date": "2027-04-20", "cabins": ["E", "A", "I"]}]
            )

            r_get = client.get("/api/v1/favorites")
            self.assertEqual(r_get.status_code, 200)
            body = r_get.json()
            self.assertEqual(body["bookable_count"], 1)
            self.assertEqual(body["unavailable_count"], 0)

            item = body["items"][0]
            self.assertEqual(item["live_availability_status"], "PARTIAL_AVAILABLE")
            self.assertTrue(item["is_bookable"])

            it = item["live_proposal"]["itinerary"]
            self.assertEqual(it["bonus_direction_coverage"], "OUTBOUND_ONLY")
            self.assertEqual(it["outbound_bonus_seats"], 2)
            self.assertEqual(it["inbound_bonus_seats"], 0)
            self.assertEqual(it["min_points_per_bonus_ticket"], 24000)
            self.assertEqual(it["min_points_basis"], "ONE_WAY")

            ch = item["live_changes"]
            self.assertTrue(ch["has_changes"])
            self.assertTrue(ch["coverage_changed"])
            self.assertTrue(ch["seats_changed"])
            self.assertFalse(ch["points_changed"])
            self.assertEqual(ch["saved_min_points_one_way"], 24000)
            self.assertEqual(ch["live_min_points_one_way"], 24000)
            self.assertIn("חזור", ch["summary_he"])
            self.assertNotIn("מחיר הנקודות עודכן", ch["summary_he"])

    def test_open_jaw_return_origin_iata_rehydration_and_partial_degradation(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_open_jaw.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY387",
                        origin_iata="TLV",
                        destination_iata="MXP",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=15000,
                    ),
                    _live_award(
                        flight_number="LY388",
                        origin_iata="MXP",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        dep_time="15:00",
                        arr_time="19:45",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=15000,
                    ),
                    _live_award(
                        flight_number="LY384",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        dep_time="21:45",
                        arr_time="02:10",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=15000,
                    ),
                ]
            )
            sess = self._login(client, "openjaw@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            oj_snap = _canonical_card_payload(
                dest="MXP",
                return_origin="FCO",
                out_flt="LY387",
                in_flt="LY384",
                min_pts=30000,
            )
            rt_snap = _canonical_card_payload(
                dest="MXP",
                return_origin="MXP",
                out_flt="LY387",
                in_flt="LY388",
                min_pts=30000,
            )
            r_oj = client.post("/api/v1/favorites", json={"proposal_snapshot": oj_snap}, headers=hdr)
            r_rt = client.post("/api/v1/favorites", json={"proposal_snapshot": rt_snap}, headers=hdr)
            self.assertEqual(r_oj.status_code, 201, r_oj.text)
            self.assertEqual(r_rt.status_code, 201, r_rt.text)
            self.assertNotEqual(r_oj.json()["proposal_fingerprint"], r_rt.json()["proposal_fingerprint"])
            oj_id = r_oj.json()["id"]

            r_get = client.get("/api/v1/favorites")
            self.assertEqual(r_get.status_code, 200)
            by_id = {it["id"]: it for it in r_get.json()["items"]}
            self.assertEqual(len(by_id), 2)
            oj_item = by_id[oj_id]
            self.assertEqual(oj_item["live_availability_status"], "AVAILABLE")
            self.assertEqual(oj_item["live_proposal"]["itinerary"]["bonus_direction_coverage"], "BOTH_DIRECTIONS")
            self.assertEqual(oj_item["live_proposal"]["itinerary"]["destination_iata"], "MXP")
            self.assertEqual(oj_item["live_proposal"]["itinerary"]["return_origin_iata"], "FCO")

            # Reconcile ONLY FCO (the Open-Jaw return airport) -> Open-Jaw degrades to PARTIAL_AVAILABLE
            # while STILL preserving return_origin_iata == "FCO"
            client.router.repository.reconcile_live_bonus_slices(
                [{"destinations": ["FCO"], "start_date": "2027-04-01", "end_date": "2027-04-30", "cabins": ["E", "A", "I"]}]
            )
            r_after = client.get("/api/v1/favorites")
            self.assertEqual(r_after.status_code, 200)
            after_by_id = {it["id"]: it for it in r_after.json()["items"]}
            oj_after = after_by_id[oj_id]
            self.assertEqual(oj_after["live_availability_status"], "PARTIAL_AVAILABLE")
            self.assertTrue(oj_after["is_bookable"])
            oj_it = oj_after["live_proposal"]["itinerary"]
            self.assertEqual(oj_it["bonus_direction_coverage"], "OUTBOUND_ONLY")
            self.assertEqual(oj_it["destination_iata"], "MXP")
            self.assertEqual(oj_it["return_origin_iata"], "FCO")
            self.assertEqual(oj_it["inbound_legs"], [])
            self.assertEqual(len(oj_it["outbound_legs"]), 1)
            self.assertEqual(oj_it["outbound_legs"][0]["destination_iata"], "MXP")
            self.assertTrue(oj_it["is_one_way"])
            self.assertEqual(oj_it["one_way_direction"], "OUTBOUND")
            self.assertIsNone(oj_it["return_date"])
            self.assertIsNone(oj_it["trip_nights"])

    def test_date_passed_marks_non_bookable_and_enforces_iron_rule(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_date_passed.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "past.trip@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            past_snap = _canonical_card_payload(dep="2024-01-10", ret="2024-01-16")
            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": past_snap, "user_note": "טיול ישן"},
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)
            item = r_save.json()
            self.assertEqual(item["live_availability_status"], "DATE_PASSED")
            self.assertFalse(item["is_bookable"])
            self._assert_iron_rule(item["live_proposal"])

            r_get = client.get("/api/v1/favorites")
            self.assertEqual(r_get.status_code, 200)
            body = r_get.json()
            self.assertEqual(body["bookable_count"], 0)
            self.assertEqual(body["unavailable_count"], 1)
            self.assertEqual(body["items"][0]["live_availability_status"], "DATE_PASSED")
            self._assert_iron_rule(body["items"][0]["live_proposal"])

    def test_removed_shortlist_share_routes_404_while_card_share_email_preserved(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0", "SMTP_TEST_MODE": "1"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_removed_share.db"
            client = VacationPlannerTestClient(db_path=db_path)
            guest = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                    ),
                ]
            )
            sess = self._login(client, "share.check@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _canonical_card_payload()},
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201)
            saved = r_save.json()

            # All 5 removed dedicated shortlist share routes must return 404
            self.assertEqual(
                client.post(
                    "/api/v1/favorites/share-link",
                    json={"saved_proposal_ids": [saved["id"]]},
                    headers=hdr,
                ).status_code,
                404,
            )
            self.assertEqual(
                client.delete("/api/v1/favorites/share-links/fake-id", headers=hdr).status_code,
                404,
            )
            self.assertEqual(guest.get("/api/v1/share-links/fake-token").status_code, 404)
            self.assertEqual(
                client.post(
                    "/api/v1/favorites/email-summary",
                    json={"saved_proposal_ids": [saved["id"]]},
                    headers=hdr,
                ).status_code,
                404,
            )
            self.assertEqual(guest.get("/share/fake-token").status_code, 404)

            # In-card share email (POST /api/v1/share/email) using live_proposal works seamlessly
            lp = saved["live_proposal"]
            it = lp["itinerary"]
            client.router.share_email_service.clear_test_outbox()
            r_card_mail = client.post(
                "/api/v1/share/email",
                json={
                    "recipients": ["spouse@example.com"],
                    "locale": "he",
                    "personal_note": "מה דעתך על רומא בפסח?",
                    "plan": {
                        "destination_name": it["destination_city_he"],
                        "destination_city_he": it["destination_city_he"],
                        "destination_city_en": it["destination_city_en"],
                        "origin_iata": it["origin_iata"],
                        "destination_iata": it["destination_iata"],
                        "departure_date": it["departure_date"],
                        "return_date": it["return_date"],
                        "trip_nights": it["trip_nights"],
                        "booking_url": it["elal_google_flights_url"],
                    },
                },
                headers=hdr,
            )
            self.assertEqual(r_card_mail.status_code, 200, r_card_mail.text)
            outbox = client.router.share_email_service.get_test_outbox()
            self.assertEqual(len(outbox), 1)
            self.assertEqual(outbox[0]["recipients"], ["spouse@example.com"])

    def test_user_isolation_csrf_duplicate_upsert_and_patch_rehydrates(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_auth_csrf.db"
            client_a = VacationPlannerTestClient(db_path=db_path)
            client_b = VacationPlannerTestClient(db_path=db_path)
            guest = VacationPlannerTestClient(db_path=db_path)
            client_a.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                    ),
                ]
            )

            # Guest rejected
            self.assertEqual(guest.get("/api/v1/favorites").status_code, 401)

            sess_a = self._login(client_a, "alice.m3@gmail.com")
            sess_b = self._login(client_b, "bob.m3@gmail.com")
            hdr_a = {"X-CSRF-Token": sess_a["csrf_token"]}
            hdr_b = {"X-CSRF-Token": sess_b["csrf_token"]}

            # Missing CSRF rejected on POST / PATCH / DELETE
            self.assertEqual(
                client_a.post("/api/v1/favorites", json={"proposal_snapshot": _canonical_card_payload()}).status_code,
                403,
            )
            r_save = client_a.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _canonical_card_payload(), "user_note": "הערה ראשונית"},
                headers=hdr_a,
            )
            self.assertEqual(r_save.status_code, 201)
            fav_id = r_save.json()["id"]

            self.assertEqual(
                client_a.patch(f"/api/v1/favorites/{fav_id}", json={"user_note": "no csrf"}).status_code,
                403,
            )
            self.assertEqual(
                client_a.delete(f"/api/v1/favorites/{fav_id}").status_code,
                403,
            )

            # Duplicate POST upserts (200) with same id & updated note
            r_dup = client_a.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _canonical_card_payload(), "user_note": "הערה מעודכנת"},
                headers=hdr_a,
            )
            self.assertEqual(r_dup.status_code, 200)
            self.assertEqual(r_dup.json()["id"], fav_id)
            self.assertEqual(r_dup.json()["user_note"], "הערה מעודכנת")

            # User B isolation
            self.assertEqual(client_b.get("/api/v1/favorites").json()["total_count"], 0)
            self.assertEqual(
                client_b.patch(f"/api/v1/favorites/{fav_id}", json={"user_note": "idor"}, headers=hdr_b).status_code,
                404,
            )
            self.assertEqual(
                client_b.delete(f"/api/v1/favorites/{fav_id}", headers=hdr_b).status_code,
                404,
            )

            # PATCH updates note AND live-rehydrates full card
            r_patch = client_a.patch(
                f"/api/v1/favorites/{fav_id}",
                json={"user_note": "ליד הקולוסיאום"},
                headers=hdr_a,
            )
            self.assertEqual(r_patch.status_code, 200, r_patch.text)
            patched = r_patch.json()
            self.assertEqual(patched["user_note"], "ליד הקולוסיאום")
            self.assertEqual(patched["live_availability_status"], "AVAILABLE")
            self.assertTrue(patched["is_bookable"])
            self.assertIn("live_proposal", patched)
            self.assertEqual(patched["live_proposal"]["itinerary"]["min_points_per_bonus_ticket"], 48000)

    def test_legacy_17_table_db_upgrade_to_16_tables_idempotency_and_legacy_check_safety(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy_17_to_16.db"

            # Bootstrap fresh DB, then downgrade it to simulate a pre-M3 17-table DB
            # with legacy 5-value CHECK on saved_proposals and proposal_share_links present
            repo_init = SQLiteRepository(db_path=db_path, auto_seed=False)
            repo_init.close()

            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute("PRAGMA foreign_keys = OFF;")
                conn.execute(
                    """
                    CREATE TABLE proposal_share_links (
                        id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        share_token_sha256 TEXT NOT NULL UNIQUE,
                        saved_proposal_ids_json TEXT NOT NULL,
                        snapshot_payload_json TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT (datetime('now'))
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX idx_share_links_user ON proposal_share_links(user_id, created_at DESC)"
                )
                conn.execute(
                    "CREATE INDEX idx_share_links_expires ON proposal_share_links(expires_at)"
                )
                # Replace saved_proposals with pre-M1/pre-M3 legacy DDL (5-value CHECK, without 6 new columns)
                conn.executescript(
                    """
                    DROP TABLE saved_proposals;
                    CREATE TABLE saved_proposals (
                        id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        proposal_fingerprint TEXT NOT NULL,
                        source_proposal_id TEXT,
                        origin_iata TEXT NOT NULL DEFAULT 'TLV',
                        destination_iata TEXT NOT NULL,
                        destination_city_he TEXT NOT NULL,
                        destination_city_en TEXT NOT NULL,
                        departure_date TEXT NOT NULL,
                        return_date TEXT NOT NULL,
                        trip_nights INTEGER NOT NULL CHECK (trip_nights >= 1),
                        holiday_code TEXT,
                        outbound_flight_number TEXT,
                        inbound_flight_number TEXT,
                        primary_cabin TEXT NOT NULL DEFAULT 'ECONOMY' CHECK (primary_cabin IN ('ECONOMY', 'PREMIUM', 'BUSINESS')),
                        bonus_direction_coverage TEXT NOT NULL DEFAULT 'BOTH_DIRECTIONS' CHECK (bonus_direction_coverage IN (
                            'BOTH_DIRECTIONS', 'OUTBOUND_ONLY', 'INBOUND_ONLY', 'NONE'
                        )),
                        seated_passengers_count INTEGER NOT NULL DEFAULT 2 CHECK (seated_passengers_count BETWEEN 1 AND 12),
                        min_points_per_ticket INTEGER NOT NULL DEFAULT 0 CHECK (min_points_per_ticket >= 0),
                        total_matmid_points INTEGER NOT NULL DEFAULT 0 CHECK (total_matmid_points >= 0),
                        workdays_off_required REAL,
                        combined_trip_optimization_score REAL NOT NULL DEFAULT 0.0 CHECK (combined_trip_optimization_score BETWEEN 0.0 AND 100.0),
                        user_note TEXT NOT NULL DEFAULT '' CHECK (length(user_note) <= 300),
                        proposal_snapshot_json TEXT NOT NULL,
                        live_availability_status TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (live_availability_status IN (
                            'AVAILABLE', 'LOW_SEATS', 'SOLD_OUT', 'DATE_PASSED', 'UNKNOWN'
                        )),
                        live_outbound_seats INTEGER CHECK (live_outbound_seats IS NULL OR live_outbound_seats BETWEEN 0 AND 9),
                        live_inbound_seats INTEGER CHECK (live_inbound_seats IS NULL OR live_inbound_seats BETWEEN 0 AND 9),
                        last_rechecked_at TEXT,
                        is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
                        created_at TEXT NOT NULL DEFAULT (datetime('now')),
                        updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                        UNIQUE(user_id, proposal_fingerprint)
                    );
                    INSERT INTO users (id, google_sub, email, display_name, notification_email)
                    VALUES ('legacy-u1', 'sub-legacy-u1', 'legacy@gmail.com', 'Legacy', 'legacy@gmail.com');
                    INSERT INTO saved_proposals (
                        id, user_id, proposal_fingerprint, origin_iata, destination_iata,
                        destination_city_he, destination_city_en, departure_date, return_date,
                        trip_nights, outbound_flight_number, inbound_flight_number,
                        primary_cabin, bonus_direction_coverage, seated_passengers_count,
                        min_points_per_ticket, proposal_snapshot_json, live_availability_status
                    ) VALUES (
                        'legacy-fav-1', 'legacy-u1', 'legacy-fp-1', 'TLV', 'FCO',
                        'רומא', 'Rome', '2027-04-14', '2027-04-20',
                        6, 'LY385', 'LY386',
                        'ECONOMY', 'BOTH_DIRECTIONS', 2,
                        28000, '{}', 'AVAILABLE'
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

            # Re-open twice via SQLiteRepository to verify migration + idempotency
            repo_up = SQLiteRepository(db_path=db_path, auto_seed=False)
            repo_up.init_schema()
            try:
                self.assertEqual(repo_up.get_health_status()["tables_count"], 20)
                self.assertNotIn("proposal_share_links", repo_up.list_tables())
                self.assertNotIn("idx_share_links_user", repo_up.list_indexes())
                self.assertNotIn("idx_share_links_expires", repo_up.list_indexes())

                with repo_up.connection() as c2:
                    sp_cols = {
                        str(r["name"])
                        for r in c2.execute("PRAGMA table_info(saved_proposals)").fetchall()
                    }
                    for col in (
                        "return_origin_iata",
                        "outbound_bonus_id",
                        "inbound_bonus_id",
                        "saved_min_points_per_bonus_ticket",
                        "saved_outbound_seats",
                        "saved_inbound_seats",
                    ):
                        self.assertIn(col, sp_cols)

                    # Existing row preserved & widened CHECK accepts PARTIAL_AVAILABLE and UNAVAILABLE
                    row = c2.execute(
                        "SELECT id, destination_iata FROM saved_proposals WHERE id = 'legacy-fav-1'"
                    ).fetchone()
                    self.assertIsNotNone(row)
                    self.assertEqual(row["destination_iata"], "FCO")

                    c2.execute(
                        "UPDATE saved_proposals SET live_availability_status = 'PARTIAL_AVAILABLE' WHERE id = 'legacy-fav-1'"
                    )
                    c2.execute(
                        "UPDATE saved_proposals SET live_availability_status = 'UNAVAILABLE' WHERE id = 'legacy-fav-1'"
                    )
            finally:
                repo_up.close()

            # End-to-end API check on upgraded DB for PARTIAL_AVAILABLE and UNAVAILABLE (commercial cash only)
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                    ),
                ]
            )
            sess = self._login(client, "legacy.api@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            r_partial = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _canonical_card_payload()},
                headers=hdr,
            )
            self.assertEqual(r_partial.status_code, 201, r_partial.text)
            self.assertEqual(r_partial.json()["live_availability_status"], "PARTIAL_AVAILABLE")

            r_unavail = client.post(
                "/api/v1/favorites",
                json={
                    "proposal_snapshot": _canonical_card_payload(
                        dest="MXP",
                        out_flt="LY387",
                        in_flt="LY388",
                        coverage="NONE",
                        strategy="COMMERCIAL_CASH_ONLY",
                    )
                },
                headers=hdr,
            )
            self.assertEqual(r_unavail.status_code, 201, r_unavail.text)
            self.assertEqual(r_unavail.json()["live_availability_status"], "UNAVAILABLE")
            self.assertFalse(r_unavail.json()["is_bookable"])
            self._assert_iron_rule(r_unavail.json()["live_proposal"])

    def test_real_search_proposal_saved_to_favorites_has_identical_full_card_keys(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_real_search_parity.db"
            client = VacationPlannerTestClient(db_path=db_path)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=15000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        dep_time="14:00",
                        arr_time="18:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=15000,
                    ),
                ]
            )
            sess = self._login(client, "search.parity@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            r_search = client.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "specific_departure_date": "2027-04-14",
                    "specific_return_date": "2027-04-20",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["FCO"],
                },
                headers=hdr,
            )
            self.assertEqual(r_search.status_code, 200, r_search.text)
            proposals = r_search.json()["proposals"]
            self.assertGreater(len(proposals), 0)
            search_card = proposals[0]

            r_save = client.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": search_card},
                headers=hdr,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)
            saved_item = r_save.json()
            self.assertTrue(saved_item["is_bookable"])
            self.assertEqual(saved_item["live_availability_status"], "AVAILABLE")
            live_card = saved_item["live_proposal"]
            self.assertEqual(set(live_card.keys()), set(search_card.keys()))
            self.assertEqual(
                set(live_card["itinerary"].keys()),
                set(search_card["itinerary"].keys()),
            )
            self.assertEqual(
                live_card["itinerary"]["min_points_per_bonus_ticket"],
                search_card["itinerary"]["min_points_per_bonus_ticket"],
            )

    def test_reconcile_wipe_with_colliding_seeded_flight_number_does_not_resurrect_seeded_row(
        self,
    ) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_colliding_seeded_wipe.db"
            # Explicitly seed offline rows (auto_seed=True)
            seed_repo = SQLiteRepository(db_path=db_path, auto_seed=True)
            try:
                with seed_repo.connection() as conn:
                    min_future_date = (date.today() + timedelta(days=7)).isoformat()
                    seeded_out = conn.execute(
                        """
                        SELECT id, flight_number, flight_date, economy_award_seats, source_url
                        FROM elal_bonus_availability
                        WHERE direction = 'OUTBOUND' AND origin_iata = 'TLV' AND destination_iata = 'FCO'
                          AND source_url NOT LIKE '%#live%'
                          AND economy_award_seats > 0
                          AND flight_date >= ?
                        ORDER BY flight_date ASC
                        LIMIT 1
                        """,
                        (min_future_date,),
                    ).fetchone()
                    self.assertIsNotNone(seeded_out, "Expected an offline seeded FCO outbound row")
                    dep = str(seeded_out["flight_date"])
                    out_flt = str(seeded_out["flight_number"])
                    seeded_out_id = str(seeded_out["id"])

                    seeded_in = conn.execute(
                        """
                        SELECT id, flight_number, flight_date, economy_award_seats, source_url
                        FROM elal_bonus_availability
                        WHERE direction = 'INBOUND' AND origin_iata = 'FCO' AND destination_iata = 'TLV'
                          AND source_url NOT LIKE '%#live%'
                          AND economy_award_seats > 0
                          AND flight_date > ?
                        ORDER BY flight_date ASC
                        LIMIT 1
                        """,
                        (dep,),
                    ).fetchone()
                    self.assertIsNotNone(seeded_in, "Expected an offline seeded FCO inbound row")
                    ret = str(seeded_in["flight_date"])
                    in_flt = str(seeded_in["flight_number"])
                    seeded_in_id = str(seeded_in["id"])
            finally:
                seed_repo.close()

            client = VacationPlannerTestClient(db_path=db_path)
            live_out_id = f"live-colliding-{out_flt}-{dep}"
            live_in_id = f"live-colliding-{in_flt}-{ret}"
            self.assertNotEqual(live_out_id, seeded_out_id)
            self.assertNotEqual(live_in_id, seeded_in_id)

            # Upsert #live rows on the exact same dates & real EL AL flight numbers with distinct IDs
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        row_id=live_out_id,
                        flight_number=out_flt,
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date=dep,
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=14000,
                    ),
                    _live_award(
                        row_id=live_in_id,
                        flight_number=in_flt,
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date=ret,
                        dep_time="14:00",
                        arr_time="18:30",
                        economy_seats=2,
                        economy_two_plus=True,
                        economy_points=14000,
                    ),
                ]
            )

            sess = self._login(client, "colliding.seed@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            payload = _canonical_card_payload(
                dest="FCO",
                dep=dep,
                ret=ret,
                out_flt=out_flt,
                in_flt=in_flt,
            )
            payload["itinerary"]["outbound_bonus_id"] = live_out_id
            payload["itinerary"]["inbound_bonus_id"] = live_in_id

            r_save = client.post("/api/v1/favorites", json={"proposal_snapshot": payload}, headers=hdr)
            self.assertEqual(r_save.status_code, 201, r_save.text)
            saved = r_save.json()
            self.assertEqual(saved["live_availability_status"], "AVAILABLE")
            self.assertTrue(saved["is_bookable"])
            self.assertEqual(saved["live_proposal"]["itinerary"]["outbound_bonus_id"], live_out_id)
            self.assertEqual(saved["live_proposal"]["itinerary"]["inbound_bonus_id"], live_in_id)

            # Wipe all #live rows for FCO — has_any_live_row drops to False while offline seeded rows remain
            client.router.repository.reconcile_live_bonus_slices(
                [{"destinations": ["FCO"], "start_date": dep, "end_date": ret, "cabins": ["E", "A", "I"]}]
            )
            with client.router.repository.connection() as conn:
                live_remaining = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM elal_bonus_availability WHERE source_url LIKE '%#live%'"
                ).fetchone()["cnt"]
                seeded_still_present = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM elal_bonus_availability WHERE id IN (?, ?)",
                    (seeded_out_id, seeded_in_id),
                ).fetchone()["cnt"]
            self.assertEqual(live_remaining, 0)
            self.assertEqual(seeded_still_present, 2)

            # Rehydration MUST return SOLD_OUT + Iron Rule and NEVER resurrect the offline seeded rows
            r_list = client.get("/api/v1/favorites")
            self.assertEqual(r_list.status_code, 200, r_list.text)
            body = r_list.json()
            self.assertEqual(body["total_count"], 1)
            self.assertEqual(body["bookable_count"], 0)
            self.assertEqual(body["unavailable_count"], 1)
            item = body["items"][0]
            self.assertEqual(item["live_availability_status"], "SOLD_OUT")
            self.assertFalse(item["is_bookable"])
            self._assert_iron_rule(item["live_proposal"])

    def test_multi_cabin_over_9_seats_unchanged_has_no_false_seats_changed_delta(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_multicabin_over9.db"
            client = VacationPlannerTestClient(db_path=db_path)
            dep = "2027-04-14"
            ret = "2027-04-20"
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date=dep,
                        economy_seats=5,
                        economy_two_plus=True,
                        economy_points=12000,
                        premium_seats=3,
                        premium_points=20000,
                        business_seats=2,
                        business_points=35000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date=ret,
                        dep_time="14:00",
                        arr_time="18:30",
                        economy_seats=5,
                        economy_two_plus=True,
                        economy_points=12000,
                        premium_seats=3,
                        premium_points=20000,
                        business_seats=2,
                        business_points=35000,
                    ),
                ]
            )

            sess = self._login(client, "multicabin.over9@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            payload = _canonical_card_payload(
                dest="FCO",
                dep=dep,
                ret=ret,
                out_flt="LY385",
                in_flt="LY386",
                out_seats=10,
                in_seats=10,
                min_pts=48000,
                strategy="SPLIT_CABIN_BONUS",
            )
            r_save = client.post("/api/v1/favorites", json={"proposal_snapshot": payload}, headers=hdr)
            self.assertEqual(r_save.status_code, 201, r_save.text)
            item = r_save.json()
            self.assertTrue(item["is_bookable"])
            self.assertEqual(item["live_outbound_seats"], 10)
            self.assertEqual(item["live_inbound_seats"], 10)
            self.assertFalse(item["live_changes"]["seats_changed"])
            self.assertFalse(item["live_changes"]["has_changes"])
            self.assertEqual(item["live_changes"]["saved_outbound_seats"], 10)
            self.assertEqual(item["live_changes"]["live_outbound_seats"], 10)
            self.assertEqual(item["live_changes"]["saved_inbound_seats"], 10)
            self.assertEqual(item["live_changes"]["live_inbound_seats"], 10)
            self.assertEqual(item["live_changes"]["summary_he"], "")

            # Verify DB columns: live_*_seats clamped to 9 (CHECK safe), saved_*_seats preserved as 10
            with client.router.repository.connection() as conn:
                db_row = conn.execute(
                    """
                    SELECT live_outbound_seats, live_inbound_seats,
                           saved_outbound_seats, saved_inbound_seats
                    FROM saved_proposals
                    WHERE id = ?
                    """,
                    (item["id"],),
                ).fetchone()
            self.assertIsNotNone(db_row)
            self.assertEqual(db_row["live_outbound_seats"], 9)
            self.assertEqual(db_row["live_inbound_seats"], 9)
            self.assertEqual(db_row["saved_outbound_seats"], 10)
            self.assertEqual(db_row["saved_inbound_seats"], 10)

            # GET /api/v1/favorites confirms zero false delta on subsequent rehydration
            r_list = client.get("/api/v1/favorites")
            self.assertEqual(r_list.status_code, 200, r_list.text)
            listed = r_list.json()["items"][0]
            self.assertEqual(listed["live_outbound_seats"], 10)
            self.assertFalse(listed["live_changes"]["seats_changed"])
            self.assertFalse(listed["live_changes"]["has_changes"])

            # Explicit preferred_cabins=["ECONOMY"] on a >2 single-cabin card must NOT pull Business/Premium seats
            single_cabin_payload = _canonical_card_payload(
                dest="FCO",
                dep=dep,
                ret=ret,
                out_flt="LY385",
                in_flt="LY386",
                out_seats=5,
                in_seats=5,
                min_pts=48000,
                strategy="FULL_BONUS_SAME_CABIN",
            )
            single_cabin_payload["itinerary"]["preferred_cabins"] = ["ECONOMY"]
            r_single = client.post(
                "/api/v1/favorites", json={"proposal_snapshot": single_cabin_payload}, headers=hdr
            )
            self.assertEqual(r_single.status_code, 201, r_single.text)
            sc_item = r_single.json()
            self.assertEqual(sc_item["live_outbound_seats"], 5)
            self.assertEqual(sc_item["live_inbound_seats"], 5)
            self.assertFalse(sc_item["live_changes"]["seats_changed"])
            self.assertFalse(sc_item["live_changes"]["has_changes"])

    def test_unarchive_via_patch_or_upsert_enforces_max_active_favorites_quota(self) -> None:
        from datetime import date, timedelta

        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fav_unarchive_quota.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "quota.unarchive@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            base_dep = date(2027, 5, 1)
            payloads: list[dict] = []
            fav_ids: list[str] = []
            for idx in range(50):
                dep_d = base_dep + timedelta(days=idx)
                ret_d = dep_d + timedelta(days=4)
                snap = _canonical_card_payload(
                    dest="FCO",
                    dep=dep_d.isoformat(),
                    ret=ret_d.isoformat(),
                    out_flt=f"LY{300 + idx}",
                    in_flt=f"LY{400 + idx}",
                )
                payloads.append(snap)
                r = client.post("/api/v1/favorites", json={"proposal_snapshot": snap}, headers=hdr)
                self.assertEqual(r.status_code, 201, f"Failed at idx={idx}: {r.text}")
                fav_ids.append(r.json()["id"])

            # 51st fresh favorite must fail with 409 shortlist_limit_reached
            dep_51 = base_dep + timedelta(days=50)
            ret_51 = dep_51 + timedelta(days=4)
            snap_51 = _canonical_card_payload(
                dest="FCO",
                dep=dep_51.isoformat(),
                ret=ret_51.isoformat(),
                out_flt="LY350",
                in_flt="LY450",
            )
            r_51_blocked = client.post(
                "/api/v1/favorites", json={"proposal_snapshot": snap_51}, headers=hdr
            )
            self.assertEqual(r_51_blocked.status_code, 409, r_51_blocked.text)
            self.assertEqual(r_51_blocked.json().get("error_code"), "shortlist_limit_reached")

            # Archive favorite #0, then save 51st favorite -> succeeds (201), active count is 50
            r_arch = client.patch(
                f"/api/v1/favorites/{fav_ids[0]}",
                json={"is_archived": True},
                headers=hdr,
            )
            self.assertEqual(r_arch.status_code, 200, r_arch.text)
            self.assertTrue(r_arch.json()["is_archived"])

            r_51_ok = client.post(
                "/api/v1/favorites", json={"proposal_snapshot": snap_51}, headers=hdr
            )
            self.assertEqual(r_51_ok.status_code, 201, r_51_ok.text)
            fav_51_id = r_51_ok.json()["id"]

            # Attempt 1: Un-archive #0 via PATCH {"is_archived": false} -> MUST return 409
            r_unarch_patch = client.patch(
                f"/api/v1/favorites/{fav_ids[0]}",
                json={"is_archived": False},
                headers=hdr,
            )
            self.assertEqual(r_unarch_patch.status_code, 409, r_unarch_patch.text)
            self.assertEqual(r_unarch_patch.json().get("error_code"), "shortlist_limit_reached")

            # Attempt 2: Un-archive #0 via duplicate-fingerprint upsert POST -> MUST return 409
            r_unarch_upsert = client.post(
                "/api/v1/favorites", json={"proposal_snapshot": payloads[0]}, headers=hdr
            )
            self.assertEqual(r_unarch_upsert.status_code, 409, r_unarch_upsert.text)
            self.assertEqual(r_unarch_upsert.json().get("error_code"), "shortlist_limit_reached")

            # Active count must remain strictly 50
            r_list = client.get("/api/v1/favorites")
            self.assertEqual(r_list.status_code, 200, r_list.text)
            self.assertEqual(r_list.json()["total_count"], 50)

            # Deleting #51 frees a slot so un-archiving #0 now succeeds cleanly
            r_del = client.delete(f"/api/v1/favorites/{fav_51_id}", headers=hdr)
            self.assertEqual(r_del.status_code, 200, r_del.text)
            r_unarch_ok = client.patch(
                f"/api/v1/favorites/{fav_ids[0]}",
                json={"is_archived": False},
                headers=hdr,
            )
            self.assertEqual(r_unarch_ok.status_code, 200, r_unarch_ok.text)
            self.assertFalse(r_unarch_ok.json()["is_archived"])
            self.assertEqual(client.get("/api/v1/favorites").json()["total_count"], 50)


if __name__ == "__main__":
    unittest.main()

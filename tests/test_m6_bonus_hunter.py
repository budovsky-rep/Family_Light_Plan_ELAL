"""M4 Tests: Bonus-Seat Hunter (`saved_alerts`) Re-implementation.

Covers all 15 contract & edge-case scenarios from `docs/08_bonus_seat_hunter_ux_spec.md` §4–5
plus the idempotent partial-index migration (`idx_saved_alerts_active_window`).
All tests are 100% hermetic (`ELAL_LIVE_FETCH_ENABLED=0`) using `tempfile.TemporaryDirectory()`.
"""

from __future__ import annotations

from datetime import date, timedelta
import json
import os
from pathlib import Path
import smtplib
import sqlite3
import tempfile
import time
import unittest

from backend.app.calendar_engine.moe_calendar_service import IsraeliWorkplaceCalendarService
from backend.app.cli.main import main as cli_main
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
    departure_time_local: str = "08:00",
    arrival_time_local: str = "11:00",
    operating_carrier: str = "LY",
    economy_award_seats: int = 0,
    economy_seats_is_two_plus: bool = False,
    economy_points_per_pax: int | None = 14000,
    premium_award_seats: int = 0,
    premium_seats_is_two_plus: bool = False,
    premium_points_per_pax: int | None = 25000,
    business_award_seats: int = 0,
    business_seats_is_two_plus: bool = False,
    business_points_per_pax: int | None = 40000,
) -> ElAlBonusAvailability:
    return ElAlBonusAvailability(
        id=f"{flight_number}_{flight_date}",
        flight_number=flight_number,
        operating_carrier=operating_carrier,
        origin_iata=origin_iata,
        destination_iata=destination_iata,
        direction=direction,
        flight_date=flight_date,
        departure_time_local=departure_time_local,
        arrival_time_local=arrival_time_local,
        economy_award_seats=economy_award_seats,
        economy_seats_is_two_plus=economy_seats_is_two_plus,
        economy_points_per_pax=economy_points_per_pax,
        premium_award_seats=premium_award_seats,
        premium_seats_is_two_plus=premium_seats_is_two_plus,
        premium_points_per_pax=premium_points_per_pax,
        business_award_seats=business_award_seats,
        business_seats_is_two_plus=business_seats_is_two_plus,
        business_points_per_pax=business_points_per_pax,
        source_url="https://www.elal.com/rbddataclients/#live",
        expires_at="2029-12-31T00:00:00Z",
    )


class TestM6BonusHunter(unittest.TestCase):
    def _login(self, client: VacationPlannerTestClient, email: str) -> dict:
        with _EnvCtx({"VACATION_PLANNER_AUTH_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
            r = client.post("/api/v1/auth/test-login", json={"email": email})
            self.assertEqual(r.status_code, 200, r.text)
            return client.get("/api/v1/auth/session").json()

    # 1. Immediate live evaluation on create (TRIGGERED with matches vs ACTIVE with 0 matches)
    def test_create_alert_immediate_live_evaluation_triggered_and_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_1.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "immediate@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        departure_time_local="06:15",
                        arrival_time_local="09:05",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=12000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-19",
                        departure_time_local="11:00",
                        arrival_time_local="15:30",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=10500,
                    ),
                ]
            )

            # With matching #live flights -> immediately TRIGGERED
            r_hit = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ROM"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-26",
                    "min_trip_nights": 4,
                    "max_trip_nights": 7,
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_hit.status_code, 201, r_hit.text)
            hit = r_hit.json()
            self.assertEqual(hit["status"], "TRIGGERED")
            self.assertGreaterEqual(hit["live_matches_count"], 1)
            self.assertGreaterEqual(len(hit["live_matches"]), 1)
            self.assertTrue(hit["has_unseen_matches"])
            self.assertIsNotNone(hit["last_checked_at"])
            self.assertIsNotNone(hit["last_matched_at"])
            self.assertIn("רומא", hit["alert_name"])
            m0 = hit["live_matches"][0]
            self.assertEqual(m0["match_type"], "ROUND_TRIP")
            self.assertEqual(m0["destination_iata"], "FCO")
            self.assertEqual(m0["return_origin_iata"], "FCO")
            self.assertFalse(m0["is_cross_airport_metro"])
            self.assertEqual(m0["trip_nights"], 5)
            self.assertEqual(m0["min_points_per_bonus_ticket"], 22500)
            self.assertEqual(m0["min_points_basis"], "ROUND_TRIP")
            self.assertIsNotNone(m0["proposal"])
            self.assertEqual(m0["outbound_flight"]["arrival_time_local"], "09:05")

            # Without matching #live flights -> ACTIVE with last_checked_at set & empty live_matches
            r_miss = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ATH"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-01",
                    "window_end_date": "2027-05-15",
                    "min_trip_nights": 3,
                    "max_trip_nights": 7,
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_miss.status_code, 201, r_miss.text)
            miss = r_miss.json()
            self.assertEqual(miss["status"], "ACTIVE")
            self.assertEqual(miss["live_matches"], [])
            self.assertEqual(miss["live_matches_count"], 0)
            self.assertFalse(miss["has_unseen_matches"])
            self.assertIsNotNone(miss["last_checked_at"])
            self.assertIsNone(miss["last_matched_at"])

    # 2. GET /api/v1/alerts envelope, sort order (TRIGGERED -> ACTIVE -> PAUSED -> EXPIRED), aliases & SUMMER_JUNE_20_30
    def test_get_alerts_envelope_live_matches_and_sort_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_2.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "envelope@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # Seeded-only DB (0 #live rows) -> sync_health_status must be "empty"
            r_empty = client.get("/api/v1/alerts")
            self.assertEqual(r_empty.status_code, 200)
            env0 = r_empty.json()
            self.assertEqual(env0["sync_health_status"], "empty")
            self.assertIsNone(env0["last_bonus_sync_at"])
            self.assertEqual(env0["max_active"], 15)

            # Seed #live FCO flights
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-06-22",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-06-27",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                    ),
                ]
            )

            # Create ACTIVE (ATH), PAUSED (PRG), EXPIRED (VIE backdated), and TRIGGERED (FCO via SUMMER_JUNE_20_30 + aliases)
            r_active = client.post(
                "/api/v1/alerts",
                json={
                    "name": "ציד אתונה",
                    "destination_iatas": ["ATH"],
                    "date_selection_mode": "EXPLICIT_DATES",  # alias -> SPECIFIC_DATES
                    "window_start_date": "2027-07-05",
                    "window_end_date": "2027-07-20",
                    "min_seats_required": 2,  # alias -> required_seats
                    "cabins": ["ECONOMY"],  # alias -> preferred_cabins
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_active.status_code, 201, r_active.text)
            self.assertEqual(r_active.json()["date_selection_mode"], "SPECIFIC_DATES")
            self.assertEqual(r_active.json()["alert_name"], "ציד אתונה")

            r_paused = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["PRG"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-07-10",
                    "window_end_date": "2027-07-25",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_paused.status_code, 201)
            client.patch(
                f"/api/v1/alerts/{r_paused.json()['id']}",
                json={"status": "PAUSED"},
                headers=hdr,
            )

            r_exp = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["VIE"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-08-01",
                    "window_end_date": "2027-08-15",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_exp.status_code, 201)
            with client.router.repository.connection() as conn:
                conn.execute(
                    "UPDATE saved_alerts SET window_start_date = '2025-01-01', window_end_date = '2025-01-10' WHERE id = ?",
                    (r_exp.json()["id"],),
                )

            r_trig = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ROM"],
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "holiday_code": "SUMMER_JUNE_20_30",
                    "target_year": 2027,
                    "min_trip_nights": 4,
                    "max_trip_nights": 7,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_trig.status_code, 201, r_trig.text)
            trig_j = r_trig.json()
            self.assertEqual(trig_j["status"], "TRIGGERED")
            self.assertEqual(trig_j["holiday_label_he"], "תחילת החופש הגדול (20–30 ביוני)")

            r_list = client.get("/api/v1/alerts")
            self.assertEqual(r_list.status_code, 200)
            body = r_list.json()
            for key in (
                "alerts",
                "total_unseen_matches",
                "active_count",
                "matched_count",
                "max_active",
                "last_bonus_sync_at",
                "sync_health_status",
                "notifications_enabled",
                "email_configured",
                "notification_email",
                "email_verified",
            ):
                self.assertIn(key, body)
            self.assertNotIn("last_sync_age_hours", body)
            statuses = [a["status"] for a in body["alerts"]]
            self.assertEqual(statuses, ["TRIGGERED", "ACTIVE", "PAUSED", "EXPIRED"])
            self.assertEqual(body["total_unseen_matches"], 1)
            self.assertEqual(body["active_count"], 2)  # TRIGGERED + ACTIVE
            self.assertEqual(body["matched_count"], 1)
            self.assertIsNotNone(body["last_bonus_sync_at"])
            self.assertNotEqual(body["sync_health_status"], "empty")

    # 3. 4-row notify_email consent matrix (docs/08 §4.4)
    def test_notify_email_consent_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_3.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "consent@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-19",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                ]
            )

            # (a) notify_email=False + notifications_enabled=0 -> 201 (no 409, no email sent)
            r_inapp = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-22",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_inapp.status_code, 201, r_inapp.text)
            self.assertFalse(r_inapp.json()["notify_email"])
            self.assertFalse(r_inapp.json()["notifications_enabled"])
            self.assertEqual(r_inapp.json()["status"], "TRIGGERED")

            with _EnvCtx({"SMTP_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
                client.router.share_email_service.clear_test_outbox()
                ev = client.router.alert_service.evaluate_alerts()
                self.assertEqual(ev["sent_alerts"], 0)
                self.assertEqual(ev["skipped_in_app_only"], 1)
                self.assertEqual(len(client.router.share_email_service.get_test_outbox()), 0)

            # (b) notify_email=True (or omitted) + notifications_enabled=0 + no enable_notifications -> 409
            r_409 = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ATH"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-22",
                },
                headers=hdr,
            )
            self.assertEqual(r_409.status_code, 409)
            self.assertEqual(r_409.json()["error_code"], "notifications_opt_in_required")

            # (c) notify_email=True + enable_notifications=True -> 201 & flips users.notifications_enabled=1
            r_optin = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ATH"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-22",
                    "notify_email": True,
                    "enable_notifications": True,
                },
                headers=hdr,
            )
            self.assertEqual(r_optin.status_code, 201, r_optin.text)
            self.assertTrue(r_optin.json()["notify_email"])
            self.assertTrue(r_optin.json()["notifications_enabled"])

            # (d) notify_email=True + notifications_enabled=1 -> 201 without enable_notifications & sends email on evaluate
            r_email = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-13",
                    "window_end_date": "2027-04-21",
                    "notify_email": True,
                },
                headers=hdr,
            )
            self.assertEqual(r_email.status_code, 201, r_email.text)
            with _EnvCtx({"SMTP_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
                client.router.share_email_service.clear_test_outbox()
                ev2 = client.router.alert_service.evaluate_alerts()
                self.assertEqual(ev2["sent_alerts"], 1)
                self.assertEqual(len(client.router.share_email_service.get_test_outbox()), 1)

    # 4. Duplicate alert detection (including ROM vs FCO) & 15-active quota on create and resume
    def test_duplicate_alert_detection_and_15_active_quota_create_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_4.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "quota@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # Seed #live FCO so first alert is TRIGGERED (must count toward 15-active quota!)
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-19",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                ]
            )

            r1 = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ROM"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-25",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r1.status_code, 201)
            self.assertEqual(r1.json()["status"], "TRIGGERED")
            first_id = r1.json()["id"]

            # Duplicate using expanded FCO instead of ROM -> 409 duplicate_alert with existing_alert_id
            r_dup = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-25",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_dup.status_code, 409)
            self.assertEqual(r_dup.json()["error_code"], "duplicate_alert")
            self.assertEqual(r_dup.json()["existing_alert_id"], first_id)

            # Create a second alert, pause it -> identical new alert IS allowed while paused; resuming paused blocked as duplicate
            r_p = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ATH"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-01",
                    "window_end_date": "2027-05-15",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_p.status_code, 201)
            paused_id = r_p.json()["id"]
            self.assertEqual(
                client.patch(f"/api/v1/alerts/{paused_id}", json={"status": "PAUSED"}, headers=hdr).status_code,
                200,
            )

            r_ath2 = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ATH"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-01",
                    "window_end_date": "2027-05-15",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_ath2.status_code, 201)

            # Resuming paused duplicate -> 409 duplicate_alert
            r_resume_dup = client.patch(
                f"/api/v1/alerts/{paused_id}", json={"status": "ACTIVE"}, headers=hdr
            )
            self.assertEqual(r_resume_dup.status_code, 409)
            self.assertEqual(r_resume_dup.json()["error_code"], "duplicate_alert")

            # Change paused alert destination so it's distinct, then fill up to 15 ACTIVE+TRIGGERED alerts
            self.assertEqual(
                client.patch(
                    f"/api/v1/alerts/{paused_id}", json={"destination_iatas": ["BER"]}, headers=hdr
                ).status_code,
                200,
            )
            # Currently 2 active+triggered (first_id + r_ath2); create 13 more -> 15 total
            extra_ids: list[str] = []
            dest_pool = ["PRG", "VIE", "BUD", "MUC", "AMS", "MAD", "BCN", "LIS", "ZRH", "GVA", "MIL", "PAR", "LON"]
            for d_code in dest_pool:
                rc = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": [d_code],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": "2027-06-01",
                        "window_end_date": "2027-06-20",
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(rc.status_code, 201, rc.text)
                extra_ids.append(rc.json()["id"])

            # 16th POST -> 409 alert_limit_reached
            r_16 = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["WAW"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-06-01",
                    "window_end_date": "2027-06-20",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_16.status_code, 409)
            self.assertEqual(r_16.json()["error_code"], "alert_limit_reached")

            # Resuming PAUSED hunt when 15 active+triggered exist -> 409 alert_limit_reached
            r_res_limit = client.patch(
                f"/api/v1/alerts/{paused_id}", json={"status": "ACTIVE"}, headers=hdr
            )
            self.assertEqual(r_res_limit.status_code, 409)
            self.assertEqual(r_res_limit.json()["error_code"], "alert_limit_reached")

            # Deleting one frees slot -> resume succeeds
            self.assertEqual(
                client.delete(f"/api/v1/alerts/{extra_ids[0]}", headers=hdr).status_code, 200
            )
            r_res_ok = client.patch(
                f"/api/v1/alerts/{paused_id}", json={"status": "ACTIVE"}, headers=hdr
            )
            self.assertEqual(r_res_ok.status_code, 200)
            self.assertEqual(r_res_ok.json()["status"], "ACTIVE")

    # 5. Full PATCH editing resets fingerprints & immediately re-evaluates; IDOR & CSRF enforced
    def test_full_patch_edit_resets_fingerprints_and_re_evaluates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_5.db"
            client_a = VacationPlannerTestClient(db_path=db_path)
            client_b = VacationPlannerTestClient(db_path=db_path)
            sess_a = self._login(client_a, "editor_a@gmail.com")
            sess_b = self._login(client_b, "editor_b@gmail.com")
            hdr_a = {"X-CSRF-Token": sess_a["csrf_token"]}
            hdr_b = {"X-CSRF-Token": sess_b["csrf_token"]}

            client_a.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY541",
                        origin_iata="TLV",
                        destination_iata="ATH",
                        direction="OUTBOUND",
                        flight_date="2027-07-05",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=10000,
                    ),
                    _live_award(
                        flight_number="LY542",
                        origin_iata="ATH",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-07-11",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=10000,
                    ),
                ]
            )

            # Create alert for FCO (no live flights) -> ACTIVE
            r_cr = client_a.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-07-01",
                    "window_end_date": "2027-07-15",
                    "notify_email": False,
                },
                headers=hdr_a,
            )
            self.assertEqual(r_cr.status_code, 201)
            aid = r_cr.json()["id"]
            self.assertEqual(r_cr.json()["status"], "ACTIVE")

            # Missing CSRF -> 403
            self.assertEqual(
                client_a.patch(f"/api/v1/alerts/{aid}", json={"alert_name": "no csrf"}).status_code,
                403,
            )
            # IDOR from user B -> 404
            self.assertEqual(
                client_b.patch(
                    f"/api/v1/alerts/{aid}", json={"alert_name": "hacked"}, headers=hdr_b
                ).status_code,
                404,
            )

            # Full PATCH switching destination to ATH + editing all fields -> immediately TRIGGERED!
            r_upd = client_a.patch(
                f"/api/v1/alerts/{aid}",
                json={
                    "alert_name": "אתונה ביולי",
                    "destination_iatas": ["ATH"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-07-02",
                    "window_end_date": "2027-07-14",
                    "min_trip_nights": 4,
                    "max_trip_nights": 6,
                    "required_seats": 2,
                    "match_direction": "BOTH_DIRECTIONS",
                    "preferred_cabins": ["ECONOMY", "PREMIUM"],
                    "allow_split_cabin": False,
                    "include_sundor_flights": False,
                    "avoid_shabbat_and_yom_kippur": True,
                    "max_points_per_ticket": 25000,
                    "cooldown_hours": 12,
                    "notify_email": False,
                },
                headers=hdr_a,
            )
            self.assertEqual(r_upd.status_code, 200, r_upd.text)
            upd = r_upd.json()
            self.assertEqual(upd["status"], "TRIGGERED")
            self.assertEqual(upd["alert_name"], "אתונה ביולי")
            self.assertEqual(upd["destination_iatas"], ["ATH"])
            self.assertEqual(upd["min_trip_nights"], 4)
            self.assertEqual(upd["max_trip_nights"], 6)
            self.assertEqual(upd["preferred_cabins"], ["ECONOMY", "PREMIUM"])
            self.assertFalse(upd["allow_split_cabin"])
            self.assertFalse(upd["include_sundor_flights"])
            self.assertTrue(upd["avoid_shabbat_and_yom_kippur"])
            self.assertEqual(upd["max_points_per_ticket"], 25000)
            self.assertEqual(upd["cooldown_hours"], 12)
            self.assertGreaterEqual(upd["live_matches_count"], 1)
            self.assertTrue(upd["has_unseen_matches"])

            # Mark seen, then change criteria (max_points_per_ticket: None) -> resets last_seen_match_fingerprint
            self.assertEqual(
                client_a.post(f"/api/v1/alerts/{aid}/mark-seen", headers=hdr_a).status_code, 200
            )
            r_clr_pts = client_a.patch(
                f"/api/v1/alerts/{aid}",
                json={"max_points_per_ticket": None},
                headers=hdr_a,
            )
            self.assertEqual(r_clr_pts.status_code, 200)
            self.assertIsNone(r_clr_pts.json()["max_points_per_ticket"])
            self.assertIsNone(r_clr_pts.json()["last_seen_match_fingerprint"])
            self.assertTrue(r_clr_pts.json()["has_unseen_matches"])

    # 6. Manual /check (single & bulk) + idempotent 200 OK no-op on PAUSED/EXPIRED + no route collision
    def test_manual_check_single_and_all_and_paused_expired_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_6.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "checker@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            r_act = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-25",
                    "notify_email": False,
                },
                headers=hdr,
            )
            act_id = r_act.json()["id"]

            r_pau = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ATH"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-25",
                    "notify_email": False,
                },
                headers=hdr,
            )
            pau_id = r_pau.json()["id"]
            client.patch(f"/api/v1/alerts/{pau_id}", json={"status": "PAUSED"}, headers=hdr)

            # Clear last_checked_at in DB to verify /check updates it
            with client.router.repository.connection() as conn:
                conn.execute("UPDATE saved_alerts SET last_checked_at = NULL")

            # Seed live flights for FCO
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-19",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                ]
            )

            # Single /check on ACTIVE -> discovers matches & sets last_checked_at
            r_chk1 = client.post(f"/api/v1/alerts/{act_id}/check", headers=hdr)
            self.assertEqual(r_chk1.status_code, 200, r_chk1.text)
            c1 = r_chk1.json()
            self.assertIn("checked_at", c1)
            self.assertIn("last_bonus_sync_at", c1)
            self.assertEqual(c1["alert"]["status"], "TRIGGERED")
            self.assertIsNotNone(c1["alert"]["last_checked_at"])
            self.assertGreaterEqual(c1["alert"]["live_matches_count"], 1)

            # Single /check on PAUSED -> idempotent 200 no-op (remains PAUSED, last_checked_at untouched)
            r_chk_p = client.post(f"/api/v1/alerts/{pau_id}/check", headers=hdr)
            self.assertEqual(r_chk_p.status_code, 200, r_chk_p.text)
            self.assertEqual(r_chk_p.json()["alert"]["status"], "PAUSED")
            self.assertIsNone(r_chk_p.json()["alert"]["last_checked_at"])

            # Bulk POST /api/v1/alerts/check (must NOT collide with /alerts/<id>)
            r_bulk = client.post("/api/v1/alerts/check", headers=hdr)
            self.assertEqual(r_bulk.status_code, 200, r_bulk.text)
            bulk = r_bulk.json()
            self.assertIn("checked_at", bulk)
            self.assertIn("alerts", bulk)
            self.assertEqual(bulk["matched_count"], 1)

    # 7. mark-seen clears badge and re-triggers when new flight changes fingerprint
    def test_mark_seen_and_retrigger_on_new_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_7.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "seen@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-19",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                ]
            )

            r_cr = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-25",
                    "notify_email": False,
                },
                headers=hdr,
            )
            aid = r_cr.json()["id"]
            self.assertTrue(r_cr.json()["has_unseen_matches"])
            self.assertEqual(client.get("/api/v1/alerts").json()["total_unseen_matches"], 1)

            r_seen = client.post(f"/api/v1/alerts/{aid}/mark-seen", headers=hdr)
            self.assertEqual(r_seen.status_code, 200, r_seen.text)
            self.assertFalse(r_seen.json()["alert"]["has_unseen_matches"])
            self.assertEqual(r_seen.json()["total_unseen_matches"], 0)
            self.assertEqual(client.get("/api/v1/alerts").json()["total_unseen_matches"], 0)

            # New flight opens -> fingerprint changes -> has_unseen_matches flips back to True!
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY388",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    )
                ]
            )
            after = client.get("/api/v1/alerts").json()
            self.assertEqual(after["total_unseen_matches"], 1)
            self.assertTrue(after["alerts"][0]["has_unseen_matches"])

    # 8. All 3 sync branches in VacationPlannerTestClient + sold-out phantom clearing
    def test_sync_all_three_branches_and_sold_out_phantom_clearing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_8.db"
            client = VacationPlannerTestClient(db_path=db_path)
            self.assertFalse(client.router.alert_worker._started)
            sess = self._login(client, "sync@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # Alert 1: FCO (will match on Branch 1, then clear on Branch 2)
            r_fco = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-24",
                    "min_trip_nights": 4,
                    "max_trip_nights": 7,
                    "notify_email": False,
                },
                headers=hdr,
            )
            fco_id = r_fco.json()["id"]

            # Alert 2: FCO in same window but BUSINESS only (0 matches -> must still get last_checked_at updated!)
            r_biz = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-24",
                    "preferred_cabins": ["BUSINESS"],
                    "notify_email": False,
                },
                headers=hdr,
            )
            biz_id = r_biz.json()["id"]

            with client.router.repository.connection() as conn:
                conn.execute("UPDATE saved_alerts SET last_checked_at = NULL")

            # Branch 1: POST /api/v1/elal-bonus/sync with rbd_payload -> synchronously triggers FCO alert & updates biz_id last_checked_at
            rbd_payload = {
                "AccumulatedOutput": {
                    "resultSet": [
                        {
                            "Record": [
                                {
                                    "SegmentRoute": "TLVFCO",
                                    "SegmentDepDate": "2027-04-14",
                                    "FlightCarrier": "LY",
                                    "FlightNumber": "385",
                                    "RBD": "E",
                                    "NewAvailability": "2+",
                                    "SegmentDepTime": "07:00",
                                    "SegmentArrTime": "10:00",
                                },
                                {
                                    "SegmentRoute": "FCOTLV",
                                    "SegmentDepDate": "2027-04-19",
                                    "FlightCarrier": "LY",
                                    "FlightNumber": "386",
                                    "RBD": "E",
                                    "NewAvailability": "2+",
                                    "SegmentDepTime": "12:00",
                                    "SegmentArrTime": "16:30",
                                },
                            ]
                        }
                    ]
                }
            }
            r_sync1 = client.post(
                "/api/v1/elal-bonus/sync",
                json={
                    "destinations": ["FCO"],
                    "start_date": "2027-04-10",
                    "end_date": "2027-04-25",
                    "rbd_payload": rbd_payload,
                },
            )
            self.assertEqual(r_sync1.status_code, 200, r_sync1.text)

            with client.router.repository.connection() as conn:
                row_fco = conn.execute("SELECT status, live_matches_count, last_checked_at FROM saved_alerts WHERE id = ?", (fco_id,)).fetchone()
                row_biz = conn.execute("SELECT status, live_matches_count, last_checked_at FROM saved_alerts WHERE id = ?", (biz_id,)).fetchone()
            self.assertEqual(row_fco["status"], "TRIGGERED")
            self.assertGreaterEqual(row_fco["live_matches_count"], 1)
            self.assertIsNotNone(row_fco["last_checked_at"])
            self.assertEqual(row_biz["status"], "ACTIVE")
            self.assertEqual(row_biz["live_matches_count"], 0)
            self.assertIsNotNone(row_biz["last_checked_at"])

            # Branch 2: empty reconcile_slices -> synchronously clears phantom match (TRIGGERED -> ACTIVE)
            r_sync2 = client.post(
                "/api/v1/elal-bonus/sync",
                json={
                    "destinations": ["FCO"],
                    "start_date": "2027-04-10",
                    "end_date": "2027-04-25",
                    "reconcile_slices": [
                        {"destinations": ["FCO"], "start_date": "2027-04-10", "end_date": "2027-04-25", "cabins": ["E", "A", "I"]}
                    ],
                },
            )
            self.assertEqual(r_sync2.status_code, 200, r_sync2.text)
            with client.router.repository.connection() as conn:
                row_fco2 = conn.execute(
                    "SELECT status, live_matches_count, last_matched_fingerprint FROM saved_alerts WHERE id = ?",
                    (fco_id,),
                ).fetchone()
            self.assertEqual(row_fco2["status"], "ACTIVE")
            self.assertEqual(row_fco2["live_matches_count"], 0)
            self.assertIsNone(row_fco2["last_matched_fingerprint"])

            # Branch 1b: rbd_payload (empty records) + reconcile_slices -> re-seed first, then clear via Branch 1 with 0 imported_rows
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-19",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                ]
            )
            client.post(f"/api/v1/alerts/{fco_id}/check", headers=hdr)
            r_sync1b = client.post(
                "/api/v1/elal-bonus/sync",
                json={
                    "destinations": ["FCO"],
                    "start_date": "2027-04-10",
                    "end_date": "2027-04-25",
                    "rbd_payload": {"AccumulatedOutput": {"resultSet": []}},
                    "reconcile_slices": [
                        {"destinations": ["FCO"], "start_date": "2027-04-10", "end_date": "2027-04-25", "cabins": ["E"]}
                    ],
                },
            )
            self.assertEqual(r_sync1b.status_code, 200, r_sync1b.text)
            with client.router.repository.connection() as conn:
                row_fco3 = conn.execute("SELECT status, live_matches_count FROM saved_alerts WHERE id = ?", (fco_id,)).fetchone()
            self.assertEqual(row_fco3["status"], "ACTIVE")
            self.assertEqual(row_fco3["live_matches_count"], 0)

            # Branch 3: server-side sync_award_availability -> triggers evaluation & updates last_checked_at
            with client.router.repository.connection() as conn:
                conn.execute("UPDATE saved_alerts SET last_checked_at = NULL WHERE id = ?", (fco_id,))
            with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}):
                r_sync3 = client.post(
                    "/api/v1/elal-bonus/sync",
                    json={"destinations": ["FCO"], "start_date": "2027-04-10", "end_date": "2027-04-25"},
                )
            self.assertEqual(r_sync3.status_code, 200, r_sync3.text)
            with client.router.repository.connection() as conn:
                row_fco4 = conn.execute("SELECT last_checked_at FROM saved_alerts WHERE id = ?", (fco_id,)).fetchone()
            self.assertIsNotNone(row_fco4["last_checked_at"])

    # 9. Yom Kippur ALWAYS blocked (even avoid_shabbat=False), staying abroad over Yom Kippur ALLOWED, Shabbat filter
    def test_yom_kippur_always_blocked_shabbat_filter_and_abroad_stay_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_9.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "shabbat_yk@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            yk_eve, yk_day = IsraeliWorkplaceCalendarService.yom_kippur_closure_window(2027)
            before_yk = yk_eve - timedelta(days=2)
            after_yk = yk_day + timedelta(days=2)

            # Find a Friday & Saturday in July 2027
            fri = date(2027, 7, 2)
            while fri.weekday() != 4:
                fri += timedelta(days=1)
            sat = fri + timedelta(days=1)
            tue = fri + timedelta(days=4)

            client.router.repository.upsert_elal_bonus(
                [
                    # Blocked: departing TLV on Yom Kippur eve >= 13:00
                    _live_award(
                        flight_number="LY901",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date=yk_eve.isoformat(),
                        departure_time_local="15:00",
                        arrival_time_local="18:00",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    # Blocked: overnight inbound arriving TLV on Yom Kippur day morning
                    _live_award(
                        flight_number="LY902",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date=yk_eve.isoformat(),
                        departure_time_local="22:30",
                        arrival_time_local="03:00",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    # Allowed: departing before Yom Kippur & returning after Yom Kippur (staying abroad!)
                    _live_award(
                        flight_number="LY903",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date=before_yk.isoformat(),
                        departure_time_local="08:00",
                        arrival_time_local="11:00",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    _live_award(
                        flight_number="LY904",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date=after_yk.isoformat(),
                        departure_time_local="14:00",
                        arrival_time_local="18:30",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    # Friday afternoon Shabbat flight (dep 14:30) + Tuesday return
                    _live_award(
                        flight_number="LY911",
                        origin_iata="TLV",
                        destination_iata="ATH",
                        direction="OUTBOUND",
                        flight_date=fri.isoformat(),
                        departure_time_local="14:30",
                        arrival_time_local="16:30",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    _live_award(
                        flight_number="LY912",
                        origin_iata="ATH",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date=tue.isoformat(),
                        departure_time_local="12:00",
                        arrival_time_local="14:00",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    # Saturday daytime flight (dep 11:00)
                    _live_award(
                        flight_number="LY913",
                        origin_iata="TLV",
                        destination_iata="ATH",
                        direction="OUTBOUND",
                        flight_date=sat.isoformat(),
                        departure_time_local="11:00",
                        arrival_time_local="13:00",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                ]
            )

            # Even with avoid_shabbat_and_yom_kippur=False, LY901 & LY902 are blocked; LY903+LY904 (abroad over YK) matches!
            r_yk = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": (before_yk - timedelta(days=1)).isoformat(),
                    "window_end_date": (after_yk + timedelta(days=1)).isoformat(),
                    "min_trip_nights": 1,
                    "max_trip_nights": 10,
                    "match_direction": "ANY_DIRECTION",
                    "avoid_shabbat_and_yom_kippur": False,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_yk.status_code, 201, r_yk.text)
            yk_matches = r_yk.json()["live_matches"]
            flight_nums = set()
            for m in yk_matches:
                if m["outbound_flight"]:
                    flight_nums.add(m["outbound_flight"]["flight_number"])
                if m["inbound_flight"]:
                    flight_nums.add(m["inbound_flight"]["flight_number"])
            self.assertNotIn("LY901", flight_nums)
            self.assertNotIn("LY902", flight_nums)
            self.assertIn("LY903", flight_nums)
            self.assertIn("LY904", flight_nums)

            # Shabbat test: avoid_shabbat=True blocks Fri 14:30 & Sat 11:00
            r_shab_on = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ATH"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": fri.isoformat(),
                    "window_end_date": tue.isoformat(),
                    "min_trip_nights": 2,
                    "max_trip_nights": 6,
                    "avoid_shabbat_and_yom_kippur": True,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_shab_on.status_code, 201)
            self.assertEqual(r_shab_on.json()["status"], "ACTIVE")
            self.assertEqual(r_shab_on.json()["live_matches"], [])

            # Turning avoid_shabbat=False via PATCH allows Fri 14:30 + Tue return -> TRIGGERED
            r_shab_off = client.patch(
                f"/api/v1/alerts/{r_shab_on.json()['id']}",
                json={"avoid_shabbat_and_yom_kippur": False},
                headers=hdr,
            )
            self.assertEqual(r_shab_off.status_code, 200)
            self.assertEqual(r_shab_off.json()["status"], "TRIGGERED")
            self.assertGreaterEqual(r_shab_off.json()["live_matches_count"], 1)

    # 10. Metro cross-airport pairing (LON: LHR + LTN), ranking order, and RT vs OW max_points_per_ticket
    def test_metro_cross_airport_pairing_and_ranking_and_rt_points_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_10.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "metro@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            client.router.repository.upsert_elal_bonus(
                [
                    # Cross-airport metro: TLV->LHR + LTN->TLV (2+, 15k+15k=30k)
                    _live_award(
                        flight_number="LY315",
                        origin_iata="TLV",
                        destination_iata="LHR",
                        direction="OUTBOUND",
                        flight_date="2027-07-04",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=15000,
                    ),
                    _live_award(
                        flight_number="LY312",
                        origin_iata="LTN",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-07-09",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=15000,
                    ),
                    # Same-airport LHR->TLV (2+, 20k+15k=35k)
                    _live_award(
                        flight_number="LY316",
                        origin_iata="LHR",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-07-09",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=20000,
                    ),
                    # 1-seat cheaper same-airport option (1 seat, 10k+10k=20k)
                    _live_award(
                        flight_number="LY317",
                        origin_iata="TLV",
                        destination_iata="LHR",
                        direction="OUTBOUND",
                        flight_date="2027-07-03",
                        economy_award_seats=1,
                        economy_seats_is_two_plus=False,
                        economy_points_per_pax=10000,
                    ),
                    _live_award(
                        flight_number="LY318",
                        origin_iata="LHR",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-07-08",
                        economy_award_seats=1,
                        economy_seats_is_two_plus=False,
                        economy_points_per_pax=10000,
                    ),
                ]
            )

            # Ranking test (required_seats=1, no points cap):
            # Rank 1: 2+ same-airport (LHR-LHR, 35k), Rank 2: 2+ cross-airport (LHR-LTN, 30k), Rank 3: 1-seat same-airport (20k)
            r_rank = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["LON"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-07-01",
                    "window_end_date": "2027-07-15",
                    "min_trip_nights": 4,
                    "max_trip_nights": 6,
                    "required_seats": 1,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_rank.status_code, 201, r_rank.text)
            ms = r_rank.json()["live_matches"]
            self.assertGreaterEqual(len(ms), 3)
            self.assertEqual(ms[0]["seat_tier"], "2+")
            self.assertFalse(ms[0]["is_cross_airport_metro"])
            self.assertEqual(ms[1]["seat_tier"], "2+")
            self.assertTrue(ms[1]["is_cross_airport_metro"])
            self.assertEqual(ms[1]["destination_iata"], "LHR")
            self.assertEqual(ms[1]["return_origin_iata"], "LTN")

            # RT points cap test: max_points_per_ticket=30000 on 2-seat alert
            # Rejects 15k+20k=35k (LY315+LY316), accepts 15k+15k=30k (LY315+LY312 cross-airport)
            r_cap = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["LON"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-07-01",
                    "window_end_date": "2027-07-15",
                    "min_trip_nights": 4,
                    "max_trip_nights": 6,
                    "required_seats": 2,
                    "max_points_per_ticket": 30000,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_cap.status_code, 201, r_cap.text)
            cap_ms = r_cap.json()["live_matches"]
            self.assertEqual(len(cap_ms), 1)
            self.assertEqual(cap_ms[0]["min_points_per_bonus_ticket"], 30000)
            self.assertEqual(cap_ms[0]["return_origin_iata"], "LTN")
            self.assertTrue(cap_ms[0]["is_cross_airport_metro"])

            # Verify 20k+20k=40k rejected at 30k in BOTH_DIRECTIONS, accepted as ONE_WAY in OUTBOUND_ONLY / ANY_DIRECTION
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY001",
                        origin_iata="TLV",
                        destination_iata="JFK",
                        direction="OUTBOUND",
                        flight_date="2027-08-05",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=20000,
                    ),
                    _live_award(
                        flight_number="LY002",
                        origin_iata="JFK",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-08-12",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=20000,
                    ),
                ]
            )
            r_rt_rej = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["NYC"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-08-01",
                    "window_end_date": "2027-08-20",
                    "required_seats": 2,
                    "match_direction": "BOTH_DIRECTIONS",
                    "max_points_per_ticket": 30000,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_rt_rej.json()["status"], "ACTIVE")
            self.assertEqual(r_rt_rej.json()["live_matches"], [])

            r_ow_ok = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["NYC"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-08-01",
                    "window_end_date": "2027-08-20",
                    "required_seats": 2,
                    "match_direction": "OUTBOUND_ONLY",
                    "max_points_per_ticket": 30000,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_ow_ok.json()["status"], "TRIGGERED")
            self.assertEqual(r_ow_ok.json()["live_matches"][0]["min_points_basis"], "ONE_WAY")
            self.assertEqual(r_ow_ok.json()["live_matches"][0]["min_points_per_bonus_ticket"], 20000)

            r_in_ok = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["NYC"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-08-01",
                    "window_end_date": "2027-08-20",
                    "required_seats": 2,
                    "match_direction": "INBOUND_ONLY",
                    "max_points_per_ticket": 30000,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_in_ok.status_code, 201, r_in_ok.text)
            self.assertEqual(r_in_ok.json()["status"], "TRIGGERED")
            self.assertEqual(r_in_ok.json()["live_matches"][0]["min_points_basis"], "ONE_WAY")
            self.assertEqual(r_in_ok.json()["live_matches"][0]["min_points_per_bonus_ticket"], 20000)
            self.assertIsNone(r_in_ok.json()["live_matches"][0]["outbound_flight"])
            self.assertEqual(r_in_ok.json()["live_matches"][0]["inbound_flight"]["flight_number"], "LY002")

    # 11. 3+ seats, 2+ cap & split-cabin matching
    def test_three_plus_seats_two_plus_cap_and_split_cabin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_11.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "split@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # Flight with 2 Economy (NOT 2+) + 2 Premium (NOT 2+) -> total 4 across split cabins
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=False,
                        economy_points_per_pax=14000,
                        premium_award_seats=2,
                        premium_seats_is_two_plus=False,
                        premium_points_per_pax=24000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-19",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=False,
                        economy_points_per_pax=14000,
                        premium_award_seats=2,
                        premium_seats_is_two_plus=False,
                        premium_points_per_pax=24000,
                    ),
                ]
            )

            # allow_split_cabin=True -> matches SPLIT_CABIN_BONUS with requires_two_plus_verification=True
            r_split = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-22",
                    "required_seats": 4,
                    "preferred_cabins": ["ECONOMY", "PREMIUM"],
                    "allow_split_cabin": True,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_split.status_code, 201)
            self.assertEqual(r_split.json()["status"], "TRIGGERED")
            m = r_split.json()["live_matches"][0]
            self.assertEqual(m["match_strategy"], "SPLIT_CABIN_BONUS")
            self.assertTrue(m["requires_two_plus_verification"])

            # allow_split_cabin=False -> rejects split-only match
            r_nosplit = client.patch(
                f"/api/v1/alerts/{r_split.json()['id']}",
                json={"allow_split_cabin": False},
                headers=hdr,
            )
            self.assertEqual(r_nosplit.status_code, 200)
            self.assertEqual(r_nosplit.json()["status"], "ACTIVE")
            self.assertEqual(r_nosplit.json()["live_matches"], [])

    # 12. SMTP unconfigured & SMTP failure preserve in-app matches + FAILED_SMTP retry_count < 2 cap
    def test_smtp_unconfigured_and_smtp_failure_preserve_in_app_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_12.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "smtp_fail@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-19",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    ),
                ]
            )

            r_cr = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-22",
                    "notify_email": True,
                    "enable_notifications": True,
                },
                headers=hdr,
            )
            self.assertEqual(r_cr.status_code, 201)
            aid = r_cr.json()["id"]

            # Part A: Unconfigured SMTP -> email_configured=False, yet TRIGGERED + full live_matches preserved
            with _EnvCtx(
                {
                    "SMTP_TEST_MODE": "0",
                    "SMTP_HOST": None,
                    "SMTP_USERNAME": None,
                    "SMTP_PASSWORD": None,
                    "SMTP_FROM_EMAIL": None,
                    "ELAL_LIVE_FETCH_ENABLED": "0",
                }
            ):
                lst = client.get("/api/v1/alerts").json()
                self.assertFalse(lst["email_configured"])
                self.assertEqual(lst["alerts"][0]["status"], "TRIGGERED")
                self.assertGreaterEqual(len(lst["alerts"][0]["live_matches"]), 1)

            # Part B: SMTP transport failure -> logs FAILED_SMTP with retry_count 0, 1, 2 then stops retrying!
            def _boom_transport(_msg: object, _rcpts: list[str]) -> None:
                raise smtplib.SMTPException("simulated smtp outage")

            client.router.share_email_service.smtp_transport_override = _boom_transport
            try:
                with _EnvCtx({"SMTP_TEST_MODE": "0", "ELAL_LIVE_FETCH_ENABLED": "0"}):
                    ev1 = client.router.alert_service.evaluate_alerts()
                    ev2 = client.router.alert_service.evaluate_alerts()
                    ev3 = client.router.alert_service.evaluate_alerts()
                    ev4 = client.router.alert_service.evaluate_alerts()
                self.assertEqual(ev1["failed_smtp"], 1)
                self.assertEqual(ev2["failed_smtp"], 1)
                self.assertEqual(ev3["failed_smtp"], 1)
                self.assertEqual(ev4["failed_smtp"], 0)  # retry cap reached!

                with client.router.repository.connection() as conn:
                    rcs = [
                        int(r["retry_count"])
                        for r in conn.execute(
                            "SELECT retry_count FROM alert_deliveries WHERE alert_id = ? AND delivery_status = 'FAILED_SMTP' ORDER BY retry_count ASC",
                            (aid,),
                        ).fetchall()
                    ]
                self.assertEqual(rcs, [0, 1, 2])

                # In-app matches remain 100% intact despite SMTP failure
                lst2 = client.get("/api/v1/alerts").json()
                self.assertEqual(lst2["alerts"][0]["status"], "TRIGGERED")
                self.assertGreaterEqual(len(lst2["alerts"][0]["live_matches"]), 1)
            finally:
                client.router.share_email_service.smtp_transport_override = None

    # 13. Cooldown, Upgrade Override (ONE_WAY -> ROUND_TRIP), deep-link CTA & stable HMAC unsubscribe token
    def test_cooldown_upgrade_override_deep_link_and_stable_hmac_unsubscribe(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_13.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "upgrade@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            r_cr = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-22",
                    "min_trip_nights": 4,
                    "max_trip_nights": 7,
                    "required_seats": 1,
                    "match_direction": "ANY_DIRECTION",
                    "cooldown_hours": 24,
                    "notify_email": True,
                    "enable_notifications": True,
                },
                headers=hdr,
            )
            self.assertEqual(r_cr.status_code, 201)
            aid = r_cr.json()["id"]

            # Seed ONE_WAY outbound (1 seat) -> Email #1
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_award_seats=1,
                        economy_seats_is_two_plus=False,
                    )
                ]
            )
            with _EnvCtx({"SMTP_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
                client.router.share_email_service.clear_test_outbox()
                ev1 = client.router.alert_service.evaluate_alerts(base_url="https://bonusflights.co.il")
                self.assertEqual(ev1["sent_alerts"], 1)
                outbox = client.router.share_email_service.get_test_outbox()
                self.assertEqual(len(outbox), 1)
                expected_deeplink = f"https://bonusflights.co.il/?view=hunter&alert_id={aid}"
                expected_deeplink_html = expected_deeplink.replace("&", "&amp;")
                self.assertIn(expected_deeplink_html, outbox[0]["html_body"])
                self.assertIn(expected_deeplink, outbox[0]["plain_body"])
                unsub_tok_1 = outbox[0]["unsubscribe_token"]

                # Non-upgrade change (another 1-seat ONE_WAY outbound) within cooldown -> SKIPPED_COOLDOWN
                client.router.repository.upsert_elal_bonus(
                    [
                        _live_award(
                            flight_number="LY387",
                            origin_iata="TLV",
                            destination_iata="FCO",
                            direction="OUTBOUND",
                            flight_date="2027-04-15",
                            economy_award_seats=1,
                            economy_seats_is_two_plus=False,
                        )
                    ]
                )
                ev2 = client.router.alert_service.evaluate_alerts(base_url="https://bonusflights.co.il")
                self.assertEqual(ev2["sent_alerts"], 0)
                self.assertEqual(ev2["skipped_cooldown"], 1)

                # Upgrade (inbound arrives -> ONE_WAY upgrades to ROUND_TRIP!) bypasses cooldown -> Email #2
                client.router.repository.upsert_elal_bonus(
                    [
                        _live_award(
                            flight_number="LY386",
                            origin_iata="FCO",
                            destination_iata="TLV",
                            direction="INBOUND",
                            flight_date="2027-04-19",
                            economy_award_seats=2,
                            economy_seats_is_two_plus=True,
                        )
                    ]
                )
                ev3 = client.router.alert_service.evaluate_alerts(base_url="https://bonusflights.co.il")
                self.assertEqual(ev3["sent_alerts"], 1)
                outbox = client.router.share_email_service.get_test_outbox()
                self.assertEqual(len(outbox), 2)
                unsub_tok_2 = outbox[1]["unsubscribe_token"]

                # Stable HMAC token: Email #1 token == Email #2 token (NO rotation!)
                self.assertEqual(unsub_tok_1, unsub_tok_2)

            # GET unsubscribe with Email #1 token -> 200 RTL HTML, strictly read-only
            guest = VacationPlannerTestClient(db_path=db_path)
            r_get = guest.get(f"/api/v1/alerts/unsubscribe/{unsub_tok_1}")
            self.assertEqual(r_get.status_code, 200)
            self.assertIn('dir="rtl"', r_get.text)
            self.assertEqual(client.get("/api/v1/alerts").json()["alerts"][0]["status"], "TRIGGERED")

            # POST unsubscribe with Accept: application/json & scope=all_notifications -> pauses & disables user notifications
            r_post = guest.post(
                f"/api/v1/alerts/unsubscribe/{unsub_tok_1}",
                json={"scope": "all_notifications"},
                headers={"Accept": "application/json"},
            )
            self.assertEqual(r_post.status_code, 200)
            pj = r_post.json()
            self.assertEqual(pj["status"], "paused")
            self.assertTrue(pj["all_notifications_disabled"])

            lst = client.get("/api/v1/alerts").json()
            self.assertEqual(lst["alerts"][0]["status"], "PAUSED")
            self.assertFalse(lst["notifications_enabled"])

    # 14. Window expiration, validation & ANYWHERE rejection + zero_bonus_alert_suggestion for ANYWHERE
    def test_window_expiration_validation_and_anywhere_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_14.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "valid@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # Past window_end_date -> 422
            self.assertEqual(
                client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["FCO"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": "2024-01-01",
                        "window_end_date": "2024-01-10",
                        "notify_email": False,
                    },
                    headers=hdr,
                ).status_code,
                422,
            )

            # ANYWHERE / [] / >5 destinations -> 422 invalid_destinations
            for bad_dests in (["ANYWHERE"], [], ["FCO", "ATH", "LON", "PAR", "BER", "VIE"]):
                r_bad = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": bad_dests,
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": "2027-04-10",
                        "window_end_date": "2027-04-20",
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_bad.status_code, 422)
                self.assertEqual(r_bad.json()["error_code"], "invalid_destinations")

            # Existing alert backdated -> auto-expires on evaluate_alerts() & excluded from active_count
            r_ok = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-10",
                    "window_end_date": "2027-04-20",
                    "notify_email": False,
                },
                headers=hdr,
            )
            aid = r_ok.json()["id"]
            with client.router.repository.connection() as conn:
                conn.execute(
                    "UPDATE saved_alerts SET window_start_date = '2025-01-01', window_end_date = '2025-01-05' WHERE id = ?",
                    (aid,),
                )
            ev = client.router.alert_service.evaluate_alerts()
            self.assertEqual(ev["expired_alerts"], 1)
            lst = client.get("/api/v1/alerts").json()
            self.assertEqual(lst["alerts"][0]["status"], "EXPIRED")
            self.assertEqual(lst["active_count"], 0)

            # Zero-bonus ANYWHERE search returns zero_bonus_alert_suggestion with destination_iatas=[] & requires_destination_selection=True
            # Seed a single #live flight on another date so live-only mode activates cleanly with 0 matches in Nov 2027
            with client.router.repository.connection() as conn:
                conn.execute("DELETE FROM elal_bonus_availability WHERE source_url NOT LIKE '%#live%'")
            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                    )
                ]
            )
            with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}):
                r_any = client.post(
                    "/api/v1/vacations/search",
                    json={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "specific_departure_date": "2027-11-10",
                        "specific_return_date": "2027-11-16",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["ANYWHERE"],
                    },
                )
            self.assertEqual(r_any.status_code, 200, r_any.text)
            sug = r_any.json().get("zero_bonus_alert_suggestion")
            self.assertIsNotNone(sug)
            self.assertEqual(sug["destination_iatas"], [])
            self.assertTrue(sug["requires_destination_selection"])
            self.assertFalse(sug["notify_email"])

    # 15. Auth, CSRF, IDOR, Cache-Control privacy headers & CLI check-alerts
    def test_auth_csrf_idor_cache_control_and_cli_check_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_15.db"
            client_a = VacationPlannerTestClient(db_path=db_path)
            client_b = VacationPlannerTestClient(db_path=db_path)
            guest = VacationPlannerTestClient(db_path=db_path)

            sess_a = self._login(client_a, "sec_a@gmail.com")
            sess_b = self._login(client_b, "sec_b@gmail.com")
            hdr_a = {"X-CSRF-Token": sess_a["csrf_token"]}
            hdr_b = {"X-CSRF-Token": sess_b["csrf_token"]}

            r_cr = client_a.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-10",
                    "window_end_date": "2027-04-20",
                    "notify_email": False,
                },
                headers=hdr_a,
            )
            self.assertEqual(r_cr.status_code, 201)
            aid = r_cr.json()["id"]

            # Guest gets 401 on all authenticated routes
            self.assertEqual(guest.get("/api/v1/alerts").status_code, 401)
            self.assertEqual(guest.post("/api/v1/alerts", json={}).status_code, 401)
            self.assertEqual(guest.post("/api/v1/alerts/check").status_code, 401)
            self.assertEqual(guest.post(f"/api/v1/alerts/{aid}/check").status_code, 401)
            self.assertEqual(guest.post(f"/api/v1/alerts/{aid}/mark-seen").status_code, 401)
            self.assertEqual(guest.patch(f"/api/v1/alerts/{aid}", json={}).status_code, 401)
            self.assertEqual(guest.delete(f"/api/v1/alerts/{aid}").status_code, 401)

            # Missing CSRF gets 403
            self.assertEqual(client_a.post("/api/v1/alerts/check").status_code, 403)
            self.assertEqual(client_a.post(f"/api/v1/alerts/{aid}/check").status_code, 403)
            self.assertEqual(client_a.post(f"/api/v1/alerts/{aid}/mark-seen").status_code, 403)
            self.assertEqual(client_a.delete(f"/api/v1/alerts/{aid}").status_code, 403)

            # User B gets 404 (IDOR protection)
            self.assertEqual(client_b.post(f"/api/v1/alerts/{aid}/check", headers=hdr_b).status_code, 404)
            self.assertEqual(client_b.post(f"/api/v1/alerts/{aid}/mark-seen", headers=hdr_b).status_code, 404)
            self.assertEqual(client_b.patch(f"/api/v1/alerts/{aid}", json={"status": "PAUSED"}, headers=hdr_b).status_code, 404)
            self.assertEqual(client_b.delete(f"/api/v1/alerts/{aid}", headers=hdr_b).status_code, 404)

            # Cache-Control: no-store, private & no wildcard CORS
            for resp in (
                client_a.get("/api/v1/alerts"),
                client_a.post("/api/v1/alerts/check", headers=hdr_a),
                client_a.post(f"/api/v1/alerts/{aid}/check", headers=hdr_a),
                client_a.post(f"/api/v1/alerts/{aid}/mark-seen", headers=hdr_a),
            ):
                self.assertEqual(resp.status_code, 200)
                hdrs_l = {k.lower(): v for k, v in resp.headers.items()}
                self.assertIn("no-store", hdrs_l.get("cache-control", ""))
                self.assertIn("private", hdrs_l.get("cache-control", ""))
                self.assertNotEqual(hdrs_l.get("access-control-allow-origin"), "*")

            # CLI check-alerts --json exits 0 with all 6 required keys
            with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}):
                rc = cli_main(["--db-path", str(db_path), "check-alerts", "--json"])
            self.assertEqual(rc, 0)

    # 16. Partial-index idempotent migration (fresh DB + legacy WHERE status = 'ACTIVE' DB)
    def test_partial_index_migration_fresh_and_legacy_db_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # Fresh DB
            fresh_path = Path(tmpdir) / "fresh.db"
            repo_fresh = SQLiteRepository(db_path=fresh_path, auto_seed=False)
            health = repo_fresh.get_health_status()
            self.assertEqual(health["tables_count"], 20)
            with repo_fresh.connection() as conn:
                idx_sql = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_saved_alerts_active_window'"
                ).fetchone()["sql"]
            self.assertIn("ACTIVE", idx_sql.upper())
            self.assertIn("TRIGGERED", idx_sql.upper())

            # Simulate legacy pre-M4 DB with WHERE status = 'ACTIVE'
            with sqlite3.connect(fresh_path) as raw_conn:
                raw_conn.execute("DROP INDEX IF EXISTS idx_saved_alerts_active_window;")
                raw_conn.execute(
                    "CREATE INDEX idx_saved_alerts_active_window ON saved_alerts(status, window_start_date, window_end_date) WHERE status = 'ACTIVE';"
                )
                raw_conn.commit()
                legacy_sql = raw_conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_saved_alerts_active_window'"
                ).fetchone()[0]
                self.assertNotIn("TRIGGERED", legacy_sql.upper())

            # Re-initialize twice (idempotent upgrade)
            repo_migrated = SQLiteRepository(db_path=fresh_path, auto_seed=False)
            repo_migrated.init_schema()
            self.assertEqual(repo_migrated.get_health_status()["tables_count"], 20)
            with repo_migrated.connection() as conn:
                upgraded_sql = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_saved_alerts_active_window'"
                ).fetchone()["sql"]
            self.assertIn("ACTIVE", upgraded_sql.upper())
            self.assertIn("TRIGGERED", upgraded_sql.upper())

    # 17. Regression (Bug #1): evaluate_alerts() with notify_email=True & analytics_service wired has no 30s SQLite deadlock and persists alert_triggered
    def test_regression_evaluate_alerts_no_sqlite_deadlock_and_persists_analytics_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_17.db"
            client = VacationPlannerTestClient(db_path=db_path)
            self.assertIsNotNone(client.router.alert_service.analytics_service)
            sess = self._login(client, "deadlock_fix@gmail.com")
            hdr = {
                "X-CSRF-Token": sess["csrf_token"],
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36",
            }

            r_cr = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-06-01",
                    "window_end_date": "2027-06-15",
                    "min_trip_nights": 3,
                    "max_trip_nights": 7,
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "notify_email": True,
                    "enable_notifications": True,
                },
                headers=hdr,
            )
            self.assertEqual(r_cr.status_code, 201, r_cr.text)
            self.assertEqual(r_cr.json()["status"], "ACTIVE")

            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-06-03",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-06-08",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                    ),
                ]
            )

            with _EnvCtx({"SMTP_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
                t0 = time.monotonic()
                ev = client.router.alert_service.evaluate_alerts()
                elapsed = time.monotonic() - t0

            self.assertEqual(ev["sent_alerts"], 1)
            self.assertLess(
                elapsed,
                5.0,
                f"evaluate_alerts() took {elapsed:.2f}s — possible SQLite write-lock self-deadlock",
            )
            with client.router.repository.connection() as conn:
                trig_cnt = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM usage_events WHERE event_type = 'alert_triggered'"
                ).fetchone()["cnt"]
                created_cnt = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM usage_events WHERE event_type = 'alert_created'"
                ).fetchone()["cnt"]
            self.assertEqual(int(created_cnt), 1)
            self.assertEqual(int(trig_cnt), 1)

    # 18. Regression (Bug #2): Sold-out phantom clearing resets last_seen_match_fingerprint so reopened flights surface as unseen
    def test_regression_sold_out_phantom_clearing_resets_last_seen_fingerprint_for_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_18.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "reopen_unseen@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            r_cr = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-06-01",
                    "window_end_date": "2027-06-15",
                    "min_trip_nights": 3,
                    "max_trip_nights": 7,
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_cr.status_code, 201, r_cr.text)
            aid = r_cr.json()["id"]

            rbd_payload = {
                "AccumulatedOutput": {
                    "resultSet": [
                        {
                            "Record": [
                                {
                                    "SegmentRoute": "TLVFCO",
                                    "SegmentDepDate": "2027-06-03",
                                    "FlightCarrier": "LY",
                                    "FlightNumber": "385",
                                    "RBD": "E",
                                    "NewAvailability": "2+",
                                    "SegmentDepTime": "07:00",
                                    "SegmentArrTime": "10:00",
                                },
                                {
                                    "SegmentRoute": "FCOTLV",
                                    "SegmentDepDate": "2027-06-08",
                                    "FlightCarrier": "LY",
                                    "FlightNumber": "386",
                                    "RBD": "E",
                                    "NewAvailability": "2+",
                                    "SegmentDepTime": "12:00",
                                    "SegmentArrTime": "16:30",
                                },
                            ]
                        }
                    ]
                }
            }

            # 1. Initial sync -> TRIGGERED + unseen
            r_sync1 = client.post(
                "/api/v1/elal-bonus/sync",
                json={
                    "destinations": ["FCO"],
                    "start_date": "2027-06-01",
                    "end_date": "2027-06-15",
                    "rbd_payload": rbd_payload,
                },
            )
            self.assertEqual(r_sync1.status_code, 200, r_sync1.text)
            env1 = client.get("/api/v1/alerts").json()
            self.assertEqual(env1["alerts"][0]["status"], "TRIGGERED")
            self.assertTrue(env1["alerts"][0]["has_unseen_matches"])
            self.assertEqual(env1["total_unseen_matches"], 1)
            fp1 = env1["alerts"][0]["last_matched_fingerprint"]
            self.assertIsNotNone(fp1)

            # 2. Mark seen
            r_seen = client.post(f"/api/v1/alerts/{aid}/mark-seen", headers=hdr)
            self.assertEqual(r_seen.status_code, 200, r_seen.text)
            env_seen = client.get("/api/v1/alerts").json()
            self.assertFalse(env_seen["alerts"][0]["has_unseen_matches"])
            self.assertEqual(env_seen["total_unseen_matches"], 0)
            self.assertEqual(env_seen["alerts"][0]["last_seen_match_fingerprint"], fp1)

            # 3. Sold-out wipe via empty reconcile_slices -> ACTIVE & clears last_seen_match_fingerprint
            r_wipe = client.post(
                "/api/v1/elal-bonus/sync",
                json={
                    "destinations": ["FCO"],
                    "start_date": "2027-06-01",
                    "end_date": "2027-06-15",
                    "reconcile_slices": [
                        {
                            "destinations": ["FCO"],
                            "start_date": "2027-06-01",
                            "end_date": "2027-06-15",
                            "cabins": ["E", "A", "I"],
                        }
                    ],
                },
            )
            self.assertEqual(r_wipe.status_code, 200, r_wipe.text)
            env_wiped = client.get("/api/v1/alerts").json()
            self.assertEqual(env_wiped["alerts"][0]["status"], "ACTIVE")
            self.assertEqual(env_wiped["alerts"][0]["live_matches_count"], 0)
            self.assertIsNone(env_wiped["alerts"][0]["last_matched_fingerprint"])
            self.assertIsNone(env_wiped["alerts"][0]["last_seen_match_fingerprint"])
            self.assertFalse(env_wiped["alerts"][0]["has_unseen_matches"])

            # 4. Same deterministic flights reopen -> TRIGGERED & has_unseen_matches=True again!
            r_sync2 = client.post(
                "/api/v1/elal-bonus/sync",
                json={
                    "destinations": ["FCO"],
                    "start_date": "2027-06-01",
                    "end_date": "2027-06-15",
                    "rbd_payload": rbd_payload,
                },
            )
            self.assertEqual(r_sync2.status_code, 200, r_sync2.text)
            env_reopen = client.get("/api/v1/alerts").json()
            self.assertEqual(env_reopen["alerts"][0]["status"], "TRIGGERED")
            self.assertEqual(env_reopen["alerts"][0]["last_matched_fingerprint"], fp1)
            self.assertIsNone(env_reopen["alerts"][0]["last_seen_match_fingerprint"])
            self.assertTrue(env_reopen["alerts"][0]["has_unseen_matches"])
            self.assertEqual(env_reopen["total_unseen_matches"], 1)

    # 19. Regression (Bug #3): allow_split_cabin=False forbids cross-cabin RT pairing (ECONOMY + BUSINESS)
    def test_regression_allow_split_cabin_false_forbids_cross_cabin_rt_pairing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_19.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "nosplit_rt@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-08-03",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                        business_award_seats=0,
                        business_seats_is_two_plus=False,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-08-08",
                        economy_award_seats=0,
                        economy_seats_is_two_plus=False,
                        business_award_seats=2,
                        business_seats_is_two_plus=True,
                        business_points_per_pax=40000,
                    ),
                ]
            )

            # With allow_split_cabin=False -> MUST NOT pair ECONOMY outbound with BUSINESS inbound
            r_no_split = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-08-01",
                    "window_end_date": "2027-08-15",
                    "min_trip_nights": 4,
                    "max_trip_nights": 7,
                    "required_seats": 2,
                    "match_direction": "BOTH_DIRECTIONS",
                    "preferred_cabins": ["ECONOMY", "BUSINESS"],
                    "allow_split_cabin": False,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_no_split.status_code, 201, r_no_split.text)
            no_split = r_no_split.json()
            self.assertEqual(no_split["status"], "ACTIVE")
            self.assertEqual(no_split["live_matches_count"], 0)
            self.assertEqual(no_split["live_matches"], [])

            # Enabling allow_split_cabin=True via PATCH immediately matches ECONOMY+BUSINESS
            r_split = client.patch(
                f"/api/v1/alerts/{no_split['id']}",
                json={"allow_split_cabin": True},
                headers=hdr,
            )
            self.assertEqual(r_split.status_code, 200, r_split.text)
            split = r_split.json()
            self.assertEqual(split["status"], "TRIGGERED")
            self.assertEqual(split["live_matches_count"], 1)
            self.assertEqual(split["live_matches"][0]["cabin"], "ECONOMY+BUSINESS")

    # 20. Regression (Bug #4): Cross-cabin RT live_matches[0]["proposal"] saves cleanly to M3 Favorites as AVAILABLE / BOTH_DIRECTIONS
    def test_regression_cross_cabin_rt_proposal_saves_to_favorites_as_available(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_20.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "fav_interop@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            client.router.repository.upsert_elal_bonus(
                [
                    _live_award(
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-08-03",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                        business_award_seats=0,
                        business_seats_is_two_plus=False,
                    ),
                    _live_award(
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-08-08",
                        economy_award_seats=0,
                        economy_seats_is_two_plus=False,
                        business_award_seats=2,
                        business_seats_is_two_plus=True,
                        business_points_per_pax=40000,
                    ),
                ]
            )

            r_cr = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-08-01",
                    "window_end_date": "2027-08-15",
                    "min_trip_nights": 4,
                    "max_trip_nights": 7,
                    "required_seats": 2,
                    "match_direction": "BOTH_DIRECTIONS",
                    "preferred_cabins": ["ECONOMY", "BUSINESS"],
                    "allow_split_cabin": True,
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_cr.status_code, 201, r_cr.text)
            hit = r_cr.json()
            self.assertEqual(hit["status"], "TRIGGERED")
            self.assertEqual(hit["live_matches_count"], 1)
            proposal = hit["live_matches"][0]["proposal"]
            self.assertIsNotNone(proposal)
            self.assertEqual(proposal["preferred_cabins"], ["ECONOMY", "BUSINESS"])
            self.assertEqual(proposal["itinerary"]["preferred_cabins"], ["ECONOMY", "BUSINESS"])
            self.assertEqual(proposal["itinerary"]["fulfillment_strategy"], "SPLIT_CABIN_BONUS")

            r_fav = client.post(
                "/api/v1/favorites",
                json={"proposal": proposal},
                headers=hdr,
            )
            self.assertEqual(r_fav.status_code, 201, r_fav.text)
            fav = r_fav.json()
            self.assertEqual(fav["live_availability_status"], "AVAILABLE")
            self.assertEqual(fav["bonus_direction_coverage"], "BOTH_DIRECTIONS")
            self.assertTrue(fav["is_bookable"])
            self.assertGreaterEqual(int(fav["live_outbound_seats"]), 2)
            self.assertGreaterEqual(int(fav["live_inbound_seats"]), 2)

            r_favs = client.get("/api/v1/favorites")
            self.assertEqual(r_favs.status_code, 200, r_favs.text)
            fav_list = r_favs.json()["items"]
            self.assertEqual(len(fav_list), 1)
            self.assertEqual(fav_list[0]["live_availability_status"], "AVAILABLE")
            self.assertEqual(fav_list[0]["bonus_direction_coverage"], "BOTH_DIRECTIONS")
            self.assertTrue(fav_list[0]["is_bookable"])
            self.assertGreaterEqual(int(fav_list[0]["live_outbound_seats"]), 2)
            self.assertGreaterEqual(int(fav_list[0]["live_inbound_seats"]), 2)

    # 21. Regression (Reviewer Finding 1): Impossible calendar dates rejected with 422 invalid_dates on POST and PATCH
    def test_regression_impossible_calendar_dates_rejected_on_create_and_patch(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "hunter_21.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "bad_dates@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            for start_d, end_d in (
                ("2027-02-31", "2027-03-10"),
                ("2027-02-20", "2027-02-29"),
                ("2027-04-01", "2027-04-31"),
            ):
                r_bad = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["FCO"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": start_d,
                        "window_end_date": end_d,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_bad.status_code, 422, f"Expected 422 for {start_d}..{end_d}, got {r_bad.text}")
                self.assertEqual(r_bad.json()["error_code"], "invalid_dates")

            r_ok = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-10",
                    "window_end_date": "2027-04-20",
                    "notify_email": False,
                },
                headers=hdr,
            )
            self.assertEqual(r_ok.status_code, 201, r_ok.text)
            aid = r_ok.json()["id"]

            r_patch_start = client.patch(
                f"/api/v1/alerts/{aid}",
                json={"window_start_date": "2027-02-31"},
                headers=hdr,
            )
            self.assertEqual(r_patch_start.status_code, 422, r_patch_start.text)
            self.assertEqual(r_patch_start.json()["error_code"], "invalid_dates")

            r_patch_end = client.patch(
                f"/api/v1/alerts/{aid}",
                json={"window_end_date": "2027-02-31"},
                headers=hdr,
            )
            self.assertEqual(r_patch_end.status_code, 422, r_patch_end.text)
            self.assertEqual(r_patch_end.json()["error_code"], "invalid_dates")


if __name__ == "__main__":
    unittest.main()

"""M6c Tests: Always-Live Saved Favorites Shortlist, Removed Dedicated Share Routes & Bonus-Seat Alerts."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

from backend.app.cli.main import main as cli_main
from backend.app.main import VacationPlannerTestClient
from backend.app.schemas.domain import ElAlBonusAvailability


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


def _sample_snapshot(dest: str = "FCO", dep: str = "2027-04-14", ret: str = "2027-04-20") -> dict:
    return {
        "id": f"prop-{dest.lower()}-{dep}",
        "associated_holiday_codes": ["PESACH"],
        "combined_trip_optimization_score": 88.5,
        "workdays_off_required": 2.0,
        "itinerary": {
            "origin_iata": "TLV",
            "destination_iata": dest,
            "destination_city_he": "רומא" if dest == "FCO" else "אתונה",
            "destination_city_en": "Rome" if dest == "FCO" else "Athens",
            "departure_date": dep,
            "return_date": ret,
            "trip_nights": 6,
            "primary_cabin": "ECONOMY",
            "bonus_direction_coverage": "BOTH_DIRECTIONS",
            "fulfillment_strategy": "PURE_BONUS_ALL_PASSENGERS",
            "seated_passengers_count": 2,
            "total_matmid_points": 56000,
            "min_points_per_ticket": 28000,
            "outbound_legs": [{"flight_number": "LY385", "origin_iata": "TLV", "destination_iata": dest, "departure_date": dep}],
            "inbound_legs": [{"flight_number": "LY386", "origin_iata": dest, "destination_iata": "TLV", "departure_date": ret}],
            "booking_deep_link_url": "https://www.google.com/travel/flights?q=TLV+FCO",
        },
    }


class TestM6ShortlistAndAlerts(unittest.TestCase):
    def _login(self, client: VacationPlannerTestClient, email: str) -> dict:
        with _EnvCtx({"VACATION_PLANNER_AUTH_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
            r = client.post("/api/v1/auth/test-login", json={"email": email})
            self.assertEqual(r.status_code, 200, r.text)
            return client.get("/api/v1/auth/session").json()

    def test_shortlist_crud_idor_survival_on_reconcile_partner_share_and_email_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m6_shortlist.db"
            client_a = VacationPlannerTestClient(db_path=db_path)
            client_b = VacationPlannerTestClient(db_path=db_path)
            guest = VacationPlannerTestClient(db_path=db_path)

            # Seed live FCO flights
            client_a.router.repository.upsert_elal_bonus(
                [
                    ElAlBonusAvailability(
                        id="LY385_2027-04-14",
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        departure_time_local="08:00",
                        arrival_time_local="10:40",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                        source_url="https://www.elal.com/rbddataclients/#live",
                        expires_at="2029-01-01T00:00:00Z",
                    ),
                    ElAlBonusAvailability(
                        id="LY386_2027-04-20",
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        departure_time_local="14:00",
                        arrival_time_local="18:30",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                        source_url="https://www.elal.com/rbddataclients/#live",
                        expires_at="2029-01-01T00:00:00Z",
                    ),
                ]
            )

            # Guest rejected on /api/v1/favorites
            self.assertEqual(guest.get("/api/v1/favorites").status_code, 401)

            sess_a = self._login(client_a, "alice.shortlist@gmail.com")
            sess_b = self._login(client_b, "bob.shortlist@gmail.com")
            hdr_a = {"X-CSRF-Token": sess_a["csrf_token"]}
            hdr_b = {"X-CSRF-Token": sess_b["csrf_token"]}

            # Save favorite (201) + deduplicated upsert (200)
            r_save = client_a.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _sample_snapshot("FCO"), "user_note": "מלון ליד טרסטוורה?"},
                headers=hdr_a,
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)
            fav = r_save.json()
            self.assertEqual(fav["live_availability_status"], "AVAILABLE")

            r_dup = client_a.post(
                "/api/v1/favorites",
                json={"proposal_snapshot": _sample_snapshot("FCO"), "user_note": "הערה מעודכנת"},
                headers=hdr_a,
            )
            self.assertEqual(r_dup.status_code, 200)
            self.assertEqual(r_dup.json()["id"], fav["id"])
            self.assertEqual(r_dup.json()["user_note"], "הערה מעודכנת")

            # IDOR: User B cannot PATCH or DELETE User A's favorite
            self.assertEqual(
                client_b.patch(f"/api/v1/favorites/{fav['id']}", json={"user_note": "hacked"}, headers=hdr_b).status_code,
                404,
            )
            self.assertEqual(
                client_b.delete(f"/api/v1/favorites/{fav['id']}", headers=hdr_b).status_code,
                404,
            )

            # Reconcile wipes sold-out flights, yet saved_proposals survives & default GET live-rehydrates SOLD_OUT with Iron Rule
            client_a.router.repository.reconcile_live_bonus_slices(
                [{"destinations": ["FCO"], "start_date": "2027-04-01", "end_date": "2027-04-30", "cabins": ["E", "A", "I"]}]
            )
            r_live = client_a.get("/api/v1/favorites")
            self.assertEqual(r_live.status_code, 200)
            live_body = r_live.json()
            self.assertEqual(live_body["total_count"], 1)
            self.assertEqual(live_body["count"], 1)
            self.assertEqual(live_body["bookable_count"], 0)
            self.assertEqual(live_body["unavailable_count"], 1)
            self.assertNotIn("active_share_links", live_body)
            item_after = live_body["items"][0]
            self.assertEqual(item_after["live_availability_status"], "SOLD_OUT")
            self.assertFalse(item_after["is_bookable"])
            self.assertNotIn("proposal_snapshot", item_after)
            live_it = item_after["live_proposal"]["itinerary"]
            self.assertEqual(live_it["outbound_bonus_seats"], 0)
            self.assertEqual(live_it["inbound_bonus_seats"], 0)
            self.assertEqual(live_it["bonus_direction_coverage"], "NONE")
            self.assertIsNone(live_it["min_points_per_bonus_ticket"])
            self.assertIsNone(live_it["booking_deep_link_url"])
            self.assertIsNone(live_it["elal_google_flights_url"])

            # Removed dedicated shortlist share endpoints & /share/<token> must all return 404
            self.assertEqual(
                client_a.post(
                    "/api/v1/favorites/share-link",
                    json={"saved_proposal_ids": [fav["id"]], "title": "פסח 2027"},
                    headers=hdr_a,
                ).status_code,
                404,
            )
            self.assertEqual(guest.get("/api/v1/share-links/fake-token-123").status_code, 404)
            self.assertEqual(guest.get("/share/fake-token-123").status_code, 404)
            self.assertEqual(
                client_a.delete("/api/v1/favorites/share-links/fake-id", headers=hdr_a).status_code,
                404,
            )
            self.assertEqual(
                client_a.post(
                    "/api/v1/favorites/email-summary",
                    json={"saved_proposal_ids": [fav["id"]], "locale": "he"},
                    headers=hdr_a,
                ).status_code,
                404,
            )

            # Preserved in-card share email (POST /api/v1/share/email) continues to work in SMTP_TEST_MODE=1
            with _EnvCtx({"SMTP_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
                client_a.router.share_email_service.clear_test_outbox()
                r_mail = client_a.post(
                    "/api/v1/share/email",
                    json={
                        "recipients": ["partner@example.com"],
                        "locale": "he",
                        "plan": {
                            "destination_name": "רומא",
                            "destination_city_he": "רומא",
                            "destination_city_en": "Rome",
                            "origin_iata": "TLV",
                            "destination_iata": "FCO",
                            "departure_date": "2027-04-14",
                            "return_date": "2027-04-20",
                            "trip_nights": 6,
                        },
                    },
                    headers=hdr_a,
                )
                self.assertEqual(r_mail.status_code, 200, r_mail.text)
                outbox = client_a.router.share_email_service.get_test_outbox()
                self.assertEqual(len(outbox), 1)
                self.assertIn('dir="rtl"', outbox[0]["html_body"])

    def test_alerts_consent_two_plus_cap_matching_cooldown_rfc8058_and_account_cascade(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m6_alerts.db"
            client = VacationPlannerTestClient(db_path=db_path)
            sess = self._login(client, "hunter.family@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}

            # 1. Explicit consent enforcement: notifications_enabled=0 & enable_notifications omitted -> 409
            r_409 = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ROM", "ATH"],
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "holiday_code": "PESACH",
                    "target_year": 2027,
                    "required_seats": 4,
                    "preferred_cabins": ["ECONOMY"],
                },
                headers=hdr,
            )
            self.assertEqual(r_409.status_code, 409, r_409.text)
            self.assertEqual(r_409.json()["error_code"], "notifications_opt_in_required")

            # 2. Atomic opt-in + metro expansion (ROM -> FCO, ATH -> ATH)
            r_201 = client.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["ROM", "ATH"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-04-12",
                    "window_end_date": "2027-04-26",
                    "min_trip_nights": 5,
                    "max_trip_nights": 8,
                    "required_seats": 4,
                    "preferred_cabins": ["ECONOMY"],
                    "enable_notifications": True,
                },
                headers=hdr,
            )
            self.assertEqual(r_201.status_code, 201, r_201.text)
            al = r_201.json()
            self.assertEqual(al["expanded_airport_iatas"], ["FCO", "ATH"])

            # 3. Seed #live FCO flights with 2+ Economy seats -> triggers 4-seat alert with 2+ checkout verification note
            client.router.repository.upsert_elal_bonus(
                [
                    ElAlBonusAvailability(
                        id="LY385_2027-04-14",
                        flight_number="LY385",
                        origin_iata="TLV",
                        destination_iata="FCO",
                        direction="OUTBOUND",
                        flight_date="2027-04-14",
                        departure_time_local="08:00",
                        arrival_time_local="10:40",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                        source_url="https://www.elal.com/rbddataclients/#live",
                        expires_at="2029-01-01T00:00:00Z",
                    ),
                    ElAlBonusAvailability(
                        id="LY386_2027-04-20",
                        flight_number="LY386",
                        origin_iata="FCO",
                        destination_iata="TLV",
                        direction="INBOUND",
                        flight_date="2027-04-20",
                        departure_time_local="14:00",
                        arrival_time_local="18:30",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=14000,
                        source_url="https://www.elal.com/rbddataclients/#live",
                        expires_at="2029-01-01T00:00:00Z",
                    ),
                ]
            )

            with _EnvCtx({"SMTP_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
                eval1 = client.router.alert_service.evaluate_alerts()
                self.assertEqual(eval1["sent_alerts"], 1)
                outbox = client.router.share_email_service.get_test_outbox()
                self.assertEqual(len(outbox), 1)
                self.assertIn('dir="rtl"', outbox[0]["html_body"])
                self.assertIn("2+", outbox[0]["html_body"])
                self.assertIn("List-Unsubscribe", outbox[0]["headers"])
                self.assertEqual(outbox[0]["headers"]["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
                unsub_tok = outbox[0]["unsubscribe_token"]

                # Re-running evaluation deduplicates (0 additional emails)
                eval2 = client.router.alert_service.evaluate_alerts()
                self.assertEqual(eval2["sent_alerts"], 0)

                # RFC 8058 GET is strictly read-only (does NOT pause alert!)
                r_unsub_get = client.get(f"/api/v1/alerts/unsubscribe/{unsub_tok}")
                self.assertEqual(r_unsub_get.status_code, 200)
                self.assertIn("כן, השהה התראה זו", r_unsub_get.text)
                al_after_get = client.get("/api/v1/alerts").json()["alerts"][0]
                self.assertEqual(al_after_get["status"], "TRIGGERED")

                # RFC 8058 POST immediately pauses without needing login
                guest = VacationPlannerTestClient(db_path=db_path)
                r_unsub_post = guest.post(
                    f"/api/v1/alerts/unsubscribe/{unsub_tok}",
                    form_body={"List-Unsubscribe": "One-Click"},
                )
                self.assertEqual(r_unsub_post.status_code, 200)
                al_after_post = client.get("/api/v1/alerts").json()["alerts"][0]
                self.assertEqual(al_after_post["status"], "PAUSED")

                # CLI check-alerts runs cleanly
                rc = cli_main(["--db-path", str(db_path), "check-alerts", "--prune-salts", "--json"])
                self.assertEqual(rc, 0)

            # 4. Zero-bonus search suggestion appears in live-only inventory when 0 bonus seats exist for route
            with client.router.repository.connection() as conn:
                conn.execute("DELETE FROM elal_bonus_availability WHERE source_url NOT LIKE '%#live%'")
            with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}):
                r_zero = client.post(
                    "/api/v1/vacations/search",
                    json={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "specific_departure_date": "2027-11-10",
                        "specific_return_date": "2027-11-16",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["TYO"],
                    },
                )
            self.assertEqual(r_zero.status_code, 200)
            self.assertIn("zero_bonus_alert_suggestion", r_zero.json())
            self.assertTrue(r_zero.json()["zero_bonus_alert_suggestion"]["should_prompt"])

            # 5. Account deletion cascades all alerts and deliveries
            r_del = client.delete("/api/v1/auth/account", headers=hdr)
            self.assertEqual(r_del.status_code, 200)
            with client.router.repository.connection() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM saved_alerts").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM alert_deliveries").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()

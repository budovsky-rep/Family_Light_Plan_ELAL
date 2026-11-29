"""M6a & M6b Tests: First-Party Server-Side Analytics, Privacy Hygiene & Owner-Only Admin Dashboard."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from backend.app.cli.main import main as cli_main
from backend.app.main import VacationPlannerTestClient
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


class TestM6AnalyticsAndAdmin(unittest.TestCase):
    def _login_user(self, client: VacationPlannerTestClient, email: str) -> dict:
        with _EnvCtx({"VACATION_PLANNER_AUTH_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
            resp = client.post(
                "/api/v1/auth/test-login",
                json={"email": email, "display_name": email.split("@", 1)[0]},
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            sess = client.get("/api/v1/auth/session")
            self.assertEqual(sess.status_code, 200)
            return sess.json()

    def test_zero_raw_ip_xff_trust_boundary_bot_filter_and_salt_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m6_analytics.db"
            client = VacationPlannerTestClient(db_path=db_path)
            an = client.router.analytics_service

            # 1. Human page_visit via trusted loopback Caddy proxy extracts X-Forwarded-For in memory only
            r_home = client.get(
                "/",
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/128.0.0.0 Safari/537.36",
                    "Accept-Language": "he-IL,he;q=0.9",
                    "X-Forwarded-For": "203.0.113.42, 10.0.0.1",
                },
                remote_addr="127.0.0.1",
            )
            self.assertEqual(r_home.status_code, 200)

            # 2. Bot UA is filtered out of page_visit
            client.get(
                "/",
                headers={"User-Agent": "Googlebot/2.1 (+http://www.google.com/bot.html)"},
                remote_addr="127.0.0.1",
            )

            # 3. Direct non-loopback connection ignores spoofed X-Forwarded-For
            ip_spoofed = an.extract_client_ip(
                "198.51.100.7", {"X-Forwarded-For": "1.2.3.4"}
            )
            self.assertEqual(ip_spoofed, "198.51.100.7")
            ip_trusted = an.extract_client_ip(
                "127.0.0.1", {"X-Forwarded-For": "203.0.113.42, 10.0.0.1"}
            )
            self.assertEqual(ip_trusted, "203.0.113.42")

            # Verify zero raw IP stored in SQLite tables
            with client.router.repository.connection() as conn:
                events = conn.execute("SELECT * FROM usage_events").fetchall()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["event_type"], "page_visit")
                self.assertEqual(len(events[0]["visitor_day_hash"]), 32)
                for ev in events:
                    row_dump = " ".join(str(ev[k]) for k in ev.keys())
                    self.assertNotIn("203.0.113.42", row_dump)
                    self.assertNotIn("127.0.0.1", row_dump)

                # Insert an old salt (>48h) and verify pruning
                conn.execute(
                    "INSERT INTO daily_visitor_salts (salt_date, salt_hex) VALUES ('2020-01-01', ?)",
                    ("a" * 64,),
                )
            pruned = an.prune_old_salts(keep_days=2)
            self.assertGreaterEqual(pruned, 1)

            # CLI prune-salts works cleanly
            rc = cli_main(["--db-path", str(db_path), "prune-salts", "--json"])
            self.assertEqual(rc, 0)

    def test_client_beacon_allowlist_pii_rejection_origin_and_size_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m6_beacon.db"
            client = VacationPlannerTestClient(db_path=db_path)

            # Allowed beacons -> 204
            r1 = client.post(
                "/api/v1/analytics/events",
                json={
                    "event_type": "open_proposal",
                    "proposal_id": "prop-1",
                    "destination_iata": "ROM",
                    "holiday_code": "PESACH",
                    "travel_month": "2027-04",
                    "metadata": {"trigger": "booking_guide"},
                },
                headers={"Host": "breezyflights.com", "Origin": "https://breezyflights.com"},
            )
            self.assertEqual(r1.status_code, 204)
            self.assertIn("no-store", r1.headers.get("Cache-Control", ""))

            # page_visit allowed ONLY with metadata.source == 'sw_cache'
            r_pv_bad = client.post("/api/v1/analytics/events", json={"event_type": "page_visit"})
            self.assertEqual(r_pv_bad.status_code, 400)
            r_pv_ok = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "page_visit", "metadata": {"source": "sw_cache"}},
            )
            self.assertEqual(r_pv_ok.status_code, 204)

            # Server-only events rejected
            for srv_ev in ("search_executed", "gmail_signin", "proposal_saved", "alert_created"):
                r_bad = client.post("/api/v1/analytics/events", json={"event_type": srv_ev})
                self.assertEqual(r_bad.status_code, 400, f"{srv_ev} must be rejected")

            # PII keys rejected
            r_pii = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "open_proposal", "metadata": {"email": "leak@gmail.com"}},
            )
            self.assertEqual(r_pii.status_code, 400)

            # Cross-origin rejected
            r_xorig = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "open_proposal"},
                headers={"Host": "breezyflights.com", "Origin": "https://evil.example"},
            )
            self.assertEqual(r_xorig.status_code, 403)

            # Removed insights_viewed beacon rejected on same-origin with 400
            r_ins_beacon = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "insights_viewed"},
                headers={"Host": "breezyflights.com", "Origin": "https://breezyflights.com"},
            )
            self.assertEqual(r_ins_beacon.status_code, 400)

            # >2KB beacon body rejected with 413
            r_big = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "open_proposal", "metadata": {"pad": "x" * 2500}},
            )
            self.assertEqual(r_big.status_code, 413)

    def test_admin_access_control_funnel_metrics_csv_and_account_delete_set_null(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m6_admin.db"
            owner_email = "owner.admin@gmail.com"
            other_email = "regular.user@gmail.com"

            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email}):
                guest = VacationPlannerTestClient(db_path=db_path)
                # Guest access: /admin/analytics -> 302, API -> 401
                r_guest_html = guest.get("/admin/analytics")
                self.assertEqual(r_guest_html.status_code, 302)
                self.assertIn("return_to=%2Fadmin%2Fanalytics", r_guest_html.headers.get("Location", ""))
                self.assertEqual(guest.get("/api/v1/admin/analytics/summary").status_code, 401)

                # Non-admin user: /admin/analytics -> 403, API -> 403
                regular = VacationPlannerTestClient(db_path=db_path)
                reg_sess = self._login_user(regular, other_email)
                r_reg_html = regular.get("/admin/analytics")
                self.assertEqual(r_reg_html.status_code, 403)
                self.assertIn("no-store", r_reg_html.headers.get("Cache-Control", ""))
                self.assertEqual(regular.get("/api/v1/admin/analytics/summary").status_code, 403)

                # Populate real 5-step funnel events for same visitor_day_hash
                an = guest.router.analytics_service
                v_hash = "1" * 32
                today = an.parse_date_range({"range": "1d"})[0]
                an.record_event(event_type="page_visit", visitor_day_hash_override=v_hash, event_date_override=today, created_at_override=f"{today}T08:00:00Z")
                an.record_event(
                    event_type="search_executed",
                    visitor_day_hash_override=v_hash,
                    event_date_override=today,
                    created_at_override=f"{today}T08:01:00Z",
                    user_id=reg_sess["user"]["id"],
                    is_authenticated=True,
                    calendar_mode="MOE",
                    date_selection_mode="HOLIDAY_DIRECT_INTENT",
                    airline_selection_mode="EL_AL_ONLY",
                    holiday_code="PESACH",
                    travel_month="2027-04",
                    destinations_list=["ROM", "ATH"],
                    results_count=0,
                    bonus_results_count=0,
                    is_zero_result=True,
                    is_zero_bonus_seats=True,
                )
                an.record_event(event_type="open_proposal", visitor_day_hash_override=v_hash, event_date_override=today, created_at_override=f"{today}T08:02:00Z", proposal_id="p1")
                an.record_event(event_type="gmail_signin", visitor_day_hash_override=v_hash, event_date_override=today, created_at_override=f"{today}T08:03:00Z", user_id=reg_sess["user"]["id"], is_authenticated=True)
                an.record_event(event_type="outbound_booking_click", visitor_day_hash_override=v_hash, event_date_override=today, created_at_override=f"{today}T08:04:00Z", outbound_target="ELAL_BOOKING")

                # Owner accesses /admin/analytics & all 4 API endpoints
                owner = VacationPlannerTestClient(db_path=db_path)
                self._login_user(owner, owner_email)

                r_own_html = owner.get("/admin/analytics")
                self.assertEqual(r_own_html.status_code, 200)
                self.assertIn("no-store", r_own_html.headers.get("Cache-Control", ""))

                r_sum = owner.get("/api/v1/admin/analytics/summary?range=30d")
                self.assertEqual(r_sum.status_code, 200)
                s_data = r_sum.json()
                self.assertFalse(s_data["privacy_guarantees"]["raw_ip_stored"])
                self.assertEqual(s_data["kpis"]["total_searches"], 1)
                self.assertEqual(s_data["kpis"]["zero_bonus_searches"], 1)
                dests = [d["destination_iata"] for d in s_data["popular_destinations"]]
                self.assertIn("ROM", dests)
                self.assertIn("ATH", dests)

                r_fun = owner.get("/api/v1/admin/analytics/funnel?range=30d")
                self.assertEqual(r_fun.status_code, 200)
                f_data = r_fun.json()
                self.assertEqual([s["count"] for s in f_data["ordered_steps"]], [1, 1, 1, 1, 1])
                self.assertEqual(f_data["overall_conversion_pct"], 100.0)

                r_zr = owner.get("/api/v1/admin/analytics/zero-results?range=30d")
                self.assertEqual(r_zr.status_code, 200)
                self.assertGreaterEqual(r_zr.json()["count"], 2)

                # Formula injection neutralization in CSV export
                an.record_event(
                    event_type="search_executed",
                    visitor_day_hash_override="2" * 32,
                    event_date_override=today,
                    holiday_code="=CMD|'/C calc'!A0",
                    is_zero_result=True,
                    is_zero_bonus_seats=True,
                )
                r_csv = owner.get("/api/v1/admin/analytics/export.csv?range=30d&dataset=zero_results")
                self.assertEqual(r_csv.status_code, 200)
                self.assertTrue(r_csv.text.startswith("\ufeff"))
                self.assertIn("'=CMD", r_csv.text)

                # Deleting regular user account sets usage_events.user_id = NULL while preserving totals
                r_del = regular.delete(
                    "/api/v1/auth/account",
                    headers={"X-CSRF-Token": reg_sess["csrf_token"]},
                )
                self.assertEqual(r_del.status_code, 200)
                with owner.router.repository.connection() as conn:
                    orphans = conn.execute(
                        "SELECT COUNT(*) AS c FROM usage_events WHERE user_id = ?",
                        (reg_sess["user"]["id"],),
                    ).fetchone()["c"]
                    kept = conn.execute(
                        "SELECT COUNT(*) AS c FROM usage_events WHERE event_type = 'search_executed'"
                    ).fetchone()["c"]
                    self.assertEqual(orphans, 0)
                    self.assertEqual(kept, 2)

    def test_insights_routes_removed_and_return_404(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m1_insights_404.db"
            client = VacationPlannerTestClient(db_path=db_path)

            for path in (
                "/insights",
                "/insights/",
                "/api/v1/insights/overview",
                "/api/v1/insights/overview?horizon_months=12&region=ALL",
                "/api/v1/insights/route-signal?destination=FCO&month=2027-04",
            ):
                resp = client.get(path)
                self.assertEqual(resp.status_code, 404, f"Expected 404 for {path}, got {resp.status_code}")

    def test_reconcile_live_bonus_slices_succeeds_without_inventory_snapshots(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m1_reconcile.db"
            repo = SQLiteRepository(db_path=db_path, auto_seed=False)
            try:
                health = repo.get_health_status()
                self.assertEqual(health["tables_count"], 16)
                self.assertNotIn("bonus_inventory_snapshots", repo.list_tables())

                # Insert a live outbound bonus row and reconcile its Economy bucket
                with repo.connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO elal_bonus_availability (
                            id, origin_iata, destination_iata, direction, flight_number,
                            operating_carrier, flight_date, departure_time_local, arrival_time_local,
                            aircraft_type, economy_award_seats, economy_seats_is_two_plus, economy_rbd_code,
                            premium_award_seats, premium_seats_is_two_plus, premium_rbd_code,
                            business_award_seats, business_seats_is_two_plus, business_rbd_code,
                            award_zone, economy_points_per_pax, premium_points_per_pax,
                            business_points_per_pax, flycard_promo_active, taxes_usd_per_pax,
                            source_url, fetched_at, expires_at
                        ) VALUES (
                            'elal-live-fco-1', 'TLV', 'FCO', 'OUTBOUND', 'LY385',
                            'LY', '2027-04-18', '08:00', '11:30',
                            '738', 2, 1, 'E',
                            0, 0, 'P',
                            0, 0, 'I',
                            'EUROPE', 22500, 35000,
                            55000, 0, 85.0,
                            'https://www.elal.com#live', '2026-11-28T10:00:00Z', '2099-12-31T00:00:00Z'
                        )
                        """
                    )

                reconciled = repo.reconcile_live_bonus_slices(
                    [
                        {
                            "destinations": ["FCO"],
                            "start_date": "2027-04-01",
                            "end_date": "2027-04-30",
                            "cabins": ["E"],
                        }
                    ]
                )
                self.assertEqual(reconciled, 1)
                self.assertEqual(repo.get_health_status()["tables_count"], 16)
                with repo.connection() as conn:
                    remaining = conn.execute(
                        "SELECT COUNT(*) AS c FROM elal_bonus_availability WHERE id = 'elal-live-fco-1'"
                    ).fetchone()["c"]
                    self.assertEqual(remaining, 0)
            finally:
                repo.close()

    def test_legacy_18_table_db_upgrade_drops_snapshots_and_adds_10_columns_idempotently(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy_18_table.db"

            # Bootstrap a fresh DB, then downgrade it to simulate a pre-M1 18-table DB
            repo_init = SQLiteRepository(db_path=db_path, auto_seed=False)
            repo_init.close()

            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute("PRAGMA foreign_keys = OFF;")
                # Recreate removed bonus_inventory_snapshots table & indexes
                conn.execute(
                    """
                    CREATE TABLE bonus_inventory_snapshots (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        snapshot_date TEXT NOT NULL,
                        destination_iata TEXT NOT NULL,
                        travel_month TEXT NOT NULL,
                        holiday_code TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX idx_inventory_snap_month_dest ON bonus_inventory_snapshots(travel_month, destination_iata)"
                )
                conn.execute(
                    "CREATE INDEX idx_inventory_snap_date ON bonus_inventory_snapshots(snapshot_date, destination_iata)"
                )
                # Drop the 6 new columns from saved_proposals and 4 new columns from saved_alerts
                for col in (
                    "return_origin_iata",
                    "outbound_bonus_id",
                    "inbound_bonus_id",
                    "saved_min_points_per_bonus_ticket",
                    "saved_outbound_seats",
                    "saved_inbound_seats",
                ):
                    conn.execute(f"ALTER TABLE saved_proposals DROP COLUMN {col}")
                for col in (
                    "notify_email",
                    "last_seen_match_fingerprint",
                    "live_matches_count",
                    "last_matched_at",
                ):
                    conn.execute(f"ALTER TABLE saved_alerts DROP COLUMN {col}")
                conn.commit()
            finally:
                conn.close()

            # Upgrade via SQLiteRepository — must drop bonus_inventory_snapshots and add all 10 columns
            upgraded = SQLiteRepository(db_path=db_path, auto_seed=False)
            try:
                self.assertEqual(upgraded.get_health_status()["tables_count"], 16)
                self.assertNotIn("bonus_inventory_snapshots", upgraded.list_tables())
                self.assertNotIn("proposal_share_links", upgraded.list_tables())
                self.assertNotIn("idx_inventory_snap_month_dest", upgraded.list_indexes())
                self.assertNotIn("idx_inventory_snap_date", upgraded.list_indexes())

                with upgraded.connection() as c2:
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

                    sa_cols = {
                        str(r["name"])
                        for r in c2.execute("PRAGMA table_info(saved_alerts)").fetchall()
                    }
                    for col in (
                        "notify_email",
                        "last_seen_match_fingerprint",
                        "live_matches_count",
                        "last_matched_at",
                    ):
                        self.assertIn(col, sa_cols)

                    # Verify CHECK (notify_email IN (0, 1)) is enforced on upgraded table
                    c2.execute(
                        "INSERT INTO users (id, google_sub, email, display_name, notification_email) VALUES ('u1', 'sub1', 'u1@example.com', 'U1', 'u1@example.com')"
                    )
                    with self.assertRaises(sqlite3.IntegrityError):
                        c2.execute(
                            """
                            INSERT INTO saved_alerts (
                                id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                                date_selection_mode, window_start_date, window_end_date,
                                unsubscribe_token_sha256, notify_email
                            ) VALUES (
                                'a-bad', 'u1', '["FCO"]', '["FCO"]',
                                'SPECIFIC_DATES', '2027-04-01', '2027-04-20',
                                ?, 2
                            )
                            """,
                            ("a" * 64,),
                        )

                # Re-running init_schema() must be completely idempotent
                upgraded.init_schema()
                self.assertEqual(upgraded.get_health_status()["tables_count"], 16)
            finally:
                upgraded.close()

    def test_frontend_static_assets_smoke_and_zero_insights_strings(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m1_assets.db"
            client = VacationPlannerTestClient(db_path=db_path)

            r_html = client.get("/")
            self.assertEqual(r_html.status_code, 200)
            self.assertNotIn("insights", r_html.text.lower())

            r_js = client.get("/src/m6_features.js")
            self.assertEqual(r_js.status_code, 200)
            self.assertIn("renderAdminAnalyticsView", r_js.text)
            self.assertIn("atc-error-card", r_js.text)
            self.assertNotIn("insights", r_js.text.lower())

            r_css = client.get("/src/styles/m6_features.css")
            self.assertEqual(r_css.status_code, 200)
            self.assertIn(".admin-analytics-shell", r_css.text)
            self.assertIn(".atc-error-card", r_css.text)
            self.assertNotIn("insights", r_css.text.lower())

            r_sw = client.get("/sw.js")
            self.assertEqual(r_sw.status_code, 200)
            self.assertIn("family-vacation-planner-v5", r_sw.text)
            self.assertIn("/admin/", r_sw.text)


if __name__ == "__main__":
    unittest.main()

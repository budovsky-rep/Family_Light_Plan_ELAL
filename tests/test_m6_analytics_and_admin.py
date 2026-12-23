"""M6a & M6b Tests: First-Party Server-Side Analytics, Privacy Hygiene & Owner-Only Admin Dashboard."""

from __future__ import annotations

import csv
from datetime import UTC, date, datetime, timedelta
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from backend.app.analytics_service import _parse_host_only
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


_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


def _same_origin_beacon_headers(
    host: str = "bonusflights.co.il",
    *,
    scheme: str = "https",
    user_agent: str = _BROWSER_UA,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    hdrs = {
        "Host": host,
        "Origin": f"{scheme}://{host}",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": user_agent,
        "Accept-Language": "he-IL,he;q=0.9",
    }
    if extra:
        hdrs.update(extra)
    return hdrs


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

            # 1. R1: Raw GET / and GET /index.html MUST NOT record any page_visit server-side
            for raw_path in ("/", "/index.html"):
                r_home = client.get(
                    raw_path,
                    headers={
                        "User-Agent": _BROWSER_UA,
                        "Accept-Language": "he-IL,he;q=0.9",
                        "X-Forwarded-For": "203.0.113.42, 10.0.0.1",
                    },
                    remote_addr="127.0.0.1",
                )
                self.assertEqual(r_home.status_code, 200)

            with client.router.repository.connection() as conn:
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"],
                    0,
                )

            # 2. Human page_visit via verified client beacon extracts X-Forwarded-For in memory only
            r_pv = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "page_visit", "metadata": {"path": "/", "source": "client_js"}},
                headers=_same_origin_beacon_headers(
                    extra={"X-Forwarded-For": "203.0.113.42, 10.0.0.1"}
                ),
                remote_addr="127.0.0.1",
            )
            self.assertEqual(r_pv.status_code, 204)

            # 3. Bot UA on beacon is silently filtered (204, zero DB writes)
            r_bot = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "page_visit", "metadata": {"path": "/", "source": "client_js"}},
                headers=_same_origin_beacon_headers(
                    user_agent="Googlebot/2.1 (+http://www.google.com/bot.html)"
                ),
                remote_addr="127.0.0.1",
            )
            self.assertEqual(r_bot.status_code, 204)

            # 4. Direct non-loopback connection ignores spoofed X-Forwarded-For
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
            valid_hdrs = _same_origin_beacon_headers()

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
                headers=valid_hdrs,
            )
            self.assertEqual(r1.status_code, 204)
            self.assertIn("no-store", r1.headers.get("Cache-Control", ""))

            # R1: page_visit accepted for both client_js and sw_cache with valid browser headers
            r_pv_js = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "page_visit", "metadata": {"source": "client_js", "path": "/"}},
                headers=valid_hdrs,
            )
            self.assertEqual(r_pv_js.status_code, 204)
            r_pv_sw = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "page_visit", "metadata": {"source": "sw_cache"}},
                headers=valid_hdrs,
            )
            self.assertEqual(r_pv_sw.status_code, 204)

            # Missing Sec-Fetch-Site or missing Origin/Referer rejected with 403
            r_pv_no_hdrs = client.post("/api/v1/analytics/events", json={"event_type": "page_visit"})
            self.assertEqual(r_pv_no_hdrs.status_code, 403)

            # Server-only events rejected with 400 (validated before 403 header checks)
            for srv_ev in ("search_executed", "gmail_signin", "proposal_saved", "alert_created"):
                r_bad = client.post("/api/v1/analytics/events", json={"event_type": srv_ev})
                self.assertEqual(r_bad.status_code, 400, f"{srv_ev} must be rejected")

            # PII keys rejected with 400
            r_pii = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "open_proposal", "metadata": {"email": "leak@gmail.com"}},
            )
            self.assertEqual(r_pii.status_code, 400)

            # Cross-origin rejected with 403
            r_xorig = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "open_proposal"},
                headers={
                    "Host": "bonusflights.co.il",
                    "Origin": "https://evil.example",
                    "Sec-Fetch-Site": "same-origin",
                    "User-Agent": _BROWSER_UA,
                },
            )
            self.assertEqual(r_xorig.status_code, 403)

            # Removed insights_viewed beacon rejected on same-origin with 400
            r_ins_beacon = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "insights_viewed"},
                headers=valid_hdrs,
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
                b_hdrs = {"User-Agent": _BROWSER_UA}
                an.record_event(event_type="page_visit", request_headers=b_hdrs, visitor_day_hash_override=v_hash, event_date_override=today, created_at_override=f"{today}T08:00:00Z")
                an.record_event(
                    event_type="search_executed",
                    request_headers=b_hdrs,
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
                an.record_event(event_type="open_proposal", request_headers=b_hdrs, visitor_day_hash_override=v_hash, event_date_override=today, created_at_override=f"{today}T08:02:00Z", proposal_id="p1")
                an.record_event(event_type="gmail_signin", request_headers=b_hdrs, visitor_day_hash_override=v_hash, event_date_override=today, created_at_override=f"{today}T08:03:00Z", user_id=reg_sess["user"]["id"], is_authenticated=True)
                an.record_event(event_type="outbound_booking_click", request_headers=b_hdrs, visitor_day_hash_override=v_hash, event_date_override=today, created_at_override=f"{today}T08:04:00Z", outbound_target="ELAL_BOOKING")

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
                    request_headers=b_hdrs,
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
                self.assertEqual(health["tables_count"], 24)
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
                self.assertEqual(repo.get_health_status()["tables_count"], 24)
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
                self.assertEqual(upgraded.get_health_status()["tables_count"], 24)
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
                self.assertEqual(upgraded.get_health_status()["tables_count"], 24)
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
            self.assertRegex(r_sw.text, r"family-vacation-planner-v\d+")
            self.assertIn("/admin/", r_sw.text)

    # ------------------------------------------------------------------
    # R1–R5 Comprehensive Automated Acceptance Tests
    # ------------------------------------------------------------------
    def test_r1_beacon_browser_header_verification_and_referer_support(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "r1_headers.db"
            client = VacationPlannerTestClient(db_path=db_path)

            # Valid via Origin + Sec-Fetch-Site: same-origin
            r_ok_origin = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "page_visit", "metadata": {"path": "/", "source": "client_js"}},
                headers=_same_origin_beacon_headers(),
            )
            self.assertEqual(r_ok_origin.status_code, 204)

            # Valid via Referer only (without Origin) + Sec-Fetch-Site: same-origin
            r_ok_ref = client.post(
                "/api/v1/analytics/events",
                json={"event_type": "open_proposal", "proposal_id": "p-ref"},
                headers={
                    "Host": "bonusflights.co.il",
                    "Referer": "https://bonusflights.co.il/?view=search",
                    "Sec-Fetch-Site": "same-origin",
                    "User-Agent": _BROWSER_UA,
                },
            )
            self.assertEqual(r_ok_ref.status_code, 204)

            # Invalid header combinations -> 403
            bad_header_cases = [
                ("missing_sec_fetch", {"Host": "bonusflights.co.il", "Origin": "https://bonusflights.co.il", "User-Agent": _BROWSER_UA}),
                ("cross_site_sec_fetch", {"Host": "bonusflights.co.il", "Origin": "https://bonusflights.co.il", "Sec-Fetch-Site": "cross-site", "User-Agent": _BROWSER_UA}),
                ("none_sec_fetch", {"Host": "bonusflights.co.il", "Origin": "https://bonusflights.co.il", "Sec-Fetch-Site": "none", "User-Agent": _BROWSER_UA}),
                ("missing_origin_and_referer", {"Host": "bonusflights.co.il", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
                ("null_origin", {"Host": "bonusflights.co.il", "Origin": "null", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
                ("mismatched_origin", {"Host": "bonusflights.co.il", "Origin": "https://attacker.test", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
                ("mismatched_referer_with_valid_origin", {"Host": "bonusflights.co.il", "Origin": "https://bonusflights.co.il", "Referer": "https://attacker.test/phish", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
                ("malformed_origin_scheme", {"Host": "bonusflights.co.il", "Origin": "javascript:alert(1)", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
            ]
            for label, hdrs in bad_header_cases:
                resp = client.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "metadata": {"source": "client_js"}},
                    headers=hdrs,
                )
                self.assertEqual(resp.status_code, 403, f"Case {label} expected 403, got {resp.status_code}")

            with client.router.repository.connection() as conn:
                cnt = conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"]
                self.assertEqual(cnt, 2)

    def test_r2_hardened_bot_short_ua_head_prefetch_and_all_23_tokens(self) -> None:
        required_new_tokens = (
            "go-http-client",
            "wget",
            "httpx",
            "aiohttp",
            "axios",
            "zgrab",
            "censys",
            "shodan",
            "nuclei",
            "nmap",
            "whatsapp",
            "telegram",
            "facebookexternalhit",
            "applebot",
            "gptbot",
            "claudebot",
            "bytespider",
            "semrush",
            "ahrefs",
            "lighthouse",
            "playwright",
            "puppeteer",
            "selenium",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "r2_bots.db"
            client = VacationPlannerTestClient(db_path=db_path)
            an = client.router.analytics_service

            # 1. Empty / short (<12 chars) User-Agent rejected by default across ALL event types
            for ev_type in ("page_visit", "search_executed", "open_proposal", "proposal_saved", "alert_created"):
                self.assertIsNone(an.record_event(event_type=ev_type, request_headers={}))
                self.assertIsNone(an.record_event(event_type=ev_type, request_headers={"User-Agent": "   "}))
                self.assertIsNone(an.record_event(event_type=ev_type, request_headers={"User-Agent": "Mozilla/5.0"}))  # 11 chars

            # 2. HEAD method rejected even with valid browser UA
            self.assertIsNone(
                an.record_event(
                    event_type="page_visit",
                    request_headers={"User-Agent": _BROWSER_UA},
                    http_method="HEAD",
                )
            )

            # 3. Prefetch / prerender / preview headers rejected even with valid browser UA
            prefetch_cases = [
                {"User-Agent": _BROWSER_UA, "Sec-Purpose": "prefetch"},
                {"User-Agent": _BROWSER_UA, "Sec-Purpose": "prefetch;anonymous-client-ip"},
                {"User-Agent": _BROWSER_UA, "Sec-Purpose": "prerender"},
                {"User-Agent": _BROWSER_UA, "Purpose": "preview"},
                {"User-Agent": _BROWSER_UA, "Purpose": "prefetch"},
                {"User-Agent": _BROWSER_UA, "X-Purpose": "preview"},
            ]
            for hdrs in prefetch_cases:
                self.assertIsNone(
                    an.record_event(event_type="search_executed", request_headers=hdrs),
                    f"Expected prefetch/preview drop for {hdrs}",
                )

            # 4. ALL 23 required bot/scanner/preview/automation tokens rejected in record_event AND beacon
            for tok in required_new_tokens:
                bot_ua = f"Mozilla/5.0 (compatible; {tok}/1.0; +https://example.test)"
                self.assertTrue(an.is_bot_user_agent(bot_ua), f"Token {tok!r} must be flagged as bot")
                self.assertIsNone(
                    an.record_event(event_type="search_executed", request_headers={"User-Agent": bot_ua}),
                    f"record_event must drop {tok!r}",
                )
                r_b = client.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "open_proposal", "proposal_id": f"bot-{tok}"},
                    headers=_same_origin_beacon_headers(user_agent=bot_ua),
                )
                self.assertEqual(r_b.status_code, 204)

            with client.router.repository.connection() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"], 0)

            # 5. Real browser UA (>=12 chars, no bot token) IS recorded
            row_id = an.record_event(
                event_type="search_executed",
                request_headers={"User-Agent": _BROWSER_UA},
                http_method="POST",
            )
            self.assertIsNotNone(row_id)

    def test_r3_admin_exclusion_toggle_ignore_device_and_engaged_users_kpi(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "r3_admin_engaged.db"
            owner_email = "owner.analytics@gmail.com"
            user_email = "real.family@gmail.com"

            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}):
                owner = VacationPlannerTestClient(db_path=db_path)
                owner_sess = self._login_user(owner, owner_email)
                regular = VacationPlannerTestClient(db_path=db_path)
                reg_sess = self._login_user(regular, user_email)
                guest = VacationPlannerTestClient(db_path=db_path)

                an = owner.router.analytics_service
                today = an.parse_date_range({"range": "1d"})[0]
                b_hdrs = {"User-Agent": _BROWSER_UA}

                # Clear any gmail_signin events from test-login before seeding clean scenario
                with owner.router.repository.connection() as conn:
                    conn.execute("DELETE FROM usage_events")

                # Admin events (MUST be excluded by default, included with exclude_admin=0)
                an.record_event(
                    event_type="page_visit",
                    request_headers=b_hdrs,
                    user_id=owner_sess["user"]["id"],
                    is_authenticated=True,
                    visitor_day_hash_override="a" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T09:00:00Z",
                )
                an.record_event(
                    event_type="search_executed",
                    request_headers=b_hdrs,
                    user_id=owner_sess["user"]["id"],
                    is_authenticated=True,
                    visitor_day_hash_override="a" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T09:01:00Z",
                    destinations_list=["TYO"],
                    is_zero_result=True,
                    is_zero_bonus_seats=True,
                )

                # Visitor 1 (anonymous guest): passive page_visit ONLY -> organic, NOT engaged
                an.record_event(
                    event_type="page_visit",
                    request_headers=b_hdrs,
                    user_id=None,
                    is_authenticated=False,
                    visitor_day_hash_override="1" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T10:00:00Z",
                )

                # Visitor 2 (anonymous guest): page_visit + autoload search -> organic, NOT engaged
                an.record_event(
                    event_type="page_visit",
                    request_headers=b_hdrs,
                    user_id=None,
                    is_authenticated=False,
                    visitor_day_hash_override="2" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T10:05:00Z",
                )
                an.record_event(
                    event_type="search_executed",
                    request_headers=b_hdrs,
                    user_id=None,
                    is_authenticated=False,
                    visitor_day_hash_override="2" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T10:05:05Z",
                    metadata={"trigger": "autoload"},
                )

                # Visitor 3 (regular user): page_visit + manual search + open_proposal -> counted ONCE as engaged
                an.record_event(
                    event_type="page_visit",
                    request_headers=b_hdrs,
                    user_id=reg_sess["user"]["id"],
                    is_authenticated=True,
                    visitor_day_hash_override="3" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T10:10:00Z",
                )
                an.record_event(
                    event_type="search_executed",
                    request_headers=b_hdrs,
                    user_id=reg_sess["user"]["id"],
                    is_authenticated=True,
                    visitor_day_hash_override="3" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T10:11:00Z",
                    destinations_list=["ROM"],
                    is_zero_result=True,
                    is_zero_bonus_seats=True,
                )
                an.record_event(
                    event_type="open_proposal",
                    request_headers=b_hdrs,
                    user_id=reg_sess["user"]["id"],
                    is_authenticated=True,
                    visitor_day_hash_override="3" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T10:12:00Z",
                    proposal_id="prop-3",
                )

                # Visitor 4 (regular user): proposal_saved -> engaged
                an.record_event(
                    event_type="proposal_saved",
                    request_headers=b_hdrs,
                    user_id=reg_sess["user"]["id"],
                    is_authenticated=True,
                    visitor_day_hash_override="4" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T10:15:00Z",
                )

                # Visitor 5 (regular user): alert_created -> engaged
                an.record_event(
                    event_type="alert_created",
                    request_headers=b_hdrs,
                    user_id=reg_sess["user"]["id"],
                    is_authenticated=True,
                    visitor_day_hash_override="5" * 32,
                    event_date_override=today,
                    created_at_override=f"{today}T10:20:00Z",
                )

                # Default summary excludes admin, preserves anonymous guests, separates organic vs engaged
                r_def = owner.get("/api/v1/admin/analytics/summary?range=30d")
                self.assertEqual(r_def.status_code, 200)
                s_def = r_def.json()
                self.assertTrue(s_def["filters"]["exclude_admin"])
                self.assertEqual(s_def["kpis"]["organic_visits"], 3)
                self.assertEqual(s_def["kpis"]["unique_organic_visitors"], 3)
                self.assertEqual(s_def["kpis"]["engaged_users"], 3)  # Visitors 3, 4, 5 (NOT 1 or 2)
                self.assertEqual(s_def["kpis"]["engaged_rate_pct"], 100.0)
                self.assertEqual(s_def["kpis"]["total_searches"], 1)  # Visitor 3 manual ONLY (excludes Visitor 2 autoload & admin)
                dests_def = [d["destination_iata"] for d in s_def["popular_destinations"]]
                self.assertIn("ROM", dests_def)
                self.assertNotIn("TYO", dests_def)

                # Funnel, zero-results, and CSV also exclude admin by default (and Step 2 excludes autoload)
                r_fun_def = owner.get("/api/v1/admin/analytics/funnel?range=30d")
                self.assertEqual(r_fun_def.status_code, 200)
                self.assertTrue(r_fun_def.json()["filters"]["exclude_admin"])
                self.assertEqual(r_fun_def.json()["ordered_steps"][0]["count"], 3)
                self.assertEqual(r_fun_def.json()["ordered_steps"][1]["count"], 1)  # Only Visitor 3 manual search

                r_zr_def = owner.get("/api/v1/admin/analytics/zero-results?range=30d")
                self.assertEqual(r_zr_def.status_code, 200)
                self.assertTrue(r_zr_def.json()["filters"]["exclude_admin"])
                self.assertNotIn("TYO", [i["destination_iata"] for i in r_zr_def.json()["items"]])

                r_csv_def = owner.get("/api/v1/admin/analytics/export.csv?range=30d&dataset=zero_results")
                self.assertEqual(r_csv_def.status_code, 200)
                self.assertNotIn("TYO", r_csv_def.text)

                # Toggle exclude_admin=0 includes admin traffic back across endpoints
                r_inc = owner.get("/api/v1/admin/analytics/summary?range=30d&exclude_admin=0")
                self.assertEqual(r_inc.status_code, 200)
                s_inc = r_inc.json()
                self.assertFalse(s_inc["filters"]["exclude_admin"])
                self.assertEqual(s_inc["kpis"]["organic_visits"], 4)
                self.assertEqual(s_inc["kpis"]["engaged_users"], 4)
                self.assertEqual(s_inc["kpis"]["total_searches"], 2)  # Visitor 3 manual + admin manual (excludes autoload)
                self.assertIn("TYO", [d["destination_iata"] for d in s_inc["popular_destinations"]])

                # Alias exclude_admins=0 also works; invalid value -> 422
                r_alias = owner.get("/api/v1/admin/analytics/summary?range=30d&exclude_admins=0")
                self.assertEqual(r_alias.status_code, 200)
                self.assertFalse(r_alias.json()["filters"]["exclude_admin"])
                self.assertEqual(
                    owner.get("/api/v1/admin/analytics/summary?range=30d&exclude_admin=maybe").status_code,
                    422,
                )

                # X-Analytics-Ignore: 1 blocks BOTH anonymous beacons and server-side search_executed
                with owner.router.repository.connection() as conn:
                    before_cnt = conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"]

                r_ign_b = guest.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "metadata": {"source": "client_js"}},
                    headers=_same_origin_beacon_headers(extra={"X-Analytics-Ignore": "1"}),
                )
                self.assertEqual(r_ign_b.status_code, 204)

                r_ign_s = guest.post(
                    "/api/v1/vacations/search",
                    json={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "specific_departure_date": "2027-06-01",
                        "specific_return_date": "2027-06-08",
                        "destination_iatas": ["ROM"],
                    },
                    headers={"User-Agent": _BROWSER_UA, "X-Analytics-Ignore": "1"},
                )
                self.assertEqual(r_ign_s.status_code, 200, r_ign_s.text)

                with owner.router.repository.connection() as conn:
                    after_cnt = conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"]
                self.assertEqual(before_cnt, after_cnt)

                # X-Search-Trigger: autoload tags search_executed so it does NOT inflate engaged_users or total_searches
                r_auto_s = guest.post(
                    "/api/v1/vacations/search",
                    json={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "specific_departure_date": "2027-06-01",
                        "specific_return_date": "2027-06-08",
                        "destination_iatas": ["ROM"],
                    },
                    headers={"User-Agent": _BROWSER_UA, "X-Search-Trigger": "autoload"},
                )
                self.assertEqual(r_auto_s.status_code, 200)
                s_after_auto = owner.get("/api/v1/admin/analytics/summary?range=30d").json()
                self.assertEqual(s_after_auto["kpis"]["engaged_users"], 3)
                self.assertEqual(s_after_auto["kpis"]["total_searches"], 1)

    def test_r4_permanent_reset_before_and_all_with_admin_csrf_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "r4_reset.db"
            owner_email = "owner.reset@gmail.com"
            other_email = "user.reset@gmail.com"

            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email}):
                guest = VacationPlannerTestClient(db_path=db_path)
                regular = VacationPlannerTestClient(db_path=db_path)
                reg_sess = self._login_user(regular, other_email)
                owner = VacationPlannerTestClient(db_path=db_path)
                own_sess = self._login_user(owner, owner_email)

                an = owner.router.analytics_service
                b_hdrs = {"User-Agent": _BROWSER_UA}
                with owner.router.repository.connection() as conn:
                    conn.execute("DELETE FROM usage_events")

                # Seed 4 events across timestamps (both ISO-Z and SQLite space format)
                an.record_event(
                    event_type="page_visit",
                    request_headers=b_hdrs,
                    event_date_override="2026-11-19",
                    created_at_override="2026-11-19T10:00:00Z",
                )
                an.record_event(
                    event_type="search_executed",
                    request_headers=b_hdrs,
                    event_date_override="2026-11-20",
                    created_at_override="2026-11-20 11:59:59",
                )
                an.record_event(
                    event_type="open_proposal",
                    request_headers=b_hdrs,
                    event_date_override="2026-11-20",
                    created_at_override="2026-11-20T12:00:00Z",
                )
                an.record_event(
                    event_type="page_visit",
                    request_headers=b_hdrs,
                    event_date_override="2026-11-21",
                    created_at_override="2026-11-21T08:00:00Z",
                )

                # Authorization & CSRF rejections (ZERO rows deleted)
                self.assertEqual(
                    guest.post("/api/v1/admin/analytics/reset", json={"mode": "all"}).status_code,
                    401,
                )
                self.assertEqual(
                    regular.post(
                        "/api/v1/admin/analytics/reset",
                        json={"mode": "all"},
                        headers={"X-CSRF-Token": reg_sess["csrf_token"]},
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    owner.post("/api/v1/admin/analytics/reset", json={"mode": "all"}).status_code,
                    403,
                )
                self.assertEqual(
                    owner.post(
                        "/api/v1/admin/analytics/reset",
                        json={"mode": "all"},
                        headers={"X-CSRF-Token": "wrong-csrf-token"},
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    owner.post(
                        "/api/v1/admin/analytics/reset",
                        json={"mode": "all"},
                        headers={
                            "X-CSRF-Token": own_sess["csrf_token"],
                            "Host": "bonusflights.co.il",
                            "Origin": "https://evil.example",
                        },
                    ).status_code,
                    403,
                )

                # Invalid payloads -> 422
                csrf_hdr = {"X-CSRF-Token": own_sess["csrf_token"]}
                for bad_payload in (
                    {"mode": "invalid"},
                    {"mode": "before"},
                    {"mode": "before", "before": "not-a-timestamp"},
                ):
                    r_422 = owner.post("/api/v1/admin/analytics/reset", json=bad_payload, headers=csrf_hdr)
                    self.assertEqual(r_422.status_code, 422, f"Expected 422 for {bad_payload}")

                # Confirm all 4 events still exist
                with owner.router.repository.connection() as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"], 4)

                # Mode "before": permanently deletes only rows strictly older than 2026-11-20T12:00:00Z
                r_before = owner.post(
                    "/api/v1/admin/analytics/reset",
                    json={"mode": "before", "before": "2026-11-20T12:00:00Z"},
                    headers=csrf_hdr,
                )
                self.assertEqual(r_before.status_code, 200, r_before.text)
                b_data = r_before.json()
                self.assertEqual(b_data["status"], "ok")
                self.assertEqual(b_data["mode"], "before")
                self.assertEqual(b_data["before"], "2026-11-20T12:00:00Z")
                self.assertEqual(b_data["deleted_count"], 2)
                self.assertEqual(b_data["remaining_count"], 2)

                with owner.router.repository.connection() as conn:
                    rem_rows = conn.execute(
                        "SELECT created_at FROM usage_events ORDER BY created_at ASC"
                    ).fetchall()
                    self.assertEqual(
                        [r["created_at"] for r in rem_rows],
                        ["2026-11-20T12:00:00Z", "2026-11-21T08:00:00Z"],
                    )

                # Mode "all": permanently deletes all remaining events
                r_all = owner.post(
                    "/api/v1/admin/analytics/reset",
                    json={"mode": "all"},
                    headers=csrf_hdr,
                )
                self.assertEqual(r_all.status_code, 200, r_all.text)
                a_data = r_all.json()
                self.assertEqual(a_data["status"], "ok")
                self.assertEqual(a_data["mode"], "all")
                self.assertIsNone(a_data["before"])
                self.assertEqual(a_data["deleted_count"], 2)
                self.assertEqual(a_data["remaining_count"], 0)

                with owner.router.repository.connection() as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"], 0)

    def test_r1_r3_r4_r5_frontend_client_gates_and_admin_ui_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "r1_r5_ui.db"
            client = VacationPlannerTestClient(db_path=db_path)

            m6_js = client.get("/src/m6_features.js").text
            app_js = client.get("/src/app.js").text

            # R1: Client-side organic page_visit gates & zero tracking cookies
            for token in (
                "fvp_page_visit_sent_v1",
                "navigator.webdriver",
                "document.visibilityState",
                "window.innerWidth",
                "visibilitychange",
                "scheduleOrganicPageVisit",
                "triggerPageVisitCheck",
                "isTrusted",
                "pointerdown",
                "touchstart",
            ):
                self.assertIn(token, m6_js, f"Missing R1 client gate token {token!r} in m6_features.js")
            self.assertNotIn("document.cookie", m6_js, "m6_features.js must create ZERO tracking cookies")

            # R3: Admin exclusion toggle, Ignore My Device (localStorage), Engaged Users KPI, Autoload header
            for token in (
                "fvp_ignore_analytics_v1",
                "atc-toggle-exclude-admins",
                "atc-toggle-ignore-device",
                "atc-ignore-device-status",
                "atc-kpi-organic-visits",
                "atc-kpi-engaged-users",
                "ביקורים אורגניים",
                "משתמשים מעורבים",
                "התעלם מהמכשיר שלי",
                "exclude_admin=",
            ):
                self.assertIn(token, m6_js, f"Missing R3 UI/logic token {token!r} in m6_features.js")

            for token in ("fvp_ignore_analytics_v1", "X-Analytics-Ignore", "X-Search-Trigger", "autoload"):
                self.assertIn(token, app_js, f"Missing R3 token {token!r} in app.js")

            # R4: Reset panel + clear in-dashboard alertdialog confirmation (NO window.confirm)
            for token in (
                "atc-btn-open-reset",
                "atc-reset-panel",
                "atc-reset-cutoff",
                "atc-reset-request-btn",
                "atc-reset-confirm-bar",
                'role="alertdialog"',
                "atc-reset-confirm-btn",
                "atc-reset-cancel-btn",
                "/api/v1/admin/analytics/reset",
                "כן, מחק לצמיתות",
                "adminRenderSeq",
            ):
                self.assertIn(token, m6_js, f"Missing R4 reset UI token {token!r} in m6_features.js")
            self.assertNotIn("window.confirm(", m6_js)
            self.assertNotIn("formatTimestampLocal(cutoffUtcPreview) : esc(", m6_js)

    def test_r1_userinfo_bypass_and_xfh_public_base_url_trust_boundary(self) -> None:
        # 1. Direct unit checks on _parse_host_only
        self.assertEqual(_parse_host_only("https://bonusflights.co.il:443@evil.com"), "")
        self.assertEqual(_parse_host_only("https://localhost:443@evil.com/path"), "")
        self.assertEqual(_parse_host_only("localhost:443@evil.com"), "")
        self.assertEqual(_parse_host_only("https://evil.com:443"), "evil.com")
        self.assertEqual(_parse_host_only("bonusflights.co.il:443"), "bonusflights.co.il")
        self.assertEqual(_parse_host_only("[::1]:8000"), "::1")
        self.assertEqual(_parse_host_only("http://[::1]:8000/test"), "::1")
        self.assertEqual(_parse_host_only("https://[::1"), "")

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "r1_host_trust.db"
            client = VacationPlannerTestClient(db_path=db_path)

            payloads = (
                {"event_type": "page_visit", "metadata": {"source": "client_js", "path": "/"}},
                {"event_type": "open_proposal", "proposal_id": "prop-sec-1"},
            )

            # 2. Userinfo bypass via Origin and Referer MUST return 403 for both event types
            with _EnvCtx({"PUBLIC_BASE_URL": None}):
                for payload in payloads:
                    r_orig_ui = client.post(
                        "/api/v1/analytics/events",
                        json=payload,
                        headers={
                            "Host": "localhost:8000",
                            "Origin": "https://localhost:443@evil.com",
                            "Sec-Fetch-Site": "same-origin",
                            "User-Agent": _BROWSER_UA,
                        },
                        remote_addr="198.51.100.11",
                    )
                    self.assertEqual(r_orig_ui.status_code, 403)

                    r_ref_ui = client.post(
                        "/api/v1/analytics/events",
                        json=payload,
                        headers={
                            "Host": "bonusflights.co.il",
                            "Referer": "https://bonusflights.co.il:443@evil.com/path",
                            "Sec-Fetch-Site": "same-origin",
                            "User-Agent": _BROWSER_UA,
                        },
                        remote_addr="198.51.100.11",
                    )
                    self.assertEqual(r_ref_ui.status_code, 403)

                    # 3a. Non-loopback X-Forwarded-Host spoof without PUBLIC_BASE_URL -> 403
                    r_xfh_pub = client.post(
                        "/api/v1/analytics/events",
                        json=payload,
                        headers={
                            "Host": "bonusflights.co.il",
                            "X-Forwarded-Host": "evil.com",
                            "Origin": "https://evil.com",
                            "Sec-Fetch-Site": "same-origin",
                            "User-Agent": _BROWSER_UA,
                        },
                        remote_addr="203.0.113.42",
                    )
                    self.assertEqual(r_xfh_pub.status_code, 403)

            # 3b & 4. With PUBLIC_BASE_URL configured, spoofed X-Forwarded-Host -> 403 from BOTH public IP and loopback
            with _EnvCtx({"PUBLIC_BASE_URL": "https://bonusflights.co.il"}):
                for payload in payloads:
                    for r_addr in ("203.0.113.42", "127.0.0.1"):
                        r_pub_override = client.post(
                            "/api/v1/analytics/events",
                            json=payload,
                            headers={
                                "Host": "bonusflights.co.il",
                                "X-Forwarded-Host": "evil.com",
                                "Origin": "https://evil.com",
                                "Sec-Fetch-Site": "same-origin",
                                "User-Agent": _BROWSER_UA,
                            },
                            remote_addr=r_addr,
                        )
                        self.assertEqual(
                            r_pub_override.status_code,
                            403,
                            f"PUBLIC_BASE_URL override from {r_addr} must return 403",
                        )

            # Confirm ZERO rows written by any of the rejected attack requests
            with client.router.repository.connection() as conn:
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"],
                    0,
                )

            # 5. Legitimate reverse-proxy X-Forwarded-Host from loopback succeeds (204) both without and with PUBLIC_BASE_URL
            for idx, pub_val in enumerate((None, "https://bonusflights.co.il")):
                with _EnvCtx({"PUBLIC_BASE_URL": pub_val}):
                    r_legit = client.post(
                        "/api/v1/analytics/events",
                        json={"event_type": "page_visit", "metadata": {"source": "client_js", "path": "/"}},
                        headers={
                            "Host": "127.0.0.1:8000",
                            "X-Forwarded-Host": "bonusflights.co.il",
                            "X-Forwarded-For": f"203.0.113.{10 + idx}",
                            "Origin": "https://bonusflights.co.il",
                            "Sec-Fetch-Site": "same-origin",
                            "User-Agent": _BROWSER_UA,
                        },
                        remote_addr="127.0.0.1",
                    )
                    self.assertEqual(r_legit.status_code, 204, f"Expected 204 for PUBLIC_BASE_URL={pub_val!r}")

            with client.router.repository.connection() as conn:
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"],
                    2,
                )

    def test_guest_funnel_counts_open_proposal_and_elal_booking_without_gmail_signin(self) -> None:
        """Guests who visit -> search -> open proposal -> click EL AL (without Gmail sign-in) must count in step 5."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "guest_funnel.db"
            owner_email = "owner.guestfunnel@gmail.com"
            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email}):
                guest = VacationPlannerTestClient(db_path=db_path)
                an = guest.router.analytics_service
                today = datetime.now(UTC).date().isoformat()
                v_hash = "9" * 32
                b_hdrs = {"User-Agent": _BROWSER_UA}

                an.record_event(
                    event_type="page_visit",
                    request_headers=b_hdrs,
                    visitor_day_hash_override=v_hash,
                    event_date_override=today,
                    created_at_override=f"{today}T09:00:00Z",
                    viewport_bucket="mobile",
                )
                an.record_event(
                    event_type="search_executed",
                    request_headers=b_hdrs,
                    visitor_day_hash_override=v_hash,
                    event_date_override=today,
                    created_at_override=f"{today}T09:01:00Z",
                    holiday_code="SUKKOT",
                    viewport_bucket="mobile",
                )
                an.record_event(
                    event_type="open_proposal",
                    request_headers=b_hdrs,
                    visitor_day_hash_override=v_hash,
                    event_date_override=today,
                    created_at_override=f"{today}T09:02:00Z",
                    proposal_id="prop-sukkot-1",
                    viewport_bucket="mobile",
                )
                an.record_event(
                    event_type="outbound_booking_click",
                    request_headers=b_hdrs,
                    visitor_day_hash_override=v_hash,
                    event_date_override=today,
                    created_at_override=f"{today}T09:03:00Z",
                    proposal_id="prop-sukkot-1",
                    outbound_target="ELAL_BOOKING",
                    viewport_bucket="mobile",
                )

                owner = VacationPlannerTestClient(db_path=db_path)
                self._login_user(owner, owner_email)
                r_fun = owner.get("/api/v1/admin/analytics/funnel?range=30d")
                self.assertEqual(r_fun.status_code, 200)
                f_data = r_fun.json()
                self.assertEqual([s["count"] for s in f_data["ordered_steps"]], [1, 1, 1, 0, 1])
                self.assertEqual([s["raw_count"] for s in f_data["ordered_steps"]], [1, 1, 1, 0, 1])
                self.assertEqual(f_data["ordered_steps"][4]["step_conversion_pct"], 100.0)
                self.assertEqual(f_data["ordered_steps"][4]["drop_off_pct"], 0.0)
                self.assertEqual(f_data["overall_conversion_pct"], 100.0)

                # Verify frontend triggers open_proposal on booking modal & share modal,
                # outbound_booking_click on modal CTA links, and fetch keepalive primary transport.
                app_js = guest.get("/src/app.js").text
                m6_js = guest.get("/src/m6_features.js").text
                self.assertIn("onOpenProposal(proposal, 'booking_modal')", app_js)
                self.assertIn("onOpenProposal(proposal, 'share_modal')", app_js)
                self.assertIn("onOpenProposal(propB, 'direct_book')", app_js)
                self.assertIn("onOutboundBookingClick(propH, outboundTarget, ctaVariant)", app_js)
                self.assertIn("type: 'text/plain;charset=UTF-8'", m6_js)

    def test_autoload_excluded_from_search_metrics_and_page_visit_burst_deduped(self) -> None:
        """Passive autoload searches must not inflate search KPIs/funnel, and scanner page_visit bursts must dedupe."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "autoload_and_burst.db"
            owner_email = "owner.burst@gmail.com"
            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email}):
                guest = VacationPlannerTestClient(db_path=db_path)

                # 1. Burst of 8 fresh-context page_visit beacons from the same IP within seconds -> deduped to 1 row
                for _ in range(8):
                    r = guest.post(
                        "/api/v1/analytics/events",
                        json={"event_type": "page_visit", "metadata": {"source": "client_js", "path": "/"}},
                        headers=_same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.55"}),
                        remote_addr="127.0.0.1",
                    )
                    self.assertEqual(r.status_code, 204)

                # 2. Meta/Facebook & AI crawler UAs on beacons are silently filtered (0 rows)
                for crawler_ua in (
                    "meta-externalagent/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler)",
                    "Facebot/1.0",
                    "OAI-SearchBot/1.0 (+https://openai.com/searchbot)",
                ):
                    r_bot = guest.post(
                        "/api/v1/analytics/events",
                        json={"event_type": "page_visit", "metadata": {"source": "client_js", "path": "/"}},
                        headers=_same_origin_beacon_headers(
                            user_agent=crawler_ua,
                            extra={"X-Forwarded-For": "198.51.100.99"},
                        ),
                        remote_addr="127.0.0.1",
                    )
                    self.assertEqual(r_bot.status_code, 204)

                # 3. Distinct real visitor IP records a 2nd visit, runs an autoload search ONLY
                r_v2 = guest.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "metadata": {"source": "client_js", "path": "/"}},
                    headers=_same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.66"}),
                    remote_addr="127.0.0.1",
                )
                self.assertEqual(r_v2.status_code, 204)
                r_auto = guest.post(
                    "/api/v1/vacations/search",
                    json={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "specific_departure_date": "2027-06-01",
                        "specific_return_date": "2027-06-08",
                        "destination_iatas": ["NAP"],
                    },
                    headers={
                        "User-Agent": _BROWSER_UA,
                        "X-Forwarded-For": "198.51.100.66",
                        "X-Search-Trigger": "autoload",
                    },
                    remote_addr="127.0.0.1",
                )
                self.assertEqual(r_auto.status_code, 200)

                owner = VacationPlannerTestClient(db_path=db_path)
                self._login_user(owner, owner_email)
                summary = owner.get("/api/v1/admin/analytics/summary?range=30d").json()
                funnel = owner.get("/api/v1/admin/analytics/funnel?range=30d").json()
                zr = owner.get("/api/v1/admin/analytics/zero-results?range=30d").json()

                # Exactly 2 organic visits (8-hit burst collapsed to 1 + visitor 2's 1; crawlers dropped)
                self.assertEqual(summary["kpis"]["organic_visits"], 2)
                self.assertEqual(summary["kpis"]["unique_organic_visitors"], 2)
                # Passive autoload search MUST NOT count in total_searches, daily_searches, destinations, zero-results, or funnel Step 2
                self.assertEqual(summary["kpis"]["total_searches"], 0)
                self.assertEqual(summary["kpis"]["engaged_users"], 0)
                self.assertEqual(summary["daily_searches"], [])
                self.assertEqual(summary["popular_destinations"], [])
                self.assertEqual(zr["items"], [])
                self.assertEqual([s["count"] for s in funnel["ordered_steps"]], [2, 0, 0, 0, 0])

                # 4. Verify initial page load does NOT auto-fire runVacationSearch({ isAutoLoad: true })
                #    and renders the interactive Pre-Search Departure Showcase instead
                app_js = guest.get("/src/app.js").text
                app_css = guest.get("/src/styles/app.css").text
                self.assertNotIn("await runVacationSearch({ isAutoLoad: true });", app_js)
                self.assertIn("presearch-departure-showcase", app_js)
                self.assertIn("btn-presearch-run-now", app_js)
                self.assertIn("data-presearch-preset", app_js)
                self.assertIn(".presearch-presets-grid", app_css)

                # 5. HOLIDAY_DIRECT_INTENT zero-result search MUST NOT inherit stale specific_departure_date as travel_month
                with owner.router.repository.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability")
                with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "1"}):
                    live_guest = VacationPlannerTestClient(db_path=db_path)
                    r_han = live_guest.post(
                        "/api/v1/vacations/search",
                        json={
                            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                            "airline_selection_mode": "EL_AL_ONLY",
                            "direct_holiday_code": "HANUKKAH",
                            "direct_target_year": 2026,
                            "specific_departure_date": "2027-08-15",
                            "specific_return_date": "2027-08-22",
                            "destination_iatas": ["MXP"],
                        },
                        headers={"User-Agent": _BROWSER_UA, "X-Forwarded-For": "198.51.100.77"},
                        remote_addr="127.0.0.1",
                    )
                    self.assertEqual(r_han.status_code, 200)
                zr_after = owner.get("/api/v1/admin/analytics/zero-results?range=30d").json()["items"]
                mxp_rows = [it for it in zr_after if it["destination_iata"] == "MXP" and it["holiday_code"] == "HANUKKAH"]
                self.assertTrue(mxp_rows, f"Expected MXP/HANUKKAH zero-result row, got {zr_after}")
                self.assertNotEqual(mxp_rows[0]["travel_month"], "2027-08")

                # 6. Zero-results table must NOT put dir="ltr" directly on <td> (breaks RTL header-cell alignment)
                m6_js = guest.get("/src/m6_features.js").text
                self.assertNotIn('<td class="m6-num" dir="ltr">', m6_js)
                self.assertIn("atc-zero-dest-cell", m6_js)

    def test_http_head_security_headers_robots_and_privacy_page(self) -> None:
        """Real TCP server supports HEAD 200, emits security headers without Python version leak, and serves robots.txt & privacy.html."""
        import threading
        import urllib.request
        from backend.app.main import create_http_server

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "http_sec.db"
            client = VacationPlannerTestClient(db_path=db_path)

            # In-process static & alias route checks
            r_robots = client.get("/robots.txt")
            self.assertEqual(r_robots.status_code, 200)
            self.assertIn("text/plain", r_robots.headers.get("Content-Type", ""))
            self.assertIn("Allow: /", r_robots.text)
            self.assertIn("Disallow: /admin/", r_robots.text)
            self.assertIn("Sitemap: https://bonusflights.co.il/sitemap.xml", r_robots.text)

            r_sitemap = client.get("/sitemap.xml")
            self.assertEqual(r_sitemap.status_code, 200)
            self.assertIn("application/xml", r_sitemap.headers.get("Content-Type", ""))
            self.assertIn("<loc>https://bonusflights.co.il/</loc>", r_sitemap.text)
            self.assertIn("<loc>https://bonusflights.co.il/privacy.html</loc>", r_sitemap.text)

            for priv_path in ("/privacy.html", "/privacy", "/about"):
                r_priv = client.get(priv_path)
                self.assertEqual(r_priv.status_code, 200, f"{priv_path} returned {r_priv.status_code}")
                self.assertIn("BonusFlights", r_priv.text)
                self.assertIn("Privacy Policy", r_priv.text)
                self.assertIn(
                    '<link rel="canonical" href="https://bonusflights.co.il/privacy.html" />',
                    r_priv.text,
                )

            r_home = client.get("/")
            self.assertEqual(r_home.status_code, 200)
            self.assertIn('href="/privacy.html"', r_home.text)
            self.assertIn(
                '<link rel="canonical" href="https://bonusflights.co.il/" />',
                r_home.text,
            )

            # Real HTTP TCP checks for HEAD, security headers, CORS scoping, HSTS on HTTPS, and no Python/ leak
            server = create_http_server("127.0.0.1", 0, db_path=db_path)
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                base_url = f"http://127.0.0.1:{server.server_port}"

                # 1) HEAD / -> 200 OK with empty body, no Python/ version leak, security headers, no wildcard CORS on HTML
                req_head = urllib.request.Request(
                    f"{base_url}/",
                    method="HEAD",
                    headers={"X-Forwarded-Proto": "https"},
                )
                with urllib.request.urlopen(req_head, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.read(), b"")
                    hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    self.assertNotIn("python", hdrs.get("server", "").lower())
                    self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
                    self.assertEqual(hdrs.get("x-frame-options"), "SAMEORIGIN")
                    self.assertEqual(hdrs.get("referrer-policy"), "strict-origin-when-cross-origin")
                    self.assertIn("max-age=31536000", hdrs.get("strict-transport-security", ""))
                    self.assertNotIn("access-control-allow-origin", hdrs)

                # 2) HEAD /robots.txt, /sitemap.xml & /privacy.html -> 200 OK
                for sub_p in ("/robots.txt", "/sitemap.xml", "/privacy.html"):
                    req_sub = urllib.request.Request(f"{base_url}{sub_p}", method="HEAD")
                    with urllib.request.urlopen(req_sub, timeout=5) as resp_sub:
                        self.assertEqual(resp_sub.status, 200)
                        self.assertEqual(resp_sub.read(), b"")

                # 3) Public API route retains CORS for browser extension sync + security headers
                with urllib.request.urlopen(f"{base_url}/api/v1/health", timeout=5) as resp_api:
                    self.assertEqual(resp_api.status, 200)
                    api_hdrs = {k.lower(): v for k, v in resp_api.headers.items()}
                    self.assertEqual(api_hdrs.get("access-control-allow-origin"), "*")
                    self.assertEqual(api_hdrs.get("x-content-type-options"), "nosniff")
            finally:
                server.shutdown()
                server.server_close()
                t.join(timeout=3)

    def test_admin_dashboard_v2_summary_metrics_and_ui_tokens(self) -> None:
        """Verify additive KPI/device/locale summary metrics and upgraded admin dashboard UI tokens."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "admin_v2_metrics.db"
            owner_email = "owner-v2@gmail.com"
            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}):
                owner = VacationPlannerTestClient(db_path=db_path)
                self._login_user(owner, owner_email)

                visitor_a_ua = (
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
                )
                visitor_b_ua = (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
                guest_a = VacationPlannerTestClient(db_path=db_path)
                guest_b = VacationPlannerTestClient(db_path=db_path)

                # Visitor A: mobile + Hebrew page_visit + 3 user searches
                r_va = guest_a.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "viewport_bucket": "mobile", "locale": "he"},
                    headers=_same_origin_beacon_headers(
                        user_agent=visitor_a_ua,
                        extra={"X-Forwarded-For": "203.0.113.41"},
                    ),
                )
                self.assertEqual(r_va.status_code, 204, r_va.text)
                for _ in range(3):
                    r_sa = guest_a.post(
                        "/api/v1/vacations/search",
                        json={"calendar_mode": "WORKPLACE", "holiday_code": "PASSOVER", "target_year": 2026},
                        headers={
                            "X-Forwarded-For": "203.0.113.41",
                            "User-Agent": visitor_a_ua,
                            "Accept-Language": "he-IL,he;q=0.9",
                        },
                    )
                    self.assertEqual(r_sa.status_code, 200)

                # Visitor B: desktop + English page_visit + 1 user search
                r_vb = guest_b.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "viewport_bucket": "desktop", "locale": "en"},
                    headers=_same_origin_beacon_headers(
                        user_agent=visitor_b_ua,
                        extra={"X-Forwarded-For": "203.0.113.42", "Accept-Language": "en-US,en;q=0.9"},
                    ),
                )
                self.assertEqual(r_vb.status_code, 204, r_vb.text)
                r_sb = guest_b.post(
                    "/api/v1/vacations/search",
                    json={"calendar_mode": "WORKPLACE", "holiday_code": "PASSOVER", "target_year": 2026, "locale": "en"},
                    headers={
                        "X-Forwarded-For": "203.0.113.42",
                        "User-Agent": visitor_b_ua,
                        "Accept-Language": "en-US,en;q=0.9",
                    },
                )
                self.assertEqual(r_sb.status_code, 200)

                summary = owner.get("/api/v1/admin/analytics/summary?range=1d").json()
                kpis = summary["kpis"]
                self.assertEqual(kpis["total_searches"], 4)
                self.assertEqual(kpis["unique_searchers"], 2)
                self.assertEqual(kpis["avg_searches_per_searcher"], 2.0)

                dev_by_bucket = {d["viewport_bucket"]: d for d in summary["device_split"]}
                self.assertEqual(dev_by_bucket["mobile"]["unique_visitors"], 1)
                self.assertEqual(dev_by_bucket["mobile"]["share_pct"], 50.0)
                self.assertEqual(dev_by_bucket["desktop"]["unique_visitors"], 1)
                self.assertEqual(dev_by_bucket["desktop"]["share_pct"], 50.0)
                self.assertEqual(dev_by_bucket["tablet"]["unique_visitors"], 0)

                loc_by_key = {l["locale"]: l for l in summary["locale_split"]}
                self.assertEqual(loc_by_key["he"]["unique_visitors"], 1)
                self.assertEqual(loc_by_key["en"]["unique_visitors"], 1)

                # Verify upgraded frontend UI tokens and '1d' default
                m6_js = owner.get("/src/m6_features.js").text
                for tok in (
                    "adminRange: '1d'",
                    "חלוקת חיפושים (אורחים מול מחוברים)",
                    "חיפושי אורחים:",
                    "אופציונלי",
                    "atc-gate-pipeline-4",
                    "פעולה על הצעה",
                    "atc-refresh-btn",
                    "atc-last-updated",
                    "atc-export-zr-csv-link",
                    "atc-device-locale-panel",
                    "data-atc-clear-filter",
                ):
                    self.assertIn(tok, m6_js, f"Missing upgraded dashboard token {tok!r}")

    # ------------------------------------------------------------------
    # Analytics v3 Expansion: All-Time, Migration, Alerts, Audience & Hygiene
    # ------------------------------------------------------------------
    def test_analytics_v3_usage_events_migration_idempotent_preserves_rows_and_indexes(self) -> None:
        """Upgrading a pre-v3 usage_events table preserves 100% of rows/IDs, adds columns/indexes, and is idempotent."""
        repo_root = Path(__file__).resolve().parents[1]
        schema_a = (repo_root / "backend/app/storage_cache/schema.sql").read_bytes()
        schema_b = (repo_root / "backend/app/db/schema.sql").read_bytes()
        self.assertEqual(schema_a, schema_b, "storage_cache/schema.sql and db/schema.sql must be byte-for-byte identical")

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy_usage_events_v2.db"
            repo_init = SQLiteRepository(db_path=db_path, auto_seed=False)
            repo_init.close()

            # Downgrade usage_events to pre-v3 DDL (no alert_opened, no referrer_host/ua_family, no new indexes)
            conn = sqlite3.connect(str(db_path))
            try:
                conn.executescript(
                    """
                    PRAGMA foreign_keys = OFF;
                    DROP INDEX IF EXISTS idx_usage_events_outbound_date;
                    DROP INDEX IF EXISTS idx_alert_deliveries_status_sent;
                    DROP TABLE usage_events;
                    CREATE TABLE usage_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_type TEXT NOT NULL CHECK (event_type IN (
                            'page_visit', 'search_executed', 'open_proposal', 'gmail_signin',
                            'outbound_booking_click', 'proposal_saved', 'proposal_shared',
                            'proposal_emailed', 'alert_created', 'alert_triggered'
                        )),
                        event_date TEXT NOT NULL,
                        visitor_day_hash TEXT NOT NULL CHECK (length(visitor_day_hash) = 32),
                        funnel_session_key TEXT,
                        user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
                        is_authenticated INTEGER NOT NULL DEFAULT 0 CHECK (is_authenticated IN (0, 1)),
                        calendar_mode TEXT CHECK (calendar_mode IS NULL OR calendar_mode IN ('MOE', 'WORKPLACE')),
                        date_selection_mode TEXT CHECK (date_selection_mode IS NULL OR date_selection_mode IN ('SPECIFIC_DATES', 'HOLIDAY_DIRECT_INTENT')),
                        airline_selection_mode TEXT CHECK (airline_selection_mode IS NULL OR airline_selection_mode IN ('EL_AL_ONLY', 'ALL_AIRLINES')),
                        holiday_code TEXT,
                        target_year INTEGER CHECK (target_year IS NULL OR target_year BETWEEN 2025 AND 2035),
                        travel_month TEXT,
                        destination_iata TEXT,
                        destinations_json TEXT,
                        seated_passengers_count INTEGER CHECK (seated_passengers_count IS NULL OR seated_passengers_count BETWEEN 1 AND 12),
                        results_count INTEGER CHECK (results_count IS NULL OR results_count >= 0),
                        bonus_results_count INTEGER CHECK (bonus_results_count IS NULL OR bonus_results_count >= 0),
                        is_zero_result INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_result IN (0, 1)),
                        is_zero_bonus_seats INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_bonus_seats IN (0, 1)),
                        proposal_id TEXT,
                        outbound_target TEXT CHECK (outbound_target IS NULL OR outbound_target IN ('ELAL_BOOKING', 'ELAL_RBD_VERIFY', 'GOOGLE_FLIGHTS')),
                        locale TEXT NOT NULL DEFAULT 'he' CHECK (locale IN ('he', 'en')),
                        viewport_bucket TEXT CHECK (viewport_bucket IS NULL OR viewport_bucket IN ('mobile', 'tablet', 'desktop')),
                        metadata_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL DEFAULT (datetime('now'))
                    );
                    INSERT INTO usage_events (id, event_type, event_date, visitor_day_hash, locale, viewport_bucket, metadata_json, created_at)
                    VALUES
                        (5, 'page_visit', '2026-01-10', 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 'he', 'desktop', '{"path":"/","source":"client_js"}', '2026-01-10T08:00:00Z'),
                        (12, 'search_executed', '2026-01-11', 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', 'en', 'mobile', '{"is_auto_load":false}', '2026-01-11T09:15:00Z'),
                        (42, 'outbound_booking_click', '2026-01-12', 'cccccccccccccccccccccccccccccccc', 'he', 'tablet', '{"source":"search"}', '2026-01-12T10:30:00Z');
                    PRAGMA foreign_keys = ON;
                    """
                )
            finally:
                conn.close()

            upgraded = SQLiteRepository(db_path=db_path, auto_seed=False)
            try:
                self.assertEqual(upgraded.get_health_status()["tables_count"], 24)
                indexes = set(upgraded.list_indexes())
                for idx_name in (
                    "idx_usage_events_type_date",
                    "idx_usage_events_visitor_date",
                    "idx_usage_events_search_dims",
                    "idx_usage_events_zero_results",
                    "idx_usage_events_travel_month",
                    "idx_usage_events_user_id",
                    "idx_usage_events_outbound_date",
                    "idx_alert_deliveries_status_sent",
                ):
                    self.assertIn(idx_name, indexes, f"Missing index after migration: {idx_name}")

                with upgraded.connection() as c2:
                    cols = {str(r["name"]) for r in c2.execute("PRAGMA table_info(usage_events)").fetchall()}
                    self.assertIn("referrer_host", cols)
                    self.assertIn("ua_family", cols)

                    rows = c2.execute(
                        "SELECT id, event_type, event_date, metadata_json, referrer_host, ua_family "
                        "FROM usage_events ORDER BY id ASC"
                    ).fetchall()
                    self.assertEqual([r["id"] for r in rows], [5, 12, 42])
                    self.assertEqual(rows[0]["metadata_json"], '{"path":"/","source":"client_js"}')
                    self.assertEqual(rows[1]["event_type"], "search_executed")
                    self.assertEqual(rows[2]["event_type"], "outbound_booking_click")
                    for r in rows:
                        self.assertIsNone(r["referrer_host"])
                        self.assertIsNone(r["ua_family"])

                    # Insert new alert_opened row: accepted and AUTOINCREMENT id > 42
                    cur = c2.execute(
                        """
                        INSERT INTO usage_events (
                            event_type, event_date, visitor_day_hash, referrer_host, ua_family, metadata_json
                        ) VALUES ('alert_opened', '2026-05-01', ?, 'google.com', 'chrome', '{"alert_id":"a-1"}')
                        """,
                        ("d" * 32,),
                    )
                    new_id = int(cur.lastrowid)
                    self.assertGreater(new_id, 42)

                    # Invalid ua_family rejected by CHECK constraint
                    with self.assertRaises(sqlite3.IntegrityError):
                        c2.execute(
                            """
                            INSERT INTO usage_events (
                                event_type, event_date, visitor_day_hash, ua_family
                            ) VALUES ('page_visit', '2026-05-01', ?, 'invalid_browser')
                            """,
                            ("e" * 32,),
                        )

                # Re-running init_schema() is idempotent and preserves all rows & IDs
                upgraded.init_schema()
                self.assertEqual(upgraded.get_health_status()["tables_count"], 24)
                with upgraded.connection() as c3:
                    ids_after = [r["id"] for r in c3.execute("SELECT id FROM usage_events ORDER BY id ASC").fetchall()]
                    self.assertEqual(ids_after, [5, 12, 42, new_id])
            finally:
                upgraded.close()

    def test_analytics_v3_range_all_time_and_parse_date_range_compat(self) -> None:
        """Verify range=all across all endpoints & CSV export, parse_date_range 3-tuple compat, 422 on 999d, and CSV formula safety."""
        from backend.app.analytics_service import AnalyticsError, AnalyticsService

        # 1. parse_date_range backwards compatibility (3-tuple + 422 on invalid range)
        s_all, e_all, d_all = AnalyticsService.parse_date_range({"range": "all"})
        self.assertEqual(s_all, "2025-01-01")
        self.assertEqual(e_all, datetime.now(UTC).date().isoformat())
        self.assertGreaterEqual(d_all, 1)
        with self.assertRaises(AnalyticsError) as ctx_err:
            AnalyticsService.parse_date_range({"range": "999d"})
        self.assertEqual(ctx_err.exception.status_code, 422)

        # Impossible calendar date in custom range must raise AnalyticsError(422), not raw ValueError
        with self.assertRaises(AnalyticsError) as ctx_cal:
            AnalyticsService.parse_date_range({"start_date": "2026-02-30", "end_date": "2026-03-05"})
        self.assertEqual(ctx_cal.exception.status_code, 422)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "all_time.db"
            owner_email = "owner-all@gmail.com"
            today_iso = datetime.now(UTC).date().isoformat()

            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}):
                owner = VacationPlannerTestClient(db_path=db_path)
                self._login_user(owner, owner_email)

                # 2. Empty DB (aside from admin user): range=all on all 5 JSON endpoints succeeds without div-by-zero
                for ep in ("summary", "funnel", "zero-results", "alerts", "audience"):
                    r_empty = owner.get(f"/api/v1/admin/analytics/{ep}?range=all")
                    self.assertEqual(r_empty.status_code, 200, f"{ep} failed: {r_empty.text}")
                    rng = r_empty.json()["range"]
                    self.assertEqual(rng["key"], "all")
                    self.assertTrue(rng["is_all_time"])
                    self.assertEqual(rng["start_date"], today_iso)
                    self.assertEqual(rng["end_date"], today_iso)
                    self.assertEqual(rng["days"], 1)

                    r_bad = owner.get(f"/api/v1/admin/analytics/{ep}?range=999d")
                    self.assertEqual(r_bad.status_code, 422, f"{ep} should reject 999d with 422")

                # 3. Seed historical rows across multiple tables (earliest = 2025-02-15 in alert_deliveries)
                with owner.router.repository.connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO users (id, google_sub, email, display_name, notification_email, created_at, last_login_at)
                        VALUES ('u-old', 'sub-old', 'old@gmail.com', 'Old User', 'old@gmail.com', '2025-03-01T10:00:00Z', '2025-03-01T10:00:00Z')
                        """
                    )
                    conn.execute(
                        """
                        INSERT INTO saved_alerts (
                            id, user_id, alert_name, destination_iatas_json, expanded_airport_iatas_json,
                            date_selection_mode, holiday_code, window_start_date, window_end_date,
                            unsubscribe_token_sha256, status, created_at
                        ) VALUES (
                            'al-old', 'u-old', 'Formula Alert', '["=CMD|evil"]', '["FCO"]',
                            'HOLIDAY_DIRECT_INTENT', '+SUM(A1:A2)', '2027-04-01', '2027-04-20',
                            ?, 'ACTIVE', '2025-02-20T08:00:00Z'
                        )
                        """,
                        ("1" * 64,),
                    )
                    conn.execute(
                        """
                        INSERT INTO alert_deliveries (
                            id, alert_id, user_id, match_fingerprint, matched_flights_json,
                            delivery_status, sent_at
                        ) VALUES (
                            'del-old', 'al-old', 'u-old', 'fp-1', '[]', 'SENT', '2025-02-15T12:00:00Z'
                        )
                        """
                    )
                    conn.execute(
                        """
                        INSERT INTO usage_events (
                            event_type, event_date, visitor_day_hash, user_id, is_authenticated,
                            destination_iata, destinations_json, is_zero_result, is_zero_bonus_seats,
                            metadata_json, created_at
                        ) VALUES (
                            'search_executed', '2025-04-10', ?, 'u-old', 1,
                            'FCO', '["FCO"]', 1, 1, '{"trigger":"user"}', '2025-04-10T09:00:00Z'
                        )
                        """,
                        ("a" * 32,),
                    )

                # 30d excludes 2025 rows; range=all includes them and anchors start_date to earliest 2025-02-15
                sum_30d = owner.get("/api/v1/admin/analytics/summary?range=30d").json()
                self.assertEqual(sum_30d["kpis"]["total_searches"], 0)
                self.assertEqual(sum_30d["kpis"]["alerts_emails_sent"], 0)
                self.assertEqual(sum_30d["kpis"]["alerts_emails_sent_all_time"], 1)

                sum_all = owner.get("/api/v1/admin/analytics/summary?range=all").json()
                self.assertEqual(sum_all["range"]["start_date"], "2025-02-15")
                self.assertEqual(sum_all["range"]["end_date"], today_iso)
                self.assertTrue(sum_all["range"]["is_all_time"])
                self.assertEqual(sum_all["range"]["key"], "all")
                self.assertEqual(sum_all["kpis"]["total_searches"], 1)
                self.assertEqual(sum_all["kpis"]["alerts_emails_sent"], 1)

                zr_all = owner.get("/api/v1/admin/analytics/zero-results?range=all").json()
                self.assertEqual(zr_all["range"]["start_date"], "2025-02-15")
                self.assertEqual(len(zr_all["items"]), 1)

                # 4. CSV exports for range=all (daily & alerts) + formula injection neutralization
                r_csv_daily = owner.get("/api/v1/admin/analytics/export.csv?range=all&dataset=daily")
                self.assertEqual(r_csv_daily.status_code, 200)
                self.assertIn(
                    "bonusflights-analytics-daily-all.csv",
                    r_csv_daily.headers.get("Content-Disposition", ""),
                )

                r_csv_alerts = owner.get("/api/v1/admin/analytics/export.csv?range=all&dataset=alerts")
                self.assertEqual(r_csv_alerts.status_code, 200)
                self.assertIn(
                    "bonusflights-analytics-alerts-all.csv",
                    r_csv_alerts.headers.get("Content-Disposition", ""),
                )
                self.assertTrue(r_csv_alerts.text.startswith("\ufeff"), "Alerts CSV must include UTF-8 BOM for Excel")
                rows_csv = list(csv.reader(io.StringIO(r_csv_alerts.text.lstrip("\ufeff"))))
                self.assertGreaterEqual(len(rows_csv), 2)
                self.assertEqual(
                    rows_csv[0],
                    ["section", "metric_or_item", "count", "active_or_secondary", "rate_or_extra"],
                )
                flat_cells = [cell for row in rows_csv[1:] for cell in row]
                self.assertTrue(
                    any(c.startswith("'=CMD|EVIL") for c in flat_cells),
                    f"Formula destination cell must be neutralized with leading quote: {flat_cells}",
                )
                self.assertTrue(
                    any(c.startswith("'+SUM(A1:A2)") for c in flat_cells),
                    f"Formula holiday cell must be neutralized with leading quote: {flat_cells}",
                )
                for cell in flat_cells:
                    if cell:
                        self.assertNotIn(
                            cell[0],
                            ("=", "+", "-", "@"),
                            f"Unescaped spreadsheet formula trigger in alerts CSV: {cell!r}",
                        )

                # 5. Regression: range=all ignores corrupt/non-ISO date strings and anchors to true earliest valid ISO date
                with tempfile.TemporaryDirectory() as tmp_corrupt:
                    c_owner = VacationPlannerTestClient(db_path=Path(tmp_corrupt) / "corrupt_dates.db")
                    self._login_user(c_owner, owner_email)
                    with c_owner.router.repository.connection() as cc:
                        cc.execute(
                            """
                            INSERT INTO users (id, google_sub, email, display_name, notification_email, created_at, last_login_at)
                            VALUES ('u-c1', 'sub-c1', 'c1@gmail.com', 'C1', 'c1@gmail.com', '2025-03-01T10:00:00Z', '2025-03-01T10:00:00Z')
                            """
                        )
                        cc.execute(
                            """
                            INSERT INTO saved_alerts (
                                id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                                date_selection_mode, window_start_date, window_end_date,
                                unsubscribe_token_sha256, status, created_at
                            ) VALUES (
                                'al-c1', 'u-c1', '["FCO"]', '["FCO"]',
                                'SPECIFIC_DATES', '2027-04-01', '2027-04-10',
                                ?, 'ACTIVE', '2025-05-01T08:00:00Z'
                            )
                            """,
                            ("9" * 64,),
                        )
                        cc.execute(
                            """
                            INSERT INTO alert_deliveries (
                                id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at
                            ) VALUES ('del-c1', 'al-c1', 'u-c1', 'fp-c1', '[]', 'SENT', '0000-99-99T00:00:00Z')
                            """
                        )
                        cc.execute(
                            """
                            INSERT INTO usage_events (
                                event_type, event_date, visitor_day_hash, metadata_json, created_at
                            ) VALUES ('page_visit', '!!corrupt-date!!', ?, '{}', '2025-04-01T00:00:00Z')
                            """,
                            ("b" * 32,),
                        )
                    r_corrupt = c_owner.get("/api/v1/admin/analytics/summary?range=all")
                    self.assertEqual(r_corrupt.status_code, 200, r_corrupt.text)
                    self.assertEqual(r_corrupt.json()["range"]["start_date"], "2025-03-01")

    def test_analytics_v3_referrer_normalization_alert_opened_and_beacon_validation(self) -> None:
        """Verify normalize_referrer_host(), beacon 400 validation, direct vs NULL, alert_opened dedupe, and json_valid resilience."""
        from backend.app.analytics_service import normalize_referrer_host

        # 1. Table-driven normalize_referrer_host checks
        cases = [
            (None, None),
            ("", None),
            ("   ", None),
            ("direct", None),
            ("NONE", None),
            ("null", None),
            ("https://www.google.co.il/search?q=elal+bonus&email=a@b.com", "google.com"),
            ("https://google.co.uk/url?sa=t", "google.com"),
            ("https://mail.google.com/mail/u/0/#inbox/123", "mail.google.com"),
            ("https://l.facebook.com/l.php?u=https%3A%2F%2Fbonusflights.co.il", "facebook.com"),
            ("https://m.facebook.com/groups/matmid", "facebook.com"),
            ("https://mobile.facebook.com/groups/matmid", "facebook.com"),
            ("https://touch.facebook.com/story.php", "facebook.com"),
            ("https://fb.com/post/1", "facebook.com"),
            ("android-app://com.google.android.googlequicksearchbox/", "google.com"),
            ("com.google.android.googlequicksearchbox", "google.com"),
            (
                "https://n-23cs6zqaxzwr5jogps7lg6xvonah2kjafya-0lu-script.googleusercontent.com/userCodeAppPanel",
                "script.google.com",
            ),
            ("https://accounts.google.com/o/oauth2/v2/auth", None),
            ("https://t.co/abc123", "x.com"),
            ("https://mobile.twitter.com/user/status/1", "x.com"),
            ("https://l.instagram.com/?u=test", "instagram.com"),
            ("https://l.messenger.com/l.php", "messenger.com"),
            ("https://m.me/someone", "messenger.com"),
            ("https://wa.me/972500000000", "whatsapp.com"),
            ("https://web.whatsapp.com/", "whatsapp.com"),
            ("https://web.telegram.org/k/", "t.me"),
            ("https://youtu.be/dQw4w9WgXcQ", "youtube.com"),
            ("https://old.reddit.com/r/awardtravel", "reddit.com"),
            ("https://lnkd.in/xyz", "linkedin.com"),
            ("https://WWW.Example-Blog.ORG.:8443/path?secret=1", "example-blog.org"),
            # Self-domains, IPs, userinfo, malformed schemes -> None
            ("https://bonusflights.co.il/?view=hunter", None),
            ("https://www.bonusflights.co.il/", None),
            ("http://localhost:8000/", None),
            ("http://testserver/", None),
            ("http://192.168.1.10/login", None),
            ("http://[::1]:8080/", None),
            ("https://user:pass@evil.example.com/", None),
            ("javascript:alert(1)", None),
            # Malformed / non-numeric ports -> None
            ("https://evil.com:notaport/a", None),
            ("javascript.com:alert(1)", None),
        ]
        for raw, expected in cases:
            self.assertEqual(
                normalize_referrer_host(raw),
                expected,
                f"normalize_referrer_host({raw!r}) expected {expected!r}",
            )
        self.assertIsNone(normalize_referrer_host("https://custom.internal/page", self_hosts={"custom.internal"}))

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "beacons_v3.db"
            owner_email = "owner-b@gmail.com"
            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}):
                client = VacationPlannerTestClient(db_path=db_path)

                # 2. Invalid referrer_host / display_mode return 400 EVEN WITHOUT same-origin headers (validation before 403)
                r_bad_ref = client.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "referrer_host": 12345},
                    headers={"User-Agent": _BROWSER_UA},
                )
                self.assertEqual(r_bad_ref.status_code, 400, r_bad_ref.text)

                r_bad_dm = client.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "display_mode": "smart_tv"},
                    headers={"User-Agent": _BROWSER_UA},
                )
                self.assertEqual(r_bad_dm.status_code, 400, r_bad_dm.text)

                r_bad_dm_meta = client.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "metadata": {"display_mode": "invalid"}},
                    headers={"User-Agent": _BROWSER_UA},
                )
                self.assertEqual(r_bad_dm_meta.status_code, 400, r_bad_dm_meta.text)

                # 3. page_visit with external referrer + PWA display_mode -> sanitized host, zero path/PII
                r_pv_ext = client.post(
                    "/api/v1/analytics/events",
                    json={
                        "event_type": "page_visit",
                        "referrer_host": "https://l.facebook.com/l.php?email=secret@gmail.com&token=xyz",
                        "display_mode": "pwa",
                        "viewport_bucket": "mobile",
                    },
                    headers=_same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.11"}),
                )
                self.assertEqual(r_pv_ext.status_code, 204)

                # page_visit with empty / self referrer_host -> explicit "direct"
                r_pv_dir = client.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "referrer_host": "", "display_mode": "browser"},
                    headers=_same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.12"}),
                )
                self.assertEqual(r_pv_dir.status_code, 204)

                # legacy client page_visit omitting referrer_host -> NULL
                r_pv_legacy = client.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit"},
                    headers=_same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.13"}),
                )
                self.assertEqual(r_pv_legacy.status_code, 204)

                with client.router.repository.connection() as conn:
                    pv_rows = conn.execute(
                        "SELECT referrer_host, ua_family, metadata_json FROM usage_events "
                        "WHERE event_type = 'page_visit' ORDER BY id ASC"
                    ).fetchall()
                    self.assertEqual(len(pv_rows), 3)
                    self.assertEqual(pv_rows[0]["referrer_host"], "facebook.com")
                    self.assertEqual(pv_rows[0]["ua_family"], "chrome")
                    self.assertEqual(json.loads(pv_rows[0]["metadata_json"]).get("display_mode"), "pwa")
                    self.assertNotIn("secret@gmail.com", pv_rows[0]["metadata_json"])
                    self.assertEqual(pv_rows[1]["referrer_host"], "direct")
                    self.assertEqual(json.loads(pv_rows[1]["metadata_json"]).get("display_mode"), "browser")
                    self.assertIsNone(pv_rows[2]["referrer_host"])

                # 4. alert_opened beacon ingestion + 30-min dedupe per (visitor, alert_id)
                hdrs_v1 = _same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.21"})
                for payload in (
                    {"event_type": "alert_opened", "metadata": {"alert_id": "al-1", "src": "email"}},
                    {"event_type": "alert_opened", "metadata": {"alert_id": "al-1", "src": "email"}},  # duplicate -> deduped
                    {"event_type": "alert_opened", "metadata": {"alert_id": "al-2", "src": "email"}},  # distinct alert -> kept
                ):
                    resp = client.post("/api/v1/analytics/events", json=payload, headers=hdrs_v1)
                    self.assertEqual(resp.status_code, 204)

                # 4b. Regression: alert_opened 30-min dedupe works for tricky non-string/long/collection alert_id values
                an_svc = client.router.analytics_service
                for idx, tricky_id in enumerate((0, False, "a" * 200, ["a1"], {"nested": "x"})):
                    hdrs_tricky = _same_origin_beacon_headers(extra={"X-Forwarded-For": f"198.51.100.{30 + idx}"})
                    first_id = an_svc.ingest_client_beacon(
                        body={"event_type": "alert_opened", "metadata": {"alert_id": tricky_id, "src": "email"}},
                        request_headers=hdrs_tricky,
                        remote_addr="127.0.0.1",
                    )
                    self.assertIsNotNone(first_id, f"First alert_opened for alert_id={tricky_id!r} should persist")
                    dup_id = an_svc.ingest_client_beacon(
                        body={"event_type": "alert_opened", "metadata": {"alert_id": tricky_id, "src": "email"}},
                        request_headers=hdrs_tricky,
                        remote_addr="127.0.0.1",
                    )
                    self.assertIsNone(dup_id, f"Second identical alert_opened for alert_id={tricky_id!r} must be deduped")

                # 5. Corrupt a usage_events row's metadata_json -> json_valid guards prevent OperationalError everywhere
                with client.router.repository.connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO usage_events (
                            event_type, event_date, visitor_day_hash, outbound_target, metadata_json
                        ) VALUES ('outbound_booking_click', ?, ?, 'ELAL_BOOKING', '{malformed-json')
                        """,
                        (datetime.now(UTC).date().isoformat(), "f" * 32),
                    )
                    conn.execute(
                        """
                        INSERT INTO usage_events (
                            event_type, event_date, visitor_day_hash, metadata_json
                        ) VALUES ('alert_opened', ?, ?, '{malformed-json')
                        """,
                        (datetime.now(UTC).date().isoformat(), "f" * 32),
                    )

                # Dedupe check & all admin endpoints must stay 204/200 despite malformed JSON rows
                r_ao_after = client.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "alert_opened", "metadata": {"alert_id": "al-3", "src": "email"}},
                    headers=hdrs_v1,
                )
                self.assertEqual(r_ao_after.status_code, 204)

                with client.router.repository.connection() as conn:
                    # 3 deduped valid rows (al-1, al-2, al-3) + 5 tricky-id deduped rows + 1 malformed row = 9
                    ao_cnt = conn.execute(
                        "SELECT COUNT(*) AS c FROM usage_events WHERE event_type = 'alert_opened'"
                    ).fetchone()["c"]
                    self.assertEqual(ao_cnt, 9)

                owner = VacationPlannerTestClient(db_path=db_path)
                self._login_user(owner, owner_email)
                for ep in ("summary", "funnel", "zero-results", "alerts", "audience"):
                    r_ep = owner.get(f"/api/v1/admin/analytics/{ep}?range=all")
                    self.assertEqual(r_ep.status_code, 200, f"{ep} crashed on malformed metadata_json: {r_ep.text}")

    def test_analytics_v3_alerts_endpoint_attribution_legacy_and_admin_exclusion(self) -> None:
        """Verify /admin/analytics/alerts deliveries, inventory, retroactive attribution funnel, exclude_admin, and 401/403."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alerts_analytics.db"
            owner_email = "owner-al@gmail.com"
            today_iso = datetime.now(UTC).date().isoformat()
            old_iso = (datetime.now(UTC).date() - timedelta(days=45)).isoformat()

            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}):
                guest = VacationPlannerTestClient(db_path=db_path)
                regular = VacationPlannerTestClient(db_path=db_path)
                owner = VacationPlannerTestClient(db_path=db_path)

                self._login_user(regular, "regular-al@gmail.com")
                owner_sess = self._login_user(owner, owner_email)
                admin_uid = owner_sess["user"]["id"]

                # Access control: guest -> 401, non-admin -> 403 on both new endpoints
                for path in ("/api/v1/admin/analytics/alerts", "/api/v1/admin/analytics/audience"):
                    self.assertEqual(guest.get(path).status_code, 401, f"Guest {path} must be 401")
                    self.assertEqual(regular.get(path).status_code, 403, f"Non-admin {path} must be 403")

                with owner.router.repository.connection() as conn:
                    reg_uid = conn.execute(
                        "SELECT id FROM users WHERE email = 'regular-al@gmail.com'"
                    ).fetchone()["id"]
                    conn.execute(
                        """
                        INSERT INTO users (id, google_sub, email, display_name, notification_email)
                        VALUES ('u-2', 'sub-u2', 'u2@gmail.com', 'U2', 'u2@gmail.com')
                        """
                    )

                    # Seed saved_alerts: 4 non-admin (ACTIVE, TRIGGERED, PAUSED, EXPIRED) + 1 admin ACTIVE
                    alerts_seed = [
                        # id, uid, dest_json, holiday, status, notify_email, from_zero, created_at, tok
                        ("a1", reg_uid, '["ROM","ROM","ATH"]', "PESACH", "ACTIVE", 1, 1, f"{today_iso}T09:00:00Z", "1" * 64),
                        ("a2", reg_uid, '["ROM","LON"]', "PESACH", "TRIGGERED", 0, 1, f"{today_iso}T10:00:00Z", "2" * 64),
                        ("a3", "u-2", '["ATH"]', None, "PAUSED", 1, 0, f"{old_iso}T10:00:00Z", "3" * 64),
                        ("a4", "u-2", '["PAR"]', None, "EXPIRED", 1, 1, f"{old_iso}T11:00:00Z", "4" * 64),
                        ("a-adm", admin_uid, '["JFK"]', "SUKKOT", "ACTIVE", 1, 0, f"{today_iso}T11:00:00Z", "5" * 64),
                    ]
                    for aid, uid, djson, hcode, st, nem, fz, cat, tok in alerts_seed:
                        conn.execute(
                            """
                            INSERT INTO saved_alerts (
                                id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                                date_selection_mode, holiday_code, window_start_date, window_end_date,
                                unsubscribe_token_sha256, status, notify_email, created_from_zero_bonus, created_at
                            ) VALUES (?, ?, ?, '["FCO"]', 'SPECIFIC_DATES', ?, '2027-04-01', '2027-04-15', ?, ?, ?, ?, ?)
                            """,
                            (aid, uid, djson, hcode, tok, st, nem, fz, cat),
                        )

                    # Seed alert_deliveries: in-range + historical + admin
                    deliveries_seed = [
                        ("d1", "a1", reg_uid, "SENT", f"{today_iso}T10:00:00Z"),
                        ("d2", "a2", reg_uid, "SENT", f"{today_iso}T10:05:00Z"),
                        ("d3", "a2", reg_uid, "FAILED_SMTP", f"{today_iso}T10:10:00Z"),
                        ("d4", "a1", reg_uid, "SKIPPED_COOLDOWN", f"{today_iso}T10:15:00Z"),
                        ("d5", "a2", reg_uid, "SKIPPED_OPT_OUT", f"{today_iso}T10:20:00Z"),
                        ("d6", "a1", reg_uid, "TEST_OUTBOX", f"{today_iso}T10:25:00Z"),
                        ("d-old", "a3", "u-2", "SENT", f"{old_iso}T10:00:00Z"),
                        ("d-adm", "a-adm", admin_uid, "SENT", f"{today_iso}T10:30:00Z"),
                    ]
                    for did, aid, uid, dst, sat in deliveries_seed:
                        conn.execute(
                            """
                            INSERT INTO alert_deliveries (
                                id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at
                            ) VALUES (?, ?, ?, ?, '[]', ?, ?)
                            """,
                            (did, aid, uid, f"fp-{did}", dst, sat),
                        )

                    # Seed usage_events: zero-bonus searches (4 real + 1 autoload + 1 admin), triggers, opens, clicks
                    events_seed = [
                        # zero-bonus searches (only 4 non-autoload non-admin count)
                        ("search_executed", today_iso, "1" * 32, reg_uid, None, None, 1, '{"trigger":"user"}'),
                        ("search_executed", today_iso, "2" * 32, reg_uid, None, None, 1, '{"trigger":"user"}'),
                        ("search_executed", today_iso, "3" * 32, "u-2", None, None, 1, '{"trigger":"user"}'),
                        ("search_executed", today_iso, "4" * 32, "u-2", None, None, 1, '{"trigger":"user"}'),
                        ("search_executed", today_iso, "4" * 32, "u-2", None, None, 1, '{"trigger":"autoload"}'),
                        ("search_executed", today_iso, "5" * 32, admin_uid, None, None, 1, '{"trigger":"user"}'),
                        # alert_triggered
                        ("alert_triggered", today_iso, "1" * 32, reg_uid, None, None, 0, '{"alert_id":"a1"}'),
                        ("alert_triggered", today_iso, "2" * 32, reg_uid, None, None, 0, '{"alert_id":"a2"}'),
                        # alert_opened (3 opens across 2 unique visitors)
                        ("alert_opened", today_iso, "1" * 32, reg_uid, None, None, 0, '{"alert_id":"a1","src":"email"}'),
                        ("alert_opened", today_iso, "1" * 32, reg_uid, None, None, 0, '{"alert_id":"a2","src":"email"}'),
                        ("alert_opened", today_iso, "2" * 32, "u-2", None, None, 0, '{"alert_id":"a1","src":"email"}'),
                        # outbound_booking_click attribution breakdown:
                        # 2 from_email (email + email_footer), 1 from_in_app, 1 legacy_hunter, 1 GOOGLE_FLIGHTS (ignored), 1 admin
                        ("outbound_booking_click", today_iso, "1" * 32, reg_uid, "hunter-a1-1", "ELAL_BOOKING", 0, '{"source":"hunter_alert","alert_id":"a1","alert_entry_source":"email"}'),
                        ("outbound_booking_click", today_iso, "2" * 32, reg_uid, "hunter-a2-1", "ELAL_RBD_VERIFY", 0, '{"source":"hunter_alert","alert_id":"a2","alert_entry_source":"email_footer"}'),
                        ("outbound_booking_click", today_iso, "3" * 32, "u-2", "hunter-a1-2", "ELAL_BOOKING", 0, '{"source":"hunter_alert","alert_id":"a1","alert_entry_source":"in_app"}'),
                        ("outbound_booking_click", today_iso, "4" * 32, "u-2", "hunter-legacy-99", "ELAL_BOOKING", 0, '{}'),
                        ("outbound_booking_click", today_iso, "4" * 32, "u-2", "hunter-gf-1", "GOOGLE_FLIGHTS", 0, '{"source":"hunter_alert","alert_entry_source":"email"}'),
                        ("outbound_booking_click", today_iso, "5" * 32, admin_uid, "hunter-adm-1", "ELAL_BOOKING", 0, '{"source":"hunter_alert","alert_entry_source":"email"}'),
                    ]
                    for et, ed, vdh, uid, pid, ot, izb, mjson in events_seed:
                        conn.execute(
                            """
                            INSERT INTO usage_events (
                                event_type, event_date, visitor_day_hash, user_id,
                                proposal_id, outbound_target, is_zero_bonus_seats, metadata_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (et, ed, vdh, uid, pid, ot, izb, mjson),
                        )

                # Query 7d with exclude_admin=1
                data_7d = owner.get("/api/v1/admin/analytics/alerts?range=7d&exclude_admin=1").json()
                self.assertTrue(data_7d["filters"]["exclude_admin"])

                dr = data_7d["deliveries_in_range"]
                self.assertEqual(dr["sent"], 2)  # excludes TEST_OUTBOX, old, and admin
                self.assertEqual(dr["failed_smtp"], 1)
                self.assertEqual(dr["skipped_cooldown"], 1)
                self.assertEqual(dr["skipped_opt_out"], 1)
                self.assertEqual(dr["test_outbox"], 1)
                self.assertEqual(dr["total"], 6)
                self.assertEqual(dr["smtp_attempted"], 3)
                self.assertEqual(dr["smtp_success_rate_pct"], 66.7)

                da = data_7d["deliveries_all_time"]
                self.assertEqual(da["sent"], 3)  # includes d-old, excludes admin
                self.assertEqual(da["smtp_attempted"], 4)
                self.assertEqual(da["smtp_success_rate_pct"], 75.0)

                inv = data_7d["alerts_inventory"]
                self.assertEqual(inv["total"], 4)
                self.assertEqual(inv["active"], 1)
                self.assertEqual(inv["triggered"], 1)
                self.assertEqual(inv["paused"], 1)
                self.assertEqual(inv["expired"], 1)
                self.assertEqual(inv["email_enabled_count"], 1)  # among ACTIVE/TRIGGERED
                self.assertEqual(inv["in_app_only_count"], 1)    # among ACTIVE/TRIGGERED
                self.assertEqual(inv["created_in_range"], 2)
                self.assertEqual(inv["created_from_zero_bonus_total"], 3)
                self.assertEqual(inv["created_from_zero_bonus_in_range"], 2)
                self.assertEqual(inv["zero_bonus_searches_in_range"], 4)
                self.assertEqual(inv["zero_bonus_rescue_rate_pct"], 50.0)

                af = data_7d["attribution_funnel"]
                self.assertEqual(af["alerts_triggered_events"], 2)
                self.assertEqual(af["emails_sent"], 2)
                self.assertEqual(af["email_opens"], 3)
                self.assertEqual(af["email_opens_unique_visitors"], 2)
                # GOOGLE_FLIGHTS handoff clicks from hunter alerts now count as EL AL booking clicks too
                self.assertEqual(af["elal_clicks_from_alerts_total"], 5)
                bd = af["elal_clicks_breakdown"]
                self.assertEqual(bd["from_email"], 3)
                self.assertEqual(bd["from_in_app"], 1)
                self.assertEqual(bd["legacy_hunter"], 1)
                self.assertEqual(
                    bd["from_email"] + bd["from_in_app"] + bd["legacy_hunter"],
                    af["elal_clicks_from_alerts_total"],
                )
                self.assertTrue(af["has_legacy_unattributed_data"])

                # Top tracked destinations dedupes duplicate ROM inside alert a1 (a1+a2 => 2, not 3)
                # and filters by selected date range (7d excludes 45d-old a3/a4)
                dest_map = {d["destination_iata"]: d for d in data_7d["top_tracked_destinations"]}
                self.assertEqual(dest_map["ROM"]["alerts_count"], 2)
                self.assertEqual(dest_map["ROM"]["active_alerts_count"], 1)
                self.assertEqual(dest_map["ROM"]["triggered_alerts_count"], 1)
                self.assertEqual(dest_map["ROM"]["zero_bonus_alerts_count"], 2)
                self.assertNotIn("PAR", dest_map)  # 45d-old alert excluded in 7d
                self.assertNotIn("JFK", dest_map)  # admin alert excluded

                hol_map = {h["holiday_bucket"]: h for h in data_7d["top_tracked_holidays"]}
                self.assertEqual(hol_map["PESACH"]["alerts_count"], 2)
                self.assertNotIn("SPECIFIC_DATES", hol_map)  # 45d-old alerts excluded in 7d

                # Under range=all, historical alerts (a3/a4) are included in top tracked targets
                data_all = owner.get("/api/v1/admin/analytics/alerts?range=all&exclude_admin=1").json()
                dest_map_all = {d["destination_iata"]: d for d in data_all["top_tracked_destinations"]}
                self.assertIn("PAR", dest_map_all)
                hol_map_all = {h["holiday_bucket"]: h for h in data_all["top_tracked_holidays"]}
                self.assertEqual(hol_map_all["PESACH"]["alerts_count"], 2)
                self.assertEqual(hol_map_all["SPECIFIC_DATES"]["alerts_count"], 2)

                # exclude_admin=0 includes admin alert, delivery, and click
                data_inc = owner.get("/api/v1/admin/analytics/alerts?range=7d&exclude_admin=0").json()
                self.assertEqual(data_inc["deliveries_in_range"]["sent"], 3)
                self.assertEqual(data_inc["alerts_inventory"]["total"], 5)
                self.assertEqual(data_inc["attribution_funnel"]["elal_clicks_from_alerts_total"], 6)
                self.assertIn("JFK", {d["destination_iata"] for d in data_inc["top_tracked_destinations"]})

    def test_analytics_v3_audience_summary_funnel_enrichments_and_email_links(self) -> None:
        """Verify /audience, Israel timezone Tuesday lift, summary/funnel additive metrics, and alert email &src links."""
        from backend.app.schemas.domain import ElAlBonusAvailability

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "audience_summary_v3.db"
            owner_email = "owner-aud@gmail.com"
            today_d = datetime.now(UTC).date()
            today_iso = today_d.isoformat()
            d_10_ago = (today_d - timedelta(days=10)).isoformat()
            d_2_ago = (today_d - timedelta(days=2)).isoformat()

            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}):
                owner = VacationPlannerTestClient(db_path=db_path)
                owner_sess = self._login_user(owner, owner_email)
                admin_uid = owner_sess["user"]["id"]

                with owner.router.repository.connection() as conn:
                    # 3 regular users:
                    # u-a: created 10d ago, logged in today, notifications=1 (returning!)
                    # u-b: created today, logged in today, notifications=0 (new, not returning)
                    # u-c: created 2d ago, last_login=2d ago, events on 2 distinct dates, notifications=1 (returning even in range=all!)
                    conn.execute(
                        """
                        INSERT INTO users (id, google_sub, email, display_name, notification_email, notifications_enabled, created_at, last_login_at)
                        VALUES
                            ('u-a', 'sub-a', 'ua@gmail.com', 'UA', 'ua@gmail.com', 1, ?, ?),
                            ('u-b', 'sub-b', 'ub@gmail.com', 'UB', 'ub@gmail.com', 0, ?, ?),
                            ('u-c', 'sub-c', 'uc@gmail.com', 'UC', 'uc@gmail.com', 1, ?, ?)
                        """,
                        (
                            f"{d_10_ago}T08:00:00Z", f"{today_iso}T08:00:00Z",
                            f"{today_iso}T09:00:00Z", f"{today_iso}T09:00:00Z",
                            f"{d_2_ago}T09:00:00Z", f"{d_2_ago}T09:00:00Z",
                        ),
                    )
                    # Page visits: 2 tracked (google.com+chrome+pwa, direct+safari+browser) + 1 historical NULL
                    conn.execute(
                        """
                        INSERT INTO usage_events (
                            event_type, event_date, visitor_day_hash, user_id,
                            referrer_host, ua_family, metadata_json, created_at
                        ) VALUES
                            ('page_visit', ?, ?, 'u-a', 'google.com', 'chrome', '{"display_mode":"pwa"}', ?),
                            ('page_visit', ?, ?, 'u-b', 'direct', 'safari', '{"display_mode":"browser"}', ?),
                            ('page_visit', ?, ?, 'u-c', NULL, NULL, '{}', ?)
                        """,
                        (
                            today_iso, "1" * 32, f"{today_iso}T08:00:00Z",
                            today_iso, "2" * 32, f"{today_iso}T09:00:00Z",
                            d_2_ago, "3" * 32, f"{d_2_ago}T10:00:00Z",
                        ),
                    )
                    # Searches (MOE/WORKPLACE, party sizes 1/2/3/5->4+, FCO/ROM/ANYWHERE, Israel TZ Tuesday & Wednesday)
                    # 2026-01-05T22:30:00Z is Monday UTC -> Tuesday 2026-01-06 00:30 Asia/Jerusalem (IST = UTC+2)
                    # 2026-01-07T10:15:00Z is Wednesday UTC -> Wednesday 2026-01-07 12:15 Asia/Jerusalem
                    searches = [
                        (today_iso, "3" * 32, "u-c", "MOE", "FCO", '["FCO"]', 1, 0, f"{today_iso}T11:00:00Z"),
                        ("2026-01-05", "1" * 32, "u-a", "WORKPLACE", "ROM", '["ROM"]', 2, 0, "2026-01-05T22:30:00Z"),
                        ("2026-01-05", "2" * 32, None, "WORKPLACE", "ANYWHERE", '["ANYWHERE"]', 3, 1, "2026-01-05T22:45:00Z"),
                        ("2026-01-07", "3" * 32, "u-c", "MOE", "FCO", '["FCO"]', 5, 1, "2026-01-07T10:15:00Z"),
                    ]
                    for ed, vdh, uid, cm, dest, djson, pax, izb, cat in searches:
                        conn.execute(
                            """
                            INSERT INTO usage_events (
                                event_type, event_date, visitor_day_hash, user_id, calendar_mode,
                                destination_iata, destinations_json, seated_passengers_count,
                                is_zero_bonus_seats, metadata_json, created_at
                            ) VALUES ('search_executed', ?, ?, ?, ?, ?, ?, ?, ?, '{"trigger":"user"}', ?)
                            """,
                            (ed, vdh, uid, cm, dest, djson, pax, izb, cat),
                        )

                    # Outbound clicks across all 4 sources + FCO metro mapping (FCO -> ROM) + share/email events
                    clicks = [
                        ("outbound_booking_click", today_iso, "1" * 32, "u-a", "FCO", "p1", "ELAL_BOOKING", '{"source":"search"}', "2026-01-05T22:40:00Z"),
                        ("outbound_booking_click", today_iso, "2" * 32, "u-b", "FCO", "hunter-1", "ELAL_BOOKING", '{"source":"hunter_alert","alert_entry_source":"email"}', "2026-01-07T10:20:00Z"),
                        ("outbound_booking_click", today_iso, "3" * 32, "u-c", "ATH", "p2", "GOOGLE_FLIGHTS", '{"source":"favorites"}', f"{today_iso}T12:00:00Z"),
                        ("outbound_booking_click", today_iso, "4" * 32, None, "LON", "p3", "ELAL_RBD_VERIFY", '{}', f"{today_iso}T12:05:00Z"),
                        ("proposal_shared", today_iso, "1" * 32, "u-a", "FCO", "p1", None, '{}', f"{today_iso}T12:10:00Z"),
                        ("proposal_emailed", today_iso, "2" * 32, "u-b", "FCO", "p2", None, '{}', f"{today_iso}T12:15:00Z"),
                    ]
                    for et, ed, vdh, uid, dest, pid, ot, mjson, cat in clicks:
                        conn.execute(
                            """
                            INSERT INTO usage_events (
                                event_type, event_date, visitor_day_hash, user_id,
                                destination_iata, proposal_id, outbound_target, metadata_json, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (et, ed, vdh, uid, dest, pid, ot, mjson, cat),
                        )

                    # Feedback submissions (bug, idea, general with FAILED_SMTP, plus admin feedback excluded)
                    conn.execute(
                        """
                        INSERT INTO feedback_submissions (id, ref_code, category, message, user_id, delivery_status, created_at)
                        VALUES
                            ('fb1', 'REF-1', 'bug', 'Bug msg', 'u-a', 'SENT', ?),
                            ('fb2', 'REF-2', 'idea', 'Idea msg', 'u-b', 'SENT', ?),
                            ('fb3', 'REF-3', 'general', 'Gen msg', 'u-c', 'FAILED_SMTP', ?),
                            ('fb-adm', 'REF-A', 'bug', 'Admin msg', ?, 'SENT', ?)
                        """,
                        (
                            f"{today_iso}T12:00:00Z",
                            f"{today_iso}T12:01:00Z",
                            f"{today_iso}T12:02:00Z",
                            admin_uid,
                            f"{today_iso}T12:03:00Z",
                        ),
                    )

                # Seed 1 live flight so system_health reports live_flights_count >= 1
                owner.router.repository.upsert_elal_bonus(
                    [
                        ElAlBonusAvailability(
                            id="LY381_2027-04-14",
                            flight_number="LY381",
                            operating_carrier="LY",
                            origin_iata="TLV",
                            destination_iata="FCO",
                            direction="OUTBOUND",
                            flight_date="2027-04-14",
                            departure_time_local="07:15",
                            arrival_time_local="10:00",
                            economy_award_seats=2,
                            economy_seats_is_two_plus=True,
                            economy_points_per_pax=14000,
                            source_url="https://www.elal.com/rbddataclients/#live",
                            expires_at="2029-12-31T00:00:00Z",
                        )
                    ]
                )

                # 1. Audience endpoint (range=7d & range=all, exclude_admin=1 & 0)
                aud_7d = owner.get("/api/v1/admin/analytics/audience?range=7d&exclude_admin=1").json()
                u7 = aud_7d["users"]
                self.assertEqual(u7["total_registered"], 3)
                self.assertEqual(u7["new_in_range"], 2)  # u-b + u-c
                self.assertEqual(u7["active_in_range"], 3)
                self.assertEqual(u7["returning_in_range"], 2)  # u-a + u-c
                self.assertEqual(u7["notifications_enabled_count"], 2)
                self.assertEqual(u7["notifications_opt_in_pct"], 66.7)

                aud_all = owner.get("/api/v1/admin/analytics/audience?range=all&exclude_admin=1").json()
                ua = aud_all["users"]
                self.assertEqual(ua["total_registered"], 3)
                self.assertEqual(ua["new_in_range"], 3)
                self.assertEqual(ua["active_in_range"], 3)
                self.assertEqual(ua["returning_in_range"], 2)  # still works accurately under range=all!

                aud_inc = owner.get("/api/v1/admin/analytics/audience?range=all&exclude_admin=0").json()
                self.assertEqual(aud_inc["users"]["total_registered"], 4)

                # Zero geo/country keys anywhere in audience response
                aud_serialized = json.dumps(aud_all).lower()
                self.assertNotIn("country_code", aud_serialized)
                self.assertNotIn("cf-ipcountry", aud_serialized)

                # Referrer / browser / PWA splits
                self.assertEqual(aud_all["referrer_split"]["tracked_visits"], 2)
                self.assertEqual(aud_all["referrer_split"]["untracked_historical_visits"], 1)
                self.assertEqual(aud_all["browser_split"]["tracked_visits"], 2)
                self.assertEqual(aud_all["browser_split"]["untracked_historical_visits"], 1)
                self.assertEqual(aud_all["pwa_split"]["pwa_visits"], 1)
                self.assertEqual(aud_all["pwa_split"]["browser_visits"], 1)
                self.assertEqual(aud_all["pwa_split"]["untracked_historical_visits"], 1)
                self.assertEqual(aud_all["pwa_split"]["pwa_share_pct"], 50.0)

                # Search profile
                sp = aud_all["search_profile"]
                self.assertEqual(sp["total_searches"], 4)
                cm_map = {c["calendar_mode"]: c["search_count"] for c in sp["calendar_mode_split"]}
                self.assertEqual(cm_map, {"WORKPLACE": 2, "MOE": 2})
                ps_map = {p["bucket"]: p for p in sp["party_size_split"]}
                self.assertEqual([ps_map[b]["search_count"] for b in ("1", "2", "3", "4+")], [1, 1, 1, 1])
                self.assertEqual(ps_map["4+"]["zero_bonus_rate_pct"], 100.0)

                # Activity in Israel time (Asia/Jerusalem)
                act = aud_all["activity_israel_time"]
                self.assertEqual(act["timezone"], "Asia/Jerusalem")
                self.assertEqual(len(act["by_weekday"]), 7)
                self.assertEqual(len(act["by_hour"]), 24)
                tue_row = act["by_weekday"][2]
                self.assertTrue(tue_row["is_tuesday"])
                self.assertEqual(tue_row["label_en"], "Tue")
                # 2 searches from 2026-01-05T22:30Z/22:45Z cross midnight into Tuesday IST hour 0
                self.assertGreaterEqual(tue_row["searches"], 2)
                self.assertGreaterEqual(act["by_hour"][0]["searches"], 2)
                self.assertIsNotNone(act["tuesday_comparison"]["tuesday_lift_pct"])

                # System health & feedback
                sh = aud_all["system_health"]
                self.assertIsNotNone(sh["inventory_last_synced_at"])
                self.assertIsNotNone(sh["last_sync_age_hours"])
                self.assertGreaterEqual(sh["live_flights_count"], 1)
                self.assertEqual(sh["feedback"]["total_in_range"], 3)
                self.assertEqual(sh["feedback"]["by_category"], {"bug": 1, "idea": 1, "general": 1})
                self.assertEqual(sh["feedback"]["failed_deliveries"], 1)

                # 2. Summary & Funnel additive enrichments
                sum_all = owner.get("/api/v1/admin/analytics/summary?range=all&exclude_admin=1").json()
                kpis = sum_all["kpis"]
                self.assertEqual(kpis["outbound_clicks_total"], 4)
                self.assertEqual(kpis["elal_clicks_total"], 4)  # includes GOOGLE_FLIGHTS EL AL handoff clicks
                self.assertEqual(kpis["elal_clicks_from_alerts"], 1)
                self.assertEqual(kpis["proposals_shared"], 1)
                self.assertEqual(kpis["proposals_emailed"], 1)
                self.assertIn("alerts_emails_sent", kpis)
                self.assertIn("alerts_emails_sent_all_time", kpis)

                pop_map = {d["destination_iata"]: d for d in sum_all["popular_destinations"]}
                # 2 FCO clicks map to both FCO (2 searches -> 100.0%) and metro ROM (1 search -> 200.0%)
                self.assertEqual(pop_map["FCO"]["outbound_clicks"], 2)
                self.assertEqual(pop_map["FCO"]["booking_conversion_pct"], 100.0)
                self.assertEqual(pop_map["ROM"]["outbound_clicks"], 2)
                self.assertEqual(pop_map["ROM"]["booking_conversion_pct"], 200.0)
                if "ANYWHERE" in pop_map:
                    self.assertEqual(pop_map["ANYWHERE"]["outbound_clicks"], 0)
                    self.assertEqual(pop_map["ANYWHERE"]["booking_conversion_pct"], 0.0)

                fun_all = owner.get("/api/v1/admin/analytics/funnel?range=all&exclude_admin=1").json()
                src_map = {s["source"]: s for s in fun_all["outbound_by_source"]}
                self.assertEqual(set(src_map.keys()), {"search", "hunter_alert", "favorites", "other"})
                for k in ("search", "hunter_alert", "favorites", "other"):
                    self.assertEqual(src_map[k]["click_count"], 1)
                    self.assertEqual(src_map[k]["share_pct"], 25.0)

                # 3. Tuesday-only denominator=0 edge case -> tuesday_lift_pct is None (no ZeroDivisionError)
                with tempfile.TemporaryDirectory() as tmp2:
                    tue_owner = VacationPlannerTestClient(db_path=Path(tmp2) / "tue_only.db")
                    self._login_user(tue_owner, owner_email)
                    with tue_owner.router.repository.connection() as c_tue:
                        c_tue.execute(
                            """
                            INSERT INTO usage_events (
                                event_type, event_date, visitor_day_hash, metadata_json, created_at
                            ) VALUES ('search_executed', '2026-01-05', ?, '{"is_auto_load":false}', '2026-01-05T22:30:00Z')
                            """,
                            ("9" * 32,),
                        )
                    tue_aud = tue_owner.get("/api/v1/admin/analytics/audience?range=all").json()
                    self.assertEqual(tue_aud["activity_israel_time"]["tuesday_comparison"]["tuesday_searches"], 1)
                    self.assertEqual(tue_aud["activity_israel_time"]["tuesday_comparison"]["non_tuesday_avg_searches"], 0.0)
                    self.assertIsNone(tue_aud["activity_israel_time"]["tuesday_comparison"]["tuesday_lift_pct"])

                # 4. Alert email deep-links (&src=email, &src=email_footer) and alert_triggered alert_id metadata
                reg_client = VacationPlannerTestClient(db_path=db_path)
                reg_sess = self._login_user(reg_client, "hunter-link@gmail.com")
                csrf_hdr = {"X-CSRF-Token": reg_sess["csrf_token"]}
                r_alert = reg_client.post(
                    "/api/v1/alerts",
                    json={
                        "alert_name": "Athens Email Attribution Test",
                        "destination_iatas": ["ATH"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": "2027-05-10",
                        "window_end_date": "2027-05-20",
                        "required_seats": 1,
                        "match_direction": "ANY_DIRECTION",
                        "notify_email": True,
                        "enable_notifications": True,
                    },
                    headers=csrf_hdr,
                )
                self.assertEqual(r_alert.status_code, 201, r_alert.text)
                aid = r_alert.json()["id"]

                # Seed matching ATH live flight AFTER alert creation so evaluate_alerts triggers fresh delivery
                reg_client.router.repository.upsert_elal_bonus(
                    [
                        ElAlBonusAvailability(
                            id="LY541_2027-05-14",
                            flight_number="LY541",
                            operating_carrier="LY",
                            origin_iata="TLV",
                            destination_iata="ATH",
                            direction="OUTBOUND",
                            flight_date="2027-05-14",
                            departure_time_local="08:00",
                            arrival_time_local="10:15",
                            economy_award_seats=2,
                            economy_seats_is_two_plus=True,
                            economy_points_per_pax=10000,
                            source_url="https://www.elal.com/rbddataclients/#live",
                            expires_at="2029-12-31T00:00:00Z",
                        )
                    ]
                )

                with _EnvCtx({"SMTP_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
                    reg_client.router.share_email_service.clear_test_outbox()
                    ev_res = reg_client.router.alert_service.evaluate_alerts(base_url="https://bonusflights.co.il")
                    self.assertGreaterEqual(ev_res["sent_alerts"], 1)
                    outbox = reg_client.router.share_email_service.get_test_outbox()
                    matching_msgs = [m for m in outbox if aid in (m.get("plain_body") or "")]
                    self.assertTrue(matching_msgs, "Expected test outbox email for created alert")
                    msg = matching_msgs[0]
                    self.assertIn(f"https://bonusflights.co.il/?view=hunter&alert_id={aid}&src=email", msg["plain_body"])
                    self.assertIn(f"https://bonusflights.co.il/?view=hunter&amp;alert_id={aid}&amp;src=email", msg["html_body"])
                    self.assertIn(f"https://bonusflights.co.il/?view=hunter&amp;alert_id={aid}&amp;src=email_footer", msg["html_body"])

                with owner.router.repository.connection() as conn:
                    trig_rows = conn.execute(
                        "SELECT metadata_json FROM usage_events WHERE event_type = 'alert_triggered'"
                    ).fetchall()
                    self.assertTrue(
                        any(json.loads(r["metadata_json"]).get("alert_id") == aid for r in trig_rows),
                        f"Expected alert_triggered event with metadata.alert_id={aid!r}, got {trig_rows}",
                    )

    def test_analytics_v3_privacy_hygiene_and_frontend_static_invariants(self) -> None:
        """Enforce zero geo-tracking (CF-IPCountry/country_code), zero insights, zero document.cookie/window.confirm, and v3 UI tokens."""
        repo_root = Path(__file__).resolve().parents[1]

        # 1. Zero CF-IPCountry or country_code anywhere in backend/app or frontend
        for scan_dir in (repo_root / "backend/app", repo_root / "frontend"):
            for fp in scan_dir.rglob("*"):
                if not fp.is_file() or fp.suffix not in (".py", ".sql", ".js", ".html", ".css"):
                    continue
                low = fp.read_text(encoding="utf-8", errors="ignore").lower()
                self.assertNotIn("cf-ipcountry", low, f"Forbidden CF-IPCountry found in {fp}")
                self.assertNotIn("country_code", low, f"Forbidden country_code found in {fp}")

        # 2. Zero 'insights' in frontend/index.html, m6_features.js, m6_features.css
        for rel in ("frontend/index.html", "frontend/src/m6_features.js", "frontend/src/styles/m6_features.css"):
            txt = (repo_root / rel).read_text(encoding="utf-8")
            self.assertNotIn("insights", txt.lower(), f"Forbidden 'insights' string found in {rel}")

        # 3. Frontend telemetry & ATC Night-Deck contract tokens + forbidden calls
        m6_js = (repo_root / "frontend/src/m6_features.js").read_text(encoding="utf-8")
        app_js = (repo_root / "frontend/src/app.js").read_text(encoding="utf-8")

        self.assertNotIn("document.cookie", m6_js)
        self.assertNotIn("window.confirm(", m6_js)
        self.assertNotIn('<td class="m6-num" dir="ltr">', m6_js)

        for tok in (
            "alert_opened",
            "referrer_host",
            "display_mode",
            "clearHunterSearchAttribution",
            "/api/v1/admin/analytics/alerts",
            "/api/v1/admin/analytics/audience",
            "atc-export-alerts-csv-link",
            "atc-effective-range",
            "atc-kpi-elal-clicks",
            "atc-kpi-alerts-sent",
            "atc-kpi-organic-visits",
            "atc-kpi-engaged-users",
            "atc-toggle-exclude-admins",
            "atc-toggle-ignore-device",
            "atc-toggle-tuesday-deal",
            "atc-btn-open-reset",
            "atc-reset-panel",
            "atc-error-card",
            "כל הזמן",
        ):
            self.assertIn(tok, m6_js, f"Missing expected v3 frontend token {tok!r} in m6_features.js")

        self.assertIn("onOutboundBookingClick(propH, outboundTarget, ctaVariant)", app_js)
        self.assertIn("preserveHunterAttribution", app_js)


def _extract_js_brace_block(source: str, anchor_pattern: str) -> str:
    """Extract a brace-balanced `{ ... }` JS literal immediately following `anchor_pattern`."""
    m = re.search(anchor_pattern, source)
    if not m:
        raise AssertionError(f"Could not locate JS anchor matching {anchor_pattern!r}")
    start_idx = source.find("{", m.end() - 1)
    if start_idx < 0:
        raise AssertionError(f"Missing opening '{{' after {anchor_pattern!r}")
    depth = 0
    in_str: str | None = None
    in_line_comment = False
    in_block_comment = False
    i = start_idx
    n = len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_str is not None:
            if ch == "\\":
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start_idx : i + 1]
        i += 1
    raise AssertionError(f"Unclosed JS object block for {anchor_pattern!r}")


def _extract_top_level_js_object_entries(obj_block: str) -> dict[str, str]:
    """Return `{key: raw_value_slice}` for top-level entries inside a `{ ... }` JS object."""
    assert obj_block.startswith("{") and obj_block.endswith("}")
    inner = obj_block[1:-1]
    entries: dict[str, str] = {}
    i = 0
    n = len(inner)
    while i < n:
        # Skip whitespace, commas, comments
        while i < n:
            if inner[i] in " \t\r\n,":
                i += 1
            elif inner[i : i + 2] == "//":
                nl = inner.find("\n", i)
                i = n if nl < 0 else nl + 1
            elif inner[i : i + 2] == "/*":
                end_c = inner.find("*/", i + 2)
                i = n if end_c < 0 else end_c + 2
            else:
                break
        if i >= n:
            break

        # Read key (quoted or bare identifier)
        if inner[i] in ("'", '"'):
            q = inner[i]
            j = i + 1
            while j < n and inner[j] != q:
                if inner[j] == "\\":
                    j += 2
                else:
                    j += 1
            key = inner[i + 1 : j]
            i = j + 1
        else:
            km = re.match(r"[A-Za-z0-9_$]+", inner[i:])
            if not km:
                break
            key = km.group(0)
            i += len(key)

        # Skip whitespace up to ':'
        while i < n and inner[i] in " \t\r\n":
            i += 1
        if i >= n or inner[i] != ":":
            break
        i += 1
        while i < n and inner[i] in " \t\r\n":
            i += 1

        # Scan balanced value until top-level ',' or end
        val_start = i
        depth = 0
        in_str: str | None = None
        while i < n:
            ch = inner[i]
            nxt = inner[i + 1] if i + 1 < n else ""
            if in_str is not None:
                if ch == "\\":
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
                i += 1
                continue
            if ch == "/" and nxt == "/":
                nl = inner.find("\n", i)
                i = n if nl < 0 else nl + 1
                continue
            if ch == "/" and nxt == "*":
                end_c = inner.find("*/", i + 2)
                i = n if end_c < 0 else end_c + 2
                continue
            if ch in ("'", '"', "`"):
                in_str = ch
                i += 1
                continue
            if ch in "{[(":
                depth += 1
            elif ch in "}])":
                depth -= 1
            elif ch == "," and depth == 0:
                break
            i += 1
        entries[key] = inner[val_start:i].strip()
        if i < n and inner[i] == ",":
            i += 1
    return entries


class TestM6AnalyticsBriefingAndTooltips(unittest.TestCase):
    """Acceptance, unit, integration, and static tests for Analytics Briefing & Desktop Hover Tooltips."""

    _VALID_CATEGORIES = {"problem", "strength", "opportunity"}
    _VALID_SEVERITIES = {"critical", "warning", "positive", "opportunity"}
    _VALID_TABS = {"overview", "alerts", "audience"}
    _SEVERITY_RANK = {"critical": 0, "warning": 1, "positive": 2, "opportunity": 3}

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

    def _base_inputs(self) -> tuple[dict, dict, dict, dict, dict]:
        """Return a clean baseline (has_sufficient_data=True) that triggers zero rules."""
        summary = {
            "range": {
                "start_date": "2026-11-12",
                "end_date": "2026-12-11",
                "days": 30,
                "key": "30d",
                "is_all_time": False,
            },
            "filters": {"exclude_admin": True},
            "kpis": {
                "unique_organic_visitors": 20,
                "unique_visitor_days": 20,
                "engaged_rate_pct": 40.0,
                "total_searches": 15,
                "guest_share_pct": 50.0,
                "zero_bonus_rate_pct": 20.0,
                "elal_clicks_total": 2,
                "elal_clicks_from_alerts": 0,
            },
            "popular_destinations": [],
        }
        funnel = {
            "ordered_steps": [
                {"event_type": "page_visit", "count": 20, "step_conversion_pct": 100.0, "drop_off_pct": 0.0},
                {"event_type": "search_executed", "count": 15, "step_conversion_pct": 75.0, "drop_off_pct": 25.0},
                {"event_type": "open_proposal", "count": 10, "step_conversion_pct": 66.7, "drop_off_pct": 33.3},
                {"event_type": "gmail_signin", "count": 5, "step_conversion_pct": 50.0, "drop_off_pct": 50.0},
                {"event_type": "outbound_booking_click", "count": 4, "step_conversion_pct": 40.0, "drop_off_pct": 60.0},
            ]
        }
        zero_results = {"items": [], "count": 0}
        alerts = {
            "deliveries_in_range": {
                "sent": 0,
                "failed_smtp": 0,
                "smtp_attempted": 0,
                "smtp_success_rate_pct": None,
            },
            "alerts_inventory": {
                "active": 1,
                "triggered": 0,
                "email_enabled_count": 1,
                "in_app_only_count": 0,
                "created_from_zero_bonus_in_range": 0,
                "zero_bonus_rescue_rate_pct": 0.0,
            },
            "attribution_funnel": {
                "emails_sent": 0,
                "emails_sent_measured": 0,
                "email_opens": 0,
                "email_open_rate_pct": None,
                "measured_open_rate_pct": None,
                "elal_clicks_from_alerts_total": 0,
                "elal_clicks_breakdown": {"from_email": 0, "from_in_app": 0, "legacy_hunter": 0},
                "has_legacy_unattributed_data": False,
            },
            "top_tracked_destinations": [],
        }
        audience = {
            "users": {
                "total_registered": 4,
                "notifications_opt_in_pct": 35.0,
            },
            "pwa_split": {
                "tracked_visits": 5,
                "pwa_share_pct": 0.0,
            },
            "search_profile": {
                "total_searches": 15,
                "party_size_split": [
                    {"bucket": "1", "search_count": 5, "zero_bonus_rate_pct": 20.0},
                    {"bucket": "2", "search_count": 10, "zero_bonus_rate_pct": 20.0},
                    {"bucket": "3", "search_count": 0, "zero_bonus_rate_pct": 0.0},
                    {"bucket": "4+", "search_count": 0, "zero_bonus_rate_pct": 0.0},
                ],
            },
            "activity_israel_time": {
                "by_hour": [{"hour": h, "searches": 1} for h in range(24)],
                "tuesday_comparison": {
                    "tuesday_searches": 3,
                    "non_tuesday_avg_searches": 2.0,
                    "tuesday_lift_pct": 50.0,
                },
            },
            "system_health": {
                "is_inventory_stale": False,
                "last_sync_age_hours": 1.0,
                "feedback": {
                    "total_in_range": 0,
                    "by_category": {"bug": 0, "idea": 0, "general": 0},
                    "failed_deliveries": 0,
                },
            },
        }
        return summary, funnel, zero_results, alerts, audience

    def _assert_briefing_schema_and_invariants(self, payload: dict) -> None:
        """Validate full briefing contract, counts consistency, deterministic sort, and zero 'insights'."""
        for key in ("range", "filters", "has_sufficient_data", "sample_stats", "counts", "items"):
            self.assertIn(key, payload, f"Missing top-level key {key!r}")
        self.assertIsInstance(payload["has_sufficient_data"], bool)
        self.assertIn("visitors", payload["sample_stats"])
        self.assertIn("searches", payload["sample_stats"])

        items = payload["items"]
        self.assertIsInstance(items, list)
        counts = payload["counts"]
        self.assertEqual(counts["total"], len(items))
        self.assertEqual(counts["problem"], sum(1 for it in items if it["category"] == "problem"))
        self.assertEqual(counts["strength"], sum(1 for it in items if it["category"] == "strength"))
        self.assertEqual(counts["opportunity"], sum(1 for it in items if it["category"] == "opportunity"))
        self.assertEqual(counts["critical"], sum(1 for it in items if it["severity"] == "critical"))

        sort_keys = []
        for it in items:
            for field in (
                "id",
                "rule",
                "category",
                "severity",
                "priority",
                "title_he",
                "title_en",
                "body_he",
                "body_en",
                "action_he",
                "action_en",
                "metric_badge",
                "target_tab",
                "target_element_id",
            ):
                self.assertIn(field, it, f"Item {it.get('id')} missing {field!r}")
                if field != "priority":
                    self.assertTrue(str(it[field]).strip(), f"Item {it.get('id')} has empty {field!r}")
            self.assertIn(it["category"], self._VALID_CATEGORIES)
            self.assertIn(it["severity"], self._VALID_SEVERITIES)
            self.assertIn(it["target_tab"], self._VALID_TABS)
            sort_keys.append((self._SEVERITY_RANK[it["severity"]], int(it["priority"]), str(it["id"])))

        self.assertEqual(sort_keys, sorted(sort_keys), f"Items not sorted deterministically: {sort_keys}")
        self.assertNotIn("insights", json.dumps(payload, ensure_ascii=False).lower())

    def test_admin_analytics_briefing_endpoint_permissions_filters_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "briefing_endpoint.db"
            owner_email = "owner-briefing@gmail.com"
            reg_email = "regular-briefing@gmail.com"
            today_iso = datetime.now(UTC).date().isoformat()
            old_iso = (datetime.now(UTC).date() - timedelta(days=45)).isoformat()

            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}):
                guest = VacationPlannerTestClient(db_path=db_path)
                regular = VacationPlannerTestClient(db_path=db_path)
                owner = VacationPlannerTestClient(db_path=db_path)

                self._login_user(regular, reg_email)
                owner_sess = self._login_user(owner, owner_email)
                admin_uid = owner_sess["user"]["id"]

                # 1. Permissions: anonymous -> 401, non-admin -> 403
                self.assertEqual(guest.get("/api/v1/admin/analytics/briefing").status_code, 401)
                self.assertEqual(regular.get("/api/v1/admin/analytics/briefing").status_code, 403)

                # Seed 6 admin searches today + 6 non-admin searches 45 days ago
                with owner.router.repository.connection() as conn:
                    reg_uid = conn.execute(
                        "SELECT id FROM users WHERE email = ?", (reg_email,)
                    ).fetchone()["id"]
                    for i in range(6):
                        conn.execute(
                            """
                            INSERT INTO usage_events (
                                event_type, event_date, visitor_day_hash, user_id,
                                destination_iata, destinations_json, holiday_code,
                                is_zero_bonus_seats, metadata_json, created_at
                            ) VALUES ('search_executed', ?, ?, ?, 'ROM', '["ROM"]', 'PESACH', 1, '{"trigger":"user"}', ?)
                            """,
                            (today_iso, f"{i:032d}", admin_uid, f"{today_iso}T10:0{i}:00Z"),
                        )
                    for i in range(6):
                        conn.execute(
                            """
                            INSERT INTO usage_events (
                                event_type, event_date, visitor_day_hash, user_id,
                                destination_iata, destinations_json, holiday_code,
                                is_zero_bonus_seats, metadata_json, created_at
                            ) VALUES ('search_executed', ?, ?, ?, 'ATH', '["ATH"]', 'SUKKOT', 0, '{"trigger":"user"}', ?)
                            """,
                            (old_iso, f"a{i:031d}", reg_uid, f"{old_iso}T11:0{i}:00Z"),
                        )

                # 2. Admin 200 + private_json_headers + range=7d with exclude_admin=1 (low-volume)
                r_7d_exc = owner.get("/api/v1/admin/analytics/briefing?range=7d&exclude_admin=1")
                self.assertEqual(r_7d_exc.status_code, 200, r_7d_exc.text)
                self.assertIn("no-store", r_7d_exc.headers.get("Cache-Control", ""))
                self.assertIn("private", r_7d_exc.headers.get("Cache-Control", ""))
                self.assertIn("Cookie", r_7d_exc.headers.get("Vary", ""))
                self.assertIn("application/json", r_7d_exc.headers.get("Content-Type", ""))
                d_7d_exc = r_7d_exc.json()
                self._assert_briefing_schema_and_invariants(d_7d_exc)
                self.assertTrue(d_7d_exc["filters"]["exclude_admin"])
                self.assertEqual(d_7d_exc["range"]["key"], "7d")
                self.assertFalse(d_7d_exc["has_sufficient_data"])
                self.assertEqual(d_7d_exc["sample_stats"]["searches"], 0)

                # 3. exclude_admin=0 includes the 6 admin searches -> has_sufficient_data=True
                r_7d_inc = owner.get("/api/v1/admin/analytics/briefing?range=7d&exclude_admin=0")
                self.assertEqual(r_7d_inc.status_code, 200)
                d_7d_inc = r_7d_inc.json()
                self._assert_briefing_schema_and_invariants(d_7d_inc)
                self.assertFalse(d_7d_inc["filters"]["exclude_admin"])
                self.assertTrue(d_7d_inc["has_sufficient_data"])
                self.assertEqual(d_7d_inc["sample_stats"]["searches"], 6)

                # 4. range=all with exclude_admin=1 picks up the 6 non-admin searches from 45d ago
                r_all = owner.get("/api/v1/admin/analytics/briefing?range=all&exclude_admin=1")
                self.assertEqual(r_all.status_code, 200)
                d_all = r_all.json()
                self._assert_briefing_schema_and_invariants(d_all)
                self.assertTrue(d_all["range"]["is_all_time"])
                self.assertEqual(d_all["range"]["key"], "all")
                self.assertTrue(d_all["has_sufficient_data"])
                self.assertEqual(d_all["sample_stats"]["searches"], 6)

                # 5. Invalid range & invalid dates -> 422
                for bad_qs in (
                    "range=999d",
                    "range=invalid",
                    "start_date=not-a-date&end_date=2026-12-01",
                    "start_date=2026-12-10&end_date=2026-12-01",
                ):
                    r_bad = owner.get(f"/api/v1/admin/analytics/briefing?{bad_qs}")
                    self.assertEqual(r_bad.status_code, 422, f"Expected 422 for {bad_qs!r}, got {r_bad.status_code}")

    def test_briefing_low_volume_guard_sorting_and_none_resilience(self) -> None:
        from backend.app.analytics_service import build_analytics_briefing

        # 1. None & empty dict resilience
        for args in (
            (None, None, None, None, None),
            ({}, {}, {}, {}, {}),
        ):
            res = build_analytics_briefing(*args)
            self._assert_briefing_schema_and_invariants(res)
            self.assertFalse(res["has_sufficient_data"])
            self.assertEqual(res["items"], [])
            self.assertEqual(res["counts"], {"total": 0, "problem": 0, "strength": 0, "opportunity": 0, "critical": 0})

        # 2. Low-volume guard (visitors=4, searches=4 -> False):
        #    suppresses trend rules (3-6, 8-12) while keeping operational rules (1, 2, 7)
        s, f, z, al, au = self._base_inputs()
        s["kpis"].update(
            {
                "unique_organic_visitors": 4,
                "unique_visitor_days": 4,
                "total_searches": 4,
                "zero_bonus_rate_pct": 80.0,
                "guest_share_pct": 95.0,
                "engaged_rate_pct": 90.0,
                "elal_clicks_from_alerts": 3,
            }
        )
        au["system_health"]["is_inventory_stale"] = True
        au["system_health"]["last_sync_age_hours"] = 30.0
        au["system_health"]["feedback"]["by_category"]["bug"] = 2
        al["deliveries_in_range"].update({"sent": 5, "failed_smtp": 1, "smtp_attempted": 6, "smtp_success_rate_pct": 83.3})
        al["attribution_funnel"]["elal_clicks_from_alerts_total"] = 3
        au["activity_israel_time"]["tuesday_comparison"].update({"tuesday_searches": 15, "tuesday_lift_pct": 80.0})

        res_lv = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(res_lv)
        self.assertFalse(res_lv["has_sufficient_data"])
        lv_rules = [it["rule"] for it in res_lv["items"]]
        self.assertEqual(lv_rules, ["stale_inventory", "smtp_failures", "bug_reports_received"])
        self.assertEqual(res_lv["counts"]["critical"], 2)

        # 3. Sufficient data boundary: visitors=5, searches=0 -> True; visitors=0, searches=5 -> True
        for vis, srch in ((5, 0), (0, 5)):
            s2, f2, z2, al2, au2 = self._base_inputs()
            s2["kpis"]["unique_organic_visitors"] = vis
            s2["kpis"]["unique_visitor_days"] = vis
            s2["kpis"]["total_searches"] = srch
            res_ok = build_analytics_briefing(s2, f2, z2, al2, au2)
            self.assertTrue(res_ok["has_sufficient_data"], f"Expected sufficient data for ({vis}, {srch})")

        # 4. Baseline triggers 0 rules
        res_clean = build_analytics_briefing(*self._base_inputs())
        self._assert_briefing_schema_and_invariants(res_clean)
        self.assertTrue(res_clean["has_sufficient_data"])
        self.assertEqual(res_clean["items"], [])

    def test_briefing_rules_1_through_7_problems_and_boundaries(self) -> None:
        from backend.app.analytics_service import build_analytics_briefing

        # --- Rule 1: stale_inventory (with age & with None sync age & missing system_health) ---
        s, f, z, al, au = self._base_inputs()
        au["system_health"]["is_inventory_stale"] = True
        au["system_health"]["last_sync_age_hours"] = 27.4
        r1 = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(r1)
        self.assertEqual([i["rule"] for i in r1["items"]], ["stale_inventory"])
        self.assertEqual(r1["items"][0]["severity"], "critical")
        self.assertEqual(r1["items"][0]["target_tab"], "audience")
        self.assertEqual(r1["items"][0]["target_element_id"], "atc-system-health-panel")
        self.assertIn("27.4", r1["items"][0]["metric_badge"])

        au["system_health"]["last_sync_age_hours"] = None
        r1_none = build_analytics_briefing(s, f, z, al, au)
        self.assertEqual(r1_none["items"][0]["metric_badge"], "No sync")

        au.pop("system_health")
        self.assertEqual(build_analytics_briefing(s, f, z, al, au)["items"], [])

        # --- Rule 2: smtp_failures (warning, critical by count, critical by rate, non-trigger boundary) ---
        smtp_cases = [
            # (failed, attempted, rate, expected_sev)
            (1, 20, 95.0, "warning"),       # failed > 0 -> warning
            (0, 20, 94.9, "warning"),       # rate < 95 -> warning
            (3, 100, 97.0, "critical"),     # failed >= 3 -> critical
            (1, 5, 80.0, "critical"),       # rate < 85 -> critical
            (0, 20, 95.0, None),            # healthy boundary -> no trigger
            (0, 0, None, None),             # zero attempts -> no trigger
        ]
        for failed, att, rate, exp_sev in smtp_cases:
            s, f, z, al, au = self._base_inputs()
            al["deliveries_in_range"].update(
                {"sent": max(0, att - failed), "failed_smtp": failed, "smtp_attempted": att, "smtp_success_rate_pct": rate}
            )
            res = build_analytics_briefing(s, f, z, al, au)
            self._assert_briefing_schema_and_invariants(res)
            smtp_items = [i for i in res["items"] if i["rule"] == "smtp_failures"]
            if exp_sev is None:
                self.assertEqual(smtp_items, [], f"Unexpected smtp_failures for {(failed, att, rate)}")
            else:
                self.assertEqual(len(smtp_items), 1)
                self.assertEqual(smtp_items[0]["severity"], exp_sev)
                self.assertEqual(smtp_items[0]["target_tab"], "alerts")
                self.assertEqual(smtp_items[0]["target_element_id"], "atc-alerts-smtp-panel")

        # --- Rule 3: funnel_bottleneck (all 3 steps, worst drop wins, drop_off_pct omission fallback, non-trigger) ---
        # Step 1->2 triggers (drop 70%) AND step 2->3 triggers (< 12% threshold -> drop 90%) -> step 2->3 wins!
        s, f, z, al, au = self._base_inputs()
        f["ordered_steps"] = [
            {"event_type": "page_visit", "count": 100, "step_conversion_pct": 100.0},
            {"event_type": "search_executed", "count": 30, "step_conversion_pct": 30.0},  # drop 70% (omitted drop_off_pct!)
            {"event_type": "open_proposal", "count": 3, "step_conversion_pct": 10.0},      # drop 90% (< 12.0% threshold!)
            {"event_type": "gmail_signin", "count": 2, "step_conversion_pct": 66.7},
            {"event_type": "outbound_booking_click", "count": 1, "step_conversion_pct": 33.3},  # s3.count=3 < 10 -> ineligible
        ]
        r3 = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(r3)
        fb_items = [i for i in r3["items"] if i["rule"] == "funnel_bottleneck"]
        self.assertEqual(len(fb_items), 1)
        self.assertEqual(fb_items[0]["target_tab"], "overview")
        self.assertEqual(fb_items[0]["target_element_id"], "atc-funnel-panel")
        self.assertIn("90", fb_items[0]["metric_badge"])

        # Healthy Step 2->3 rate (15.2% >= 12.0% threshold) MUST NOT fire a false bottleneck alarm
        s, f, z, al, au = self._base_inputs()
        f["ordered_steps"] = [
            {"event_type": "page_visit", "count": 200, "step_conversion_pct": 100.0},
            {"event_type": "search_executed", "count": 100, "step_conversion_pct": 50.0},
            {"event_type": "open_proposal", "count": 15, "step_conversion_pct": 15.2},
            {"event_type": "gmail_signin", "count": 10, "step_conversion_pct": 5.0},
            {"event_type": "outbound_booking_click", "count": 6, "step_conversion_pct": 40.0},
        ]
        self.assertEqual(
            [i for i in build_analytics_briefing(s, f, z, al, au)["items"] if i["rule"] == "funnel_bottleneck"],
            [],
        )

        # Step 3->5 triggers when s3.count >= 10 and s5.step_conversion_pct < 20
        s, f, z, al, au = self._base_inputs()
        f["ordered_steps"][2]["count"] = 12
        f["ordered_steps"][4] = {"event_type": "outbound_booking_click", "count": 1, "step_conversion_pct": 8.3}
        r3_s5 = build_analytics_briefing(s, f, z, al, au)
        fb_s5 = [i for i in r3_s5["items"] if i["rule"] == "funnel_bottleneck"]
        self.assertEqual(len(fb_s5), 1)
        self.assertIn("91.7", fb_s5[0]["metric_badge"])

        # Non-trigger boundary: s1.count == 14 (< 15), s2.step_conversion == 35.0
        s, f, z, al, au = self._base_inputs()
        f["ordered_steps"][0]["count"] = 14
        f["ordered_steps"][1] = {"event_type": "search_executed", "count": 2, "step_conversion_pct": 14.3, "drop_off_pct": 85.7}
        self.assertEqual([i for i in build_analytics_briefing(s, f, z, al, au)["items"] if i["rule"] == "funnel_bottleneck"], [])

        # --- Rule 4: high_zero_bonus (formatted hotspot with NO raw enum codes, ANYWHERE skip, empty items fallback) ---
        s, f, z, al, au = self._base_inputs()
        s["kpis"]["total_searches"] = 10
        s["kpis"]["zero_bonus_rate_pct"] = 45.0
        z["items"] = [
            {"destination_iata": "ANYWHERE", "holiday_code": "PESACH", "zero_searches_count": 9},
            {"destination_iata": "ROM", "holiday_code": "SUMMER_JUNE_20_30", "zero_searches_count": 6},
        ]
        r4 = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(r4)
        zb_items = [i for i in r4["items"] if i["rule"] == "high_zero_bonus"]
        self.assertEqual(len(zb_items), 1)
        self.assertEqual(zb_items[0]["target_tab"], "overview")
        self.assertEqual(zb_items[0]["target_element_id"], "atc-zero-results-panel")
        self.assertIn("ROM", zb_items[0]["body_he"])
        self.assertNotIn("SUMMER_JUNE_20_30", zb_items[0]["body_he"])
        self.assertNotIn("SUMMER_JUNE_20_30", zb_items[0]["body_en"])
        self.assertNotIn("PESACH", zb_items[0]["body_he"])

        # Empty zero_results.items fallback
        z["items"] = []
        r4_empty = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(r4_empty)
        self.assertEqual(len([i for i in r4_empty["items"] if i["rule"] == "high_zero_bonus"]), 1)

        # Non-trigger boundary: total_searches=9 or zero_bonus_rate_pct=44.9
        for tot, pct in ((9, 60.0), (15, 44.9)):
            s2, f2, z2, al2, au2 = self._base_inputs()
            s2["kpis"]["total_searches"] = tot
            s2["kpis"]["zero_bonus_rate_pct"] = pct
            self.assertEqual([i for i in build_analytics_briefing(s2, f2, z2, al2, au2)["items"] if i["rule"] == "high_zero_bonus"], [])

        # --- Rule 5: large_party_friction (exact boundary large_searches=2 at total=10 & gap=15%) ---
        s, f, z, al, au = self._base_inputs()
        au["search_profile"]["party_size_split"] = [
            {"bucket": "1", "search_count": 3, "zero_bonus_rate_pct": 20.0},
            {"bucket": "2", "search_count": 5, "zero_bonus_rate_pct": 20.0},
            {"bucket": "3", "search_count": 1, "zero_bonus_rate_pct": 30.0},
            {"bucket": "4+", "search_count": 1, "zero_bonus_rate_pct": 40.0},  # weighted large = 35.0% vs small = 20.0% (gap 15.0%)
        ]
        r5 = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(r5)
        lp_items = [i for i in r5["items"] if i["rule"] == "large_party_friction"]
        self.assertEqual(len(lp_items), 1)
        self.assertEqual(lp_items[0]["target_tab"], "audience")
        self.assertEqual(lp_items[0]["target_element_id"], "atc-search-profile-panel")
        self.assertIn("2+", lp_items[0]["body_he"] + lp_items[0]["body_en"])

        # Non-trigger boundaries: total=9, gap=14.9, large_share < 20%
        au["search_profile"]["party_size_split"][3]["zero_bonus_rate_pct"] = 39.0  # weighted large 34.5 -> gap 14.5 < 15
        self.assertEqual([i for i in build_analytics_briefing(s, f, z, al, au)["items"] if i["rule"] == "large_party_friction"], [])

        # --- Rule 6: low_alert_engagement (measured v3 vs legacy historical suppression) ---
        alert_cases = [
            # (attribution_funnel overrides, should_trigger)
            ({"emails_sent": 5, "emails_sent_measured": 5, "email_opens": 0, "measured_open_rate_pct": 0.0, "elal_clicks_from_alerts_total": 0, "has_legacy_unattributed_data": True}, True),
            ({"emails_sent": 10, "emails_sent_measured": 10, "email_opens": 1, "measured_open_rate_pct": 10.0, "elal_clicks_from_alerts_total": 2}, True),
            ({"emails_sent": 10, "emails_sent_measured": 10, "email_opens": 5, "measured_open_rate_pct": 50.0, "elal_clicks_from_alerts_total": 0}, True),
            ({"emails_sent": 10, "emails_sent_measured": 10, "email_opens": 2, "measured_open_rate_pct": 20.0, "elal_clicks_from_alerts_total": 1}, False),
            ({"emails_sent": 20, "emails_sent_measured": 0, "email_opens": 0, "measured_open_rate_pct": None, "elal_clicks_from_alerts_total": 0, "has_legacy_unattributed_data": True}, False),
            ({"emails_sent": 4, "emails_sent_measured": 4, "email_opens": 0, "measured_open_rate_pct": 0.0, "elal_clicks_from_alerts_total": 0}, False),
        ]
        for af_upd, should_fire in alert_cases:
            s, f, z, al, au = self._base_inputs()
            al["attribution_funnel"].update(af_upd)
            res = build_analytics_briefing(s, f, z, al, au)
            self._assert_briefing_schema_and_invariants(res)
            lae = [i for i in res["items"] if i["rule"] == "low_alert_engagement"]
            self.assertEqual(len(lae), 1 if should_fire else 0, f"Mismatch for {af_upd}")
            if should_fire:
                self.assertEqual(lae[0]["target_tab"], "alerts")
                self.assertEqual(lae[0]["target_element_id"], "atc-alerts-attribution-panel")

        # Synthetic fallback (without emails_sent_measured key) respects legacy flag
        s, f, z, al, au = self._base_inputs()
        al["attribution_funnel"] = {
            "emails_sent": 12,
            "email_opens": 0,
            "email_open_rate_pct": 0.0,
            "elal_clicks_from_alerts_total": 0,
            "elal_clicks_breakdown": {"from_email": 0, "from_in_app": 0, "legacy_hunter": 0},
            "has_legacy_unattributed_data": True,
        }
        self.assertEqual([i for i in build_analytics_briefing(s, f, z, al, au)["items"] if i["rule"] == "low_alert_engagement"], [])

        # --- Rule 7: bug_reports_received (bug > 0 OR failed_deliveries > 0; ideas/general alone do not fire) ---
        for bug_c, idea_c, fail_c, exp in ((1, 0, 0, True), (0, 0, 1, True), (0, 5, 0, False)):
            s, f, z, al, au = self._base_inputs()
            au["system_health"]["feedback"] = {
                "total_in_range": bug_c + idea_c,
                "by_category": {"bug": bug_c, "idea": idea_c, "general": 0},
                "failed_deliveries": fail_c,
            }
            res = build_analytics_briefing(s, f, z, al, au)
            self._assert_briefing_schema_and_invariants(res)
            bugs = [i for i in res["items"] if i["rule"] == "bug_reports_received"]
            self.assertEqual(len(bugs), 1 if exp else 0)
            if exp:
                self.assertEqual(bugs[0]["target_tab"], "audience")
                self.assertEqual(bugs[0]["target_element_id"], "atc-system-health-panel")

    def test_briefing_rules_8_through_12_strengths_and_opportunities(self) -> None:
        from backend.app.analytics_service import build_analytics_briefing

        # --- Rule 8: top_converting_dest (excludes ANYWHERE; >=15% OR >=1.5x avg; respects >=5 searches) ---
        s, f, z, al, au = self._base_inputs()
        s["popular_destinations"] = [
            {"destination_iata": "ANYWHERE", "is_anywhere_bucket": 1, "search_count": 30, "outbound_clicks": 20, "booking_conversion_pct": 66.7},
            {"destination_iata": "PAR", "is_anywhere_bucket": 0, "search_count": 4, "outbound_clicks": 4, "booking_conversion_pct": 100.0},  # <5 searches
            {"destination_iata": "ATH", "is_anywhere_bucket": 0, "search_count": 10, "outbound_clicks": 2, "booking_conversion_pct": 20.0},
            {"destination_iata": "ROM", "is_anywhere_bucket": 0, "search_count": 20, "outbound_clicks": 1, "booking_conversion_pct": 5.0},
        ]
        r8 = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(r8)
        tcd = [i for i in r8["items"] if i["rule"] == "top_converting_dest"]
        self.assertEqual(len(tcd), 1)
        self.assertEqual(tcd[0]["category"], "strength")
        self.assertEqual(tcd[0]["target_tab"], "overview")
        self.assertEqual(tcd[0]["target_element_id"], "atc-popular-destinations-panel")
        self.assertIn("ATH", tcd[0]["body_he"] + tcd[0]["body_en"])

        # Test <15% but >=1.5x average (avg = 4/100 = 4%, LON = 10% >= 6%)
        s, f, z, al, au = self._base_inputs()
        s["popular_destinations"] = [
            {"destination_iata": "LON", "is_anywhere_bucket": 0, "search_count": 20, "outbound_clicks": 2, "booking_conversion_pct": 10.0},
            {"destination_iata": "ROM", "is_anywhere_bucket": 0, "search_count": 80, "outbound_clicks": 2, "booking_conversion_pct": 2.5},
        ]
        r8_rel = build_analytics_briefing(s, f, z, al, au)
        self.assertEqual(len([i for i in r8_rel["items"] if i["rule"] == "top_converting_dest"]), 1)

        # --- Rule 9: hunter_driving_bookings (clicks -> attribution panel; rescue-only -> inventory panel) ---
        s, f, z, al, au = self._base_inputs()
        al["attribution_funnel"]["elal_clicks_from_alerts_total"] = 3
        r9_clk = build_analytics_briefing(s, f, z, al, au)
        h9 = [i for i in r9_clk["items"] if i["rule"] == "hunter_driving_bookings"]
        self.assertEqual(len(h9), 1)
        self.assertEqual(h9[0]["target_tab"], "alerts")
        self.assertEqual(h9[0]["target_element_id"], "atc-alerts-attribution-panel")

        s, f, z, al, au = self._base_inputs()
        al["alerts_inventory"].update({"zero_bonus_rescue_rate_pct": 12.5, "created_from_zero_bonus_in_range": 2})
        r9_resc = build_analytics_briefing(s, f, z, al, au)
        h9r = [i for i in r9_resc["items"] if i["rule"] == "hunter_driving_bookings"]
        self.assertEqual(len(h9r), 1)
        self.assertEqual(h9r[0]["target_tab"], "alerts")
        self.assertEqual(h9r[0]["target_element_id"], "atc-alerts-inventory-panel")

        # --- Rule 10: tuesday_deal_lift (>=10 searches & >=20% lift) ---
        for tue_s, lift, exp in ((10, 20.0, True), (9, 50.0, False), (15, 19.9, False), (15, None, False)):
            s, f, z, al, au = self._base_inputs()
            au["activity_israel_time"]["tuesday_comparison"].update({"tuesday_searches": tue_s, "tuesday_lift_pct": lift})
            res = build_analytics_briefing(s, f, z, al, au)
            tdl = [i for i in res["items"] if i["rule"] == "tuesday_deal_lift"]
            self.assertEqual(len(tdl), 1 if exp else 0, f"Mismatch for tue=({tue_s}, {lift})")
            if exp:
                self.assertEqual(tdl[0]["target_tab"], "audience")
                self.assertEqual(tdl[0]["target_element_id"], "atc-israel-time-panel")

        # --- Rule 11: strong_engagement_or_loyalty (3 independent signals + exact organic denominator) ---
        # (a) Engaged rate with unique_organic_visitors=9 and visitor_days=20 must NOT fire
        s, f, z, al, au = self._base_inputs()
        s["kpis"].update({"unique_organic_visitors": 9, "unique_visitor_days": 20, "engaged_rate_pct": 80.0})
        self.assertEqual([i for i in build_analytics_briefing(s, f, z, al, au)["items"] if i["rule"] == "strong_engagement_or_loyalty"], [])

        # (a) Engaged rate >= 55% with unique_organic_visitors >= 10 -> overview / atc-kpi-engaged-users
        s["kpis"]["unique_organic_visitors"] = 10
        r11_a = build_analytics_briefing(s, f, z, al, au)
        sig_a = [i for i in r11_a["items"] if i["rule"] == "strong_engagement_or_loyalty"]
        self.assertEqual(len(sig_a), 1)
        self.assertEqual((sig_a[0]["target_tab"], sig_a[0]["target_element_id"]), ("overview", "atc-kpi-engaged-users"))

        # (b) Opt-in >= 40% with registered >= 5 -> audience / atc-kpi-users-optin
        s, f, z, al, au = self._base_inputs()
        au["users"] = {"total_registered": 5, "notifications_opt_in_pct": 40.0}
        r11_b = build_analytics_briefing(s, f, z, al, au)
        sig_b = [i for i in r11_b["items"] if i["rule"] == "strong_engagement_or_loyalty"]
        self.assertEqual(len(sig_b), 1)
        self.assertEqual((sig_b[0]["target_tab"], sig_b[0]["target_element_id"]), ("audience", "atc-kpi-users-optin"))

        # (c) PWA >= 15% with tracked_visits >= 10 -> audience / atc-browsers-pwa-panel
        s, f, z, al, au = self._base_inputs()
        au["pwa_split"] = {"tracked_visits": 10, "pwa_share_pct": 15.0}
        r11_c = build_analytics_briefing(s, f, z, al, au)
        sig_c = [i for i in r11_c["items"] if i["rule"] == "strong_engagement_or_loyalty"]
        self.assertEqual(len(sig_c), 1)
        self.assertEqual((sig_c[0]["target_tab"], sig_c[0]["target_element_id"]), ("audience", "atc-browsers-pwa-panel"))

        # --- Rule 12: growth_opportunities (each sub-opportunity + max-2 cap + midnight wrap) ---
        # (a) guest_share >= 75% with total_searches >= 20
        s, f, z, al, au = self._base_inputs()
        s["kpis"].update({"total_searches": 20, "guest_share_pct": 75.0})
        r12_a = build_analytics_briefing(s, f, z, al, au)
        g_a = [i for i in r12_a["items"] if i["rule"] == "growth_opportunities"]
        self.assertEqual([i["id"] for i in g_a], ["growth_guest_conversion"])
        self.assertEqual((g_a[0]["target_tab"], g_a[0]["target_element_id"]), ("overview", "atc-kpi-total-searches"))

        # (b1) in-app > email_enabled with live_alerts >= 3 -> alerts / atc-alerts-inventory-panel
        s, f, z, al, au = self._base_inputs()
        al["alerts_inventory"].update({"active": 2, "triggered": 1, "in_app_only_count": 2, "email_enabled_count": 1})
        r12_b1 = build_analytics_briefing(s, f, z, al, au)
        g_b1 = [i for i in r12_b1["items"] if i["rule"] == "growth_opportunities"]
        self.assertEqual([i["id"] for i in g_b1], ["growth_email_opt_in"])
        self.assertEqual((g_b1[0]["target_tab"], g_b1[0]["target_element_id"]), ("alerts", "atc-alerts-inventory-panel"))

        # (b2) low opt-in (< 30%) with registered >= 5 -> audience / atc-kpi-users-optin
        s, f, z, al, au = self._base_inputs()
        au["users"] = {"total_registered": 5, "notifications_opt_in_pct": 20.0}
        r12_b2 = build_analytics_briefing(s, f, z, al, au)
        g_b2 = [i for i in r12_b2["items"] if i["rule"] == "growth_opportunities"]
        self.assertEqual([i["id"] for i in g_b2], ["growth_email_opt_in"])
        self.assertEqual((g_b2[0]["target_tab"], g_b2[0]["target_element_id"]), ("audience", "atc-kpi-users-optin"))

        # (c) peak hour sync (test hour 0 wrap -> 23:00 + top tracked destination)
        s, f, z, al, au = self._base_inputs()
        au["activity_israel_time"]["by_hour"][0]["searches"] = 8
        al["top_tracked_destinations"] = [{"destination_iata": "ROM", "alerts_count": 5}]
        r12_c = build_analytics_briefing(s, f, z, al, au)
        g_c = [i for i in r12_c["items"] if i["rule"] == "growth_opportunities"]
        self.assertEqual([i["id"] for i in g_c], ["growth_sync_timing"])
        self.assertEqual((g_c[0]["target_tab"], g_c[0]["target_element_id"]), ("audience", "atc-israel-time-panel"))
        self.assertIn("23:00", g_c[0]["action_he"] + g_c[0]["body_he"])
        self.assertIn("ROM", g_c[0]["body_he"] + g_c[0]["action_he"])

        # All 3 opportunities qualifying simultaneously -> strictly capped at 2 by priority!
        s, f, z, al, au = self._base_inputs()
        s["kpis"].update({"total_searches": 25, "guest_share_pct": 85.0})
        au["users"] = {"total_registered": 10, "notifications_opt_in_pct": 10.0}
        au["activity_israel_time"]["by_hour"][20]["searches"] = 12
        r12_cap = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(r12_cap)
        g_cap = [i for i in r12_cap["items"] if i["rule"] == "growth_opportunities"]
        self.assertEqual(len(g_cap), 2)
        self.assertEqual([i["id"] for i in g_cap], ["growth_guest_conversion", "growth_email_opt_in"])

    def test_alerts_analytics_measured_open_rate_v3_vs_legacy_cohort(self) -> None:
        """Verify emails_sent_measured & measured_open_rate_pct avoid legacy distortion while catching real 0%-open v3 cohorts."""
        owner_email = "owner-measured@gmail.com"
        today_d = datetime.now(UTC).date()
        today_iso = today_d.isoformat()
        legacy_iso = (today_d - timedelta(days=20)).isoformat()

        def _seed_user_and_alert(conn: sqlite3.Connection, uid: str = "u-meas") -> None:
            conn.execute(
                "INSERT INTO users (id, google_sub, email, display_name, notification_email) VALUES (?, ?, ?, 'UM', ?)",
                (uid, f"sub-{uid}", f"{uid}@example.com", f"{uid}@example.com"),
            )
            conn.execute(
                """
                INSERT INTO saved_alerts (
                    id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                    date_selection_mode, window_start_date, window_end_date,
                    unsubscribe_token_sha256, status, notify_email, created_at
                ) VALUES ('al-1', ?, '["ROM"]', '["FCO"]', 'SPECIFIC_DATES', '2027-04-01', '2027-04-15', ?, 'ACTIVE', 1, ?)
                """,
                (uid, "9" * 64, f"{legacy_iso}T08:00:00Z"),
            )

        def _seed_searches(conn: sqlite3.Connection, count: int, ev_date: str) -> None:
            for i in range(count):
                conn.execute(
                    """
                    INSERT INTO usage_events (
                        event_type, event_date, visitor_day_hash, user_id,
                        destination_iata, destinations_json, is_zero_bonus_seats, metadata_json, created_at
                    ) VALUES ('search_executed', ?, ?, 'u-meas', 'ROM', '["ROM"]', 0, '{"trigger":"user"}', ?)
                    """,
                    (ev_date, f"s{i:031d}", f"{ev_date}T09:0{i % 10}:00Z"),
                )

        # Case A: Pure legacy DB (6 SENT deliveries, zero v3 markers) -> emails_sent_measured=0, NO low_alert_engagement
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            {"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}
        ):
            owner = VacationPlannerTestClient(db_path=Path(tmpdir) / "legacy_cohort.db")
            self._login_user(owner, owner_email)
            with owner.router.repository.connection() as conn:
                _seed_user_and_alert(conn)
                _seed_searches(conn, 6, legacy_iso)
                for i in range(6):
                    conn.execute(
                        """
                        INSERT INTO alert_deliveries (id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at)
                        VALUES (?, 'al-1', 'u-meas', ?, '[]', 'SENT', ?)
                        """,
                        (f"d-leg-{i}", f"fp-leg-{i}", f"{legacy_iso}T10:0{i}:00Z"),
                    )
            al_a = owner.get("/api/v1/admin/analytics/alerts?range=30d&exclude_admin=1").json()
            af_a = al_a["attribution_funnel"]
            self.assertEqual(af_a["emails_sent"], 6)
            self.assertEqual(af_a["emails_sent_measured"], 0)
            self.assertIsNone(af_a["measured_open_rate_pct"])
            br_a = owner.get("/api/v1/admin/analytics/briefing?range=30d&exclude_admin=1").json()
            self.assertNotIn("low_alert_engagement", [i["rule"] for i in br_a["items"]])

        # Case B: Live v3 0%-open cohort (5 SENT today + v3 referrer_host marker today + 0 opens) -> DOES trigger low_alert_engagement!
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            {"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}
        ):
            owner = VacationPlannerTestClient(db_path=Path(tmpdir) / "v3_zero_open.db")
            self._login_user(owner, owner_email)
            with owner.router.repository.connection() as conn:
                _seed_user_and_alert(conn)
                _seed_searches(conn, 6, today_iso)
                conn.execute(
                    """
                    INSERT INTO usage_events (event_type, event_date, visitor_day_hash, user_id, referrer_host, ua_family, metadata_json, created_at)
                    VALUES ('page_visit', ?, ?, 'u-meas', 'google.com', 'chrome', '{}', ?)
                    """,
                    (today_iso, "v" * 32, f"{today_iso}T08:00:00Z"),
                )
                for i in range(5):
                    conn.execute(
                        """
                        INSERT INTO alert_deliveries (id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at)
                        VALUES (?, 'al-1', 'u-meas', ?, '[]', 'SENT', ?)
                        """,
                        (f"d-v3-{i}", f"fp-v3-{i}", f"{today_iso}T10:0{i}:00Z"),
                    )
            al_b = owner.get("/api/v1/admin/analytics/alerts?range=30d&exclude_admin=1").json()
            af_b = al_b["attribution_funnel"]
            self.assertEqual(af_b["emails_sent_measured"], 5)
            self.assertEqual(af_b["measured_open_rate_pct"], 0.0)
            br_b = owner.get("/api/v1/admin/analytics/briefing?range=30d&exclude_admin=1").json()
            self.assertIn("low_alert_engagement", [i["rule"] for i in br_b["items"]])

        # Case C: Mixed legacy (10 old) + live v3 (5 today, 2 opens, 1 click) -> raw open rate 13.3% (<15%),
        #         but measured_open_rate_pct == 40.0% -> must NOT falsely fire low_alert_engagement!
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            {"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}
        ):
            owner = VacationPlannerTestClient(db_path=Path(tmpdir) / "mixed_cohort.db")
            self._login_user(owner, owner_email)
            with owner.router.repository.connection() as conn:
                _seed_user_and_alert(conn)
                _seed_searches(conn, 6, today_iso)
                for i in range(10):
                    conn.execute(
                        """
                        INSERT INTO alert_deliveries (id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at)
                        VALUES (?, 'al-1', 'u-meas', ?, '[]', 'SENT', ?)
                        """,
                        (f"d-old-{i}", f"fp-old-{i}", f"{legacy_iso}T10:{i:02d}:00Z"),
                    )
                for i in range(5):
                    conn.execute(
                        """
                        INSERT INTO alert_deliveries (id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at)
                        VALUES (?, 'al-1', 'u-meas', ?, '[]', 'SENT', ?)
                        """,
                        (f"d-new-{i}", f"fp-new-{i}", f"{today_iso}T10:{i:02d}:00Z"),
                    )
                for i in range(2):
                    conn.execute(
                        """
                        INSERT INTO usage_events (event_type, event_date, visitor_day_hash, user_id, metadata_json, created_at)
                        VALUES ('alert_opened', ?, ?, 'u-meas', '{"alert_id":"al-1","src":"email"}', ?)
                        """,
                        (today_iso, f"o{i:031d}", f"{today_iso}T11:0{i}:00Z"),
                    )
                conn.execute(
                    """
                    INSERT INTO usage_events (event_type, event_date, visitor_day_hash, user_id, proposal_id, outbound_target, metadata_json, created_at)
                    VALUES ('outbound_booking_click', ?, ?, 'u-meas', 'hunter-al-1', 'ELAL_BOOKING', '{"source":"hunter_alert","alert_entry_source":"email"}', ?)
                    """,
                    (today_iso, "c" * 32, f"{today_iso}T11:10:00Z"),
                )
            al_c = owner.get("/api/v1/admin/analytics/alerts?range=30d&exclude_admin=1").json()
            af_c = al_c["attribution_funnel"]
            self.assertEqual(af_c["emails_sent"], 15)
            self.assertEqual(af_c["emails_sent_measured"], 5)
            self.assertEqual(af_c["email_open_rate_pct"], 13.3)
            self.assertEqual(af_c["measured_open_rate_pct"], 40.0)
            br_c = owner.get("/api/v1/admin/analytics/briefing?range=30d&exclude_admin=1").json()
            self.assertNotIn("low_alert_engagement", [i["rule"] for i in br_c["items"]])

    def test_briefing_and_tooltip_glossary_static_invariants(self) -> None:
        """Bi-directional glossary check, briefing target_element_id DOM coverage, desktop-only CSS, and zero 'insights'."""
        from backend.app.analytics_service import build_analytics_briefing

        repo_root = Path(__file__).resolve().parents[1]
        index_html = (repo_root / "frontend/index.html").read_text(encoding="utf-8")
        m6_js = (repo_root / "frontend/src/m6_features.js").read_text(encoding="utf-8")
        m6_css = (repo_root / "frontend/src/styles/m6_features.css").read_text(encoding="utf-8")

        # 1. Hard regression constraint: zero occurrences of 'insights' (case-insensitive)
        for name, content in (
            ("frontend/index.html", index_html),
            ("frontend/src/m6_features.js", m6_js),
            ("frontend/src/styles/m6_features.css", m6_css),
        ):
            self.assertNotIn("insights", content.lower(), f"Forbidden 'insights' string found in {name}")

        # 2. Required briefing & tooltip tokens in JS
        for tok in (
            "/api/v1/admin/analytics/briefing",
            "atc-tab-briefing",
            "atc-tabpanel-briefing",
            "atc-floating-tooltip",
            "ATC_METRIC_GLOSSARY",
            "ATC_FUNNEL_STEP_TIP_KEYS",
        ):
            self.assertIn(tok, m6_js, f"Missing required token {tok!r} in frontend/src/m6_features.js")

        # 3. Parse ATC_METRIC_GLOSSARY & verify non-empty HE + EN fields for every key
        glossary_block = _extract_js_brace_block(m6_js, r"(?:const|let|var)\s+ATC_METRIC_GLOSSARY\s*=\s*\{")
        glossary_entries = _extract_top_level_js_object_entries(glossary_block)
        glossary_keys = set(glossary_entries.keys())
        self.assertGreaterEqual(len(glossary_keys), 35, f"Expected >=35 glossary entries, got {len(glossary_keys)}")

        for gkey, raw_entry in glossary_entries.items():
            lang_blocks = _extract_top_level_js_object_entries(raw_entry)
            for lang in ("he", "en"):
                self.assertIn(lang, lang_blocks, f"Glossary key {gkey!r} missing {lang!r} block")
                fields = _extract_top_level_js_object_entries(lang_blocks[lang])
                for req_f in ("title", "what", "how"):
                    self.assertIn(req_f, fields, f"Glossary key {gkey!r}.{lang} missing {req_f!r}")
                    val_clean = fields[req_f].strip().strip("'\"`").strip()
                    self.assertTrue(val_clean, f"Glossary key {gkey!r}.{lang}.{req_f} must be non-empty")

        # 4. Bi-directional check: every used tooltip key is in ATC_METRIC_GLOSSARY AND zero orphan glossary keys
        funnel_map_block = _extract_js_brace_block(m6_js, r"(?:const|let|var)\s+ATC_FUNNEL_STEP_TIP_KEYS\s*=\s*\{")
        funnel_map_entries = _extract_top_level_js_object_entries(funnel_map_block)
        funnel_tip_keys = {v.strip().strip("'\"") for v in funnel_map_entries.values()}

        attr_tip_keys = {
            k for k in re.findall(r"""data-atc-tip=["']([A-Za-z0-9_]+)["']""", m6_js)
        }
        fn_tip_keys = {
            k for k in re.findall(r"""renderAtcTipBtn\(\s*["']([A-Za-z0-9_]+)["']""", m6_js)
        }
        used_keys = funnel_tip_keys | attr_tip_keys | fn_tip_keys

        missing_from_glossary = sorted(used_keys - glossary_keys)
        orphan_in_glossary = sorted(glossary_keys - used_keys)
        self.assertEqual(
            missing_from_glossary,
            [],
            f"Tooltip keys used in m6_features.js but missing from ATC_METRIC_GLOSSARY: {missing_from_glossary}",
        )
        self.assertEqual(
            orphan_in_glossary,
            [],
            f"Orphan keys in ATC_METRIC_GLOSSARY never referenced in m6_features.js: {orphan_in_glossary}",
        )

        # 5. Every target_element_id emitted across all 12 rules (+ sub-branches) exists in m6_features.js
        emitted_ids: set[str] = set()
        # Scenario 1: rules 1,2,3,4,5,6,7,8,9(clicks),10,11(engaged),12(guest+in_app)
        s, f, z, al, au = self._base_inputs()
        s["kpis"].update({"total_searches": 30, "zero_bonus_rate_pct": 60.0, "guest_share_pct": 85.0, "engaged_rate_pct": 70.0})
        s["popular_destinations"] = [{"destination_iata": "ATH", "is_anywhere_bucket": 0, "search_count": 10, "outbound_clicks": 3, "booking_conversion_pct": 30.0}]
        f["ordered_steps"][1]["step_conversion_pct"] = 20.0
        f["ordered_steps"][1]["drop_off_pct"] = 80.0
        z["items"] = [{"destination_iata": "ROM", "holiday_code": "PESACH", "zero_searches_count": 10}]
        al["deliveries_in_range"].update({"sent": 5, "failed_smtp": 2, "smtp_attempted": 7, "smtp_success_rate_pct": 71.4})
        al["alerts_inventory"].update({"active": 3, "in_app_only_count": 3, "email_enabled_count": 0})
        al["attribution_funnel"].update({"emails_sent": 10, "emails_sent_measured": 10, "email_opens": 1, "measured_open_rate_pct": 10.0, "elal_clicks_from_alerts_total": 1})
        au["search_profile"]["party_size_split"] = [
            {"bucket": "2", "search_count": 6, "zero_bonus_rate_pct": 10.0},
            {"bucket": "4+", "search_count": 4, "zero_bonus_rate_pct": 75.0},
        ]
        au["activity_israel_time"]["tuesday_comparison"].update({"tuesday_searches": 15, "tuesday_lift_pct": 40.0})
        au["system_health"]["is_inventory_stale"] = True
        au["system_health"]["feedback"]["by_category"]["bug"] = 1
        for it in build_analytics_briefing(s, f, z, al, au)["items"]:
            emitted_ids.add(it["target_element_id"])

        # Scenario 2: sub-branches 9(rescue), 11(opt-in), 12(sync_timing)
        s2, f2, z2, al2, au2 = self._base_inputs()
        al2["alerts_inventory"].update({"zero_bonus_rescue_rate_pct": 25.0, "created_from_zero_bonus_in_range": 2})
        au2["users"] = {"total_registered": 10, "notifications_opt_in_pct": 60.0}
        au2["activity_israel_time"]["by_hour"][20]["searches"] = 10
        for it in build_analytics_briefing(s2, f2, z2, al2, au2)["items"]:
            emitted_ids.add(it["target_element_id"])

        # Scenario 3: sub-branch 11(pwa) + 12(low opt-in)
        s3, f3, z3, al3, au3 = self._base_inputs()
        au3["users"] = {"total_registered": 10, "notifications_opt_in_pct": 10.0}
        au3["pwa_split"] = {"tracked_visits": 12, "pwa_share_pct": 25.0}
        for it in build_analytics_briefing(s3, f3, z3, al3, au3)["items"]:
            emitted_ids.add(it["target_element_id"])

        self.assertGreaterEqual(len(emitted_ids), 11)
        for target_id in sorted(emitted_ids):
            has_id = (f'id="{target_id}"' in m6_js) or (f"id='{target_id}'" in m6_js)
            self.assertTrue(has_id, f"Briefing target_element_id {target_id!r} not found as id=... in m6_features.js")

        # 6. Desktop-only tooltip media query check in m6_features.css
        found_desktop_only_hide = False
        for m_hdr in re.finditer(r"@media\s+([^{]+)\{", m6_css):
            cond = re.sub(r"\s+", " ", m_hdr.group(1)).lower()
            if "(hover: none)" in cond and "(pointer: coarse)" in cond and "(max-width: 768px)" in cond:
                block = _extract_js_brace_block(m6_css[m_hdr.start() :], r"@media\s+[^{]+\{")
                if ".atc-tip-btn" in block and ".atc-floating-tooltip" in block and "display: none" in block.lower():
                    found_desktop_only_hide = True
                    break
        self.assertTrue(
            found_desktop_only_hide,
            "Missing desktop-only tooltip hiding @media (hover: none), (pointer: coarse), (max-width: 768px) rule in m6_features.css",
        )
        self.assertIn(".atc-panel-pulse", m6_css)
        self.assertIn("prefers-reduced-motion", m6_css)

    def test_briefing_defensive_numeric_sanitization_and_gate2_regressions(self) -> None:
        """Gate 2 regressions: NaN/Inf/bool/negative numeric safety, CSS border-color order, and 90d low-volume guard."""
        from backend.app.analytics_service import build_analytics_briefing

        # 1. NaN / +/-Inf / "NaN" / "inf" in numeric fields never crash and always emit strict JSON (allow_nan=False)
        for bad_val in (float("nan"), float("inf"), float("-inf"), "NaN", "inf", "-inf"):
            s, f, z, al, au = self._base_inputs()
            s["kpis"]["total_searches"] = bad_val
            s["kpis"]["zero_bonus_rate_pct"] = bad_val
            f["ordered_steps"][1]["drop_off_pct"] = bad_val
            f["ordered_steps"][1]["step_conversion_pct"] = 20.0
            au["system_health"]["is_inventory_stale"] = True
            au["system_health"]["last_sync_age_hours"] = bad_val

            res = build_analytics_briefing(s, f, z, al, au)
            self._assert_briefing_schema_and_invariants(res)
            serialized = json.dumps(res, ensure_ascii=False, allow_nan=False)
            self.assertNotIn("nan", serialized.lower())
            self.assertNotIn("infinity", serialized.lower())
            stale_items = [i for i in res["items"] if i["rule"] == "stale_inventory"]
            self.assertEqual(len(stale_items), 1)
            self.assertEqual(stale_items[0]["metric_badge"], "No sync")

        # 2. bool values (e.g. {"hour": True, "searches": 10}) must NOT be coerced into int 1/0
        s, f, z, al, au = self._base_inputs()
        au["activity_israel_time"]["by_hour"] = [
            {"hour": True, "searches": 10},
            {"hour": False, "searches": 12},
            {"hour": 14, "searches": True},
        ]
        res_bool = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(res_bool)
        sync_items = [i for i in res_bool["items"] if i["id"] == "growth_sync_timing"]
        self.assertEqual(sync_items, [], f"bool hour/searches must not emit growth_sync_timing: {sync_items}")

        # 3. Negative search_count in party_size_split does not distort total_p or produce shares > 100%
        s, f, z, al, au = self._base_inputs()
        au["search_profile"]["party_size_split"] = [
            {"bucket": "1", "search_count": -10, "zero_bonus_rate_pct": 10.0},
            {"bucket": "2", "search_count": 8, "zero_bonus_rate_pct": 10.0},
            {"bucket": "3", "search_count": 5, "zero_bonus_rate_pct": 70.0},
            {"bucket": "4+", "search_count": 5, "zero_bonus_rate_pct": 80.0},
        ]
        res_neg_p = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(res_neg_p)
        lp_items = [i for i in res_neg_p["items"] if i["rule"] == "large_party_friction"]
        self.assertEqual(len(lp_items), 1)
        # Valid positive counts: small=8, large=10, total=18 -> large_share = 55.6% (never >100% from -10!)
        self.assertNotIn("125%", lp_items[0]["body_he"])
        self.assertNotIn("125%", lp_items[0]["body_en"])
        self.assertIn("55.6%", lp_items[0]["body_he"])

        # 4. Negative visitors/searches clamp cleanly to 0 in sample_stats
        s, f, z, al, au = self._base_inputs()
        s["kpis"]["unique_organic_visitors"] = -7
        s["kpis"]["unique_visitor_days"] = -3
        s["kpis"]["total_searches"] = -12
        res_neg_s = build_analytics_briefing(s, f, z, al, au)
        self._assert_briefing_schema_and_invariants(res_neg_s)
        self.assertFalse(res_neg_s["has_sufficient_data"])
        self.assertEqual(res_neg_s["sample_stats"]["visitors"], 0)
        self.assertEqual(res_neg_s["sample_stats"]["searches"], 0)

        # 5. Frontend CSS regression: border-color precedes border-inline-start-color on all 4 severity cards
        repo_root = Path(__file__).resolve().parents[1]
        m6_css = (repo_root / "frontend/src/styles/m6_features.css").read_text(encoding="utf-8")
        for sev in ("critical", "warning", "positive", "opportunity"):
            block = _extract_js_brace_block(
                m6_css, rf"\.atc-briefing-card\.is-{sev}\s*\{{"
            )
            self.assertIn("border-color:", block, f".atc-briefing-card.is-{sev} missing border-color")
            self.assertIn(
                "border-inline-start-color:",
                block,
                f".atc-briefing-card.is-{sev} missing border-inline-start-color",
            )
            self.assertLess(
                block.index("border-color:"),
                block.index("border-inline-start-color:"),
                f".atc-briefing-card.is-{sev} must declare border-color BEFORE border-inline-start-color",
            )

        # 6. Frontend JS regression: low-volume showSwitch30d guard excludes '90d', '30d', and isAllTimeRange
        m6_js = (repo_root / "frontend/src/m6_features.js").read_text(encoding="utf-8")
        m_sw = re.search(r"const\s+showSwitch30d\s*=\s*([^;]+);", m6_js)
        self.assertIsNotNone(m_sw, "Missing showSwitch30d declaration in frontend/src/m6_features.js")
        expr = m_sw.group(1)
        self.assertIn("'30d'", expr)
        self.assertIn("'90d'", expr)
        self.assertIn("isAllTimeRange", expr)

    def test_analytics_audit_8_bugfixes_regressions(self) -> None:
        """Regression tests for all 8 production analytics bugs audited across tabs 1-4."""
        from backend.app.analytics_service import build_analytics_briefing, normalize_referrer_host

        repo_root = Path(__file__).resolve().parents[1]

        # Fix #2: .atc-tip-btn overrides global button { min-height: 44px } with min-height: 0 / min-width: 0
        m6_css = (repo_root / "frontend/src/styles/m6_features.css").read_text(encoding="utf-8")
        tip_btn_block = _extract_js_brace_block(m6_css, r"\.atc-tip-btn\s*\{")
        self.assertIn("min-height: 0;", tip_btn_block)
        self.assertIn("min-width: 0;", tip_btn_block)

        # Fix #8a: Android app package referrers normalize cleanly + frontend renders legacy stored values
        self.assertEqual(normalize_referrer_host("android-app://com.google.android.gm/"), "mail.google.com")
        self.assertEqual(normalize_referrer_host("com.google.android.gm"), "mail.google.com")
        self.assertEqual(normalize_referrer_host("com.whatsapp"), "whatsapp.com")
        self.assertEqual(normalize_referrer_host("org.telegram.messenger"), "t.me")
        m6_js = (repo_root / "frontend/src/m6_features.js").read_text(encoding="utf-8")
        self.assertIn("formatReferrerDisplayLabel", m6_js)
        self.assertIn("com.google.android.gm", m6_js)

        # Fix #8b: Large counts in briefing narratives use thousand separators (e.g. 1,606 / 5,002)
        s, f, z, al, au = self._base_inputs()
        s["kpis"]["total_searches"] = 5002
        s["kpis"]["guest_share_pct"] = 93.1
        f["ordered_steps"][1]["count"] = 1606
        f["ordered_steps"][2]["count"] = 160
        f["ordered_steps"][2]["step_conversion_pct"] = 10.0
        f["ordered_steps"][2]["drop_off_pct"] = 90.0
        res_fmt = build_analytics_briefing(s, f, z, al, au)
        all_bodies = " ".join(i["body_he"] + " " + i["body_en"] for i in res_fmt["items"])
        self.assertIn("1,606", all_bodies)
        self.assertIn("5,002", all_bodies)

        # End-to-end DB tests for Fixes #3, #4, #6, #7
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "audit_8_fixes.db"
            owner_email = "owner-audit@gmail.com"
            today_iso = datetime.now(UTC).date().isoformat()
            with _EnvCtx({"VACATION_PLANNER_ADMIN_EMAILS": owner_email, "ELAL_LIVE_FETCH_ENABLED": "0"}):
                owner = VacationPlannerTestClient(db_path=db_path)
                self._login_user(owner, owner_email)

                with owner.router.repository.connection() as conn:
                    conn.execute(
                        "INSERT INTO users (id, google_sub, email, display_name, notification_email) "
                        "VALUES ('u-aud', 'sub-aud', 'uaud@example.com', 'UAud', 'uaud@example.com')"
                    )
                    conn.execute(
                        """
                        INSERT INTO saved_alerts (
                            id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                            date_selection_mode, window_start_date, window_end_date,
                            unsubscribe_token_sha256, status, notify_email, created_at
                        ) VALUES ('al-today', 'u-aud', '["LON"]', '["LHR"]', 'SPECIFIC_DATES',
                                  '2027-04-01', '2027-04-10', ?, 'ACTIVE', 1, ?)
                        """,
                        ("7" * 64, f"{today_iso}T08:00:00Z"),
                    )
                    # Fix #6: Fresh v3 day (referrer_host recorded today) + 2 SENT emails today + 0 opens
                    conn.execute(
                        """
                        INSERT INTO alert_deliveries (
                            id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at
                        ) VALUES
                            ('d-t1', 'al-today', 'u-aud', 'fp-t1', '[]', 'SENT', ?),
                            ('d-t2', 'al-today', 'u-aud', 'fp-t2', '[]', 'SENT', ?)
                        """,
                        (f"{today_iso}T09:00:00Z", f"{today_iso}T09:05:00Z"),
                    )
                    # Fix #3: Visitor visits page and signs in with Gmail WITHOUT opening a proposal first
                    conn.execute(
                        """
                        INSERT INTO usage_events (
                            event_type, event_date, visitor_day_hash, user_id, referrer_host, metadata_json, created_at
                        ) VALUES
                            ('page_visit', ?, ?, 'u-aud', 'direct', '{}', ?),
                            ('gmail_signin', ?, ?, 'u-aud', NULL, '{}', ?)
                        """,
                        (
                            today_iso, "1" * 32, f"{today_iso}T08:00:00Z",
                            today_iso, "1" * 32, f"{today_iso}T08:02:00Z",
                        ),
                    )
                    # Fix #4: 16 specific destinations (2 searches each) + 1 ANYWHERE search
                    dests_16 = [
                        "LON", "PAR", "ROM", "ATH", "NYC", "BKK", "HKT", "TYO",
                        "MIA", "BOS", "BSL", "FLL", "MAD", "BCN", "BER", "AMS",
                    ]
                    for idx, code in enumerate(dests_16):
                        for rep in range(2):
                            conn.execute(
                                """
                                INSERT INTO usage_events (
                                    event_type, event_date, visitor_day_hash, destination_iata,
                                    destinations_json, metadata_json, created_at
                                ) VALUES ('search_executed', ?, ?, ?, ?, '{"trigger":"user"}', ?)
                                """,
                                (
                                    today_iso,
                                    f"d{idx:02d}{rep:029d}",
                                    code,
                                    json.dumps([code]),
                                    f"{today_iso}T10:{idx:02d}:0{rep}Z",
                                ),
                            )
                    conn.execute(
                        """
                        INSERT INTO usage_events (
                            event_type, event_date, visitor_day_hash, destination_iata,
                            destinations_json, metadata_json, created_at
                        ) VALUES ('search_executed', ?, ?, 'ANYWHERE', '["ANYWHERE"]', '{"trigger":"user"}', ?)
                        """,
                        (today_iso, "a" * 32, f"{today_iso}T11:00:00Z"),
                    )

                # Verify Fix #3: Funnel Step 4 (gmail_signin) counts visitor directly from Step 1
                fun_1d = owner.get("/api/v1/admin/analytics/funnel?range=1d&exclude_admin=1").json()
                step_map = {st["event_type"]: st for st in fun_1d["ordered_steps"]}
                self.assertEqual(step_map["page_visit"]["count"], 1)
                self.assertEqual(step_map["open_proposal"]["count"], 0)
                self.assertEqual(step_map["gmail_signin"]["count"], 1)
                self.assertEqual(step_map["gmail_signin"]["step_conversion_pct"], 100.0)

                # Verify Fix #4: ANYWHERE preserved alongside top 15 specific destinations
                sum_1d = owner.get("/api/v1/admin/analytics/summary?range=1d&exclude_admin=1").json()
                pop_codes = [d["destination_iata"] for d in sum_1d["popular_destinations"]]
                self.assertIn("ANYWHERE", pop_codes)
                self.assertEqual(len([c for c in pop_codes if c != "ANYWHERE"]), 15)

                # Verify Fix #6: Fresh v3 day with 2 measured SENT emails & 0 opens does NOT show legacy banner
                al_1d = owner.get("/api/v1/admin/analytics/alerts?range=1d&exclude_admin=1").json()
                af_1d = al_1d["attribution_funnel"]
                self.assertEqual(af_1d["emails_sent"], 2)
                self.assertEqual(af_1d["emails_sent_measured"], 2)
                self.assertEqual(af_1d["email_opens"], 0)
                self.assertFalse(af_1d["has_legacy_unattributed_data"])

                # Verify Fix #7: tuesday_lift_pct is None on range=1d (< 7 days span)
                aud_1d = owner.get("/api/v1/admin/analytics/audience?range=1d&exclude_admin=1").json()
                self.assertIsNone(aud_1d["activity_israel_time"]["tuesday_comparison"]["tuesday_lift_pct"])

    def test_utm_attribution_ingestion_dedupe_audience_and_csv(self) -> None:
        """Verify first-party cookie-free UTM capture, PII guard, per-UTM dedupe, funnel attribution, and CSV export."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m6_utm.db"
            owner = VacationPlannerTestClient(db_path=db_path)
            vis_ad1 = VacationPlannerTestClient(db_path=db_path)
            vis_ad2 = VacationPlannerTestClient(db_path=db_path)
            vis_org = VacationPlannerTestClient(db_path=db_path)

            with _EnvCtx(
                {
                    "VACATION_PLANNER_ADMIN_EMAILS": "owner@gmail.com",
                    "VACATION_PLANNER_AUTH_TEST_MODE": "1",
                    "ELAL_LIVE_FETCH_ENABLED": "0",
                }
            ):
                self._login_user(owner, "owner@gmail.com")

                # 1. PII & type validation on UTM parameters
                r_bad_type = vis_ad1.post(
                    "/api/v1/analytics/events",
                    json={"event_type": "page_visit", "utm_source": 12345},
                    headers=_same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.11"}),
                    remote_addr="127.0.0.1",
                )
                self.assertEqual(r_bad_type.status_code, 400)
                self.assertEqual(r_bad_type.json().get("error"), "invalid_utm")

                r_pii = vis_ad1.post(
                    "/api/v1/analytics/events",
                    json={
                        "event_type": "page_visit",
                        "metadata": {"utm_source": "meta", "utm_content": "user@example.com"},
                    },
                    headers=_same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.11"}),
                    remote_addr="127.0.0.1",
                )
                self.assertEqual(r_pii.status_code, 400)
                self.assertEqual(r_pii.json().get("error"), "pii_forbidden")

                # 2. Visitor 1 arrives organically FIRST, then clicks Ad #1 (must record UTM visit!)
                #    and repeats Ad #1 immediately (must dedupe identical UTM within 30 min!)
                hdr_v1 = _same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.11"})
                self.assertEqual(
                    vis_ad1.post(
                        "/api/v1/analytics/events",
                        json={"event_type": "page_visit", "referrer_host": "direct", "metadata": {"path": "/"}},
                        headers=hdr_v1,
                        remote_addr="127.0.0.1",
                    ).status_code,
                    204,
                )
                self.assertEqual(
                    vis_ad1.post(
                        "/api/v1/analytics/events",
                        json={
                            "event_type": "page_visit",
                            "referrer_host": "l.facebook.com",
                            "metadata": {
                                "path": "/",
                                "utm_source": "Meta",
                                "utm_medium": "Paid_Social",
                                "utm_campaign": "elal_bonus_launch_v1",
                                "utm_content": "ad1_launch_pain",
                            },
                        },
                        headers=hdr_v1,
                        remote_addr="127.0.0.1",
                    ).status_code,
                    204,
                )
                # Repeat exact same UTM within 30 min -> silently deduplicated
                self.assertEqual(
                    vis_ad1.post(
                        "/api/v1/analytics/events",
                        json={
                            "event_type": "page_visit",
                            "referrer_host": "l.facebook.com",
                            "metadata": {
                                "path": "/",
                                "utm_source": "meta",
                                "utm_medium": "paid_social",
                                "utm_campaign": "elal_bonus_launch_v1",
                                "utm_content": "ad1_launch_pain",
                            },
                        },
                        headers=hdr_v1,
                        remote_addr="127.0.0.1",
                    ).status_code,
                    204,
                )

                # Visitor 1 completes downstream funnel: search -> signin -> alert -> outbound EL AL click
                an = owner.router.analytics_service
                v1_hash = an.compute_visitor_day_hash(
                    remote_addr="127.0.0.1", request_headers=hdr_v1
                )
                an.record_event(
                    event_type="search_executed",
                    visitor_day_hash_override=v1_hash,
                    destination_iata="ROM",
                    metadata={"trigger": "user"},
                    skip_bots=False,
                )
                an.record_event(
                    event_type="gmail_signin",
                    visitor_day_hash_override=v1_hash,
                    skip_bots=False,
                )
                an.record_event(
                    event_type="alert_created",
                    visitor_day_hash_override=v1_hash,
                    destination_iata="ROM",
                    skip_bots=False,
                )
                self.assertEqual(
                    vis_ad1.post(
                        "/api/v1/analytics/events",
                        json={
                            "event_type": "outbound_booking_click",
                            "destination_iata": "ROM",
                            "outbound_target": "ELAL_BOOKING",
                            "metadata": {
                                "utm_source": "meta",
                                "utm_campaign": "elal_bonus_launch_v1",
                                "utm_content": "ad1_launch_pain",
                            },
                        },
                        headers=hdr_v1,
                        remote_addr="127.0.0.1",
                    ).status_code,
                    204,
                )

                # 3. Visitor 2 arrives via Ad #2 -> runs manual search only
                hdr_v2 = _same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.22"})
                self.assertEqual(
                    vis_ad2.post(
                        "/api/v1/analytics/events",
                        json={
                            "event_type": "page_visit",
                            "referrer_host": "l.instagram.com",
                            "metadata": {
                                "path": "/",
                                "utm_source": "meta",
                                "utm_medium": "paid_social",
                                "utm_campaign": "elal_bonus_launch_v1",
                                "utm_content": "ad2_holidays_bridges",
                            },
                        },
                        headers=hdr_v2,
                        remote_addr="127.0.0.1",
                    ).status_code,
                    204,
                )
                v2_hash = an.compute_visitor_day_hash(
                    remote_addr="127.0.0.1", request_headers=hdr_v2
                )
                an.record_event(
                    event_type="search_executed",
                    visitor_day_hash_override=v2_hash,
                    destination_iata="LAX",
                    metadata={"trigger": "user"},
                    skip_bots=False,
                )

                # 4. Visitor 3 arrives organically without UTM
                hdr_v3 = _same_origin_beacon_headers(extra={"X-Forwarded-For": "198.51.100.33"})
                self.assertEqual(
                    vis_org.post(
                        "/api/v1/analytics/events",
                        json={"event_type": "page_visit", "referrer_host": "google.com", "metadata": {"path": "/"}},
                        headers=hdr_v3,
                        remote_addr="127.0.0.1",
                    ).status_code,
                    204,
                )

                # 5. Query /api/v1/admin/analytics/audience and verify full UTM attribution
                aud_resp = owner.get("/api/v1/admin/analytics/audience?range=7d&exclude_admin=1")
                self.assertEqual(aud_resp.status_code, 200, aud_resp.text)
                utm_data = aud_resp.json()["utm_campaigns"]
                # Total page_visits: v1 organic (1) + v1 ad1 (1, dup skipped) + v2 ad2 (1) + v3 org (1) = 4
                self.assertEqual(utm_data["total_page_visits"], 4)
                self.assertEqual(utm_data["tracked_utm_visits"], 2)
                self.assertEqual(utm_data["unique_utm_visitors"], 2)
                self.assertEqual(utm_data["utm_share_pct"], 50.0)

                by_content = {it["utm_content"]: it for it in utm_data["items"]}
                self.assertIn("ad1_launch_pain", by_content)
                self.assertIn("ad2_holidays_bridges", by_content)

                ad1 = by_content["ad1_launch_pain"]
                self.assertEqual(ad1["utm_source"], "meta")
                self.assertEqual(ad1["utm_medium"], "paid_social")
                self.assertEqual(ad1["utm_campaign"], "elal_bonus_launch_v1")
                self.assertEqual(ad1["visits"], 1)
                self.assertEqual(ad1["unique_visitors"], 1)
                self.assertEqual(ad1["search_visitors"], 1)
                self.assertEqual(ad1["search_rate_pct"], 100.0)
                self.assertEqual(ad1["signin_visitors"], 1)
                self.assertEqual(ad1["alert_visitors"], 1)
                self.assertEqual(ad1["alerts_created"], 1)
                self.assertEqual(ad1["alert_rate_pct"], 100.0)
                self.assertEqual(ad1["outbound_clicks"], 1)

                ad2 = by_content["ad2_holidays_bridges"]
                self.assertEqual(ad2["visits"], 1)
                self.assertEqual(ad2["search_visitors"], 1)
                self.assertEqual(ad2["signin_visitors"], 0)
                self.assertEqual(ad2["alerts_created"], 0)
                self.assertEqual(ad2["outbound_clicks"], 0)

                # 6. Verify UTM CSV export endpoint
                csv_resp = owner.get("/api/v1/admin/analytics/export.csv?range=7d&dataset=utm&exclude_admin=1")
                self.assertEqual(csv_resp.status_code, 200, csv_resp.text)
                rows = list(csv.DictReader(io.StringIO(csv_resp.text.lstrip("\ufeff"))))
                self.assertEqual(len(rows), 2)
                csv_contents = {r["utm_content"]: r for r in rows}
                self.assertEqual(csv_contents["ad1_launch_pain"]["alerts_created"], "1")
                self.assertEqual(csv_contents["ad2_holidays_bridges"]["search_visitors"], "1")

                # 7. Chronological guard + Google Flights EL AL booking bridge alignment:
                #    an earlier organic EL AL click BEFORE a UTM visit (08:00:00Z) MUST NOT be retroactively
                #    attributed to the later UTM visit (10:00:00Z), while the post-UTM GOOGLE_FLIGHTS EL AL
                #    booking bridge click (10:02:00Z) MUST count (yielding 1, not 0 and not 2).
                today_iso = datetime.now(UTC).date().isoformat()
                v_chron = "c" * 32
                an.record_event(
                    event_type="outbound_booking_click",
                    visitor_day_hash_override=v_chron,
                    destination_iata="ROM",
                    outbound_target="ELAL_BOOKING",
                    event_date_override=today_iso,
                    created_at_override=f"{today_iso}T08:00:00Z",
                    skip_bots=False,
                )
                an.record_event(
                    event_type="page_visit",
                    visitor_day_hash_override=v_chron,
                    referrer_host="facebook.com",
                    metadata={
                        "utm_source": "meta",
                        "utm_medium": "paid_social",
                        "utm_campaign": "elal_bonus_launch_v1",
                        "utm_content": "ad3_oneway_hunter",
                    },
                    event_date_override=today_iso,
                    created_at_override=f"{today_iso}T10:00:00Z",
                    skip_bots=False,
                )
                an.record_event(
                    event_type="search_executed",
                    visitor_day_hash_override=v_chron,
                    destination_iata="ROM",
                    metadata={"trigger": "user"},
                    event_date_override=today_iso,
                    created_at_override=f"{today_iso}T10:01:00Z",
                    skip_bots=False,
                )
                an.record_event(
                    event_type="outbound_booking_click",
                    visitor_day_hash_override=v_chron,
                    destination_iata="ROM",
                    outbound_target="GOOGLE_FLIGHTS",
                    event_date_override=today_iso,
                    created_at_override=f"{today_iso}T10:02:00Z",
                    skip_bots=False,
                )
                aud_chron = owner.get("/api/v1/admin/analytics/audience?range=7d&exclude_admin=1").json()
                ad3 = {it["utm_content"]: it for it in aud_chron["utm_campaigns"]["items"]}["ad3_oneway_hunter"]
                self.assertEqual(ad3["unique_visitors"], 1)
                self.assertEqual(ad3["search_visitors"], 1)
                self.assertEqual(ad3["outbound_clicks"], 1)
                self.assertEqual(ad3["outbound_visitors"], 1)

    def test_admin_control_tower_mailing_and_settings_tabs_and_endpoints(self) -> None:
        """Verify upgraded Admin Control Tower exposes Mailing & Settings tabs and admin endpoints."""
        root = Path(__file__).resolve().parents[1]
        m6_js = (root / "frontend" / "src" / "m6_features.js").read_text(encoding="utf-8")
        for token in (
            "atc-tab-mailing",
            "atc-tab-settings",
            "atc-tabpanel-mailing",
            "atc-tabpanel-settings",
            "/api/v1/admin/settings",
            "/api/v1/admin/mailing/overview",
        ):
            self.assertIn(token, m6_js)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m6_admin_tabs.db"
            with _EnvCtx(
                {
                    "VACATION_PLANNER_ADMIN_EMAILS": "owner@gmail.com",
                    "VACATION_PLANNER_AUTH_TEST_MODE": "1",
                    "ELAL_LIVE_FETCH_ENABLED": "0",
                    "SMTP_TEST_MODE": "1",
                }
            ):
                owner = VacationPlannerTestClient(db_path=db_path)
                self._login_user(owner, "owner@gmail.com")

                r_settings = owner.get("/api/v1/admin/settings")
                self.assertEqual(r_settings.status_code, 200, r_settings.text)
                settings_data = r_settings.json()
                self.assertEqual(settings_data["status"], "ok")
                self.assertIn("analytics_default_exclude_admin", settings_data["settings"])
                self.assertIn("tuesday_deal_feature_enabled", settings_data["settings"])

                r_overview = owner.get("/api/v1/admin/mailing/overview")
                self.assertEqual(r_overview.status_code, 200, r_overview.text)
                ov_data = r_overview.json()
                self.assertEqual(ov_data["status"], "ok")
                self.assertIn("quota", ov_data)
                self.assertIn("onboarding", ov_data)
                self.assertIn("recent_campaigns", ov_data)

    def test_audience_referrer_read_time_folding_and_display_labels(self) -> None:
        """Historical mobile/OAuth/Android/Apps-Script referrer rows fold cleanly at read time and stay truncated in CSS."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "ref_fold.db"
            with _EnvCtx(
                {
                    "VACATION_PLANNER_ADMIN_EMAILS": "owner@gmail.com",
                    "VACATION_PLANNER_AUTH_TEST_MODE": "1",
                    "ELAL_LIVE_FETCH_ENABLED": "0",
                }
            ):
                owner = VacationPlannerTestClient(db_path=db_path)
                self._login_user(owner, "owner@gmail.com")
                today_iso = datetime.now(UTC).date().isoformat()
                now_iso = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                legacy_rows = [
                    "facebook.com",
                    "mobile.facebook.com",
                    "direct",
                    "accounts.google.com",
                    "google.com",
                    "com.google.android.googlequicksearchbox",
                    "n-23cs6zqaxzwr5jogps7lg6xvonah2kjafya-0lu-script.googleusercontent.com",
                ]
                with owner.router.repository.connection() as conn:
                    for idx, ref_h in enumerate(legacy_rows, start=1):
                        conn.execute(
                            """
                            INSERT INTO usage_events (
                                event_type, event_date, visitor_day_hash,
                                is_authenticated, referrer_host, created_at
                            ) VALUES ('page_visit', ?, ?, 0, ?, ?)
                            """,
                            (today_iso, f"{idx:032x}", ref_h, now_iso),
                        )

                r_aud = owner.get("/api/v1/admin/analytics/audience?range=7d")
                self.assertEqual(r_aud.status_code, 200, r_aud.text)
                ref_block = r_aud.json()["referrer_split"]
                self.assertEqual(ref_block["tracked_visits"], 7)
                by_host = {it["referrer_host"]: it["visits"] for it in ref_block["items"]}
                self.assertEqual(by_host.get("facebook.com"), 2)
                self.assertEqual(by_host.get("direct"), 2)
                self.assertEqual(by_host.get("google.com"), 2)
                self.assertEqual(by_host.get("script.google.com"), 1)
                self.assertNotIn("mobile.facebook.com", by_host)
                self.assertNotIn("accounts.google.com", by_host)
                self.assertNotIn("com.google.android.googlequicksearchbox", by_host)

        repo_root = Path(__file__).resolve().parents[1]
        m6_css = (repo_root / "frontend" / "src" / "styles" / "m6_features.css").read_text(encoding="utf-8")
        self.assertIn(".atc-rank-label > span", m6_css)
        self.assertIn("text-overflow: ellipsis", m6_css)
        m6_js = (repo_root / "frontend" / "src" / "m6_features.js").read_text(encoding="utf-8")
        self.assertIn("'script.google.com': 'Google Apps Script'", m6_js)
        self.assertIn("-script.googleusercontent.com", m6_js)

    def test_admin_rank_list_subgrid_alignment_bidi_and_design_system_invariants(self) -> None:
        """Admin rank-list charts enforce Subgrid column alignment, RTL/LTR BiDi isolation, 2-line mobile layout, and Design System tokens."""
        repo_root = Path(__file__).resolve().parents[1]
        m6_css = (repo_root / "frontend" / "src" / "styles" / "m6_features.css").read_text(encoding="utf-8")
        m6_js = (repo_root / "frontend" / "src" / "m6_features.js").read_text(encoding="utf-8")
        m6_css_clean = re.sub(r"/\*.*?\*/", "", m6_css, flags=re.DOTALL)

        # 1. `.atc-rank-label > span` block isolates BiDi inline without `display: block`
        label_span_block = _extract_js_brace_block(
            m6_css_clean,
            r"\.atc-rank-label\s*>\s*span\b[^{]*\{",
        )
        self.assertRegex(
            label_span_block,
            r"unicode-bidi\s*:\s*isolate\b",
            "Expected `unicode-bidi: isolate` on `.atc-rank-label > span`",
        )
        self.assertRegex(
            label_span_block,
            r"display\s*:\s*inline\s*(?:;|\})",
            "Expected `display: inline` on `.atc-rank-label > span`",
        )
        self.assertNotRegex(
            label_span_block,
            r"display\s*:\s*block\b",
            "`.atc-rank-label > span` must NOT use `display: block` (breaks RTL start alignment)",
        )

        # 2. `formatReferrerDisplayLabel` uses `.atc-rank-bidi` with `dir="ltr"` and drops `m6-num`
        ref_label_fn = _extract_js_brace_block(
            m6_js,
            r"(?:(?:const|let|var)\s+formatReferrerDisplayLabel\s*=\s*\([^)]*\)\s*=>|function\s+formatReferrerDisplayLabel\s*\([^)]*\))\s*\{",
        )
        self.assertIn(
            'class="atc-rank-bidi" dir="ltr"',
            ref_label_fn,
            "formatReferrerDisplayLabel must wrap raw domains in `<span class=\"atc-rank-bidi\" dir=\"ltr\">`",
        )
        self.assertNotIn(
            "m6-num",
            ref_label_fn,
            "formatReferrerDisplayLabel must NOT apply monospace `.m6-num` to referrer domain labels",
        )

        # 3. CSS Grid + Subgrid + dedicated value/pill slots + full-span footers/empties
        rank_list_block = _extract_js_brace_block(m6_css_clean, r"\.atc-rank-list\s*\{")
        self.assertRegex(rank_list_block, r"display\s*:\s*grid\b")
        self.assertRegex(rank_list_block, r"grid-template-columns\s*:")

        has_pill_col_block = _extract_js_brace_block(m6_css_clean, r"\.atc-rank-list\.has-pill-col\s*\{")
        self.assertRegex(has_pill_col_block, r"grid-template-columns\s*:")

        subgrid_block = _extract_js_brace_block(
            m6_css_clean,
            r"@supports\s*\(\s*grid-template-columns\s*:\s*subgrid\s*\)\s*\{",
        )
        self.assertRegex(subgrid_block, r"grid-template-columns\s*:\s*subgrid\b")
        self.assertIn(".atc-rank-row", subgrid_block)

        rank_val_block = _extract_js_brace_block(m6_css_clean, r"\.atc-rank-val\s*\{")
        self.assertRegex(rank_val_block, r"justify-self\s*:\s*end\b")
        self.assertRegex(rank_val_block, r"white-space\s*:\s*nowrap\b")

        pill_slot_block = _extract_js_brace_block(m6_css_clean, r"\.atc-rank-pill-slot\s*\{")
        self.assertRegex(pill_slot_block, r"justify-self\s*:\s*end\b")
        self.assertRegex(pill_slot_block, r"white-space\s*:\s*nowrap\b")

        anywhere_foot_block = _extract_js_brace_block(m6_css_clean, r"\.atc-anywhere-foot\s*\{")
        self.assertRegex(anywhere_foot_block, r"border-block-start\s*:")

        full_span_selectors = {
            ".atc-anywhere-foot": False,
            ".atc-panel-empty": False,
            ".atc-empty-callout": False,
        }
        for m_rule in re.finditer(r"([^{}@;]+)\{", m6_css_clean):
            sel_text = m_rule.group(1)
            if not any(tok in sel_text for tok in full_span_selectors):
                continue
            rule_body = _extract_js_brace_block(m6_css_clean[m_rule.start() :], r"\{")
            if re.search(r"grid-column\s*:\s*1\s*/\s*-1\b", rule_body):
                for tok in full_span_selectors:
                    if tok in sel_text:
                        full_span_selectors[tok] = True
        for tok, found in full_span_selectors.items():
            self.assertTrue(
                found,
                f"Expected `grid-column: 1 / -1` rule covering `{tok}` in m6_features.css",
            )

        # 4. No ASCII `──` inside `.atc-anywhere-foot` in m6_features.js
        anywhere_matches = re.findall(
            r"<div\b[^>]*\batc-anywhere-foot\b[^>]*>.*?</div>",
            m6_js,
            flags=re.DOTALL,
        )
        self.assertGreaterEqual(len(anywhere_matches), 1, "Expected `.atc-anywhere-foot` markup in m6_features.js")
        for snippet in anywhere_matches:
            self.assertNotIn(
                "──",
                snippet,
                "`.atc-anywhere-foot` must use CSS `border-block-start` instead of ASCII `──`",
            )

        # 5. JS rank-list tokens and all 7 `.atc-rank-list` charts using `.atc-rank-val`
        for required_tok in (
            "hasDestConvPills",
            "hasPartyZbPills",
            "has-pill-col",
            "atc-rank-val",
            "atc-rank-pill-slot",
        ):
            self.assertIn(required_tok, m6_js, f"Missing expected rank-list token {required_tok!r} in m6_features.js")

        rank_list_containers = re.findall(r'<div\s+class="atc-rank-list\b', m6_js)
        self.assertEqual(
            len(rank_list_containers),
            7,
            f"Expected 7 `.atc-rank-list` chart containers in m6_features.js, found {len(rank_list_containers)}",
        )

        row_blocks: list[str] = []
        div_tag_re = re.compile(r"<div\b|</div>")
        for m_row in re.finditer(r'<div\s+class="atc-rank-row\b', m6_js):
            depth = 0
            end_pos = -1
            for m_tag in div_tag_re.finditer(m6_js, m_row.start()):
                if m_tag.group(0) == "</div>":
                    depth -= 1
                    if depth == 0:
                        end_pos = m_tag.end()
                        break
                else:
                    depth += 1
            self.assertGreater(end_pos, m_row.start(), "Unclosed `.atc-rank-row` template in m6_features.js")
            row_blocks.append(m6_js[m_row.start() : end_pos])

        self.assertEqual(
            len(row_blocks),
            7,
            f"Expected 7 `.atc-rank-row` templates matching the 7 `.atc-rank-list` charts, found {len(row_blocks)}",
        )
        for idx, row_tpl in enumerate(row_blocks, start=1):
            self.assertIn(
                "atc-rank-val",
                row_tpl,
                f"Rank chart #{idx} `.atc-rank-row` template must render `.atc-rank-val`",
            )

        # 6. Mobile `@media (max-width: 640px)` 2-line stacked layout & no `.atc-rank-row` in `max-width: 520px`
        found_mobile_rank_layout = False
        for m_media in re.finditer(r"@media\s+([^{]+)\{", m6_css_clean):
            cond = re.sub(r"\s+", " ", m_media.group(1)).strip().lower()
            block = _extract_js_brace_block(m6_css_clean[m_media.start() :], r"@media\s+[^{]+\{")
            if "(max-width: 640px)" in cond and ".atc-rank-track" in block and ".atc-rank-pill-slot:empty" in block:
                track_mobile_block = _extract_js_brace_block(block, r"\.atc-rank-track\s*\{")
                has_track_row2 = bool(re.search(r"grid-row\s*:\s*2\b", track_mobile_block))
                has_track_span = bool(re.search(r"grid-column\s*:\s*1\s*/\s*-1\b", track_mobile_block))
                has_non_empty_pill = bool(
                    re.search(r":has\(\s*>\s*\.atc-rank-pill-slot:not\(:empty\)\s*\)", block)
                )
                empty_pill_block = _extract_js_brace_block(block, r"\.atc-rank-pill-slot:empty\s*\{")
                has_empty_pill_hide = bool(re.search(r"display\s*:\s*none\b", empty_pill_block))
                if has_track_row2 and has_track_span and has_non_empty_pill and has_empty_pill_hide:
                    found_mobile_rank_layout = True
            if "(max-width: 520px)" in cond:
                self.assertNotIn(
                    ".atc-rank-row",
                    block,
                    "`@media (max-width: 520px)` must NOT override `.atc-rank-row`",
                )
        self.assertTrue(
            found_mobile_rank_layout,
            "Expected `@media (max-width: 640px)` 2-line stacked mobile rank layout "
            "(`.atc-rank-track` at `grid-row: 2` / `grid-column: 1 / -1`, "
            "`:has(> .atc-rank-pill-slot:not(:empty))`, and `.atc-rank-pill-slot:empty { display: none; }`)",
        )

        # 7. Zero forbidden colors/selectors per `bonusflights-design-system/SKILL.md`
        forbidden_re = re.compile(
            r"#1452A6|#0E3D7E|#F27D65|#062C3A|#0B5D69|#138D97|#0E7480|"
            r"--thai-|brand-wordmark-cap|"
            r"rgba\(\s*20\s*,\s*82\s*,\s*166\b|"
            r"rgba\(\s*242\s*,\s*125\s*,\s*101\b",
            re.IGNORECASE,
        )
        forbidden_hits = forbidden_re.findall(m6_css)
        self.assertEqual(
            forbidden_hits,
            [],
            f"Found forbidden design-system colors/selectors in m6_features.css: {forbidden_hits}",
        )

    def test_funnel_redesign_steps_grace_window_google_flights_bridge_and_diagnostics(self) -> None:
        """Verify redesigned get_funnel(): Step 3 labels, 5-step compat, GOOGLE_FLIGHTS EL AL bridge, -5s grace window, diagnostics & UTM."""
        today_iso = datetime.now(UTC).date().isoformat()
        owner_email = "owner-funnel-redesign@gmail.com"
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            {
                "VACATION_PLANNER_ADMIN_EMAILS": owner_email,
                "VACATION_PLANNER_AUTH_TEST_MODE": "1",
                "ELAL_LIVE_FETCH_ENABLED": "0",
            }
        ):
            owner = VacationPlannerTestClient(db_path=Path(tmpdir) / "funnel_redesign.db")
            self._login_user(owner, owner_email)
            an = owner.router.analytics_service

            # 1. Empty DB zero-safety & Step 3 labels + 5-step backward compatibility
            empty_resp = owner.get("/api/v1/admin/analytics/funnel?range=7d&exclude_admin=1")
            self.assertEqual(empty_resp.status_code, 200, empty_resp.text)
            empty_f = empty_resp.json()
            expected_step_order = [
                "page_visit",
                "search_executed",
                "open_proposal",
                "gmail_signin",
                "outbound_booking_click",
            ]
            self.assertEqual([s["event_type"] for s in empty_f["ordered_steps"]], expected_step_order)
            self.assertEqual([s["event_type"] for s in empty_f["raw_steps"]], expected_step_order)
            step3_empty = empty_f["ordered_steps"][2]
            self.assertEqual(step3_empty["event_type"], "open_proposal")
            self.assertEqual(step3_empty["label_he"], "פעולה על הצעה")
            self.assertEqual(step3_empty["label_en"], "Proposal Action")
            self.assertEqual(
                empty_f["search_quality"],
                {
                    "searchers_with_bonus_results": 0,
                    "searchers_only_zero_bonus": 0,
                    "bonus_result_searcher_pct": 0.0,
                    "zero_bonus_rescued_to_alert": 0,
                    "zero_bonus_rescue_pct": 0.0,
                },
            )
            self.assertEqual(
                empty_f["intent_breakdown"],
                {
                    "booking_handoff_visitors": 0,
                    "favorites_visitors": 0,
                    "alerts_visitors": 0,
                    "share_visitors": 0,
                },
            )
            self.assertEqual(
                empty_f["handoff_conversion"],
                {
                    "search_with_bonus_action_visitors": 0,
                    "search_with_bonus_to_action_pct": 0.0,
                    "booking_handoff_elal_visitors": 0,
                    "booking_handoff_to_elal_pct": 0.0,
                    "direct_elal_without_search_visitors": 0,
                },
            )

            # 2. Seed 8 distinct visitors covering all funnel diagnostics, grace window, mixed timestamps & GOOGLE_FLIGHTS bridge
            def rec(vh: str, ev: str, ts: str, **kw: object) -> None:
                an.record_event(
                    event_type=ev,
                    visitor_day_hash_override=vh,
                    event_date_override=today_iso,
                    created_at_override=ts,
                    skip_bots=False,
                    **kw,
                )

            # v1: Bonus search -> booking_modal -> GOOGLE_FLIGHTS EL AL booking bridge (2s after)
            v1 = "1" * 32
            rec(v1, "page_visit", f"{today_iso}T10:00:00Z")
            rec(v1, "search_executed", f"{today_iso}T10:01:00Z", destination_iata="ROM", metadata={"trigger": "user"})
            rec(v1, "open_proposal", f"{today_iso}T10:02:00Z", destination_iata="ROM", metadata={"trigger": "booking_modal"})
            rec(
                v1,
                "outbound_booking_click",
                f"{today_iso}T10:02:02Z",
                destination_iata="ROM",
                outbound_target="GOOGLE_FLIGHTS",
                metadata={"source": "search"},
            )

            # v2: Mixed ISO-8601 (T...Z) & space-separated (YYYY-MM-DD HH:MM:SS) + -5s grace window (click 3s BEFORE open_proposal)
            v2 = "2" * 32
            rec(v2, "page_visit", f"{today_iso}T10:00:00Z")
            rec(v2, "search_executed", f"{today_iso} 10:01:00", destination_iata="ATH", metadata={"trigger": "user"})
            rec(
                v2,
                "outbound_booking_click",
                f"{today_iso} 10:01:57",
                destination_iata="ATH",
                outbound_target="ELAL_BOOKING",
                metadata={"source": "search"},
            )
            rec(v2, "open_proposal", f"{today_iso}T10:02:00Z", destination_iata="ATH", metadata={"trigger": "direct_book"})

            # v3: Out-of-window (>5s before open_proposal: 6s earlier) MUST NOT count in ordered s5 or booking_handoff_elal
            v3 = "3" * 32
            rec(v3, "page_visit", f"{today_iso}T10:00:00Z")
            rec(v3, "search_executed", f"{today_iso}T10:01:00Z", destination_iata="PAR", metadata={"trigger": "user"})
            rec(
                v3,
                "outbound_booking_click",
                f"{today_iso}T10:01:54Z",
                destination_iata="PAR",
                outbound_target="ELAL_BOOKING",
                metadata={"source": "search"},
            )
            rec(v3, "open_proposal", f"{today_iso}T10:02:00Z", destination_iata="PAR", metadata={"trigger": "booking_guide"})

            # v4: Bonus searcher with no proposal action
            v4 = "4" * 32
            rec(v4, "page_visit", f"{today_iso}T10:00:00Z")
            rec(v4, "search_executed", f"{today_iso}T10:01:00Z", destination_iata="LON", metadata={"trigger": "user"})

            # v5: Zero-bonus searcher rescued to Bonus Hunter alert
            v5 = "5" * 32
            rec(v5, "page_visit", f"{today_iso}T10:00:00Z")
            rec(
                v5,
                "search_executed",
                f"{today_iso}T10:01:00Z",
                destination_iata="TYO",
                is_zero_bonus_seats=True,
                metadata={"trigger": "user"},
            )
            rec(v5, "alert_created", f"{today_iso}T10:03:00Z", destination_iata="TYO")

            # v6: Strict zero-result searcher NOT rescued (counts in searchers_only_zero_bonus)
            v6 = "6" * 32
            rec(v6, "page_visit", f"{today_iso}T10:00:00Z")
            rec(
                v6,
                "search_executed",
                f"{today_iso}T10:01:00Z",
                destination_iata="LIS",
                is_zero_result=True,
                metadata={"trigger": "user"},
            )

            # v7: Multi-intent visitor (favorites + share + alert + Gmail signin; deduped per bucket)
            v7 = "7" * 32
            rec(v7, "page_visit", f"{today_iso}T10:00:00Z")
            rec(v7, "search_executed", f"{today_iso}T10:01:00Z", destination_iata="MAD", metadata={"trigger": "user"})
            rec(v7, "open_proposal", f"{today_iso}T10:02:00Z", destination_iata="MAD", metadata={"trigger": "favorite"})
            rec(v7, "proposal_saved", f"{today_iso}T10:02:05Z", destination_iata="MAD")
            rec(v7, "open_proposal", f"{today_iso}T10:02:10Z", destination_iata="MAD", metadata={"trigger": "share_modal"})
            rec(v7, "proposal_emailed", f"{today_iso}T10:02:15Z", destination_iata="MAD")
            rec(v7, "open_proposal", f"{today_iso}T10:02:20Z", destination_iata="MAD", metadata={"trigger": "oneway_alert"})
            rec(v7, "gmail_signin", f"{today_iso}T10:03:00Z")

            # v8: Direct EL AL click via GOOGLE_FLIGHTS from Bonus Hunter WITHOUT any manual search
            v8 = "8" * 32
            rec(v8, "page_visit", f"{today_iso}T11:00:00Z")
            rec(
                v8,
                "outbound_booking_click",
                f"{today_iso}T11:00:30Z",
                destination_iata="ROM",
                outbound_target="GOOGLE_FLIGHTS",
                metadata={"source": "hunter_alert"},
            )

            fun = owner.get("/api/v1/admin/analytics/funnel?range=7d&exclude_admin=1").json()
            summary = owner.get("/api/v1/admin/analytics/summary?range=7d&exclude_admin=1").json()

            # Summary includes GOOGLE_FLIGHTS bridge clicks in elal_clicks_total (v1, v2, v3, v8)
            self.assertEqual(summary["kpis"]["elal_clicks_total"], 4)
            self.assertEqual(summary["kpis"]["outbound_clicks_total"], 4)

            # 5-step ordered & raw counts
            ord_counts = {s["event_type"]: s["count"] for s in fun["ordered_steps"]}
            raw_counts = {s["event_type"]: s["count"] for s in fun["raw_steps"]}
            self.assertEqual(
                ord_counts,
                {
                    "page_visit": 8,
                    "search_executed": 7,
                    "open_proposal": 4,
                    "gmail_signin": 1,
                    "outbound_booking_click": 2,  # v1 (GOOGLE_FLIGHTS) + v2 (-3s grace window); v3 (-6s) excluded
                },
            )
            self.assertEqual(
                raw_counts,
                {
                    "page_visit": 8,
                    "search_executed": 7,
                    "open_proposal": 4,
                    "gmail_signin": 1,
                    "outbound_booking_click": 4,  # v1, v2, v3, v8
                },
            )

            # Diagnostic blocks
            sq = fun["search_quality"]
            self.assertEqual(sq["searchers_with_bonus_results"], 5)
            self.assertEqual(sq["searchers_only_zero_bonus"], 2)
            self.assertEqual(sq["searchers_with_bonus_results"] + sq["searchers_only_zero_bonus"], ord_counts["search_executed"])
            self.assertEqual(sq["bonus_result_searcher_pct"], 71.4)
            self.assertEqual(sq["zero_bonus_rescued_to_alert"], 1)
            self.assertEqual(sq["zero_bonus_rescue_pct"], 50.0)

            ib = fun["intent_breakdown"]
            self.assertEqual(ib["booking_handoff_visitors"], 3)
            self.assertEqual(ib["favorites_visitors"], 1)
            self.assertEqual(ib["alerts_visitors"], 2)
            self.assertEqual(ib["share_visitors"], 1)

            hc = fun["handoff_conversion"]
            self.assertEqual(hc["search_with_bonus_action_visitors"], 4)
            self.assertEqual(hc["search_with_bonus_to_action_pct"], 80.0)
            self.assertEqual(hc["booking_handoff_elal_visitors"], 2)
            self.assertEqual(hc["booking_handoff_to_elal_pct"], 66.7)
            self.assertEqual(hc["direct_elal_without_search_visitors"], 1)

            # Funnel CSV export stays backward compatible with all 5 steps
            csv_resp = owner.get("/api/v1/admin/analytics/export.csv?range=7d&dataset=funnel&exclude_admin=1")
            self.assertEqual(csv_resp.status_code, 200)
            for step_key in expected_step_order:
                self.assertIn(step_key, csv_resp.text)

            # 3. UTM attribution alignment: post-UTM GOOGLE_FLIGHTS bridge click counts, pre-UTM ELAL click stays blocked
            v9 = "9" * 32
            rec(v9, "outbound_booking_click", f"{today_iso}T07:00:00Z", destination_iata="ROM", outbound_target="ELAL_BOOKING")
            rec(
                v9,
                "page_visit",
                f"{today_iso}T09:00:00Z",
                referrer_host="facebook.com",
                metadata={
                    "utm_source": "meta",
                    "utm_medium": "paid_social",
                    "utm_campaign": "bridge_utm_check",
                    "utm_content": "bridge_ad_1",
                },
            )
            rec(v9, "outbound_booking_click", f"{today_iso}T09:05:00Z", destination_iata="ROM", outbound_target="GOOGLE_FLIGHTS")
            aud = owner.get("/api/v1/admin/analytics/audience?range=7d&exclude_admin=1").json()
            utm_ad = {it["utm_content"]: it for it in aud["utm_campaigns"]["items"]}["bridge_ad_1"]
            self.assertEqual(utm_ad["outbound_clicks"], 1)
            self.assertEqual(utm_ad["outbound_visitors"], 1)

    def test_funnel_bottleneck_thresholds_diagnostics_and_clamping(self) -> None:
        """Verify build_analytics_briefing() funnel_bottleneck <12% threshold, bonus-denom, modal-handoff, fallback, and [0,100] clamping."""
        from backend.app.analytics_service import build_analytics_briefing

        def get_fb(summary: dict, funnel: dict, zr: dict, al: dict, au: dict) -> list[dict]:
            res = build_analytics_briefing(summary, funnel, zr, al, au)
            self._assert_briefing_schema_and_invariants(res)
            return [it for it in res["items"] if it["rule"] == "funnel_bottleneck"]

        # 1. Step 2->3 with search_quality: 15.2% is healthy (NO alarm), 10.0% fires with bonus-searcher wording
        s, f, z, al, au = self._base_inputs()
        f["ordered_steps"][1]["count"] = 50
        f["ordered_steps"][2] = {"event_type": "open_proposal", "count": 6, "step_conversion_pct": 12.0}
        f["search_quality"] = {"searchers_with_bonus_results": 40, "searchers_only_zero_bonus": 10}
        f["handoff_conversion"] = {"search_with_bonus_to_action_pct": 15.2}
        self.assertEqual(get_fb(s, f, z, al, au), [])

        f["handoff_conversion"]["search_with_bonus_to_action_pct"] = 10.0
        fb_bonus = get_fb(s, f, z, al, au)
        self.assertEqual(len(fb_bonus), 1)
        self.assertIn("פעולה על הצעה", fb_bonus[0]["title_he"])
        self.assertIn("proposal action", fb_bonus[0]["title_en"].lower())
        self.assertIn("40", fb_bonus[0]["body_he"])
        self.assertIn("90", fb_bonus[0]["metric_badge"])

        # 2. Zero-bonus skew guard: 30 searchers total, only 10 saw bonus (<15) -> NO false Step 2->3 alarm
        s, f, z, al, au = self._base_inputs()
        f["ordered_steps"][1]["count"] = 30
        f["ordered_steps"][2] = {"event_type": "open_proposal", "count": 2, "step_conversion_pct": 6.7}
        f["search_quality"] = {"searchers_with_bonus_results": 10, "searchers_only_zero_bonus": 20}
        f["handoff_conversion"] = {"search_with_bonus_to_action_pct": 5.0}
        self.assertEqual(get_fb(s, f, z, al, au), [])

        # 3. Fallback when search_quality is absent/zero: uses s2_cnt >= 15 and s3_conv < 12.0%
        s, f, z, al, au = self._base_inputs()
        f["ordered_steps"][1]["count"] = 25
        f["ordered_steps"][2] = {"event_type": "open_proposal", "count": 2, "step_conversion_pct": 8.0}
        fb_fallback = get_fb(s, f, z, al, au)
        self.assertEqual(len(fb_fallback), 1)
        self.assertIn("25", fb_fallback[0]["body_he"])
        self.assertIn("92", fb_fallback[0]["metric_badge"])

        # 4. Modal-handoff-aware Step 3->5 (open_to_elal):
        #    (a) 20 favorites + only 3 booking_handoff_visitors (<10) -> NO false alarm even at 0% handoff
        s, f, z, al, au = self._base_inputs()
        f["ordered_steps"][2]["count"] = 23
        f["ordered_steps"][4] = {"event_type": "outbound_booking_click", "count": 0, "step_conversion_pct": 0.0}
        f["intent_breakdown"] = {
            "booking_handoff_visitors": 3,
            "favorites_visitors": 20,
            "alerts_visitors": 0,
            "share_visitors": 0,
        }
        f["handoff_conversion"] = {"booking_handoff_to_elal_pct": 0.0}
        self.assertEqual(get_fb(s, f, z, al, au), [])

        #    (b) 15 booking_handoff_visitors + 20.0% (< 35.0%) -> FIRES with modal handoff wording
        f["intent_breakdown"]["booking_handoff_visitors"] = 15
        f["handoff_conversion"]["booking_handoff_to_elal_pct"] = 20.0
        fb_modal = get_fb(s, f, z, al, au)
        self.assertEqual(len(fb_modal), 1)
        self.assertIn("מודאל", fb_modal[0]["title_he"])
        self.assertIn("modal", fb_modal[0]["title_en"].lower())
        self.assertIn("80", fb_modal[0]["metric_badge"])

        #    (c) 15 booking_handoff_visitors + 53.3% (>= 35.0%) -> healthy, NO alarm
        f["handoff_conversion"]["booking_handoff_to_elal_pct"] = 53.3
        self.assertEqual(get_fb(s, f, z, al, au), [])

        # 5. [0.0, 100.0] clamping for negative synthetic conversion percentages across primary & fallback paths
        clamp_cases = [
            ("bonus_primary", {"search_quality": {"searchers_with_bonus_results": 20, "searchers_only_zero_bonus": 5}, "handoff_conversion": {"search_with_bonus_to_action_pct": -15.0}}, None),
            ("s2_fallback", {}, (2, {"event_type": "open_proposal", "count": 0, "step_conversion_pct": -10.0})),
            ("modal_primary", {"intent_breakdown": {"booking_handoff_visitors": 15, "favorites_visitors": 0, "alerts_visitors": 0, "share_visitors": 0}, "handoff_conversion": {"booking_handoff_to_elal_pct": -5.0}}, None),
            ("s3_fallback", {}, (4, {"event_type": "outbound_booking_click", "count": 0, "step_conversion_pct": -20.0})),
        ]
        for label, extra_funnel, step_override in clamp_cases:
            s, f, z, al, au = self._base_inputs()
            f["ordered_steps"][1]["count"] = 20
            f["ordered_steps"][2]["count"] = 12
            f.update(extra_funnel)
            if step_override is not None:
                f["ordered_steps"][step_override[0]] = step_override[1]
            fb_c = get_fb(s, f, z, al, au)
            self.assertEqual(len(fb_c), 1, f"Expected clamped funnel_bottleneck for {label}")
            m_pct = re.search(r"-([0-9]+(?:\.[0-9]+)?)%", fb_c[0]["metric_badge"])
            self.assertIsNotNone(m_pct, f"Missing drop pct in badge for {label}: {fb_c[0]['metric_badge']}")
            self.assertLessEqual(float(m_pct.group(1)), 100.0, f"Unclamped drop > 100% for {label}: {fb_c[0]['metric_badge']}")
            self.assertNotIn("-", fb_c[0]["body_en"].split("%")[0], f"Negative conversion rendered for {label}: {fb_c[0]['body_en']}")

    def test_funnel_redesign_frontend_glossary_bridge_and_css_invariants(self) -> None:
        """Verify GOOGLE_FLIGHTS bridge copy, diagnostic glossary keys, 4-step panel empty-state guard, mobile CSS, and palette/insights rules."""
        repo_root = Path(__file__).resolve().parents[1]
        m6_js = (repo_root / "frontend/src/m6_features.js").read_text(encoding="utf-8")
        m6_css = (repo_root / "frontend/src/styles/m6_features.css").read_text(encoding="utf-8")
        m6_css_clean = re.sub(r"/\*.*?\*/", "", m6_css, flags=re.DOTALL)

        # 1. Zero 'insights' and zero forbidden design-system colors
        self.assertNotIn("insights", m6_js.lower())
        self.assertNotIn("insights", m6_css.lower())
        forbidden_re = re.compile(
            r"#1452A6|#0E3D7E|#F27D65|#062C3A|#0B5D69|#138D97|#0E7480|"
            r"--thai-|rgba\(\s*20\s*,\s*82\s*,\s*166\b|rgba\(\s*242\s*,\s*125\s*,\s*101\b",
            re.IGNORECASE,
        )
        self.assertEqual(forbidden_re.findall(m6_css), [])

        # 2. GOOGLE_FLIGHTS display label describes the Google Flights -> EL AL booking bridge
        fmt_target_fn = _extract_js_brace_block(
            m6_js,
            r"(?:(?:const|let|var)\s+formatOutboundTargetLabel\s*=\s*\([^)]*\)\s*=>|function\s+formatOutboundTargetLabel\s*\([^)]*\))\s*\{",
        )
        self.assertIn("GOOGLE_FLIGHTS", fmt_target_fn)
        self.assertIn("גשר Google Flights", fmt_target_fn)
        self.assertRegex(fmt_target_fn, r"Google Flights\s*(?:→|->)\s*EL AL")
        self.assertNotIn("השוואת מחיר", fmt_target_fn)
        self.assertNotIn("cash comparison", fmt_target_fn.lower())

        # 3. Glossary entries: outbound_targets & utm_campaigns drop stale cash-comparison / exclusion wording,
        #    and all 3 new diagnostic keys exist with non-empty HE + EN entries
        glossary_block = _extract_js_brace_block(m6_js, r"(?:const|let|var)\s+ATC_METRIC_GLOSSARY\s*=\s*\{")
        glossary_entries = _extract_top_level_js_object_entries(glossary_block)
        for stale_phrase in ("השוואת מחיר כסף", "cash comparison", "ולא Google Flights", "and Google Flights"):
            self.assertNotIn(
                stale_phrase.lower(),
                glossary_entries["outbound_targets"].lower(),
                f"Stale phrase {stale_phrase!r} still in ATC_METRIC_GLOSSARY.outbound_targets",
            )
            self.assertNotIn(
                stale_phrase.lower(),
                glossary_entries["utm_campaigns"].lower(),
                f"Stale phrase {stale_phrase!r} still in ATC_METRIC_GLOSSARY.utm_campaigns",
            )
        for diag_key in ("funnel_search_quality", "funnel_intent_handoff", "funnel_retention_branch"):
            self.assertIn(diag_key, glossary_entries, f"Missing glossary key {diag_key!r}")
            self.assertRegex(m6_js, rf"""renderAtcTipBtn\(\s*["']{diag_key}["']""")

        # 4. 4-step primary funnel + 3 diagnostic cards + empty-state safety when booking_handoff_visitors === 0
        for tok in (
            "atc-gate-pipeline-4",
            'data-funnel-diag="search-quality"',
            'data-funnel-diag="intent-handoff"',
            'data-funnel-diag="retention-branch"',
            "searchers_with_bonus_results",
            "searchers_only_zero_bonus",
            "zero_bonus_rescued_to_alert",
            "booking_handoff_visitors",
            "booking_handoff_to_elal_pct",
            "direct_elal_without_search_visitors",
        ):
            self.assertIn(tok, m6_js, f"Missing funnel redesign token {tok!r} in m6_features.js")

        # Empty-state guard, RTL step dot isolation & outbound_by_source pct safety inside the REAL funnel builder section
        funnel_start = m6_js.find("const allFunnelSteps")
        funnel_end = m6_js.find("const rawDays = summary.daily_searches", funnel_start)
        self.assertGreater(funnel_start, 0, "Missing `const allFunnelSteps` in m6_features.js")
        self.assertGreater(funnel_end, funnel_start, "Missing end anchor after funnel builder in m6_features.js")
        self.assertLess(
            funnel_end - funnel_start,
            15000,
            "Funnel builder slice unexpectedly wide (prevent tautological scan window)",
        )
        funnel_builder = m6_js[funnel_start:funnel_end]

        # (a) searchQualityCardBodyHtml empty-state branch renders width:0% + .atc-panel-empty
        sq_start = funnel_builder.find("const searchQualityCardBodyHtml")
        sq_end = funnel_builder.find("const handoffToneClass", sq_start)
        self.assertGreater(sq_start, 0)
        self.assertGreater(sq_end, sq_start)
        sq_section = funnel_builder[sq_start:sq_end]
        self.assertIn("width:0%", sq_section, "searchQualityCardBodyHtml empty branch must set `width:0%`")
        self.assertIn("atc-panel-empty", sq_section, "searchQualityCardBodyHtml empty branch must render `.atc-panel-empty`")

        # (b) handoffToneClass returns neutral '' (no is-coral) and handoffPctDisplay returns '—' when ibBooking === 0
        ih_start = sq_end
        ih_end = funnel_builder.find("const signinCnt", ih_start)
        self.assertGreater(ih_end, ih_start)
        ih_section = funnel_builder[ih_start:ih_end]
        self.assertRegex(
            ih_section,
            r"const\s+handoffToneClass\s*=\s*ibBooking\s*===\s*0\s*\?\s*''",
            "handoffToneClass must return neutral '' when ibBooking === 0 (never is-coral)",
        )
        self.assertRegex(
            ih_section,
            r"const\s+handoffPctDisplay\s*=\s*ibBooking\s*>\s*0\s*\?[^:]+:\s*'—'",
            "handoffPctDisplay must return neutral '—' when ibBooking === 0",
        )
        self.assertIn("atc-panel-empty", ih_section, "intentHandoffCardBodyHtml must render `.atc-panel-empty` when ibTotal === 0")

        # (c) .atc-gate-step renders '.' outside `<span class="m6-num" dir="ltr">` so RTL dot order stays fixed
        self.assertIn(
            'class="atc-gate-step"><span><span class="m6-num" dir="ltr">${displayStep}</span>. ${esc(',
            funnel_builder,
            "`.atc-gate-step` must place '.' outside the LTR `.m6-num` span (`</span>. ${esc(`) for RTL correctness",
        )
        self.assertNotIn(
            'dir="ltr">${displayStep}.</span>',
            funnel_builder,
            "`.atc-gate-step` must NOT place '.' inside the LTR `.m6-num` span",
        )

        # (d) outbound_by_source uses toSafePct(s.share_pct)
        ob_start = funnel_builder.find("const outboundTargets")
        self.assertGreater(ob_start, 0)
        ob_section = funnel_builder[ob_start:]
        self.assertIn(
            "toSafePct(s.share_pct)",
            ob_section,
            "outbound_by_source must sanitize percentages via `toSafePct(s.share_pct)`",
        )

        # 5. CSS invariants: diagnostic grid/cards, specificity guard on diag head & mobile .atc-gate-pipeline-4 flex: 0 1 auto
        for css_sel in (
            ".atc-funnel-diag-grid",
            ".atc-funnel-diag-card",
            ".atc-funnel-diag-card.is-optional",
            ".atc-funnel-qual-bar",
            ".atc-split-subhead.atc-funnel-diag-head",
        ):
            self.assertIn(css_sel, m6_css_clean, f"Missing CSS selector {css_sel!r} in m6_features.css")

        found_pipeline4_mobile_flex = False
        for m_media in re.finditer(r"@media\s*\([^)]*max-width\s*:\s*\d+px[^)]*\)\s*\{", m6_css_clean):
            block = _extract_js_brace_block(m6_css_clean[m_media.start() :], r"@media\s*[^{]+\{")
            if ".atc-gate-pipeline-4 .atc-gate-node" in block:
                node_block = _extract_js_brace_block(block, r"\.atc-gate-pipeline-4\s+\.atc-gate-node\s*\{")
                if re.search(r"flex\s*:\s*0\s+1\s+auto\b", node_block):
                    found_pipeline4_mobile_flex = True
                    break
        self.assertTrue(
            found_pipeline4_mobile_flex,
            "Expected mobile @media rule setting `flex: 0 1 auto` on `.atc-gate-pipeline-4 .atc-gate-node` in m6_features.css",
        )

    def test_utm_candidate_actions_explain_query_plan_avoids_full_table_scan_on_180d_db(self) -> None:
        """Gate 2 regression: get_audience_analytics() UTM candidate_actions query uses idx_usage_events_type_date with ZERO SCAN usage_events."""
        from contextlib import contextmanager

        today_dt = datetime.now(UTC).date()
        owner_email = "owner-eqp@gmail.com"
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            {
                "VACATION_PLANNER_ADMIN_EMAILS": owner_email,
                "VACATION_PLANNER_AUTH_TEST_MODE": "1",
                "ELAL_LIVE_FETCH_ENABLED": "0",
            }
        ):
            owner = VacationPlannerTestClient(db_path=Path(tmpdir) / "utm_eqp_180d.db")
            self._login_user(owner, owner_email)
            repo = owner.router.repository

            # Seed realistic 180-day history across event types + recent 7d UTM traffic + ANALYZE
            bulk_rows: list[tuple[str, str, str, str | None, str, str]] = []
            for day_offset in range(180):
                d_iso = (today_dt - timedelta(days=day_offset)).isoformat()
                vh = f"{day_offset + 1:032x}"
                meta_pv = (
                    '{"utm_source":"meta","utm_medium":"paid_social","utm_campaign":"eqp_camp","utm_content":"eqp_ad"}'
                    if day_offset < 5
                    else '{"path":"/"}'
                )
                bulk_rows.append(("page_visit", d_iso, vh, None, meta_pv, f"{d_iso}T10:00:00Z"))
                bulk_rows.append(("search_executed", d_iso, vh, None, '{"trigger":"user"}', f"{d_iso}T10:01:00Z"))
                bulk_rows.append(("outbound_booking_click", d_iso, vh, "GOOGLE_FLIGHTS", '{"source":"search"}', f"{d_iso}T10:02:00Z"))
                if day_offset % 3 == 0:
                    bulk_rows.append(("alert_created", d_iso, vh, None, "{}", f"{d_iso}T10:03:00Z"))
                if day_offset % 5 == 0:
                    bulk_rows.append(("gmail_signin", d_iso, vh, None, "{}", f"{d_iso}T10:04:00Z"))

            with repo.connection() as conn:
                conn.executemany(
                    """
                    INSERT INTO usage_events (
                        event_type, event_date, visitor_day_hash,
                        outbound_target, metadata_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    bulk_rows,
                )
                conn.execute("ANALYZE")

            # Trace the exact SQL emitted by get_audience_analytics() for a 7d window
            traced_sqls: list[str] = []
            orig_connection = repo.connection

            @contextmanager
            def _traced_connection():
                with orig_connection() as conn:
                    conn.set_trace_callback(traced_sqls.append)
                    try:
                        yield conn
                    finally:
                        conn.set_trace_callback(None)

            repo.connection = _traced_connection  # type: ignore[method-assign]
            try:
                aud = owner.router.analytics_service.get_audience_analytics({"range": "7d", "exclude_admin": "1"})
            finally:
                repo.connection = orig_connection  # type: ignore[method-assign]

            utm_items = aud["utm_campaigns"]["items"]
            self.assertEqual(len(utm_items), 1)
            self.assertEqual(utm_items[0]["utm_content"], "eqp_ad")
            self.assertEqual(utm_items[0]["outbound_clicks"], 5)

            cand_sqls = [sql for sql in traced_sqls if "candidate_actions" in sql]
            self.assertGreaterEqual(len(cand_sqls), 1, "Expected candidate_actions UTM SQL to be traced")

            with repo.connection() as conn:
                plan_rows = conn.execute(f"EXPLAIN QUERY PLAN {cand_sqls[0]}").fetchall()
            plan_details = [str(row["detail"]) for row in plan_rows]
            plan_dump = "\n".join(plan_details)

            for detail in plan_details:
                self.assertNotRegex(
                    detail,
                    r"\bSCAN\s+(?:TABLE\s+)?usage_events\b",
                    f"UTM candidate_actions query fell back to full table SCAN on usage_events:\n{plan_dump}",
                )

            has_type_date_pushdown = any(
                "idx_usage_events_type_date" in detail
                and "event_type=" in detail
                and ("event_date>" in detail or "event_date>=" in detail or "event_date=" in detail)
                for detail in plan_details
            )
            self.assertTrue(
                has_type_date_pushdown,
                f"Expected idx_usage_events_type_date with event_type AND event_date range pushdown in EQP:\n{plan_dump}",
            )


if __name__ == "__main__":
    unittest.main()

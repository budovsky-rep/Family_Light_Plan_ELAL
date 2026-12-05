"""M6a & M6b Tests: First-Party Server-Side Analytics, Privacy Hygiene & Owner-Only Admin Dashboard."""

from __future__ import annotations

from datetime import UTC, datetime
import os
from pathlib import Path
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
    host: str = "breezyflights.com",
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
                    "Host": "breezyflights.com",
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
                self.assertEqual(health["tables_count"], 18)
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
                self.assertEqual(repo.get_health_status()["tables_count"], 18)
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
                self.assertEqual(upgraded.get_health_status()["tables_count"], 18)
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
                self.assertEqual(upgraded.get_health_status()["tables_count"], 18)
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
            self.assertIn("family-vacation-planner-v32", r_sw.text)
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
                    "Host": "breezyflights.com",
                    "Referer": "https://breezyflights.com/?view=search",
                    "Sec-Fetch-Site": "same-origin",
                    "User-Agent": _BROWSER_UA,
                },
            )
            self.assertEqual(r_ok_ref.status_code, 204)

            # Invalid header combinations -> 403
            bad_header_cases = [
                ("missing_sec_fetch", {"Host": "breezyflights.com", "Origin": "https://breezyflights.com", "User-Agent": _BROWSER_UA}),
                ("cross_site_sec_fetch", {"Host": "breezyflights.com", "Origin": "https://breezyflights.com", "Sec-Fetch-Site": "cross-site", "User-Agent": _BROWSER_UA}),
                ("none_sec_fetch", {"Host": "breezyflights.com", "Origin": "https://breezyflights.com", "Sec-Fetch-Site": "none", "User-Agent": _BROWSER_UA}),
                ("missing_origin_and_referer", {"Host": "breezyflights.com", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
                ("null_origin", {"Host": "breezyflights.com", "Origin": "null", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
                ("mismatched_origin", {"Host": "breezyflights.com", "Origin": "https://attacker.test", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
                ("mismatched_referer_with_valid_origin", {"Host": "breezyflights.com", "Origin": "https://breezyflights.com", "Referer": "https://attacker.test/phish", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
                ("malformed_origin_scheme", {"Host": "breezyflights.com", "Origin": "javascript:alert(1)", "Sec-Fetch-Site": "same-origin", "User-Agent": _BROWSER_UA}),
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
                            "Host": "breezyflights.com",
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
        self.assertEqual(_parse_host_only("https://breezyflights.com:443@evil.com"), "")
        self.assertEqual(_parse_host_only("https://localhost:443@evil.com/path"), "")
        self.assertEqual(_parse_host_only("localhost:443@evil.com"), "")
        self.assertEqual(_parse_host_only("https://evil.com:443"), "evil.com")
        self.assertEqual(_parse_host_only("breezyflights.com:443"), "breezyflights.com")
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
                            "Host": "breezyflights.com",
                            "Referer": "https://breezyflights.com:443@evil.com/path",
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
                            "Host": "breezyflights.com",
                            "X-Forwarded-Host": "evil.com",
                            "Origin": "https://evil.com",
                            "Sec-Fetch-Site": "same-origin",
                            "User-Agent": _BROWSER_UA,
                        },
                        remote_addr="203.0.113.42",
                    )
                    self.assertEqual(r_xfh_pub.status_code, 403)

            # 3b & 4. With PUBLIC_BASE_URL configured, spoofed X-Forwarded-Host -> 403 from BOTH public IP and loopback
            with _EnvCtx({"PUBLIC_BASE_URL": "https://breezyflights.com"}):
                for payload in payloads:
                    for r_addr in ("203.0.113.42", "127.0.0.1"):
                        r_pub_override = client.post(
                            "/api/v1/analytics/events",
                            json=payload,
                            headers={
                                "Host": "breezyflights.com",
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
            for idx, pub_val in enumerate((None, "https://breezyflights.com")):
                with _EnvCtx({"PUBLIC_BASE_URL": pub_val}):
                    r_legit = client.post(
                        "/api/v1/analytics/events",
                        json={"event_type": "page_visit", "metadata": {"source": "client_js", "path": "/"}},
                        headers={
                            "Host": "127.0.0.1:8000",
                            "X-Forwarded-Host": "breezyflights.com",
                            "X-Forwarded-For": f"203.0.113.{10 + idx}",
                            "Origin": "https://breezyflights.com",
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

            for priv_path in ("/privacy.html", "/privacy", "/about"):
                r_priv = client.get(priv_path)
                self.assertEqual(r_priv.status_code, 200, f"{priv_path} returned {r_priv.status_code}")
                self.assertIn("breezyflights", r_priv.text)
                self.assertIn("Privacy Policy", r_priv.text)

            r_home = client.get("/")
            self.assertEqual(r_home.status_code, 200)
            self.assertIn('href="/privacy.html"', r_home.text)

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

                # 2) HEAD /robots.txt & HEAD /privacy.html -> 200 OK
                for sub_p in ("/robots.txt", "/privacy.html"):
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
                    "משלב 3",
                    "atc-refresh-btn",
                    "atc-last-updated",
                    "atc-export-zr-csv-link",
                    "atc-device-locale-panel",
                    "data-atc-clear-filter",
                ):
                    self.assertIn(tok, m6_js, f"Missing upgraded dashboard token {tok!r}")


if __name__ == "__main__":
    unittest.main()

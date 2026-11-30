"""Tier 2 E2E Tests: Boundary, Corner & Negative Cases (F1–F7).

44 pure pytest opaque-box tests (>= 5 per feature area F1–F7) exercising input
boundaries, error statuses, quota caps, cross-user isolation, Shabbat/Yom Kippur/
Sun d'Or/points filters, SMTP-unconfigured resilience, and legacy DB migration.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
import re
import sqlite3

from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_DEP_2,
    CLEAN_RET,
    CLEAN_RET_2,
    PROJECT_ROOT,
    SHABBAT_FRI,
    SHABBAT_SAT,
    YK_DAY,
    YK_EVE,
    EnvGuard,
    M7TestEnv,
    alert_status,
    unwrap_alert,
    unwrap_favorite,
)


# ===========================================================================
# F1: Insights Rollback Boundaries (5 tests)
# ===========================================================================
def test_f1_b_insights_viewed_beacon_rejected_400() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        resp = guest.post(
            "/api/v1/analytics/events",
            json={"event_type": "insights_viewed", "viewport_bucket": "desktop"},
        )
        assert resp.status_code == 400, f"insights_viewed must be rejected with 400, got {resp.status_code} {resp.text}"


def test_f1_b_post_and_delete_insights_endpoints_return_404() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        assert admin.post("/api/v1/insights/overview", json={}).status_code == 404
        assert admin.delete("/api/v1/insights/overview").status_code == 404
        assert admin.post("/api/v1/insights/route-signal", json={}).status_code == 404


def test_f1_b_insights_trailing_slash_and_query_return_404() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        assert guest.get("/insights/").status_code == 404
        assert guest.get("/insights?region=EUROPE&horizon=12").status_code == 404
        assert guest.get("/api/v1/insights/overview?horizon_months=12").status_code == 404


def test_f1_b_legacy_db_migration_drops_removed_tables_idempotently() -> None:
    with M7TestEnv() as env:
        # Seed a legacy pre-rollback SQLite DB containing both removed tables with legacy columns
        conn = sqlite3.connect(str(env.db_path))
        try:
            conn.execute(
                """
                CREATE TABLE bonus_inventory_snapshots (
                    id TEXT PRIMARY KEY,
                    snapshot_date TEXT,
                    destination_iata TEXT,
                    val TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO bonus_inventory_snapshots (id, snapshot_date, destination_iata, val) "
                "VALUES ('s1', '2026-10-01', 'FCO', 'old')"
            )
            conn.execute(
                """
                CREATE TABLE proposal_share_links (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "INSERT INTO proposal_share_links (id, user_id, token_hash, created_at, expires_at) "
                "VALUES ('l1', 'u1', 'tok', '2026-10-01T00:00:00Z', '2026-11-01T00:00:00Z')"
            )
            conn.commit()
        finally:
            conn.close()

        # Opening the app against the legacy DB must drop both tables idempotently
        _ = env.make_guest_client()
        _ = env.make_guest_client()  # second open verifies idempotency
        conn = sqlite3.connect(str(env.db_path))
        try:
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
        finally:
            conn.close()
        assert "bonus_inventory_snapshots" not in tables
        assert "proposal_share_links" not in tables


def test_f1_b_health_endpoint_reports_16_tables() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        resp = guest.get("/api/v1/health")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data.get("tables_count") == 16, f"Expected tables_count == 16, got {data.get('tables_count')}"


# ===========================================================================
# F2: Analytics & Admin Boundaries (7 tests)
# ===========================================================================
def test_f2_b_non_admin_gets_403_on_admin_analytics_page_and_apis() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("regular.f2b@gmail.com")
        assert user.get("/admin/analytics").status_code == 403
        for path in (
            "/api/v1/admin/analytics/summary",
            "/api/v1/admin/analytics/funnel",
            "/api/v1/admin/analytics/zero-results",
            "/api/v1/admin/analytics/export.csv",
        ):
            r = user.get(path)
            assert r.status_code == 403, f"Non-admin {path} expected 403, got {r.status_code}"


def test_f2_b_guest_gets_302_on_admin_analytics_page_and_401_on_admin_apis() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        page = guest.get("/admin/analytics")
        assert page.status_code == 302
        assert "/api/v1/auth/google/login" in page.headers.get("Location", "")
        for path in (
            "/api/v1/admin/analytics/summary",
            "/api/v1/admin/analytics/funnel",
            "/api/v1/admin/analytics/zero-results",
            "/api/v1/admin/analytics/export.csv",
        ):
            r = guest.get(path)
            assert r.status_code == 401, f"Guest {path} expected 401, got {r.status_code}"


def test_f2_b_beacon_rejects_pii_fields_and_email_values_400() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        r1 = guest.post(
            "/api/v1/analytics/events",
            json={"event_type": "open_proposal", "email": "leak@gmail.com"},
        )
        assert r1.status_code == 400
        r2 = guest.post(
            "/api/v1/analytics/events",
            json={
                "event_type": "open_proposal",
                "metadata": {"note": "contact me at secret@gmail.com"},
            },
        )
        assert r2.status_code == 400
        r3 = guest.post(
            "/api/v1/analytics/events",
            json={"event_type": "open_proposal", "ip": "1.2.3.4"},
        )
        assert r3.status_code == 400


def test_f2_b_beacon_rejects_oversized_body_over_2048_bytes_413() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        resp = guest.post(
            "/api/v1/analytics/events",
            json={"event_type": "open_proposal", "metadata": {"pad": "x" * 2500}},
        )
        assert resp.status_code == 413


def test_f2_b_beacon_rejects_cross_origin_request_403() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        resp = guest.post(
            "/api/v1/analytics/events",
            json={"event_type": "open_proposal", "viewport_bucket": "desktop"},
            headers={"Host": "127.0.0.1:8000", "Origin": "https://evil.example.com"},
        )
        assert resp.status_code == 403


def test_f2_b_csv_export_neutralizes_formula_injection() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        admin.router.analytics_service.record_event(
            event_type="search_executed",
            visitor_day_hash_override="f" * 32,
            event_date_override=today,
            holiday_code="=CMD|'/C calc'!A0",
            is_zero_result=True,
            is_zero_bonus_seats=True,
            skip_bots=False,
        )
        csv_resp = admin.get(
            "/api/v1/admin/analytics/export.csv",
            params={"range": "30d", "dataset": "zero_results"},
        )
        assert csv_resp.status_code == 200, csv_resp.text
        assert csv_resp.text.startswith("\ufeff")
        assert "'=CMD" in csv_resp.text
        # Must NOT have an unescaped formula cell starting with ,=CMD
        assert ",=CMD" not in csv_resp.text


def test_f2_b_admin_analytics_rejects_invalid_range_and_dataset_422() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        assert admin.get("/api/v1/admin/analytics/summary", params={"range": "999d"}).status_code == 422
        assert (
            admin.get(
                "/api/v1/admin/analytics/summary",
                params={"start_date": "2027-06-10", "end_date": "2027-06-01"},
            ).status_code
            == 422
        )
        assert (
            admin.get(
                "/api/v1/admin/analytics/export.csv",
                params={"range": "30d", "dataset": "nonexistent"},
            ).status_code
            == 422
        )


# ===========================================================================
# F3: Live Favorites Boundaries (6 tests)
# ===========================================================================
def test_f3_b_duplicate_favorite_is_idempotent_upsert() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.b1@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]

        r1 = user.post("/api/v1/favorites", json={"proposal_snapshot": prop, "user_note": "first"})
        assert r1.status_code == 201
        r2 = user.post("/api/v1/favorites", json={"proposal_snapshot": prop, "user_note": "second"})
        assert r2.status_code in (200, 201)
        assert unwrap_favorite(r1.json())["id"] == unwrap_favorite(r2.json())["id"]
        assert user.get("/api/v1/favorites").json()["total_count"] == 1


def test_f3_b_51st_active_favorite_returns_409_limit_reached() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.b2@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        base_prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]

        start_dt = datetime(2027, 5, 1)
        for i in range(50):
            p = json.loads(json.dumps(base_prop))
            dep_i = (start_dt + timedelta(days=i)).strftime("%Y-%m-%d")
            ret_i = (start_dt + timedelta(days=i + 4)).strftime("%Y-%m-%d")
            p["id"] = f"prop-cap-{i}"
            p["itinerary"]["departure_date"] = dep_i
            p["itinerary"]["return_date"] = ret_i
            p["itinerary"]["outbound_bonus_id"] = f"ob-cap-{i}"
            p["itinerary"]["inbound_bonus_id"] = f"ib-cap-{i}"
            r = user.post("/api/v1/favorites", json={"proposal_snapshot": p})
            assert r.status_code in (200, 201), f"Failed on favorite #{i+1}: {r.status_code} {r.text}"

        # 51st must fail with 409
        p51 = json.loads(json.dumps(base_prop))
        p51["id"] = "prop-cap-50"
        p51["itinerary"]["departure_date"] = "2027-09-01"
        p51["itinerary"]["return_date"] = "2027-09-06"
        p51["itinerary"]["outbound_bonus_id"] = "ob-cap-50"
        p51["itinerary"]["inbound_bonus_id"] = "ib-cap-50"
        r51 = user.post("/api/v1/favorites", json={"proposal_snapshot": p51})
        assert r51.status_code == 409, f"Expected 409 on 51st favorite, got {r51.status_code} {r51.text}"


def test_f3_b_snapshot_exceeding_32kb_returns_413() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.b3@gmail.com")
        huge_snapshot = {
            "itinerary": {
                "origin_iata": "TLV",
                "destination_iata": "FCO",
                "departure_date": CLEAN_DEP,
                "return_date": CLEAN_RET,
            },
            "padding": "A" * 36000,
        }
        resp = user.post("/api/v1/favorites", json={"proposal_snapshot": huge_snapshot})
        assert resp.status_code == 413, f"Expected 413 for >32KB snapshot, got {resp.status_code} {resp.text}"


def test_f3_b_invalid_or_missing_snapshot_returns_422() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.b4@gmail.com")
        assert user.post("/api/v1/favorites", json={}).status_code == 422
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": {"itinerary": {}}}).status_code == 422


def test_f3_b_favorites_require_auth_401_and_csrf_403() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        assert guest.get("/api/v1/favorites").status_code == 401
        assert guest.post("/api/v1/favorites", json={"proposal_snapshot": {}}).status_code == 401

        user, _ = env.make_user_client("fav.b5@gmail.com")
        r_no_csrf = user.post(
            "/api/v1/favorites",
            json={"proposal_snapshot": {}},
            headers={"X-CSRF-Token": "wrong-csrf"},
        )
        assert r_no_csrf.status_code == 403


def test_f3_b_cross_user_favorite_patch_and_delete_return_404() -> None:
    with M7TestEnv() as env:
        alice, _ = env.make_user_client("alice.f3b@gmail.com")
        bob, _ = env.make_user_client("bob.f3b@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=alice).status_code == 200
        prop = env.search_explicit(alice, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        fav_id = unwrap_favorite(alice.post("/api/v1/favorites", json={"proposal_snapshot": prop}).json())["id"]

        assert bob.get("/api/v1/favorites").json()["total_count"] == 0
        assert bob.patch(f"/api/v1/favorites/{fav_id}", json={"user_note": "hijack"}).status_code == 404
        assert bob.delete(f"/api/v1/favorites/{fav_id}").status_code == 404
        assert alice.get("/api/v1/favorites").json()["total_count"] == 1


# ===========================================================================
# F4: Unavailability & Share Negative Boundaries (6 tests)
# ===========================================================================
def test_f4_b_past_date_saved_favorite_rehydrates_as_date_passed_non_bookable() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f4b1@gmail.com")
        past_snapshot = {
            "id": "past-prop-1",
            "destination_name_he": "רומא",
            "destination_name_en": "Rome",
            "itinerary": {
                "origin_iata": "TLV",
                "destination_iata": "FCO",
                "return_origin_iata": "FCO",
                "departure_date": "2024-05-01",
                "return_date": "2024-05-08",
                "trip_nights": 7,
                "outbound_bonus_seats": 2,
                "inbound_bonus_seats": 2,
                "bonus_direction_coverage": "BOTH_DIRECTIONS",
                "min_points_per_bonus_ticket": 30000,
                "booking_deep_link_url": "https://www.elal.com/heb/israel",
                "elal_google_flights_url": "https://www.google.com/travel/flights",
                "elal_google_flights_single_adult_url": "https://www.google.com/travel/flights",
                "rbddataclients_verify_url": "https://www.elal.com/rbddataclients/",
                "outbound_legs": [],
                "inbound_legs": [],
            },
        }
        save = user.post("/api/v1/favorites", json={"proposal_snapshot": past_snapshot})
        assert save.status_code == 201, save.text

        item = user.get("/api/v1/favorites").json()["items"][0]
        assert item["live_availability_status"] == "DATE_PASSED"
        assert item["is_bookable"] is False
        itin = item["live_proposal"]["itinerary"]
        assert itin["outbound_bonus_seats"] == 0
        assert itin["inbound_bonus_seats"] == 0
        assert itin["booking_deep_link_url"] is None
        assert itin["elal_google_flights_url"] is None
        assert itin["rbddataclients_verify_url"] is None


def test_f4_b_partial_one_leg_sold_out_rehydrates_as_partial_available_outbound_only() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f4b2@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201

        # Inbound date (CLEAN_RET) sells out while outbound (CLEAN_DEP) stays available
        rec = env.reconcile_empty(["FCO"], CLEAN_RET, CLEAN_RET, client=user)
        assert rec.status_code == 200, rec.text

        item = user.get("/api/v1/favorites").json()["items"][0]
        assert item["live_availability_status"] == "PARTIAL_AVAILABLE"
        assert item["live_proposal"]["itinerary"]["bonus_direction_coverage"] == "OUTBOUND_ONLY"
        assert item["live_proposal"]["itinerary"]["outbound_bonus_seats"] >= 2
        assert item["live_proposal"]["itinerary"]["inbound_bonus_seats"] == 0
        assert item["live_changes"]["coverage_changed"] is True


def test_f4_b_delete_favorites_share_link_returns_404() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f4b3@gmail.com")
        resp = user.delete("/api/v1/favorites/share-links/abc123")
        assert resp.status_code == 404


def test_f4_b_per_card_share_email_rejects_more_than_3_recipients_422() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("share.f4b4@gmail.com")
        payload = env.make_share_plan_payload(
            recipients=["a@gmail.com", "b@gmail.com", "c@gmail.com", "d@gmail.com"]
        )
        resp = user.post("/api/v1/share/email", json=payload)
        assert resp.status_code == 422, f"Expected 422 for >3 recipients, got {resp.status_code} {resp.text}"


def test_f4_b_per_card_share_email_rejects_crlf_header_injection_422() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("share.f4b5@gmail.com")
        payload = env.make_share_plan_payload(recipients=["victim@gmail.com\r\nBcc: evil@gmail.com"])
        resp = user.post("/api/v1/share/email", json=payload)
        assert resp.status_code == 422, f"Expected 422 for CRLF recipient, got {resp.status_code} {resp.text}"


def test_f4_b_per_card_share_email_requires_auth_401_and_csrf_403() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        assert guest.post("/api/v1/share/email", json=env.make_share_plan_payload()).status_code == 401

        user, _ = env.make_user_client("share.f4b6@gmail.com")
        assert (
            user.post(
                "/api/v1/share/email",
                json=env.make_share_plan_payload(),
                headers={"X-CSRF-Token": "invalid-token"},
            ).status_code
            == 403
        )


# ===========================================================================
# F5: Bonus-Seat Hunter Boundaries & Filters (8 tests)
# ===========================================================================
def test_f5_b_anywhere_destination_and_over_5_destinations_rejected_422() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.b1@gmail.com")
        base = {
            "date_selection_mode": "SPECIFIC_DATES",
            "window_start_date": "2027-05-01",
            "window_end_date": "2027-05-15",
            "notify_email": False,
        }
        assert user.post("/api/v1/alerts", json={**base, "destination_iatas": ["ANYWHERE"]}).status_code == 422
        assert (
            user.post(
                "/api/v1/alerts",
                json={**base, "destination_iatas": ["FCO", "MXP", "ATH", "CDG", "LHR", "AMS"]},
            ).status_code
            == 422
        )


def test_f5_b_past_window_end_date_and_inverted_window_rejected_422() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.b2@gmail.com")
        r_past = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2023-05-01",
                "window_end_date": "2023-05-10",
                "notify_email": False,
            },
        )
        assert r_past.status_code == 422

        r_inv = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-20",
                "window_end_date": "2027-05-10",
                "notify_email": False,
            },
        )
        assert r_inv.status_code == 422


def test_f5_b_duplicate_alert_returns_409_with_existing_alert_id() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.b3@gmail.com")
        env.clear_all_bonus_rows()
        body = {
            "alert_name": "ציד כפול",
            "destination_iatas": ["FCO"],
            "date_selection_mode": "SPECIFIC_DATES",
            "window_start_date": "2027-05-01",
            "window_end_date": "2027-05-15",
            "min_trip_nights": 5,
            "max_trip_nights": 8,
            "required_seats": 2,
            "preferred_cabins": ["ECONOMY"],
            "notify_email": False,
        }
        r1 = user.post("/api/v1/alerts", json=body)
        assert r1.status_code == 201, r1.text
        first_id = unwrap_alert(r1.json())["id"]

        r2 = user.post("/api/v1/alerts", json=body)
        assert r2.status_code == 409, f"Expected 409 duplicate_alert, got {r2.status_code} {r2.text}"
        err = r2.json()
        assert err.get("error") == "duplicate_alert" or "duplicate" in json.dumps(err).lower()
        assert err.get("existing_alert_id") == first_id


def test_f5_b_16th_active_alert_returns_409_and_email_without_opt_in_returns_409() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.b4@gmail.com", notifications_enabled=False)
        env.clear_all_bonus_rows()

        # Email-enabled without opt-in must return 409
        r_no_opt = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "מייל ללא אישור",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "notify_email": True,
            },
        )
        assert r_no_opt.status_code == 409

        # Create 15 distinct active alerts
        dest_pool = ["FCO", "MXP", "ATH", "LHR", "LTN", "CDG", "AMS", "VIE", "PRG", "BUD", "MAD", "BCN", "LIS", "ZRH", "BKK"]
        for idx, dest in enumerate(dest_pool):
            r = user.post(
                "/api/v1/alerts",
                json={
                    "alert_name": f"ציד #{idx + 1}",
                    "destination_iatas": [dest],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-01",
                    "window_end_date": "2027-05-20",
                    "notify_email": False,
                },
            )
            assert r.status_code == 201, f"Alert #{idx + 1} failed: {r.status_code} {r.text}"

        # 16th must fail with 409
        r16 = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד 16",
                "destination_iatas": ["JFK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-20",
                "notify_email": False,
            },
        )
        assert r16.status_code == 409, f"Expected 409 on 16th active alert, got {r16.status_code} {r16.text}"


def test_f5_b_shabbat_and_yom_kippur_flights_filtered_while_friday_morning_allowed() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.b5@gmail.com")
        env.clear_all_bonus_rows()

        # 1) Shabbat test: sync flights then set exact Fri 16:00 & Sat 10:00 times in DB
        # (because _make_bonus_row normalizes Shabbat times on import)
        shabbat_flights = [
            env.flight_row("FCO", SHABBAT_FRI, "OUTBOUND", flight_number="LY381", dep_time="09:00", arr_time="11:45", economy_seats=2),
            env.flight_row("FCO", SHABBAT_SAT, "OUTBOUND", flight_number="LY383", dep_time="21:45", arr_time="00:30", economy_seats=2),
            env.flight_row("FCO", "2027-05-12", "INBOUND", flight_number="LY384", dep_time="11:00", arr_time="15:20", economy_seats=2),
        ]
        assert env.sync_flights(shabbat_flights, destinations=["FCO"], start_date="2027-05-01", end_date="2027-05-20", client=user).status_code == 200
        conn = sqlite3.connect(str(env.db_path))
        try:
            # Make LY381 Fri 16:00 (blocked) and LY383 Sat 10:00 (blocked)
            conn.execute(
                "UPDATE elal_bonus_availability SET departure_time_local = '16:00', arrival_time_local = '18:45' "
                "WHERE flight_date = ? AND flight_number = 'LY381'",
                (SHABBAT_FRI,),
            )
            conn.execute(
                "UPDATE elal_bonus_availability SET departure_time_local = '10:00', arrival_time_local = '12:45' "
                "WHERE flight_date = ? AND flight_number = 'LY383'",
                (SHABBAT_SAT,),
            )
            conn.commit()
        finally:
            conn.close()

        a_shabbat = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "שומר שבת",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-06",
                "window_end_date": "2027-05-14",
                "min_trip_nights": 3,
                "max_trip_nights": 7,
                "avoid_shabbat_and_yom_kippur": True,
                "notify_email": False,
            },
        )
        assert a_shabbat.status_code == 201, a_shabbat.text
        a_shabbat_obj = unwrap_alert(a_shabbat.json())
        assert a_shabbat_obj.get("live_matches_count") == 0, (
            f"Fri 16:00 and Sat 10:00 must be filtered out: {a_shabbat_obj.get('live_matches')}"
        )

        # Friday 09:00 IS allowed (positive boundary)
        conn = sqlite3.connect(str(env.db_path))
        try:
            conn.execute(
                "UPDATE elal_bonus_availability SET departure_time_local = '09:00', arrival_time_local = '11:45' "
                "WHERE flight_date = ? AND flight_number = 'LY381'",
                (SHABBAT_FRI,),
            )
            conn.commit()
        finally:
            conn.close()
        chk = user.post(f"/api/v1/alerts/{a_shabbat_obj['id']}/check", json={})
        assert chk.status_code == 200, chk.text
        assert unwrap_alert(chk.json()).get("live_matches_count", 0) >= 1

        # 2) Yom Kippur 2027 (2027-10-10 14:00 & 2027-10-11 10:00) MUST be filtered out
        # unconditionally EVEN when avoid_shabbat_and_yom_kippur=False (UX Spec Edge Case #7).
        yk_flights = [
            env.flight_row("ATH", YK_EVE, "OUTBOUND", flight_number="LY541", dep_time="14:00", arr_time="16:15", economy_seats=2),
            env.flight_row("ATH", YK_DAY, "OUTBOUND", flight_number="LY543", dep_time="10:00", arr_time="12:15", economy_seats=2),
            env.flight_row("ATH", "2027-10-15", "INBOUND", flight_number="LY544", dep_time="11:00", arr_time="13:15", economy_seats=2),
        ]
        assert env.sync_flights(yk_flights, destinations=["ATH"], start_date="2027-10-08", end_date="2027-10-20", client=user).status_code == 200
        a_yk = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "סינון יום כיפור ללא סינון שבת",
                "destination_iatas": ["ATH"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-10-09",
                "window_end_date": "2027-10-17",
                "min_trip_nights": 3,
                "max_trip_nights": 7,
                "avoid_shabbat_and_yom_kippur": False,
                "notify_email": False,
            },
        )
        assert a_yk.status_code == 201, a_yk.text
        assert unwrap_alert(a_yk.json()).get("live_matches_count") == 0

        # Staying abroad across Yom Kippur (Thu 2027-10-07 -> Thu 2027-10-14) IS allowed!
        abroad_flights = [
            env.flight_row("ATH", "2027-10-07", "OUTBOUND", flight_number="LY541", dep_time="08:00", arr_time="10:15", economy_seats=2),
            env.flight_row("ATH", "2027-10-14", "INBOUND", flight_number="LY544", dep_time="11:00", arr_time="13:15", economy_seats=2),
        ]
        assert env.sync_flights(abroad_flights, destinations=["ATH"], start_date="2027-10-06", end_date="2027-10-20", client=user).status_code == 200
        a_yk_abroad = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "שהייה בחו״ל על יום כיפור",
                "destination_iatas": ["ATH"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-10-06",
                "window_end_date": "2027-10-16",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "avoid_shabbat_and_yom_kippur": False,
                "notify_email": False,
            },
        )
        assert a_yk_abroad.status_code == 201, a_yk_abroad.text
        abroad_matches = unwrap_alert(a_yk_abroad.json()).get("live_matches") or []
        assert any(
            m.get("departure_date") == "2027-10-07" and m.get("return_date") == "2027-10-14"
            for m in abroad_matches
        ), f"Expected staying-abroad pair 2027-10-07->2027-10-14 to match, got {abroad_matches}"
        assert not any(
            m.get("departure_date") in {YK_EVE, YK_DAY} for m in abroad_matches
        ), f"TLV Yom Kippur closure departures must never appear in matches: {abroad_matches}"


def test_f5_b_sundor_excluded_when_disabled_and_max_points_cap_enforced() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.b6@gmail.com")
        env.clear_all_bonus_rows()

        # Sync RHO (Sun d'Or 2U, 17,000 RT) and FCO (LY, 15,000/way = 30,000 RT)
        flights = [
            env.flight_row("RHO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
            env.flight_row("RHO", CLEAN_RET, "INBOUND", economy_seats=2),
            env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
            env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
        ]
        assert env.sync_flights(flights, destinations=["RHO", "FCO"], client=user).status_code == 200

        # include_sundor_flights=False excludes RHO
        a_no_sd = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ללא סאן דור",
                "destination_iatas": ["RHO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "include_sundor_flights": False,
                "notify_email": False,
            },
        )
        assert a_no_sd.status_code == 201, a_no_sd.text
        assert unwrap_alert(a_no_sd.json()).get("live_matches_count") == 0

        # max_points_per_ticket=20000 is strictly between FCO's 15,000 one-way and 30,000 RT sum
        # so it genuinely enforces round-trip summation (Defect #17 / UX Spec Edge Case #12).
        a_mid_pts = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "תקרת נקודות 20000",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "max_points_per_ticket": 20000,
                "notify_email": False,
            },
        )
        assert a_mid_pts.status_code == 201, a_mid_pts.text
        mid_alert = unwrap_alert(a_mid_pts.json())
        assert mid_alert.get("live_matches_count") == 0, (
            f"FCO 30,000 RT must be rejected at max_points_per_ticket=20000 (not compared one-way 15,000): {mid_alert}"
        )

        # Positive boundary: at max_points_per_ticket=30000 (exact RT sum), FCO DOES match
        assert user.delete(f"/api/v1/alerts/{mid_alert['id']}").status_code == 200
        a_exact_pts = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "תקרת נקודות 30000",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "max_points_per_ticket": 30000,
                "notify_email": False,
            },
        )
        assert a_exact_pts.status_code == 201, a_exact_pts.text
        assert unwrap_alert(a_exact_pts.json()).get("live_matches_count", 0) >= 1, (
            "FCO 30,000 RT must match at exact boundary max_points_per_ticket=30000"
        )


def test_f5_b_required_seats_four_sets_requires_two_plus_verification_flag() -> None:
    """UX Spec Edge Case #13: required_seats >= 3 marks live matches with requires_two_plus_verification=True."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.b8@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        a_family4 = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "משפחה 4 נוסעים",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "required_seats": 4,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert a_family4.status_code == 201, a_family4.text
        alert4 = unwrap_alert(a_family4.json())
        assert alert4.get("live_matches_count", 0) >= 1
        assert alert4["live_matches"][0].get("requires_two_plus_verification") is True

        a_couple2 = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "זוג 2 נוסעים",
                "destination_iatas": ["ATH"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert a_couple2.status_code == 201, a_couple2.text
        alert2 = unwrap_alert(a_couple2.json())
        assert alert2.get("live_matches_count", 0) >= 1
        assert alert2["live_matches"][0].get("requires_two_plus_verification") is False


def test_f5_b_smtp_unconfigured_resilience_still_shows_in_app_matches() -> None:
    with M7TestEnv(smtp_test_mode=False) as env:
        user, _ = env.make_user_client("hunter.b7@gmail.com", notifications_enabled=True)
        env.clear_all_bonus_rows()

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "עמידות ללא SMTP",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "notify_email": True,
            },
        )
        assert created.status_code == 201, created.text

        # Sync matching flights while SMTP is completely unconfigured — MUST NOT crash & MUST show live_matches!
        sync_resp = env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user)
        assert sync_resp.status_code == 200, sync_resp.text

        listing = user.get("/api/v1/alerts").json()
        assert listing.get("email_configured") is False
        alert = listing["alerts"][0]
        assert alert.get("live_matches_count", 0) >= 1
        assert len(alert.get("live_matches") or []) >= 1


# ===========================================================================
# F6: Hunter Lifecycle & Edge Boundaries (7 tests)
# ===========================================================================
def test_f6_b_resume_paused_alert_at_15_active_cap_returns_409() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6b1@gmail.com")
        env.clear_all_bonus_rows()
        dest_pool = ["FCO", "MXP", "ATH", "LHR", "LTN", "CDG", "AMS", "VIE", "PRG", "BUD", "MAD", "BCN", "LIS", "ZRH", "BKK"]
        ids: list[str] = []
        for idx, dest in enumerate(dest_pool):
            r = user.post(
                "/api/v1/alerts",
                json={
                    "alert_name": f"ציד #{idx + 1}",
                    "destination_iatas": [dest],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-01",
                    "window_end_date": "2027-05-20",
                    "notify_email": False,
                },
            )
            assert r.status_code == 201
            ids.append(unwrap_alert(r.json())["id"])

        # Pause #1, create #16 (now 15 active + 1 paused), then try to resume #1 -> 409
        assert user.patch(f"/api/v1/alerts/{ids[0]}", json={"status": "PAUSED"}).status_code == 200
        r16 = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד 16",
                "destination_iatas": ["JFK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-20",
                "notify_email": False,
            },
        )
        assert r16.status_code == 201
        resume_resp = user.patch(f"/api/v1/alerts/{ids[0]}", json={"status": "ACTIVE"})
        assert resume_resp.status_code == 409, f"Expected 409 resuming at 15-cap, got {resume_resp.status_code}"


def test_f6_b_sold_out_reconcile_clears_previously_matched_live_matches() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6b2@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "אזילה אחרי התאמה",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "notify_email": False,
            },
        )
        assert created.status_code == 201
        assert unwrap_alert(created.json()).get("live_matches_count", 0) >= 1

        # Reconcile empty removes the flights -> live_matches MUST clear to 0!
        assert env.reconcile_empty(["FCO"], CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        alert = user.get("/api/v1/alerts").json()["alerts"][0]
        assert alert.get("live_matches_count") == 0
        assert (alert.get("live_matches") or []) == []
        assert alert_status(alert) == "ACTIVE"


def test_f6_b_zero_match_sync_still_updates_last_checked_at() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6b3@gmail.com")
        env.clear_all_bonus_rows()
        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "סנכרון ללא התאמה",
                "destination_iatas": ["LIS"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "notify_email": False,
            },
        )
        assert created.status_code == 201
        alert_id = unwrap_alert(created.json())["id"]

        # Wind last_checked_at back to an old timestamp in temp DB so we can observe update deterministically
        old_ts = "2025-01-01T00:00:00Z"
        conn = sqlite3.connect(str(env.db_path))
        try:
            conn.execute("UPDATE saved_alerts SET last_checked_at = ? WHERE id = ?", (old_ts, alert_id))
            conn.commit()
        finally:
            conn.close()

        # Reconcile empty for LIS on the matching May window -> 0 matches for LIS,
        # yet destination-scoped evaluation MUST still refresh last_checked_at (UX Spec Edge Case #2).
        assert env.reconcile_empty(["LIS"], "2027-05-01", "2027-05-15", client=user).status_code == 200
        alert = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)
        assert alert.get("live_matches_count") == 0
        assert alert.get("last_checked_at") and alert["last_checked_at"] > old_ts


def test_f6_b_expired_window_alert_transitions_to_expired_status() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6b4@gmail.com")
        env.clear_all_bonus_rows()
        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "חלון שפג תוקפו",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "notify_email": False,
            },
        )
        assert created.status_code == 201
        alert_id = unwrap_alert(created.json())["id"]

        # Simulate passage of time by setting window_end_date in the past in temp DB
        conn = sqlite3.connect(str(env.db_path))
        try:
            conn.execute(
                "UPDATE saved_alerts SET window_start_date = '2024-01-01', window_end_date = '2024-01-10' WHERE id = ?",
                (alert_id,),
            )
            conn.commit()
        finally:
            conn.close()

        assert user.post("/api/v1/alerts/check", json={}).status_code == 200
        alert = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)
        assert alert_status(alert) == "EXPIRED"


def test_f6_b_cross_user_alert_patch_delete_check_mark_seen_return_404() -> None:
    with M7TestEnv() as env:
        alice, _ = env.make_user_client("alice.f6b5@gmail.com")
        bob, _ = env.make_user_client("bob.f6b5@gmail.com")
        env.clear_all_bonus_rows()
        created = alice.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד פרטי",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "notify_email": False,
            },
        )
        assert created.status_code == 201
        alert_id = unwrap_alert(created.json())["id"]

        assert bob.get("/api/v1/alerts").json()["alerts"] == []
        assert bob.patch(f"/api/v1/alerts/{alert_id}", json={"status": "PAUSED"}).status_code == 404
        assert bob.delete(f"/api/v1/alerts/{alert_id}").status_code == 404
        assert bob.post(f"/api/v1/alerts/{alert_id}/check", json={}).status_code == 404
        assert bob.post(f"/api/v1/alerts/{alert_id}/mark-seen", json={}).status_code == 404


def test_f6_b_invalid_unsubscribe_token_404_and_invalid_required_seats_422() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        assert guest.get("/api/v1/alerts/unsubscribe/not-a-valid-token-xyz").status_code == 404
        assert guest.post("/api/v1/alerts/unsubscribe/not-a-valid-token-xyz", json={}).status_code == 404

        user, _ = env.make_user_client("hunter.f6b6@gmail.com")
        base = {
            "destination_iatas": ["FCO"],
            "date_selection_mode": "SPECIFIC_DATES",
            "window_start_date": "2027-05-01",
            "window_end_date": "2027-05-15",
            "notify_email": False,
        }
        assert user.post("/api/v1/alerts", json={**base, "required_seats": 0}).status_code == 422
        assert user.post("/api/v1/alerts", json={**base, "required_seats": 9}).status_code == 422


def test_f6_b_unsubscribe_token_from_first_email_remains_valid_after_second_email() -> None:
    """UX Spec Edge Case #14: RFC 8058 unsubscribe token from email #1 stays valid after email #2."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6b7@gmail.com", notifications_enabled=True)
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "יציבות טוקן הסרה",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "required_seats": 1,
                "match_direction": "ANY_DIRECTION",
                "preferred_cabins": ["ECONOMY"],
                "notify_email": True,
            },
        )
        assert created.status_code == 201, created.text
        alert_id = unwrap_alert(created.json())["id"]

        # Sync #1: 1-seat outbound only -> sends email #1
        sync1 = env.sync_flights(
            [env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=1)],
            destinations=["FCO"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            client=user,
        )
        assert sync1.status_code == 200, sync1.text
        outbox = user.router.share_email_service.get_test_outbox()
        assert len(outbox) >= 1, "Expected 1st alert email after outbound sync"
        m1 = re.search(r"/api/v1/alerts/unsubscribe/([A-Za-z0-9._\-]+)", json.dumps(outbox[-1], ensure_ascii=False))
        assert m1, "Missing unsubscribe token in 1st alert email"
        token_1 = m1.group(1)

        # Sync #2: Upgrade to 2+ round-trip (Upgrade Override bypasses cooldown -> sends email #2)
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        outbox_after = user.router.share_email_service.get_test_outbox()
        assert len(outbox_after) >= 2, "Expected 2nd alert email after round-trip 2+ upgrade sync"

        # Token #1 from the FIRST email MUST still work cleanly (GET read-only, POST pauses)
        get_resp = guest.get(f"/api/v1/alerts/unsubscribe/{token_1}")
        assert get_resp.status_code == 200, f"Token #1 invalidated after 2nd email: {get_resp.status_code}"
        cur = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)
        assert alert_status(cur) != "PAUSED"

        post_resp = guest.post(
            f"/api/v1/alerts/unsubscribe/{token_1}",
            headers={"Accept": "application/json"},
            form_body={"List-Unsubscribe": "One-Click"},
        )
        assert post_resp.status_code == 200, post_resp.text
        after = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)
        assert alert_status(after) == "PAUSED"


# ===========================================================================
# F7: UX Spec RTL, Security & Legacy Schema Migration Boundaries (5 tests)
# ===========================================================================
def _find_hebrew_rtl_violations(text: str) -> list[str]:
    in_code_fence = False
    violations: list[str] = []
    hebrew_re = re.compile(r"[\u0590-\u05ff]")
    prefix_re = re.compile(r"^(?:#{1,6}\s+|[-*+]\s+(?:\[[ xX]\]\s+)?|\d+\.\s+|>\s+)*")

    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence or not stripped or stripped.startswith("|") or stripped.startswith("---"):
            continue
        body = prefix_re.sub("", stripped)
        if not body or not hebrew_re.search(body):
            continue
        if not body.startswith("\u200f"):
            violations.append(f"L{lineno}: missing U+200F: {stripped[:90]}")
    return violations


def test_f7_b_ux_spec_hebrew_rtl_no_bare_latin_leading_hebrew_lines() -> None:
    for rel_path in ("docs/08_bonus_seat_hunter_ux_spec.md", "TEST_INFRA.md"):
        doc_path = PROJECT_ROOT / rel_path
        assert doc_path.exists(), f"Missing {doc_path}"
        violations = _find_hebrew_rtl_violations(doc_path.read_text("utf-8"))
        assert not violations, (
            f"{rel_path} has Hebrew lines missing leading U+200F (breaks RTL alignment):\n"
            + "\n".join(violations[:15])
        )


def test_f7_b_all_mutating_endpoints_enforce_auth_401_and_csrf_403() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        user, _ = env.make_user_client("sec.f7b2@gmail.com")
        bad_csrf = {"X-CSRF-Token": "forged-csrf-token"}

        cases = [
            ("POST", "/api/v1/favorites", {"proposal_snapshot": {}}),
            ("POST", "/api/v1/alerts", {"destination_iatas": ["FCO"]}),
            ("POST", "/api/v1/alerts/check", {}),
            ("POST", "/api/v1/share/email", env.make_share_plan_payload()),
            ("PUT", "/api/v1/auth/notifications", {"notifications_enabled": True}),
            ("PUT", "/api/v1/profile", {"adults_count": 2, "children": []}),
        ]
        for method, path, body in cases:
            g_resp = guest.request(method, path, json_body=body)
            assert g_resp.status_code == 401, f"Guest {method} {path} expected 401, got {g_resp.status_code}"
            u_resp = user.request(method, path, json_body=body, headers=bad_csrf)
            assert u_resp.status_code == 403, f"Bad CSRF {method} {path} expected 403, got {u_resp.status_code}"


def test_f7_b_legacy_db_auto_migrates_new_saved_proposals_and_saved_alerts_columns() -> None:
    with M7TestEnv() as env:
        # Build an authentic pre-M7 (commit 632d2f7) schema for saved_proposals (29 cols + old CHECK)
        # and saved_alerts (30 cols) lacking only the 6+4 new M7 columns.
        conn = sqlite3.connect(str(env.db_path))
        try:
            conn.execute(
                """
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
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE saved_alerts (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    alert_name TEXT NOT NULL DEFAULT '' CHECK (length(alert_name) <= 120),
                    origin_iata TEXT NOT NULL DEFAULT 'TLV',
                    destination_iatas_json TEXT NOT NULL CHECK (json_valid(destination_iatas_json)),
                    expanded_airport_iatas_json TEXT NOT NULL CHECK (json_valid(expanded_airport_iatas_json)),
                    date_selection_mode TEXT NOT NULL CHECK (date_selection_mode IN ('SPECIFIC_DATES', 'HOLIDAY_DIRECT_INTENT')),
                    holiday_code TEXT,
                    target_year INTEGER CHECK (target_year IS NULL OR target_year BETWEEN 2025 AND 2035),
                    window_start_date TEXT NOT NULL,
                    window_end_date TEXT NOT NULL,
                    min_trip_nights INTEGER NOT NULL DEFAULT 4 CHECK (min_trip_nights >= 1),
                    max_trip_nights INTEGER NOT NULL DEFAULT 10 CHECK (max_trip_nights >= min_trip_nights),
                    required_seats INTEGER NOT NULL DEFAULT 2 CHECK (required_seats BETWEEN 1 AND 8),
                    match_direction TEXT NOT NULL DEFAULT 'BOTH_DIRECTIONS' CHECK (match_direction IN (
                        'BOTH_DIRECTIONS', 'ANY_DIRECTION', 'OUTBOUND_ONLY'
                    )),
                    preferred_cabins_json TEXT NOT NULL DEFAULT '["ECONOMY"]',
                    allow_split_cabin INTEGER NOT NULL DEFAULT 1 CHECK (allow_split_cabin IN (0, 1)),
                    include_sundor_flights INTEGER NOT NULL DEFAULT 1 CHECK (include_sundor_flights IN (0, 1)),
                    avoid_shabbat_and_yom_kippur INTEGER NOT NULL DEFAULT 0 CHECK (avoid_shabbat_and_yom_kippur IN (0, 1)),
                    max_points_per_ticket INTEGER CHECK (max_points_per_ticket IS NULL OR max_points_per_ticket > 0),
                    created_from_zero_bonus INTEGER NOT NULL DEFAULT 0 CHECK (created_from_zero_bonus IN (0, 1)),
                    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'PAUSED', 'TRIGGERED', 'EXPIRED')),
                    cooldown_hours INTEGER NOT NULL DEFAULT 24 CHECK (cooldown_hours BETWEEN 1 AND 168),
                    last_checked_at TEXT,
                    last_matched_fingerprint TEXT,
                    last_notified_at TEXT,
                    notification_count INTEGER NOT NULL DEFAULT 0 CHECK (notification_count >= 0),
                    unsubscribe_token_sha256 TEXT NOT NULL UNIQUE CHECK (length(unsubscribe_token_sha256) = 64),
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

        # Startup must migrate all required columns without error
        _ = env.make_guest_client()

        conn = sqlite3.connect(str(env.db_path))
        try:
            sp_cols = {r[1] for r in conn.execute("PRAGMA table_info(saved_proposals)").fetchall()}
            sa_cols = {r[1] for r in conn.execute("PRAGMA table_info(saved_alerts)").fetchall()}
        finally:
            conn.close()

        for col in (
            "return_origin_iata",
            "outbound_bonus_id",
            "inbound_bonus_id",
            "saved_min_points_per_bonus_ticket",
            "saved_outbound_seats",
            "saved_inbound_seats",
        ):
            assert col in sp_cols, f"Missing migrated column saved_proposals.{col}"

        for col in (
            "notify_email",
            "last_seen_match_fingerprint",
            "live_matches_count",
            "last_matched_at",
        ):
            assert col in sa_cols, f"Missing migrated column saved_alerts.{col}"


def test_f7_b_static_path_traversal_blocked_403_or_404() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        for bad_path in (
            "/../../etc/passwd",
            "/src/../../backend/app/main.py",
            "/%2e%2e/%2e%2e/etc/passwd",
        ):
            r = guest.get(bad_path)
            assert r.status_code in (400, 403, 404), f"Path traversal {bad_path} returned {r.status_code}"
            assert "root:" not in r.text


def test_f7_b_session_payload_never_leaks_secrets_or_tokens() -> None:
    with M7TestEnv() as env:
        user, sess = env.make_user_client("sec.f7b5@gmail.com")
        raw = json.dumps(sess).lower()
        assert "password" not in raw
        assert "secret" not in raw
        assert "session_token_hash" not in raw
        assert "access_token" not in raw
        assert "refresh_token" not in raw
        assert "insights" not in raw
        # Guest session must never expose any signed-in user email
        guest = env.make_guest_client()
        g_sess = guest.get("/api/v1/auth/session").json()
        assert g_sess.get("authenticated") is False
        assert "sec.f7b5@gmail.com" not in json.dumps(g_sess)

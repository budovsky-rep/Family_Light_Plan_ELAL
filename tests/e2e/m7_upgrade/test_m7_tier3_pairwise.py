"""Tier 3 E2E Tests: Pairwise Cross-Feature Interactions (12 tests).

Tests end-to-end interactions across pairs and chains of feature areas F1–F7:
- Favorites + Live Sync + Per-Card Share
- Sold-Out Favorite -> Bonus-Seat Hunter -> Seat Restoration
- Analytics + Admin Dashboard + Insights Rollback + User Actions
- Multi-User Isolation + OAuth PKCE + CSRF
- Email-Enabled Alert + Sync + RFC 8058 Unsubscribe + Re-Sync Silence
- Open-Jaw Favorite + Partial Reconcile + Profile Household Size Rehydration
- Zero-Bonus Search Suggestion -> Hunter Alert -> Sync -> Mark-Seen
- Holiday PESACH 2027 Alert + Reconcile + CLI `check-alerts`
- LON Metro Alert (`LHR`+`LTN`) + Shabbat Filtering
- Account Deletion Cascade + Multi-User Isolation
- Raw EL AL `AccumulatedOutput` Sync -> Favorite + Alert Co-Update
- Full 5-Step Admin Analytics Funnel + CSV Export Consistency
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys

from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_RET,
    PESACH_DEP,
    PESACH_RET,
    PROJECT_ROOT,
    SHABBAT_FRI,
    EnvGuard,
    M7TestEnv,
    alert_status,
    is_matched_status,
    unwrap_alert,
    unwrap_favorite,
)


def test_p01_search_save_favorite_sync_delta_and_native_per_card_email_share() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("p01.alice@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        search = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET)
        assert search.status_code == 200
        prop = search.json()["proposals"][0]

        saved = user.post("/api/v1/favorites", json={"proposal_snapshot": prop, "user_note": "רומא מאי"})
        assert saved.status_code == 201

        # Live sync drops seats 2 -> 1 on outbound and upgrades inbound to Business
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ=1,
                in_econ=0,
                in_biz=2,
                reconcile_first=True,
                client=user,
            ).status_code
            == 200
        )

        fav = user.get("/api/v1/favorites").json()["items"][0]
        assert fav["is_bookable"] is True
        assert fav["live_changes"]["has_changes"] is True
        assert fav["live_changes"]["seats_changed"] is True
        assert fav["live_proposal"]["itinerary"]["booking_deep_link_url"]

        # Share the live proposal via native per-card email share
        share = user.post(
            "/api/v1/share/email",
            json=env.make_share_plan_payload(fav["live_proposal"], recipients=["spouse.p01@gmail.com"]),
        )
        assert share.status_code == 200, share.text
        assert share.json()["delivery_mode"] == "test_outbox"
        assert len(user.router.share_email_service.get_test_outbox()) == 1


def test_p02_favorite_sells_out_then_hunter_alert_catches_restored_seats() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("p02.alice@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201

        # Flights sell out on sync
        assert env.reconcile_empty(["FCO"], CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        fav = user.get("/api/v1/favorites").json()["items"][0]
        assert fav["is_bookable"] is False
        assert fav["live_proposal"]["itinerary"]["booking_deep_link_url"] is None

        # User creates Bonus-Seat Hunter for the same route/window
        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "חזרה לרומא",
                "destination_iatas": ["FCO"],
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
        assert created.status_code == 201
        alert_id = unwrap_alert(created.json())["id"]
        assert unwrap_alert(created.json())["live_matches_count"] == 0

        # Subsequent sync restores seats -> BOTH Hunter and Favorite recover live!
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        alerts = user.get("/api/v1/alerts").json()
        alert = next(a for a in alerts["alerts"] if a["id"] == alert_id)
        assert alert["live_matches_count"] >= 1
        assert alert["has_unseen_matches"] is True
        assert is_matched_status(alert_status(alert))

        # Inspect and mark seen
        assert user.post(f"/api/v1/alerts/{alert_id}/mark-seen", json={}).status_code == 200
        after = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)
        assert after["has_unseen_matches"] is False

        # Favorite also reflects restored availability live
        fav_restored = user.get("/api/v1/favorites").json()["items"][0]
        assert fav_restored["is_bookable"] is True
        assert fav_restored["live_availability_status"] == "AVAILABLE"


def test_p03_analytics_tracks_search_open_save_alert_trigger_email_after_insights_rollback() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        user, _ = env.make_user_client("p03.user@gmail.com", notifications_enabled=True)
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200

        # Confirm Insights is gone while Analytics stays operational
        assert user.get("/insights").status_code == 404
        assert (
            user.post("/api/v1/analytics/events", json={"event_type": "insights_viewed"}).status_code == 400
        )

        # Full user activity sequence (including client-side page_visit beacon for sequential funnel)
        beacon_hdrs = {
            "Host": "127.0.0.1:8000",
            "Origin": "http://127.0.0.1:8000",
            "Sec-Fetch-Site": "same-origin",
        }
        assert user.get("/").status_code == 200
        assert (
            user.post(
                "/api/v1/analytics/events",
                json={"event_type": "page_visit", "viewport_bucket": "desktop", "metadata": {"path": "/", "source": "client_js"}},
                headers=beacon_hdrs,
            ).status_code
            == 204
        )
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert (
            user.post(
                "/api/v1/analytics/events",
                json={"event_type": "open_proposal", "destination_iata": "FCO", "viewport_bucket": "desktop"},
                headers=beacon_hdrs,
            ).status_code
            == 204
        )
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201
        assert (
            user.post(
                "/api/v1/share/email",
                json=env.make_share_plan_payload(prop, recipients=["friend.p03@gmail.com"]),
            ).status_code
            == 200
        )
        assert (
            user.post(
                "/api/v1/alerts",
                json={
                    "alert_name": "ציד אנליטיקס",
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-01",
                    "window_end_date": "2027-05-15",
                    "min_trip_nights": 5,
                    "max_trip_nights": 8,
                    "notify_email": True,
                },
            ).status_code
            == 201
        )

        # Verify tracked cleanly in admin summary, funnel, and CSV
        summary = admin.get("/api/v1/admin/analytics/summary", params={"range": "30d"})
        assert summary.status_code == 200
        kpis = summary.json()["kpis"]
        assert int(kpis.get("total_searches", 0)) >= 1

        funnel = admin.get("/api/v1/admin/analytics/funnel", params={"range": "30d"})
        assert funnel.status_code == 200
        step_map = {s["event_type"]: s["count"] for s in funnel.json()["ordered_steps"]}
        assert step_map["search_executed"] >= 1
        assert step_map["open_proposal"] >= 1

        csv_r = admin.get("/api/v1/admin/analytics/export.csv", params={"range": "30d", "dataset": "daily"})
        assert csv_r.status_code == 200 and csv_r.text.startswith("\ufeff")

        # Verify event types recorded in usage_events table
        conn = sqlite3.connect(str(env.db_path))
        try:
            recorded = {r[0] for r in conn.execute("SELECT DISTINCT event_type FROM usage_events").fetchall()}
        finally:
            conn.close()
        assert {"search_executed", "open_proposal", "proposal_saved", "alert_created", "proposal_emailed"}.issubset(
            recorded
        )


def test_p04_multi_user_isolation_csrf_and_oauth_pkce_across_favorites_and_hunter() -> None:
    with M7TestEnv() as env:
        alice, _ = env.make_user_client("alice.p04@gmail.com", use_oauth=True)
        bob, _ = env.make_user_client("bob.p04@gmail.com", use_oauth=True)
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=alice).status_code == 200

        prop = env.search_explicit(alice, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        fav_id = unwrap_favorite(alice.post("/api/v1/favorites", json={"proposal_snapshot": prop}).json())["id"]
        alert_id = unwrap_alert(
            alice.post(
                "/api/v1/alerts",
                json={
                    "alert_name": "ציד אליס",
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-01",
                    "window_end_date": "2027-05-15",
                    "notify_email": False,
                },
            ).json()
        )["id"]

        # Bob cannot see or mutate Alice's favorites or alerts
        assert bob.get("/api/v1/favorites").json()["total_count"] == 0
        assert bob.get("/api/v1/alerts").json()["alerts"] == []
        assert bob.patch(f"/api/v1/favorites/{fav_id}", json={"user_note": "x"}).status_code == 404
        assert bob.delete(f"/api/v1/favorites/{fav_id}").status_code == 404
        assert bob.patch(f"/api/v1/alerts/{alert_id}", json={"status": "PAUSED"}).status_code == 404
        assert bob.post(f"/api/v1/alerts/{alert_id}/mark-seen", json={}).status_code == 404
        assert bob.delete(f"/api/v1/alerts/{alert_id}").status_code == 404

        # Even Alice fails without valid CSRF
        assert (
            alice.delete(f"/api/v1/alerts/{alert_id}", headers={"X-CSRF-Token": "wrong"}).status_code == 403
        )
        assert len(alice.get("/api/v1/alerts").json()["alerts"]) == 1


def test_p05_email_alert_sync_outbox_rfc8058_unsubscribe_silences_subsequent_sync() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("p05.mail@gmail.com", notifications_enabled=True)
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "מייל והסרה",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-20",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "notify_email": True,
            },
        )
        assert created.status_code == 201
        alert_id = unwrap_alert(created.json())["id"]

        # First sync sends email into test outbox
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        outbox = user.router.share_email_service.get_test_outbox()
        assert len(outbox) == 1
        blob = json.dumps(outbox[0], ensure_ascii=False)
        m = re.search(r"/api/v1/alerts/unsubscribe/([A-Za-z0-9._\-]+)", blob)
        assert m, "Unsubscribe URL not found in email"
        token = m.group(1)

        # GET is read-only
        assert guest.get(f"/api/v1/alerts/unsubscribe/{token}").status_code == 200
        assert alert_status(user.get("/api/v1/alerts").json()["alerts"][0]) != "PAUSED"

        # POST pauses alert
        assert (
            guest.post(
                f"/api/v1/alerts/unsubscribe/{token}",
                headers={"Accept": "application/json"},
                form_body={"List-Unsubscribe": "One-Click"},
            ).status_code
            == 200
        )
        assert alert_status(user.get("/api/v1/alerts").json()["alerts"][0]) == "PAUSED"

        # Subsequent sync with brand-new flights MUST NOT send another email
        user.router.share_email_service.clear_test_outbox()
        assert env.sync_roundtrip("FCO", "2027-05-05", "2027-05-12", client=user).status_code == 200
        assert user.router.share_email_service.get_test_outbox() == []


def test_p06_open_jaw_favorite_partial_leg_reconcile_and_profile_household_rehydration() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(
            "p06.openjaw@gmail.com",
            profile={"adults_count": 4, "children": []},
        )
        env.clear_non_live_bonus_rows()
        flights = [
            env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
            env.flight_row("MXP", CLEAN_RET, "INBOUND", economy_seats=2),
        ]
        assert env.sync_flights(flights, destinations=["FCO", "MXP"], client=user).status_code == 200

        search = env.search_explicit(user, ["FCO", "MXP"], CLEAN_DEP, CLEAN_RET, include_open_jaw=True)
        oj = next(
            p
            for p in search.json()["proposals"]
            if p["itinerary"]["destination_iata"] == "FCO" and p["itinerary"]["return_origin_iata"] == "MXP"
        )
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": oj}).status_code == 201

        # Update family profile (4 adults -> 2 adults) and verify rehydration uses live profile
        assert user.put("/api/v1/profile", json={"adults_count": 2, "children": []}).status_code == 200
        fav1 = user.get("/api/v1/favorites").json()["items"][0]
        assert fav1["is_bookable"] is True
        assert fav1["live_proposal"]["itinerary"]["return_origin_iata"] == "MXP"

        # Reconcile MXP inbound empty -> Open-Jaw becomes PARTIAL_AVAILABLE (OUTBOUND_ONLY)
        assert env.reconcile_empty(["MXP"], CLEAN_RET, CLEAN_RET, client=user).status_code == 200
        fav2 = user.get("/api/v1/favorites").json()["items"][0]
        assert fav2["live_availability_status"] == "PARTIAL_AVAILABLE"
        assert fav2["live_proposal"]["itinerary"]["bonus_direction_coverage"] == "OUTBOUND_ONLY"
        assert fav2["live_proposal"]["itinerary"]["outbound_bonus_seats"] >= 2
        assert fav2["live_proposal"]["itinerary"]["inbound_bonus_seats"] == 0


def test_p07_zero_bonus_search_suggestion_to_hunter_alert_sync_match_and_mark_seen() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("p07.zero@gmail.com")
        env.clear_all_bonus_rows()

        with EnvGuard({"ELAL_LIVE_FETCH_ENABLED": "1"}):
            s_resp = env.search_explicit(user, ["LIS"], CLEAN_DEP, CLEAN_RET)
            assert s_resp.status_code == 200, s_resp.text
            s_data = s_resp.json()
            assert s_data["count"] == 0
            suggestion = s_data.get("zero_bonus_alert_suggestion")
            assert isinstance(suggestion, dict), f"Missing zero_bonus_alert_suggestion: {s_data.keys()}"

        # Use suggested criteria to create an in-app Hunter alert
        alert_body = {
            "alert_name": suggestion.get("suggested_alert_name") or "ציד ליסבון",
            "destination_iatas": suggestion.get("destination_iatas") or ["LIS"],
            "date_selection_mode": "SPECIFIC_DATES",
            "window_start_date": "2027-05-01",
            "window_end_date": "2027-05-15",
            "min_trip_nights": 5,
            "max_trip_nights": 8,
            "notify_email": False,
        }
        created = user.post("/api/v1/alerts", json=alert_body)
        assert created.status_code == 201, created.text
        alert_id = unwrap_alert(created.json())["id"]

        # Sync matching LIS flights
        assert env.sync_roundtrip("LIS", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        alert = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)
        assert alert["live_matches_count"] >= 1
        assert alert["has_unseen_matches"] is True

        assert user.post(f"/api/v1/alerts/{alert_id}/mark-seen", json={}).status_code == 200
        after = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)
        assert after["has_unseen_matches"] is False


def test_p08_pesach_2027_holiday_alert_reconcile_cleanup_and_cli_check_alerts_sweep() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("p08.pesach@gmail.com")
        env.clear_all_bonus_rows()

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "פסח 2027 רומא",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "holiday_code": "PESACH",
                "target_year": 2027,
                "min_trip_nights": 4,
                "max_trip_nights": 8,
                "notify_email": False,
            },
        )
        assert created.status_code == 201, created.text
        alert_id = unwrap_alert(created.json())["id"]

        assert env.sync_roundtrip("FCO", PESACH_DEP, PESACH_RET, client=user).status_code == 200
        assert next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)["live_matches_count"] >= 1

        # Reconcile empty removes Pesach flights
        assert env.reconcile_empty(["FCO"], PESACH_DEP, PESACH_RET, client=user).status_code == 200
        assert next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)["live_matches_count"] == 0

        # CLI check-alerts sweep runs cleanly against the same DB
        cli_res = subprocess.run(
            [sys.executable, "-m", "backend.app.cli.main", "--db-path", str(env.db_path), "check-alerts", "--json"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert cli_res.returncode == 0, cli_res.stderr
        sweep = json.loads(cli_res.stdout)
        assert int(sweep.get("checked_alerts", 0)) >= 1


def test_p09_lon_metro_alert_shabbat_filtering_excludes_fri_afternoon_and_matches_weekday() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("p09.lon@gmail.com")
        env.clear_all_bonus_rows()

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "לונדון שומר שבת",
                "destination_iatas": ["LON"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "avoid_shabbat_and_yom_kippur": True,
                "notify_email": False,
            },
        )
        assert created.status_code == 201
        alert_id = unwrap_alert(created.json())["id"]

        # Sync a clean weekday LHR->LTN pair + a Friday afternoon LHR flight (updated to 16:00 in DB)
        flights = [
            env.flight_row("LHR", CLEAN_DEP, "OUTBOUND", flight_number="LY315", dep_time="09:05", arr_time="12:35", economy_seats=2),
            env.flight_row("LHR", SHABBAT_FRI, "OUTBOUND", flight_number="LY317", dep_time="09:05", arr_time="12:35", economy_seats=2),
            env.flight_row("LTN", CLEAN_RET, "INBOUND", flight_number="LY312", dep_time="11:05", arr_time="18:00", economy_seats=2),
            env.flight_row("LTN", "2027-05-13", "INBOUND", flight_number="LY314", dep_time="11:05", arr_time="18:00", economy_seats=2),
        ]
        assert env.sync_flights(flights, destinations=["LON"], client=user).status_code == 200
        conn = sqlite3.connect(str(env.db_path))
        try:
            conn.execute(
                "UPDATE elal_bonus_availability SET departure_time_local = '16:00', arrival_time_local = '19:30' "
                "WHERE flight_date = ? AND flight_number = 'LY317'",
                (SHABBAT_FRI,),
            )
            conn.commit()
        finally:
            conn.close()

        chk = user.post(f"/api/v1/alerts/{alert_id}/check", json={})
        assert chk.status_code == 200, chk.text
        matches = unwrap_alert(chk.json()).get("live_matches") or []
        assert len(matches) >= 1
        assert any(m.get("departure_date") == CLEAN_DEP for m in matches)
        assert not any(m.get("departure_date") == SHABBAT_FRI for m in matches), (
            f"Shabbat Fri 16:00 flight must be excluded from LON matches: {matches}"
        )


def test_p10_account_deletion_cascades_favorites_and_alerts_without_affecting_other_user() -> None:
    with M7TestEnv() as env:
        alice, _ = env.make_user_client("alice.p10@gmail.com")
        bob, _ = env.make_user_client("bob.p10@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=alice).status_code == 200

        prop = env.search_explicit(alice, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        for cli, label in ((alice, "אליס"), (bob, "בוב")):
            assert cli.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201
            assert (
                cli.post(
                    "/api/v1/alerts",
                    json={
                        "alert_name": f"ציד {label}",
                        "destination_iatas": ["FCO"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": "2027-05-01",
                        "window_end_date": "2027-05-15",
                        "notify_email": False,
                    },
                ).status_code
                == 201
            )

        # Alice deletes her account
        del_resp = alice.delete("/api/v1/auth/account")
        assert del_resp.status_code == 200, del_resp.text

        # Bob's favorite and alert remain completely intact
        assert bob.get("/api/v1/favorites").json()["total_count"] == 1
        assert len(bob.get("/api/v1/alerts").json()["alerts"]) == 1

        # DB contains only Bob's rows (1 favorite, 1 alert)
        conn = sqlite3.connect(str(env.db_path))
        try:
            fav_cnt = conn.execute("SELECT COUNT(*) FROM saved_proposals").fetchone()[0]
            alert_cnt = conn.execute("SELECT COUNT(*) FROM saved_alerts").fetchone()[0]
        finally:
            conn.close()
        assert fav_cnt == 1
        assert alert_cnt == 1


def test_p11_accumulated_output_raw_elal_sync_updates_both_favorite_and_hunter_alert() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("p11.acc@gmail.com")
        env.clear_all_bonus_rows()

        # Import initial flights using raw EL AL AccumulatedOutput format
        acc_payload = env.accumulated_output_payload(
            [
                {
                    "SegmentRoute": "TLVFCO",
                    "SegmentDepDate": CLEAN_DEP,
                    "SegmentDepTime": "07:15",
                    "SegmentArrTime": "10:00",
                    "FlightCarrier": "LY",
                    "FlightNumber": "381",
                    "RBD": "E",
                    "NewAvailability": "2+",
                },
                {
                    "SegmentRoute": "FCOTLV",
                    "SegmentDepDate": CLEAN_RET,
                    "SegmentDepTime": "21:45",
                    "SegmentArrTime": "02:10",
                    "FlightCarrier": "LY",
                    "FlightNumber": "384",
                    "RBD": "E",
                    "NewAvailability": "2+",
                },
            ]
        )
        sync_resp = user.post(
            "/api/v1/elal-bonus/sync",
            json={
                "origin": "TLV",
                "destinations": ["FCO"],
                "start_date": "2027-05-01",
                "end_date": "2027-05-15",
                "rbd_payload": acc_payload,
            },
        )
        assert sync_resp.status_code == 200, sync_resp.text

        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201
        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד רומא גולמי",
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
        assert unwrap_alert(created.json())["live_matches_count"] >= 1
        assert user.get("/api/v1/favorites").json()["items"][0]["is_bookable"] is True


def test_p12_admin_analytics_full_five_step_funnel_and_csv_consistency() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        visitor = env.make_guest_client()
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=visitor).status_code == 200

        # Drive all 5 sequential funnel steps for one visitor:
        # 1) page_visit (client beacon) -> 2) search_executed -> 3) open_proposal -> 4) gmail_signin -> 5) outbound_booking_click
        beacon_hdrs = {
            "Host": "127.0.0.1:8000",
            "Origin": "http://127.0.0.1:8000",
            "Sec-Fetch-Site": "same-origin",
        }
        assert visitor.get("/").status_code == 200
        assert (
            visitor.post(
                "/api/v1/analytics/events",
                json={"event_type": "page_visit", "viewport_bucket": "desktop", "metadata": {"path": "/", "source": "client_js"}},
                headers=beacon_hdrs,
            ).status_code
            == 204
        )
        assert env.search_explicit(visitor, ["FCO"], CLEAN_DEP, CLEAN_RET).status_code == 200
        assert (
            visitor.post(
                "/api/v1/analytics/events",
                json={"event_type": "open_proposal", "destination_iata": "FCO", "viewport_bucket": "desktop"},
                headers=beacon_hdrs,
            ).status_code
            == 204
        )
        sess = env._login_via_oauth(visitor, email="p12.funnel@gmail.com", display_name="P12 Funnel")
        visitor.default_headers["X-CSRF-Token"] = sess["csrf_token"]
        assert (
            visitor.post(
                "/api/v1/analytics/events",
                json={
                    "event_type": "outbound_booking_click",
                    "destination_iata": "FCO",
                    "outbound_target": "ELAL_BOOKING",
                    "viewport_bucket": "desktop",
                },
                headers=beacon_hdrs,
            ).status_code
            == 204
        )

        funnel = admin.get("/api/v1/admin/analytics/funnel", params={"range": "30d"}).json()
        counts = {s["event_type"]: int(s["count"]) for s in funnel["ordered_steps"]}
        for step in ("page_visit", "search_executed", "open_proposal", "gmail_signin", "outbound_booking_click"):
            assert counts[step] >= 1, f"Funnel step {step} expected >=1, got {counts}"

        csv_resp = admin.get("/api/v1/admin/analytics/export.csv", params={"range": "30d", "dataset": "funnel"})
        assert csv_resp.status_code == 200
        for step in ("page_visit", "search_executed", "open_proposal", "gmail_signin", "outbound_booking_click"):
            assert step in csv_resp.text

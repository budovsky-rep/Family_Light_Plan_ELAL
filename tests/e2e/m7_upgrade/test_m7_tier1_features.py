"""Tier 1 E2E Tests: Isolated Feature Coverage (Happy Path, F1–F7).

41 pure pytest opaque-box tests (>= 5 per feature area F1–F7) derived directly
from `ORIGINAL_REQUEST.md` and `PROJECT.md § Feature Inventory & Interface Contracts`.
"""

from __future__ import annotations

import json
from pathlib import Path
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
    EnvGuard,
    M7TestEnv,
    alert_name,
    alert_status,
    is_matched_status,
    iter_active_app_files,
    unwrap_alert,
    unwrap_favorite,
)


# ===========================================================================
# F1: Insights Rollback (6 tests)
# ===========================================================================
def test_f1_insights_page_returns_404() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        resp = guest.get("/insights")
        assert resp.status_code == 404, f"Expected 404 for GET /insights, got {resp.status_code}"


def test_f1_insights_overview_api_returns_404() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        resp = guest.get("/api/v1/insights/overview")
        assert resp.status_code == 404, f"Expected 404 for /api/v1/insights/overview, got {resp.status_code}"


def test_f1_insights_route_signal_api_returns_404() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        resp = guest.get("/api/v1/insights/route-signal", params={"destination": "FCO"})
        assert resp.status_code == 404, f"Expected 404 for /api/v1/insights/route-signal, got {resp.status_code}"


def test_f1_cli_rollup_insights_removed_while_prune_salts_and_check_alerts_work() -> None:
    with M7TestEnv() as env:
        help_res = subprocess.run(
            [sys.executable, "-m", "backend.app.cli.main", "--help"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert help_res.returncode == 0, help_res.stderr
        assert "rollup-insights" not in (help_res.stdout + help_res.stderr)

        rollup_res = subprocess.run(
            [sys.executable, "-m", "backend.app.cli.main", "--db-path", str(env.db_path), "rollup-insights"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert rollup_res.returncode != 0, "rollup-insights subcommand must be rejected after R1 rollback"

        prune_res = subprocess.run(
            [sys.executable, "-m", "backend.app.cli.main", "--db-path", str(env.db_path), "prune-salts", "--json"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert prune_res.returncode == 0, prune_res.stderr
        prune_data = json.loads(prune_res.stdout)
        assert prune_data.get("status") == "ok"

        alerts_res = subprocess.run(
            [sys.executable, "-m", "backend.app.cli.main", "--db-path", str(env.db_path), "check-alerts", "--json"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert alerts_res.returncode == 0, alerts_res.stderr
        alerts_data = json.loads(alerts_res.stdout)
        assert "checked_alerts" in alerts_data


def test_f1_reconcile_live_bonus_slices_succeeds_without_snapshot_table() -> None:
    with M7TestEnv() as env:
        client = env.make_guest_client()
        env.clear_non_live_bonus_rows()
        sync_resp = env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=client)
        assert sync_resp.status_code == 200, sync_resp.text

        rec_resp = env.reconcile_empty(["FCO"], CLEAN_DEP, CLEAN_RET, client=client)
        assert rec_resp.status_code == 200, rec_resp.text
        rec_data = rec_resp.json()
        assert rec_data.get("live_fetch_status") == "RECONCILED_EMPTY_SLICE"
        assert int(rec_data.get("records_reconciled", 0)) >= 1

        conn = sqlite3.connect(str(env.db_path))
        try:
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
        finally:
            conn.close()
        assert "bonus_inventory_snapshots" not in tables


def test_f1_insights_files_deleted_and_static_codebase_clean() -> None:
    assert not (PROJECT_ROOT / "backend" / "app" / "insights_service.py").exists()
    assert not (PROJECT_ROOT / "tests" / "test_m6_insights.py").exists()

    forbidden_patterns = [
        re.compile(r"/api/v1/insights/overview"),
        re.compile(r"/api/v1/insights/route-signal"),
        re.compile(r"/insights(?![A-Za-z0-9_-])"),
        re.compile(r"\brollup-insights\b"),
        re.compile(r"\binsights_viewed\b"),
        re.compile(r"btn-open-insights"),
        re.compile(r"btn-mobile-dock-insights"),
        re.compile(r"m6-route-micro-signal"),
        re.compile(r"\binsights_service\b"),
    ]
    drop_allowed = re.compile(
        r"(?:DROP\s+TABLE\s+IF\s+EXISTS\s+bonus_inventory_snapshots\b|^\s*#.*drop.*bonus_inventory_snapshots\b)",
        re.I,
    )

    hits: list[str] = []
    for path in iter_active_app_files():
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        text = path.read_text("utf-8", errors="replace")
        for line_no, line in enumerate(text.splitlines(), start=1):
            for pat in forbidden_patterns:
                if pat.search(line):
                    hits.append(f"{rel}:{line_no} matched {pat.pattern}: {line.strip()[:100]}")
            if "bonus_inventory_snapshots" in line:
                if rel == "backend/app/storage_cache/repository.py" and drop_allowed.search(line):
                    continue
                hits.append(f"{rel}:{line_no} references bonus_inventory_snapshots: {line.strip()[:100]}")

    assert not hits, "Found leftover Insights references:\n" + "\n".join(hits[:20])


# ===========================================================================
# F2: Analytics & /admin/analytics Preserved (6 tests)
# ===========================================================================
def test_f2_analytics_beacon_accepts_allowed_events() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        beacon_hdrs = {
            "Host": "127.0.0.1:8000",
            "Origin": "http://127.0.0.1:8000",
            "Sec-Fetch-Site": "same-origin",
        }
        for payload in (
            {"event_type": "open_proposal", "destination_iata": "FCO", "viewport_bucket": "desktop"},
            {
                "event_type": "outbound_booking_click",
                "destination_iata": "FCO",
                "outbound_target": "ELAL_BOOKING",
                "viewport_bucket": "mobile",
            },
            {
                "event_type": "page_visit",
                "viewport_bucket": "tablet",
                "metadata": {"source": "sw_cache"},
            },
            {
                "event_type": "page_visit",
                "viewport_bucket": "desktop",
                "metadata": {"source": "client_js", "path": "/"},
            },
        ):
            resp = guest.post("/api/v1/analytics/events", json=payload, headers=beacon_hdrs)
            assert resp.status_code == 204, f"Beacon rejected for {payload}: {resp.status_code} {resp.text}"


def test_f2_admin_analytics_page_loads_for_admin() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        resp = admin.get("/admin/analytics")
        assert resp.status_code == 200, f"Expected 200 for admin /admin/analytics, got {resp.status_code}"
        assert "<html" in resp.text.lower()


def test_f2_admin_analytics_summary_counts_search_and_engagement() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        user, _ = env.make_user_client("viewer.f2@gmail.com")
        env.clear_non_live_bonus_rows()
        env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user)

        s_resp = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET)
        assert s_resp.status_code == 200, s_resp.text
        b_resp = user.post(
            "/api/v1/analytics/events",
            json={"event_type": "open_proposal", "destination_iata": "FCO", "viewport_bucket": "desktop"},
            headers={
                "Host": "127.0.0.1:8000",
                "Origin": "http://127.0.0.1:8000",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        assert b_resp.status_code == 204

        summary = admin.get("/api/v1/admin/analytics/summary", params={"range": "30d"})
        assert summary.status_code == 200, summary.text
        data = summary.json()
        assert "kpis" in data and "privacy_guarantees" in data
        assert "daily_searches" in data and "popular_destinations" in data
        kpis = data["kpis"]
        assert int(kpis.get("total_searches", kpis.get("searches", 0))) >= 1


def test_f2_admin_analytics_funnel_returns_five_ordered_steps() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        resp = admin.get("/api/v1/admin/analytics/funnel", params={"range": "30d"})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        steps = [s.get("event_type") for s in data.get("ordered_steps", [])]
        assert steps == [
            "page_visit",
            "search_executed",
            "open_proposal",
            "gmail_signin",
            "outbound_booking_click",
        ]


def test_f2_admin_analytics_zero_results_captures_zero_bonus_search() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        with EnvGuard({"ELAL_LIVE_FETCH_ENABLED": "1"}):
            s_resp = env.search_explicit(guest, ["LIS"], CLEAN_DEP, CLEAN_RET)
            assert s_resp.status_code == 200, s_resp.text
            assert s_resp.json().get("count") == 0

        zr = admin.get("/api/v1/admin/analytics/zero-results", params={"range": "30d", "limit": 25})
        assert zr.status_code == 200, zr.text
        zr_data = zr.json()
        assert int(zr_data.get("count", 0)) >= 1
        assert len(zr_data.get("items", [])) >= 1


def test_f2_admin_analytics_csv_export_for_all_datasets() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        for dataset in ("daily", "funnel", "zero_results"):
            resp = admin.get(
                "/api/v1/admin/analytics/export.csv",
                params={"range": "30d", "dataset": dataset},
            )
            assert resp.status_code == 200, f"CSV export failed for {dataset}: {resp.status_code} {resp.text}"
            assert "text/csv" in resp.headers.get("Content-Type", "").lower()
            assert resp.text.startswith("\ufeff"), f"CSV for {dataset} must include UTF-8 BOM"
            assert f"breezyflights-analytics-{dataset}" in resp.headers.get("Content-Disposition", "")


# ===========================================================================
# F3: Live Full-Card Favorites & Sync (6 tests)
# ===========================================================================
def test_f3_save_favorite_returns_live_full_card_available() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f3a@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        search = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET)
        assert search.status_code == 200, search.text
        proposals = search.json().get("proposals") or []
        assert proposals, "Expected at least one FCO proposal"
        prop = proposals[0]

        save = user.post("/api/v1/favorites", json={"proposal_snapshot": prop, "user_note": "חופשה ברומא"})
        assert save.status_code == 201, save.text
        item = unwrap_favorite(save.json())
        assert item.get("id")
        assert item.get("is_bookable") is True
        assert item.get("live_availability_status") == "AVAILABLE"
        assert isinstance(item.get("live_proposal"), dict)
        live_itin = item["live_proposal"]["itinerary"]
        assert live_itin["destination_iata"] == "FCO"
        assert live_itin["outbound_bonus_seats"] >= 2
        assert live_itin["inbound_bonus_seats"] >= 2
        assert live_itin.get("booking_deep_link_url")
        assert isinstance(item.get("live_changes"), dict)


def test_f3_get_favorites_rehydrates_live_by_default_without_recheck_param() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f3b@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201

        # Deliberately omit ?recheck=1 — live rehydration MUST happen by default
        resp = user.get("/api/v1/favorites")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data.get("total_count") == 1
        assert data.get("bookable_count") == 1
        assert data.get("unavailable_count") == 0
        assert "last_bonus_sync_at" in data
        assert "active_share_links" not in data
        item = data["items"][0]
        assert item.get("is_bookable") is True
        assert item.get("live_availability_status") == "AVAILABLE"
        assert isinstance(item.get("live_proposal"), dict)
        assert item["live_proposal"]["itinerary"]["outbound_legs"]
        assert item["live_proposal"]["itinerary"]["inbound_legs"]


def test_f3_sync_seat_change_updates_favorite_live_and_flags_delta() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f3c@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201

        # Sync drops outbound seats from 2 to 1 (reconcile first because rbd_payload skips 0 / preserves existing)
        assert (
            env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=1, in_econ=2, reconcile_first=True, client=user).status_code
            == 200
        )

        favs = user.get("/api/v1/favorites").json()
        item = favs["items"][0]
        assert item["is_bookable"] is True
        assert item["live_proposal"]["itinerary"]["outbound_bonus_seats"] == 1
        changes = item["live_changes"]
        assert changes["has_changes"] is True
        assert changes["seats_changed"] is True
        assert changes["saved_outbound_seats"] == 2
        assert changes["live_outbound_seats"] == 1


def test_f3_sync_cabin_or_points_change_updates_favorite_live_points_delta() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f3d@gmail.com")
        env.clear_non_live_bonus_rows()
        # Start with Economy seats (15,000 pts/way -> 30,000 RT for FCO)
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        saved_pts = prop["itinerary"]["min_points_per_bonus_ticket"]
        assert saved_pts == 30000
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201

        # Simulate an EL AL seasonal/tariff points update (15,000 -> 19,500 per leg => 39,000 RT)
        # while Economy seats remain AVAILABLE (2+2) and bookable.
        conn = sqlite3.connect(str(env.db_path))
        try:
            cur = conn.execute(
                """
                UPDATE elal_bonus_availability
                SET economy_points_per_pax = 19500
                WHERE (destination_iata = 'FCO' OR origin_iata = 'FCO')
                  AND flight_date IN (?, ?)
                """,
                (CLEAN_DEP, CLEAN_RET),
            )
            assert cur.rowcount >= 2, f"Expected >=2 live FCO rows updated, got {cur.rowcount}"
            conn.commit()
        finally:
            conn.close()

        item = user.get("/api/v1/favorites").json()["items"][0]
        assert item["is_bookable"] is True
        assert item["live_availability_status"] == "AVAILABLE"
        live_pts = item["live_proposal"]["itinerary"]["min_points_per_bonus_ticket"]
        assert live_pts == 39000
        changes = item["live_changes"]
        assert changes["has_changes"] is True
        assert changes["points_changed"] is True
        assert changes["saved_min_points"] == 30000
        assert changes["live_min_points"] == 39000

        # Secondary check: if Economy seats later sell out leaving only Business (90,000 RT),
        # the saved single-cabin Economy favorite must NOT be falsely reported as Economy-available.
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ=0,
                in_econ=0,
                out_biz=2,
                in_biz=2,
                reconcile_first=True,
                client=user,
            ).status_code
            == 200
        )
        sold_out_item = user.get("/api/v1/favorites").json()["items"][0]
        assert sold_out_item["is_bookable"] is False
        assert sold_out_item["live_availability_status"] in {"SOLD_OUT", "UNAVAILABLE"}
        assert sold_out_item["live_proposal"]["itinerary"]["booking_deep_link_url"] is None


def test_f3_open_jaw_favorite_preserves_and_rehydrates_return_origin_iata() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f3e@gmail.com")
        env.clear_non_live_bonus_rows()
        flights = [
            env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
            env.flight_row("MXP", CLEAN_RET, "INBOUND", economy_seats=2),
        ]
        assert env.sync_flights(flights, destinations=["FCO", "MXP"], client=user).status_code == 200

        search = env.search_explicit(user, ["FCO", "MXP"], CLEAN_DEP, CLEAN_RET, include_open_jaw=True)
        assert search.status_code == 200, search.text
        oj_props = [
            p
            for p in search.json().get("proposals", [])
            if p["itinerary"].get("destination_iata") == "FCO"
            and p["itinerary"].get("return_origin_iata") == "MXP"
        ]
        assert oj_props, "Expected Open-Jaw FCO->MXP proposal"

        save = user.post("/api/v1/favorites", json={"proposal_snapshot": oj_props[0]})
        assert save.status_code == 201, save.text
        item = user.get("/api/v1/favorites").json()["items"][0]
        assert item["is_bookable"] is True
        assert item["live_availability_status"] == "AVAILABLE"
        assert item["live_proposal"]["itinerary"]["destination_iata"] == "FCO"
        assert item["live_proposal"]["itinerary"]["return_origin_iata"] == "MXP"


def test_f3_favorite_patch_note_delete_and_per_card_email_share_work() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f3f@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]

        save = user.post("/api/v1/favorites", json={"proposal_snapshot": prop, "user_note": "הערה ראשונית"})
        assert save.status_code == 201
        fav_id = unwrap_favorite(save.json())["id"]

        patch = user.patch(f"/api/v1/favorites/{fav_id}", json={"user_note": "הערה מעודכנת למשפחה"})
        assert patch.status_code == 200, patch.text
        assert unwrap_favorite(patch.json()).get("user_note") == "הערה מעודכנת למשפחה"

        # Native per-card share MUST continue working
        share_resp = user.post(
            "/api/v1/share/email",
            json=env.make_share_plan_payload(prop, recipients=["partner.f3@gmail.com"]),
        )
        assert share_resp.status_code == 200, share_resp.text
        share_data = share_resp.json()
        assert share_data.get("status") == "sent"
        assert share_data.get("delivery_mode") == "test_outbox"
        assert len(user.router.share_email_service.get_test_outbox()) >= 1

        delete = user.delete(f"/api/v1/favorites/{fav_id}")
        assert delete.status_code == 200, delete.text
        assert user.get("/api/v1/favorites").json()["total_count"] == 0


# ===========================================================================
# F4: Unavailable/Sold-Out Protection & Compare/Share Removal (6 tests)
# ===========================================================================
def test_f4_reconcile_empty_marks_favorite_sold_out_and_strips_booking_data() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f4a@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201

        # Reconcile empty removes the live flights
        rec = env.reconcile_empty(["FCO"], CLEAN_DEP, CLEAN_RET, client=user)
        assert rec.status_code == 200, rec.text

        favs = user.get("/api/v1/favorites").json()
        assert favs["total_count"] == 1
        assert favs["bookable_count"] == 0
        assert favs["unavailable_count"] == 1

        item = favs["items"][0]
        assert item["is_bookable"] is False
        assert item["live_availability_status"] in {"SOLD_OUT", "UNAVAILABLE"}
        itin = item["live_proposal"]["itinerary"]
        assert itin["outbound_bonus_seats"] == 0
        assert itin["inbound_bonus_seats"] == 0
        assert itin["outbound_bonus_seats_is_two_plus"] is False
        assert itin["inbound_bonus_seats_is_two_plus"] is False
        assert itin["bonus_direction_coverage"] == "NONE"
        assert itin["min_points_per_bonus_ticket"] is None
        assert itin["booking_deep_link_url"] is None
        assert itin["elal_google_flights_url"] is None
        assert itin["elal_google_flights_single_adult_url"] is None
        assert itin["rbddataclients_verify_url"] is None


def test_f4_partner_share_page_route_returns_404() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        resp = guest.get("/share/some-partner-token-abc")
        assert resp.status_code == 404, f"Expected 404 for /share/<token>, got {resp.status_code}"


def test_f4_favorites_share_link_apis_return_404() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f4c@gmail.com")
        r_post = user.post("/api/v1/favorites/share-link", json={"title": "Trip"})
        assert r_post.status_code == 404, f"Expected 404 for POST /api/v1/favorites/share-link, got {r_post.status_code}"
        r_get = user.get("/api/v1/share-links/some-token")
        assert r_get.status_code == 404, f"Expected 404 for GET /api/v1/share-links/<token>, got {r_get.status_code}"


def test_f4_favorites_email_summary_api_returns_404() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fav.f4d@gmail.com")
        resp = user.post(
            "/api/v1/favorites/email-summary",
            json={"recipients": ["partner@gmail.com"], "favorite_ids": []},
        )
        assert resp.status_code == 404, f"Expected 404 for /api/v1/favorites/email-summary, got {resp.status_code}"


def test_f4_proposal_share_links_table_removed_and_16_tables_present() -> None:
    with M7TestEnv() as env:
        _ = env.make_guest_client()
        conn = sqlite3.connect(str(env.db_path))
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
        finally:
            conn.close()
        assert "proposal_share_links" not in tables
        assert "bonus_inventory_snapshots" not in tables
        assert "feedback_submissions" in tables
        assert len(tables) == 20, f"Expected exactly 20 tables, found {len(tables)}: {sorted(tables)}"


def test_f4_static_codebase_free_of_compare_matrix_and_dedicated_share() -> None:
    forbidden_patterns = [
        re.compile(r"(?<!/api/v1)/share/"),
        re.compile(r"/api/v1/favorites/share-link"),
        re.compile(r"/api/v1/share-links/"),
        re.compile(r"/api/v1/favorites/email-summary"),
        re.compile(r"\bsend_shortlist_summary_email\b"),
        re.compile(r"m6-btn-open-compare"),
        re.compile(r"m6-compare-table"),
        re.compile(r"m6-compare-check"),
        re.compile(r"m6-btn-share-partner"),
        re.compile(r"m6-btn-email-shortlist"),
        re.compile(r"m6-partner-share-view"),
    ]
    drop_allowed = re.compile(
        r"(?:DROP\s+TABLE\s+IF\s+EXISTS\s+proposal_share_links\b|^\s*#.*drop.*proposal_share_links\b)",
        re.I,
    )

    hits: list[str] = []
    found_per_card_share_endpoint = False
    found_send_vacation_plan = False

    for path in iter_active_app_files():
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        text = path.read_text("utf-8", errors="replace")
        if "/api/v1/share/email" in text:
            found_per_card_share_endpoint = True
        if "send_vacation_plan_email" in text:
            found_send_vacation_plan = True
        for line_no, line in enumerate(text.splitlines(), start=1):
            for pat in forbidden_patterns:
                if pat.search(line):
                    hits.append(f"{rel}:{line_no} matched {pat.pattern}: {line.strip()[:100]}")
            if "proposal_share_links" in line:
                if rel == "backend/app/storage_cache/repository.py" and drop_allowed.search(line):
                    continue
                hits.append(f"{rel}:{line_no} references proposal_share_links: {line.strip()[:100]}")

    assert not hits, "Found leftover Compare Matrix / dedicated share references:\n" + "\n".join(hits[:20])
    assert found_per_card_share_endpoint, "Native per-card /api/v1/share/email must remain intact"
    assert found_send_vacation_plan, "ShareEmailService.send_vacation_plan_email must remain intact"


# ===========================================================================
# F5: Bonus-Seat Hunter Creation, Immediate Check & Live Sync Evaluation (7 tests)
# ===========================================================================
def test_f5_create_in_app_alert_without_email_opt_in_runs_immediate_check() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f5a@gmail.com", notifications_enabled=False)
        env.clear_all_bonus_rows()

        resp = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד רומא באפליקציה",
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
        assert resp.status_code == 201, resp.text
        alert = unwrap_alert(resp.json())
        assert alert.get("id")
        assert alert.get("notify_email") is False
        assert alert.get("last_checked_at"), "Creating an alert must immediately run check & set last_checked_at"
        assert isinstance(alert.get("live_matches"), list)
        assert alert.get("live_matches_count") == 0
        assert alert_status(alert) == "ACTIVE"


def test_f5_create_alert_when_live_flights_exist_returns_matches_immediately() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f5b@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        resp = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד רומא מיידי",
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
        assert resp.status_code == 201, resp.text
        alert = unwrap_alert(resp.json())
        assert alert.get("live_matches_count", 0) >= 1
        matches = alert.get("live_matches") or []
        assert len(matches) >= 1
        assert is_matched_status(alert_status(alert))
        m0 = matches[0]
        assert m0.get("destination_iata") == "FCO"
        assert m0.get("departure_date") == CLEAN_DEP
        assert m0.get("return_date") == CLEAN_RET
        assert m0.get("booking_url") or (isinstance(m0.get("proposal"), dict) and m0["proposal"]["itinerary"].get("booking_deep_link_url"))


def test_f5_sync_populates_live_matches_and_unseen_flag_for_existing_alert() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f5c@gmail.com")
        env.clear_all_bonus_rows()

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד אתונה בסנכרון",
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
        assert created.status_code == 201, created.text
        assert unwrap_alert(created.json()).get("live_matches_count") == 0

        # Now sync matching live flights
        sync_resp = env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user)
        assert sync_resp.status_code == 200, sync_resp.text

        listing = user.get("/api/v1/alerts").json()
        assert listing.get("total_unseen_matches", 0) >= 1
        assert listing.get("matched_count", 0) >= 1
        alert = listing["alerts"][0]
        assert alert.get("live_matches_count", 0) >= 1
        assert alert.get("has_unseen_matches") is True
        assert alert.get("last_matched_at")
        assert is_matched_status(alert_status(alert))


def test_f5_metro_code_lon_matches_lhr_outbound_and_ltn_inbound() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f5d@gmail.com")
        env.clear_all_bonus_rows()

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד לונדון מטרופולין",
                "destination_iatas": ["LON"],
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
        assert created.status_code == 201, created.text

        flights = [
            env.flight_row("LHR", CLEAN_DEP, "OUTBOUND", economy_seats=2),
            env.flight_row("LTN", CLEAN_RET, "INBOUND", economy_seats=2),
        ]
        assert env.sync_flights(flights, destinations=["LON"], client=user).status_code == 200

        alert = user.get("/api/v1/alerts").json()["alerts"][0]
        assert alert.get("live_matches_count", 0) >= 1
        m0 = alert["live_matches"][0]
        assert m0.get("destination_iata") == "LHR", f"Expected LHR outbound destination, got {m0}"
        assert m0.get("return_origin_iata") == "LTN", f"Expected LTN cross-airport return_origin_iata, got {m0}"


def test_f5_live_matches_ranked_by_seat_tier_same_airport_and_lowest_points() -> None:
    """UX Spec Edge Case #12: 2+ beats 1-seat, same-airport beats cross-airport metro, lowest points first."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f5rank@gmail.com")
        env.clear_all_bonus_rows()

        flights = [
            # FCO: 2+ seats, same airport, 30,000 RT (expected rank #1 — lowest points among 2+ same-airport)
            env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
            env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
            # BKK: 2+ seats, same airport, 75,000 RT (expected rank #2 — same-airport beats cheaper 40k LHR->LTN cross-metro)
            env.flight_row("BKK", CLEAN_DEP, "OUTBOUND", economy_seats=2),
            env.flight_row("BKK", CLEAN_RET, "INBOUND", economy_seats=2),
            # LON (LHR->LTN): 2+ seats, cross-airport metro, 40,000 RT (expected rank #3 — 2+ beats cheaper 17k ATH 1-seat)
            env.flight_row("LHR", CLEAN_DEP, "OUTBOUND", economy_seats=2),
            env.flight_row("LTN", CLEAN_RET, "INBOUND", economy_seats=2),
            # ATH: 1 seat, same airport, 17,000 RT (expected rank #4 — cheapest overall, yet last because 1-seat < 2+)
            env.flight_row("ATH", CLEAN_DEP, "OUTBOUND", economy_seats=1),
            env.flight_row("ATH", CLEAN_RET, "INBOUND", economy_seats=1),
        ]
        assert (
            env.sync_flights(
                flights,
                destinations=["FCO", "BKK", "LON", "ATH"],
                client=user,
            ).status_code
            == 200
        )

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "דירוג התאמות צייד",
                "destination_iatas": ["FCO", "BKK", "LON", "ATH"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "required_seats": 1,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert created.status_code == 201, created.text
        alert = unwrap_alert(created.json())
        matches = alert.get("live_matches") or []
        assert len(matches) >= 4, f"Expected 4 ranked live matches, got {len(matches)}: {matches}"

        dest_order = [m.get("destination_iata") for m in matches[:4]]
        assert dest_order == ["FCO", "BKK", "LHR", "ATH"], (
            f"Expected ranking [FCO (2+ same 30k), BKK (2+ same 75k), LHR->LTN (2+ cross-metro 40k), ATH (1-seat 17k)], got {dest_order}"
        )
        assert matches[2].get("return_origin_iata") == "LTN"


def test_f5_holiday_direct_intent_pesach_2027_alert_matches_april_2027_flights() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f5e@gmail.com")
        env.clear_all_bonus_rows()

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "פסח 2027 אתונה",
                "destination_iatas": ["ATH"],
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "holiday_code": "PESACH",
                "target_year": 2027,
                "min_trip_nights": 4,
                "max_trip_nights": 8,
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert created.status_code == 201, created.text

        assert env.sync_roundtrip("ATH", PESACH_DEP, PESACH_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        alert = user.get("/api/v1/alerts").json()["alerts"][0]
        assert alert.get("live_matches_count", 0) >= 1
        assert any(
            m.get("departure_date") == PESACH_DEP and m.get("return_date") == PESACH_RET
            for m in alert.get("live_matches", [])
        )


def test_f5_create_email_alert_with_atomic_enable_notifications_flag() -> None:
    with M7TestEnv() as env:
        user, sess = env.make_user_client("hunter.f5f@gmail.com", notifications_enabled=False)
        assert sess["user"]["notifications_enabled"] is False
        env.clear_all_bonus_rows()

        resp = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד מייל אטומי",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": True,
                "enable_notifications": True,
            },
        )
        assert resp.status_code == 201, resp.text
        alert = unwrap_alert(resp.json())
        assert alert.get("notify_email") is True
        updated_sess = user.get("/api/v1/auth/session").json()
        assert updated_sess["user"]["notifications_enabled"] is True


# ===========================================================================
# F6: Hunter Inbox, Lifecycle & RFC 8058 Unsubscribe (5 tests)
# ===========================================================================
def test_f6_manual_check_single_and_all_alerts_refresh_last_checked_at() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6a@gmail.com")
        env.clear_all_bonus_rows()
        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "בדיקה ידנית רומא",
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

        chk_one = user.post(f"/api/v1/alerts/{alert_id}/check", json={})
        assert chk_one.status_code == 200, chk_one.text
        assert unwrap_alert(chk_one.json()).get("last_checked_at")

        chk_all = user.post("/api/v1/alerts/check", json={})
        assert chk_all.status_code == 200, chk_all.text


def test_f6_mark_seen_clears_has_unseen_matches_and_decrements_total() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6b@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "סימון כנקרא",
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

        before = user.get("/api/v1/alerts").json()
        assert before["alerts"][0]["has_unseen_matches"] is True
        assert before["total_unseen_matches"] >= 1

        mark = user.post(f"/api/v1/alerts/{alert_id}/mark-seen", json={})
        assert mark.status_code == 200, mark.text

        after = user.get("/api/v1/alerts").json()
        assert after["alerts"][0]["has_unseen_matches"] is False
        assert after["total_unseen_matches"] == 0


def test_f6_patch_alert_full_criteria_edit_resets_and_reevaluates_immediately() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6c@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד ראשוני אתונה",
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
        assert created.status_code == 201
        alert_id = unwrap_alert(created.json())["id"]
        assert unwrap_alert(created.json()).get("live_matches_count") == 0

        patched = user.patch(
            f"/api/v1/alerts/{alert_id}",
            json={
                "alert_name": "ציד מעודכן לרומא",
                "destination_iatas": ["FCO"],
                "min_trip_nights": 4,
                "max_trip_nights": 9,
            },
        )
        assert patched.status_code == 200, patched.text
        updated = unwrap_alert(patched.json())
        assert alert_name(updated) == "ציד מעודכן לרומא"
        assert "FCO" in updated.get("destination_iatas", [])
        assert updated.get("live_matches_count", 0) >= 1


def test_f6_pause_resume_and_delete_alert_lifecycle() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6d@gmail.com")
        env.clear_all_bonus_rows()
        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "מחזור חיים",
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

        paused = user.patch(f"/api/v1/alerts/{alert_id}", json={"status": "PAUSED"})
        assert paused.status_code == 200, paused.text
        assert alert_status(unwrap_alert(paused.json())) == "PAUSED"

        resumed = user.patch(f"/api/v1/alerts/{alert_id}", json={"status": "ACTIVE"})
        assert resumed.status_code == 200, resumed.text
        assert alert_status(unwrap_alert(resumed.json())) == "ACTIVE"

        deleted = user.delete(f"/api/v1/alerts/{alert_id}")
        assert deleted.status_code == 200, deleted.text
        assert user.get("/api/v1/alerts").json()["alerts"] == []


def test_f6_rfc8058_unsubscribe_get_readonly_and_post_pauses_alert() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hunter.f6e@gmail.com", notifications_enabled=True)
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()

        created = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ביטול רישום",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": True,
            },
        )
        assert created.status_code == 201, created.text
        alert_id = unwrap_alert(created.json())["id"]

        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        outbox = user.router.share_email_service.get_test_outbox()
        assert outbox, "Expected alert email in SMTP_TEST_MODE outbox after matching sync"
        blob = json.dumps(outbox[-1], ensure_ascii=False)
        m = re.search(r"/api/v1/alerts/unsubscribe/([A-Za-z0-9._\-]+)", blob)
        assert m, f"Unsubscribe link missing from alert email: {blob[:400]}"
        token = m.group(1)

        # GET must be read-only (status stays active/matched)
        get_resp = guest.get(f"/api/v1/alerts/unsubscribe/{token}")
        assert get_resp.status_code == 200, get_resp.text
        assert 'dir="rtl"' in get_resp.text.lower()
        cur_alert = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)
        assert alert_status(cur_alert) != "PAUSED"

        # POST (RFC 8058 one-click) pauses the alert
        post_resp = guest.post(
            f"/api/v1/alerts/unsubscribe/{token}",
            headers={"Accept": "application/json"},
            form_body={"List-Unsubscribe": "One-Click"},
        )
        assert post_resp.status_code == 200, post_resp.text
        after_alert = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == alert_id)
        assert alert_status(after_alert) == "PAUSED"


# ===========================================================================
# F7: Hebrew RTL Spec, Frontend & Schema Contracts (5 tests)
# ===========================================================================
def test_f7_bonus_seat_hunter_ux_spec_exists_with_hebrew_rtl_and_sections() -> None:
    spec_path = PROJECT_ROOT / "docs" / "08_bonus_seat_hunter_ux_spec.md"
    assert spec_path.exists(), f"Missing M2 Hebrew UX spec at {spec_path}"
    content = spec_path.read_text("utf-8")
    assert len(content.strip()) >= 1500, "UX spec document is unexpectedly short"
    assert "\u200f" in content, "UX spec must use U+200F Right-to-Left Marks per R4"
    assert re.search(r"[\u0590-\u05ff]{4,}", content), "UX spec must be authored in Hebrew"
    # Verify key conceptual coverage (purpose, sync, edge cases, rubric)
    assert any(kw in content for kw in ("סנכרון", "סנכרונים"))
    assert any(kw in content for kw in ("מקרי קצה", "קצה"))
    assert any(kw in content for kw in ("שופט", "רובריקה", "Agent-as-Judge"))


def test_f7_index_html_rtl_no_coming_soon_and_no_insights_hooks() -> None:
    html = (PROJECT_ROOT / "frontend" / "index.html").read_text("utf-8")
    assert 'dir="rtl"' in html and 'lang="he"' in html
    assert "(בקרוב)" not in html, "Remove stale '(בקרוב)' label from notifications toggle"
    assert "(coming soon)" not in html.lower(), "Remove stale '(coming soon)' label from notifications toggle"
    assert "btn-open-insights" not in html
    assert "btn-mobile-dock-insights" not in html
    assert "m6-route-micro-signal" not in html


def test_f7_service_worker_has_no_removed_share_route() -> None:
    sw_path = PROJECT_ROOT / "frontend" / "public" / "sw.js"
    assert sw_path.exists()
    sw_text = sw_path.read_text("utf-8")
    assert not re.search(r"(?<!/api/v1)/share/", sw_text), "Service worker must not cache removed /share/ route"


def test_f7_both_schema_sql_files_are_byte_for_byte_identical() -> None:
    s1 = (PROJECT_ROOT / "backend" / "app" / "db" / "schema.sql").read_bytes()
    s2 = (PROJECT_ROOT / "backend" / "app" / "storage_cache" / "schema.sql").read_bytes()
    assert s1 == s2, "backend/app/db/schema.sql and backend/app/storage_cache/schema.sql must be identical"


def test_f7_root_spa_and_static_assets_serve_200_cleanly() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        for asset_path, expected_substr in (
            ("/", "text/html"),
            ("/src/app.js", "javascript"),
            ("/src/m6_features.js", "javascript"),
            ("/src/styles/app.css", "text/css"),
            ("/src/styles/m6_features.css", "text/css"),
        ):
            resp = guest.get(asset_path)
            assert resp.status_code == 200, f"GET {asset_path} returned {resp.status_code}"
            assert expected_substr in resp.headers.get("Content-Type", "").lower()

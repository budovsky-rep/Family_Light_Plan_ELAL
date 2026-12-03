"""Tier 3 — Cross-Feature Pairwise Combinatorial Tests (`15` pure pytest functions).

Verifies real interactions across feature pairs (F1-F8 + RBAC + legacy migration)
via HTTP APIs, isolated SQLite DBs, and Headless Chrome CDP.
"""
from __future__ import annotations

import json
import sqlite3
from urllib.parse import unquote_plus

from backend.app.main import VacationPlannerTestClient
from tests.e2e.one_way_bonus.helpers import (
    CLEAN_DEP,
    CLEAN_INBOUND_DATE,
    CLEAN_OUTBOUND_DATE,
    CLEAN_RET,
    PESACH_DEP,
    PESACH_INBOUND_DATE,
    PESACH_OUTBOUND_DATE,
    PESACH_RET,
    SHABBAT_MISSING_INBOUND_DATE,
    SHABBAT_SAT,
    SUKKOT_INBOUND_DATE,
    SUKKOT_SEARCH_DEP,
    VIEWPORT_MOBILE_360,
    VIEWPORT_MOBILE_390,
    YK_DAY,
    YK_MISSING_INBOUND_DATE,
    M7TestEnv,
    OneWayDesktopCDPSession,
    alert_matches_dest,
    alert_status,
    apply_viewport,
    assert_booking_modal_geometry,
    assert_honest_one_way_proposal,
    assert_smart_date_defaults,
    assert_variation_b_card,
    build_legacy_pre_migration_db,
    card_selector_for,
    clear_env_bonus_rows,
    find_proposals,
    get_alerts,
    get_favorites,
    inspect_oneway_card_dom,
    is_matched_status,
    make_one_way_share_payload,
    open_booking_modal,
    open_favorites_view,
    open_hunter_view,
    open_missing_leg_alert_modal,
    open_share_modal_for_card,
    run_browser_search_and_wait_cards,
    seed_mixed_oneway_and_rt_stream,
    seed_uncatalogued_one_way,
    set_compact_alert_dates,
    set_compact_alert_notify_email,
    settle_and_assert_clean_ow,
    submit_compact_alert_modal,
    switch_locale_and_assert,
    sync_bkk_inbound_only,
    sync_fco_outbound_only,
    sync_one_way_leg,
    sync_roundtrip_reference,
    toggle_alert_modal_date_mode,
    trigger_guest_alert_auth_gate,
    unwrap_alert,
    unwrap_favorite,
    wait_spa_boot,
)


def test_t3_p01_f1_x_f2_holiday_mode_dedup_and_paired_suppression() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_roundtrip_reference(env, dest="FCO", dep_date=PESACH_DEP, ret_date=PESACH_RET)
        sync_bkk_inbound_only(env, flight_date=PESACH_INBOUND_DATE, flight_number="LY084")
        sync_one_way_leg(env, "ATH", PESACH_OUTBOUND_DATE, "OUTBOUND", flight_number="LY541")
        guest = env.make_guest_client()
        resp = env.search_holiday(guest, ["ANYWHERE"], holiday_code="PESACH", target_year=2027, min_nights=4, max_nights=10)
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert len(find_proposals(data, dest_iata="FCO", coverage="BOTH_DIRECTIONS")) >= 1
        assert find_proposals(data, dest_iata="FCO", coverage="OUTBOUND_ONLY") == []
        assert find_proposals(data, dest_iata="FCO", coverage="INBOUND_ONLY") == []

        bkk = find_proposals(data, dest_iata="BKK", coverage="INBOUND_ONLY")
        ath = find_proposals(data, dest_iata="ATH", coverage="OUTBOUND_ONLY")
        assert len(bkk) == 1, f"BKK duplicated across 7 trip lengths: {len(bkk)}"
        assert len(ath) == 1, f"ATH duplicated across 7 trip lengths: {len(ath)}"
        assert_honest_one_way_proposal(bkk[0], "INBOUND", PESACH_INBOUND_DATE, context="p01 BKK")
        assert_honest_one_way_proposal(ath[0], "OUTBOUND", PESACH_OUTBOUND_DATE, context="p01 ATH")


def test_t3_p02_f1_x_f3_holiday_context_and_style_filtered_ctos() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=PESACH_INBOUND_DATE, flight_number="LY084")
        sync_one_way_leg(env, "DXB", PESACH_OUTBOUND_DATE, "OUTBOUND")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["BKK", "DXB"],
            dep_date=PESACH_DEP,
            ret_date=PESACH_RET,
            flex_days=4,
            extra={
                "preferred_vacation_types": ["SNOW_AND_SKI"],
                "children": [{"child_age_years": 9, "framework_type": "ELEMENTARY_1_3"}],
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        p_bkk = find_proposals(data, dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        p_dxb = find_proposals(data, dest_iata="DXB", coverage="OUTBOUND_ONLY")[0]
        assert_honest_one_way_proposal(p_bkk, "INBOUND", PESACH_INBOUND_DATE, context="p02 BKK")
        assert_honest_one_way_proposal(p_dxb, "OUTBOUND", PESACH_OUTBOUND_DATE, context="p02 DXB")
        assert p_bkk.get("flight_date_holiday_he") and p_bkk.get("flight_date_holiday_en")
        for p in (p_bkk, p_dxb):
            assert p["ctos_breakdown"]["mode"] == "ONE_WAY_STYLE_FILTERED"
            assert float(p["ctos_breakdown"]["calendar_weight"]) == 0.0
            assert p["workplace_vacation_days_cost"] is None
            assert p["per_child_impact"] == []


def test_t3_p03_f1_x_f3_uncatalogued_zzz_vs_catalogued_one_way_ctos() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        seed_uncatalogued_one_way(env.db_path, dest="ZZZ", flight_date=CLEAN_OUTBOUND_DATE, direction="OUTBOUND")
        sync_fco_outbound_only(env, flight_date=CLEAN_OUTBOUND_DATE, flight_number="LY385")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["ZZZ", "FCO"],
            dep_date=CLEAN_OUTBOUND_DATE,
            ret_date=CLEAN_INBOUND_DATE,
            extra={"preferred_vacation_types": ["ANY"]},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        p_zzz = find_proposals(data, dest_iata="ZZZ", coverage="OUTBOUND_ONLY")[0]
        p_fco = find_proposals(data, dest_iata="FCO", coverage="OUTBOUND_ONLY")[0]
        assert_honest_one_way_proposal(p_zzz, "OUTBOUND", CLEAN_OUTBOUND_DATE, context="p03 ZZZ")
        assert_honest_one_way_proposal(p_fco, "OUTBOUND", CLEAN_OUTBOUND_DATE, context="p03 FCO")
        assert p_zzz["ctos_breakdown"]["mode"] == "ONE_WAY_NO_CLIMATE_DATA"
        assert abs(float(p_zzz["ctos_breakdown"]["flight_weight"]) - 1.0) < 1e-6
        assert p_fco["ctos_breakdown"]["mode"] == "ONE_WAY_WITH_CLIMATE"
        assert abs(float(p_fco["ctos_breakdown"]["flight_weight"]) - 0.75) < 1e-6
        assert abs(float(p_fco["ctos_breakdown"]["weather_weight"]) - 0.25) < 1e-6


def test_t3_p04_f1_x_f2_shabbat_avoidance_missing_side_not_dropped() -> None:
    """Verify TLV Yom Kippur closure blocks actual YK legs while missing-side Shabbat/YK never drops valid one-way legs."""
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        # Oct window: BKK Thu 2027-10-14 (missing -3d = YK_DAY) survives; FCO Mon 2027-10-11 (YK_DAY itself) blocked
        sync_bkk_inbound_only(env, flight_date=YK_MISSING_INBOUND_DATE, flight_number="LY084")
        sync_one_way_leg(env, "FCO", YK_DAY, "OUTBOUND", flight_number="LY381", dep_time="12:00", arr_time="15:00")
        # May window: ATH Thu 2027-05-13 (missing -5d = SHABBAT_SAT) survives honestly
        sync_one_way_leg(env, "ATH", SHABBAT_MISSING_INBOUND_DATE, "INBOUND", flight_number="LY542")
        guest = env.make_guest_client()

        resp_yk = env.search_explicit(
            guest,
            ["BKK", "FCO"],
            dep_date="2027-10-10",
            ret_date=YK_MISSING_INBOUND_DATE,
            flex_days=3,
        )
        assert resp_yk.status_code == 200, resp_yk.text
        data_yk = resp_yk.json()
        bkk = find_proposals(data_yk, dest_iata="BKK", coverage="INBOUND_ONLY")
        fco = find_proposals(data_yk, dest_iata="FCO", coverage="OUTBOUND_ONLY")
        assert len(bkk) == 1, "Thursday BKK INBOUND_ONLY (missing -3d = YK_DAY) must survive"
        assert_honest_one_way_proposal(bkk[0], "INBOUND", YK_MISSING_INBOUND_DATE, context="p04 BKK missing YK")
        assert fco == [], "FCO OUTBOUND_ONLY directly on Yom Kippur Day (TLV closed) must be blocked"

        resp_shab = env.search_explicit(
            guest,
            ["ATH"],
            dep_date=SHABBAT_SAT,
            ret_date=SHABBAT_MISSING_INBOUND_DATE,
            flex_days=2,
        )
        assert resp_shab.status_code == 200, resp_shab.text
        ath = find_proposals(resp_shab.json(), dest_iata="ATH", coverage="INBOUND_ONLY")
        assert len(ath) == 1, "Thursday ATH INBOUND_ONLY (missing -5d = SHABBAT_SAT) must survive"
        assert_honest_one_way_proposal(ath[0], "INBOUND", SHABBAT_MISSING_INBOUND_DATE, context="p04 ATH missing Shabbat")


def test_t3_p05_f1_x_f4_one_way_favorite_save_rehydrate_and_soldout() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=CLEAN_RET, flight_number="LY084")
        sync_fco_outbound_only(env, flight_date=CLEAN_DEP, flight_number="LY385")
        user, _ = env.make_user_client(email="p05.fav@gmail.com")
        sr = env.search_explicit(user, ["ANYWHERE"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET).json()
        p_bkk = find_proposals(sr, dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        p_fco = find_proposals(sr, dest_iata="FCO", coverage="OUTBOUND_ONLY")[0]

        assert user.post("/api/v1/favorites", json={"proposal_snapshot": p_bkk}).status_code == 201
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": p_fco}).status_code == 201
        listed = user.get("/api/v1/favorites").json()
        items = listed.get("items") or listed.get("favorites") or []
        assert len(items) == 2
        assert "LY_CASH" not in json.dumps(listed, ensure_ascii=False)
        for it in items:
            assert it["is_one_way"] is True and it["trip_nights"] is None

        # Reconcile BKK empty -> sold out without fabricating LY_CASH
        env.reconcile_empty(["BKK"], start_date="2027-05-01", end_date="2027-05-15", client=user)
        after = user.get("/api/v1/favorites").json()
        assert "LY_CASH" not in json.dumps(after, ensure_ascii=False)
        bkk_after = next(i for i in (after.get("items") or after.get("favorites")) if i["destination_iata"] == "BKK")
        assert bkk_after["live_availability_status"] in ("SOLD_OUT", "UNAVAILABLE")
        assert bkk_after["departure_date"] is None and bkk_after["trip_nights"] is None


def test_t3_p06_f1_x_f4_one_way_email_share_he_rtl_and_en_ltr() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=CLEAN_RET, flight_number="LY084")
        sync_fco_outbound_only(env, flight_date=CLEAN_DEP, flight_number="LY385")
        user, _ = env.make_user_client(email="p06.share@gmail.com")
        sr = env.search_explicit(user, ["ANYWHERE"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET).json()
        p_bkk = find_proposals(sr, dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        p_fco = find_proposals(sr, dest_iata="FCO", coverage="OUTBOUND_ONLY")[0]

        for prop, loc, expected_phrase in (
            (p_bkk, "he", "אורך חופשה גמיש"),
            (p_bkk, "en", "Flexible trip length"),
            (p_fco, "he", "אורך חופשה גמיש"),
            (p_fco, "en", "Flexible trip length"),
        ):
            r = user.post("/api/v1/share/email", json=make_one_way_share_payload(prop, locale=loc))
            assert r.status_code == 200, r.text
            msg = user.router.share_email_service.get_test_outbox()[-1]
            blob = f"{msg.get('subject', '')}\n{msg.get('plain_body', '')}\n{msg.get('html_body', '')}"
            assert expected_phrase in blob, f"Missing {expected_phrase!r} in {loc} email"
            for bad in ("טיסה רגילה", "Regular flight", "LY_CASH", "7 לילות", "7 nights"):
                assert bad.lower() not in blob.lower(), f"Forbidden {bad!r} leaked into {loc} share email"


def test_t3_p07_f1_x_f5_inbound_only_alert_direction_isolation_and_email() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        user, _ = env.make_user_client(email="p07.alert@gmail.com", notifications_enabled=True)
        r = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-10-15",
                "window_end_date": "2027-10-22",
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": True,
            },
        )
        assert r.status_code == 201, r.text
        aid = unwrap_alert(r.json())["id"]

        # Sync opposite direction (OUTBOUND) -> MUST produce 0 matches and 0 emails
        sync_one_way_leg(env, "BKK", SUKKOT_INBOUND_DATE, "OUTBOUND", flight_number="LY081", client=user)
        a_mid = next(a for a in get_alerts(user) if a["id"] == aid)
        assert int(a_mid.get("live_matches_count") or 0) == 0
        assert len(user.router.share_email_service.get_test_outbox()) == 0

        # Sync matching INBOUND -> triggers live match AND email delivery
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", client=user)
        a_end = next(a for a in get_alerts(user) if a["id"] == aid)
        assert is_matched_status(alert_status(a_end)) or int(a_end.get("live_matches_count") or 0) >= 1
        assert len(user.router.share_email_service.get_test_outbox()) >= 1


def test_t3_p08_f5_x_f5_all_four_directions_single_date_range_and_patch() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_one_way_leg(env, "FCO", CLEAN_RET, "INBOUND", flight_number="LY384")
        user, _ = env.make_user_client(email="p08.four@gmail.com")
        specs = [
            ("BOTH_DIRECTIONS", "2027-05-01", "2027-05-15"),
            ("ANY_DIRECTION", CLEAN_RET, CLEAN_RET),
            ("OUTBOUND_ONLY", "2027-05-01", "2027-05-15"),
            ("INBOUND_ONLY", CLEAN_RET, CLEAN_RET),
        ]
        created_ids: dict[str, str] = {}
        for direction, s_d, e_d in specs:
            resp = user.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": s_d,
                    "window_end_date": e_d,
                    "match_direction": direction,
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "notify_email": False,
                },
            )
            assert resp.status_code == 201, f"Failed creating {direction}: {resp.text}"
            a = unwrap_alert(resp.json())
            created_ids[direction] = a["id"]
            if direction in ("ANY_DIRECTION", "INBOUND_ONLY"):
                assert int(a.get("live_matches_count") or 0) >= 1
            else:
                assert int(a.get("live_matches_count") or 0) == 0

        # PATCH OUTBOUND_ONLY -> INBOUND_ONLY immediately flips live_matches_count > 0
        patched = user.patch(f"/api/v1/alerts/{created_ids['OUTBOUND_ONLY']}", json={"match_direction": "INBOUND_ONLY"})
        assert patched.status_code == 200, patched.text
        assert int(unwrap_alert(patched.json()).get("live_matches_count") or 0) >= 1


def test_t3_p09_f5_x_rbac_guest_401_and_cross_user_isolation() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        payload = {
            "destination_iatas": ["BKK"],
            "date_selection_mode": "SPECIFIC_DATES",
            "window_start_date": "2027-10-15",
            "window_end_date": "2027-10-22",
            "match_direction": "INBOUND_ONLY",
            "required_seats": 2,
            "preferred_cabins": ["ECONOMY"],
            "notify_email": False,
        }
        assert guest.post("/api/v1/alerts", json=payload).status_code == 401

        user_a, _ = env.make_user_client(email="p09.a@gmail.com")
        user_b, _ = env.make_user_client(email="p09.b@gmail.com")
        aid = unwrap_alert(user_a.post("/api/v1/alerts", json=payload).json())["id"]

        assert user_b.patch(f"/api/v1/alerts/{aid}", json={"match_direction": "OUTBOUND_ONLY"}).status_code in (403, 404)
        assert user_b.delete(f"/api/v1/alerts/{aid}").status_code in (403, 404)
        b_alerts = get_alerts(user_b)
        assert all(a.get("id") != aid for a in b_alerts)


def test_t3_p10_f1_x_f5_legacy_db_migration_preserves_rows_and_unlocks_ow() -> None:
    with M7TestEnv() as env:
        legacy_path = env._tmpdir / "p10_legacy.db"
        seeded = build_legacy_pre_migration_db(legacy_path)
        cli = VacationPlannerTestClient(db_path=legacy_path)
        try:
            health = cli.get("/api/v1/health").json()
            assert int(health.get("tables_count") or 0) == 17

            # Login as the migrated legacy user via test-login and verify preserved rows + new INBOUND_ONLY & one-way favorite
            login = cli.post(
                "/api/v1/auth/test-login",
                json={"email": seeded["email"], "google_sub": seeded["google_sub"], "display_name": "Legacy User"},
            )
            assert login.status_code == 200, login.text
            sess = cli.get("/api/v1/auth/session").json()
            cli.default_headers["X-CSRF-Token"] = sess["csrf_token"]

            old_favs = get_favorites(cli)
            old_alerts = get_alerts(cli)
            assert any(f["id"] == seeded["favorite_id"] for f in old_favs)
            assert any(a["id"] == seeded["alert_id"] for a in old_alerts)

            # Unlock new INBOUND_ONLY alert via HTTP
            r_alert = cli.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["BKK"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-10-15",
                    "window_end_date": "2027-10-22",
                    "match_direction": "INBOUND_ONLY",
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "notify_email": False,
                },
            )
            assert r_alert.status_code == 201, r_alert.text

            # Unlock nullable one-way search & favorite on upgraded DB
            with sqlite3.connect(str(legacy_path)) as conn:
                conn.execute("DELETE FROM elal_bonus_availability")
                conn.commit()
            sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", client=cli)
            sr = env.search_explicit(cli, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
            assert sr.status_code == 200
            p_bkk = find_proposals(sr.json(), dest_iata="BKK", coverage="INBOUND_ONLY")[0]
            assert cli.post("/api/v1/favorites", json={"proposal_snapshot": p_bkk}).status_code == 201
        finally:
            cli.router.repository.close()


def test_t3_p11_f1_x_f6_browser_mixed_stream_rtl_to_ltr_arrow_flip() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="p11_rtl")
            assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="he", viewport_mode="desktop")
            assert_variation_b_card(browser, dest_iata="FCO", bonus_direction="outbound", lang="he", viewport_mode="desktop")

            switch_locale_and_assert(browser, "en", context="p11_ltr")
            assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="en", viewport_mode="desktop")
            assert_variation_b_card(browser, dest_iata="FCO", bonus_direction="outbound", lang="en", viewport_mode="desktop")


def test_t3_p12_f6_x_f6_responsive_copy_desktop_vs_mobile_390_360() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            desk_bkk_he_info = inspect_oneway_card_dom(browser, dest_iata="BKK", bonus_direction="inbound")
            desk_fco_he_info = inspect_oneway_card_dom(browser, dest_iata="FCO", bonus_direction="outbound")
            desk_bkk_he = desk_bkk_he_info["endpoints"][0]["visibleTextExcludingAlertBtn"]
            desk_fco_he = desk_fco_he_info["endpoints"][1]["visibleTextExcludingAlertBtn"]

            # Capture English desktop baseline before shrinking to mobile
            switch_locale_and_assert(browser, "en", context="p12_en_desk")
            desk_bkk_en_info = assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="en", viewport_mode="desktop")
            desk_fco_en_info = assert_variation_b_card(browser, dest_iata="FCO", bonus_direction="outbound", lang="en", viewport_mode="desktop")
            switch_locale_and_assert(browser, "he", context="p12_he_desk_back")

            for vp_name, vp in (("390", VIEWPORT_MOBILE_390), ("360", VIEWPORT_MOBILE_360)):
                apply_viewport(browser, vp[0], vp[1], mobile=True, dpr=2, ensure_results_tab=True)
                settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context=f"p12_he_{vp_name}")
                mb = assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="he", viewport_mode="mobile")
                mf = assert_variation_b_card(browser, dest_iata="FCO", bonus_direction="outbound", lang="he", viewport_mode="mobile")
                assert len(mb["endpoints"][0]["visibleTextExcludingAlertBtn"]) < len(desk_bkk_he)
                assert len(mf["endpoints"][1]["visibleTextExcludingAlertBtn"]) < len(desk_fco_he)
                assert len(mb["pillText"]) < len(desk_bkk_he_info["pillText"])
                assert len(mf["pillText"]) < len(desk_fco_he_info["pillText"])

            switch_locale_and_assert(browser, "en", context="p12_en_360")
            mb_en = assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="en", viewport_mode="mobile")
            mf_en = assert_variation_b_card(browser, dest_iata="FCO", bonus_direction="outbound", lang="en", viewport_mode="mobile")
            assert len(mb_en["endpoints"][0]["visibleTextExcludingAlertBtn"]) < len(
                desk_bkk_en_info["endpoints"][0]["visibleTextExcludingAlertBtn"]
            )
            assert len(mf_en["endpoints"][1]["visibleTextExcludingAlertBtn"]) < len(
                desk_fco_en_info["endpoints"][1]["visibleTextExcludingAlertBtn"]
            )
            assert len(mb_en["pillText"]) < len(desk_bkk_en_info["pillText"])
            assert len(mf_en["pillText"]) < len(desk_fco_en_info["pillText"])


def test_t3_p13_f6_x_f7_browser_one_way_booking_and_share_modals() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        user, _ = env.make_user_client(email="p13.modals@gmail.com")
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="p13.modals@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )

            for iata, bdir, expected_flt in (("BKK", "inbound", "LY084"), ("FCO", "outbound", "LY385")):
                open_booking_modal(browser, card_selector=card_selector_for(iata, bdir))
                assert_booking_modal_geometry(browser, vw=1440, vh=900, is_mobile=False, context=f"p13_booking_{iata}")
                info = browser.eval(
                    "(() => { const m = document.querySelector('#booking-handoff-modal'); return { txt: m.innerText, hrefs: Array.from(m.querySelectorAll('a[href]')).map((a) => a.href) }; })()"
                )
                assert expected_flt in info["txt"] and "טיסה רגילה" not in info["txt"]
                assert any("one way" in unquote_plus(h).lower() for h in info["hrefs"])
                browser.real_key("Escape", after_ms=250)

            open_share_modal_for_card(browser, card_selector_for("BKK", "inbound"))
            browser.real_click("#share-email-form button[type='submit']", after_ms=500)
            browser.wait_until(
                "Boolean(document.querySelector('#share-email-status.is-success') || /(נשלח|sent)/i.test(document.querySelector('#share-email-status')?.innerText || ''))",
                "p13 share email success",
                timeout_ms=10000,
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="p13_end")


def test_t3_p14_f6_x_f8_browser_alert_modal_prefill_symmetry_both_legs() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        user, _ = env.make_user_client(email="p14.sym@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="p14.sym@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )

            # 1. BKK INBOUND_ONLY -> missing OUTBOUND_ONLY, smart dates < CLEAN_RET, notify_email=True, save range
            bkk_modal = open_missing_leg_alert_modal(browser, dest_iata="BKK", bonus_direction="inbound")
            assert_smart_date_defaults(bkk_modal, existing_flight_date=CLEAN_RET, missing_direction="OUTBOUND_ONLY", context="p14 BKK")
            set_compact_alert_notify_email(browser, True)
            submit_compact_alert_modal(browser, wait_close=True)

            # 2. FCO OUTBOUND_ONLY -> missing INBOUND_ONLY, smart dates > CLEAN_DEP, notify_email=False, single date & save
            fco_modal = open_missing_leg_alert_modal(browser, dest_iata="FCO", bonus_direction="outbound")
            assert_smart_date_defaults(fco_modal, existing_flight_date=CLEAN_DEP, missing_direction="INBOUND_ONLY", context="p14 FCO")
            set_compact_alert_notify_email(browser, False)
            toggle_alert_modal_date_mode(browser, "single")
            set_compact_alert_dates(browser, "2027-05-11", "2027-05-11")
            submit_compact_alert_modal(browser, wait_close=True)

            alerts = get_alerts(user)
            bkk_a = next((a for a in alerts if alert_matches_dest(a, "BKK")), None)
            fco_a = next((a for a in alerts if alert_matches_dest(a, "FCO")), None)
            assert bkk_a is not None and bkk_a["match_direction"] == "OUTBOUND_ONLY"
            assert bool(bkk_a.get("notify_email")) is True, f"Expected notify_email=True on BKK alert: {bkk_a}"
            assert fco_a is not None and fco_a["match_direction"] == "INBOUND_ONLY"
            assert bool(fco_a.get("notify_email")) is False, f"Expected notify_email=False on FCO alert: {fco_a}"
            assert fco_a["window_start_date"] == fco_a["window_end_date"] == "2027-05-11"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="p14_done")


def test_t3_p15_f7_x_f8_browser_guest_auth_gates_and_authed_workspaces() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        user, _ = env.make_user_client(email="p15.ws@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )

            # Guest alert auth gate
            trigger_guest_alert_auth_gate(browser, dest_iata="BKK", bonus_direction="inbound")
            browser.real_key("Escape", after_ms=250)

            # Guest favorite auth gate
            browser.real_click(f"{card_selector_for('BKK', 'inbound')} .btn-save-favorite", after_ms=350)
            browser.wait_until("window.__fvpTest.vis('#m6-btn-oauth-continue')", "guest favorite auth gate", timeout_ms=8000)
            browser.real_key("Escape", after_ms=250)

            # Authenticate -> save one-way favorite & alert -> verify workspaces + back-to-search
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="p15.ws@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )
            browser.real_click(f"{card_selector_for('BKK', 'inbound')} .btn-save-favorite", after_ms=400)
            open_missing_leg_alert_modal(browser, dest_iata="FCO", bonus_direction="outbound")
            submit_compact_alert_modal(browser, wait_close=True)

            open_favorites_view(browser)
            assert "טיסה רגילה" not in browser.eval("document.querySelector('#m6-dedicated-view')?.innerText || ''")
            open_hunter_view(browser)
            assert "רומא" in browser.eval("document.querySelector('#m6-dedicated-view')?.innerText || ''") or "FCO" in browser.eval("document.querySelector('#m6-dedicated-view')?.innerText || ''")

            assert browser.vis("#m6-btn-back-to-search"), "Expected #m6-btn-back-to-search visible in Alerts workspace"
            browser.real_click("#m6-btn-back-to-search", after_ms=350)
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 3",
                "results preserved after back-to-search",
                timeout_ms=8000,
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="p15_done")

"""Tier 3 E2E Tests: Pairwise Cross-Feature Interactions (F1–F6, 10 tests).

10 pure pytest opaque-box combinatorial tests (0 unittest.TestCase classes) verifying
interactions across Deduplication (F1), Freshness/Staleness (F2), Honest Booking CTA &
Modal (F3), CTOS/Climate/Tooltip (F4), Left-Aligned Navigation (F5), and Responsive
RTL/LTR Integrity (F6).
"""

from __future__ import annotations

import json

from tests.e2e.prod_improvements.helpers import (
    CLEAN_DEP,
    CLEAN_RET,
    JAN_DEP,
    JAN_RET,
    ChromeCDPSession,
    EnvGuard,
    M7TestEnv,
    assert_freshness_contract,
    assert_no_admin_leakage,
    cdp_enable_clipboard,
    cdp_settle_and_assert_clean,
    click_card_more_item,
    find_proposal_by_dest,
    has_zero_of_100,
    open_booking_modal,
    open_favorites_view,
    open_hunter_view,
    open_search_filters_drawer,
    proposal_dedup_key,
    run_specific_search_in_browser,
    seed_uncatalogued_roundtrip,
    set_bonus_inventory_timestamps,
    sync_dest_roundtrip,
    toggle_locale_via_ui,
    wait_spa_boot,
)


def test_t3_p01_f1_x_f2_stale_dedup_then_resync_becomes_fresh() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ="2+",
                in_econ="2+",
                out_prem="2+",
                in_prem="2+",
                client=guest,
            ).status_code
            == 200
        )
        set_bonus_inventory_timestamps(env.db_path, age_hours=48.0, expires_in_hours=168.0)

        extra = {
            "adults_count": 2,
            "children": [{"child_age_years": 8}, {"child_age_years": 6}],
            "preferred_cabins": ["ECONOMY", "PREMIUM"],
            "allow_hybrid_bonus_cash": True,
            "matmid_points_balance": 200000,
        }
        r_stale = env.search_explicit(guest, ["FCO"], CLEAN_DEP, CLEAN_RET, extra=extra)
        assert r_stale.status_code == 200, r_stale.text
        d_stale = r_stale.json()
        assert_freshness_contract(d_stale, expect_stale=True, context="p01 stale")
        assert_no_admin_leakage(d_stale, "p01 stale")
        assert len(d_stale["proposals"]) == 1
        assert len(d_stale["proposals"][0].get("alternative_strategies") or []) >= 1

        # Re-sync fresh inventory -> immediately transitions to is_inventory_stale=False with dedup intact
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ="2+",
                in_econ="2+",
                out_prem="2+",
                in_prem="2+",
                client=guest,
            ).status_code
            == 200
        )
        r_fresh = env.search_explicit(guest, ["FCO"], CLEAN_DEP, CLEAN_RET, extra=extra)
        assert r_fresh.status_code == 200, r_fresh.text
        d_fresh = r_fresh.json()
        assert_freshness_contract(d_fresh, expect_stale=False, context="p01 fresh after resync")
        assert len(d_fresh["proposals"]) == 1
        assert len(d_fresh["proposals"][0].get("alternative_strategies") or []) >= 1


def test_t3_p02_f1_x_f4_any_dedup_and_ctos_ranking_dxb_over_waw() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        for dest in ("DXB", "WAW"):
            assert (
                sync_dest_roundtrip(
                    env,
                    dest,
                    JAN_DEP,
                    JAN_RET,
                    out_econ="2+",
                    in_econ="2+",
                    out_prem="2+",
                    in_prem="2+",
                    client=guest,
                ).status_code
                == 200
            )

        resp = env.search_explicit(
            guest,
            ["DXB", "WAW"],
            JAN_DEP,
            JAN_RET,
            extra={
                "adults_count": 2,
                "children": [{"child_age_years": 9}, {"child_age_years": 6}],
                "preferred_cabins": ["ECONOMY", "PREMIUM"],
                "allow_hybrid_bonus_cash": True,
                "matmid_points_balance": 200000,
                "preferred_vacation_types": [],
            },
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        keys = [proposal_dedup_key(p) for p in proposals]
        assert len(keys) == len(set(keys)) == 2, f"Expected 2 deduplicated cards (DXB, WAW), got {keys}"

        p_dxb = find_proposal_by_dest(proposals, "DXB")
        p_waw = find_proposal_by_dest(proposals, "WAW")
        assert float(p_dxb["combined_trip_optimization_score"]) > float(p_waw["combined_trip_optimization_score"])
        assert (p_dxb.get("ctos_breakdown") or {}).get("mode") == "ANY_WITH_CLIMATE"
        assert (p_waw.get("ctos_breakdown") or {}).get("mode") == "ANY_WITH_CLIMATE"
        assert len(p_dxb.get("alternative_strategies") or []) >= 1
        assert len(p_waw.get("alternative_strategies") or []) >= 1


def test_t3_p03_f1_x_f4_style_mismatch_with_dedup_and_alternatives() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert (
            sync_dest_roundtrip(
                env,
                "DXB",
                JAN_DEP,
                JAN_RET,
                out_econ="2+",
                in_econ="2+",
                out_prem="2+",
                in_prem="2+",
                client=guest,
            ).status_code
            == 200
        )

        resp = env.search_explicit(
            guest,
            ["DXB"],
            JAN_DEP,
            JAN_RET,
            extra={
                "adults_count": 2,
                "children": [{"child_age_years": 8}, {"child_age_years": 6}],
                "preferred_cabins": ["ECONOMY", "PREMIUM"],
                "allow_hybrid_bonus_cash": True,
                "matmid_points_balance": 200000,
                "preferred_vacation_types": ["SNOW_AND_SKI"],
                "weather_filter_mode": "SOFT_PRIORITIZE",
            },
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        assert len(proposals) == 1, f"Expected 1 deduplicated DXB card, got {len(proposals)}"
        prop = proposals[0]
        assert prop.get("climate_display_status") == "STYLE_MISMATCH"
        assert "סקי" in str(prop.get("climate_status_label_he") or "")
        assert len(prop.get("alternative_strategies") or []) >= 1


def test_t3_p04_f2_x_f3_stale_banner_plus_booking_modal_copy_and_elal_home() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=52.0, expires_in_hours=168.0)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            cdp_enable_clipboard(browser, base_url)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            browser.wait_until(
                "document.querySelector('#inventory-freshness-banner')?.getAttribute('data-inventory-stale') === 'true'",
                "stale warning banner visible",
                timeout_ms=8000,
            )
            assert browser.eval("document.querySelector('#inventory-freshness-banner')?.getAttribute('role')") == "alert"

            open_booking_modal(browser)
            step1_txt = browser.text("#booking-handoff-steps .handoff-step:first-child")
            assert "Google Flights" in step1_txt
            assert browser.eval("document.querySelector('#btn-handoff-copy-flights')") is None
            assert browser.eval("document.querySelector('#btn-handoff-elal-home')") is None
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t3_p04_stale_plus_modal")


def test_t3_p05_f2_x_f4_empty_db_stale_then_sync_fresh_with_ctos_differentiation() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()

        with EnvGuard({"ELAL_LIVE_FETCH_ENABLED": "1"}):
            r_empty = env.search_explicit(guest, ["FCO", "BKK"], CLEAN_DEP, CLEAN_RET)
            assert r_empty.status_code == 200, r_empty.text
            d_empty = r_empty.json()
            assert d_empty.get("proposals") == []
            assert_freshness_contract(d_empty, expect_stale=True, expect_synced_at_non_empty=False, context="p05 empty")

            assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
            assert env.sync_roundtrip("BKK", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200

            r_full = env.search_explicit(
                guest,
                ["FCO", "BKK"],
                CLEAN_DEP,
                CLEAN_RET,
                extra={"matmid_points_balance": 200000, "preferred_vacation_types": []},
            )
            assert r_full.status_code == 200, r_full.text
            d_full = r_full.json()
            assert_freshness_contract(d_full, expect_stale=False, context="p05 after sync")
            p_fco = find_proposal_by_dest(d_full["proposals"], "FCO")
            p_bkk = find_proposal_by_dest(d_full["proposals"], "BKK")
            # In May: FCO WSS=98.5 vs BKK WSS=52.7 -> FCO outranks BKK in ANY mode
            assert float(p_fco["combined_trip_optimization_score"]) > float(p_bkk["combined_trip_optimization_score"])


def test_t3_p06_f4_x_f4_fco_score_and_zzz_missing_data_in_same_search() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        seed_uncatalogued_roundtrip(env.db_path, dest="ZZZ", dep_date=CLEAN_DEP, ret_date=CLEAN_RET)

        resp = env.search_explicit(guest, ["FCO", "ZZZ"], CLEAN_DEP, CLEAN_RET, extra={"preferred_vacation_types": []})
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        p_fco = find_proposal_by_dest(proposals, "FCO")
        p_zzz = find_proposal_by_dest(proposals, "ZZZ")

        assert p_fco.get("climate_data_available") is True
        assert p_fco.get("climate_display_status") == "SCORE"
        assert (p_fco.get("ctos_breakdown") or {}).get("mode") == "ANY_WITH_CLIMATE"

        assert p_zzz.get("climate_data_available") is False
        assert p_zzz.get("climate_display_status") == "MISSING_DATA"
        assert (p_zzz.get("ctos_breakdown") or {}).get("mode") == "NO_CLIMATE_DATA"


def test_t3_p07_f3_x_f4_style_mismatch_interactive_ctos_tooltip_and_share_modal() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert sync_dest_roundtrip(env, "DXB", JAN_DEP, JAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            open_search_filters_drawer(browser)
            browser.real_click('[data-vacation-type="SNOW_AND_SKI"]', after_ms=250)
            browser.eval(
                f"""
                window.FVP_BRIDGE.applySearchFromHuntOrMatch({{
                  destination_iatas: ['DXB'],
                  departure_date: {json.dumps(JAN_DEP)},
                  return_date: {json.dumps(JAN_RET)},
                  flex_days: 0
                }});
                true
                """
            )
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
                "DXB card under SNOW_AND_SKI",
                timeout_ms=12000,
            )
            browser.pump(300)

            # Mismatch label visible and zero "0/100"
            mismatch_txt = browser.text("#proposals-container .proposal-card .stub-weather-score-mismatch")
            assert "סקי" in mismatch_txt, f"Expected ski mismatch label in card: {mismatch_txt!r}"
            assert not has_zero_of_100(browser.text("#proposals-container"))

            # Open CTOS tooltip on mismatch card
            badge_sel = "#proposals-container .proposal-card .stub-ctos-badge"
            browser.real_click(badge_sel, after_ms=250)
            assert browser.vis(f"{badge_sel} .kpi-tooltip")
            browser.real_key("Escape", after_ms=200)

            # Open Share modal (via card `⋯` overflow menu) and ensure zero "0/100"
            click_card_more_item(
                browser,
                ".btn-share-plan",
                card_selector="#proposals-container .proposal-card",
                card_index=0,
                after_ms=300,
            )
            browser.wait_until("window.__fvpTest.vis('#share-plan-modal')", "share modal", timeout_ms=8000)
            assert not has_zero_of_100(browser.text("#share-plan-modal"))
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t3_p07_mismatch_tooltip_share")


def test_t3_p08_f1_x_f5_deduped_search_favorites_hunter_back_preserves_state() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("p08.state@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "p08.state@gmail.com")
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value=None)

            before_count = int(browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length"))
            assert before_count == 2, f"Expected 2 deduplicated cards (FCO, ATH), got {before_count}"

            # Visit Favorites -> back via #m6-btn-back-to-search
            open_favorites_view(browser)
            browser.real_click("#m6-btn-back-to-search", after_ms=300)
            browser.wait_until("!document.body.classList.contains('m6-dedicated-active')", "back from Favorites", timeout_ms=8000)
            after_fav_count = int(browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length"))
            assert after_fav_count == before_count, f"Search cards lost after Favorites return: {after_fav_count} != {before_count}"

            # Visit Hunter -> back via top-right #header-brand icon
            open_hunter_view(browser)
            browser.real_click("#header-brand .brand-emblem", after_ms=300)
            browser.wait_until("!document.body.classList.contains('m6-dedicated-active')", "back from Hunter", timeout_ms=8000)
            after_hunt_count = int(browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length"))
            assert after_hunt_count == before_count, f"Search cards lost after Hunter return: {after_hunt_count} != {before_count}"
            assert browser.eval("document.querySelector('#input-dep-date')?.value") == CLEAN_DEP
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t3_p08_preserve_state")


def test_t3_p09_f2_x_rbac_guest_user_admin_same_stale_db() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        user, _ = env.make_user_client("p09.user@gmail.com")
        admin, _ = env.make_admin_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=48.0, expires_in_hours=168.0)

        g_sess = guest.get("/api/v1/auth/session").json()
        u_sess = user.get("/api/v1/auth/session").json()
        a_sess = admin.get("/api/v1/auth/session").json()

        for role, data in (("guest", g_sess), ("user", u_sess), ("admin", a_sess)):
            assert_freshness_contract(data, expect_stale=True, context=f"p09 {role}")

        assert g_sess["inventory_last_synced_at"] == u_sess["inventory_last_synced_at"] == a_sess["inventory_last_synced_at"]
        assert_no_admin_leakage(g_sess, "p09 guest")
        assert_no_admin_leakage(u_sess, "p09 user")
        assert isinstance(a_sess.get("admin_bonus_sync"), dict), "Admin must keep admin_bonus_sync"


def test_t3_p10_f5_x_f6_english_ltr_back_to_search_modal_copied_and_tooltip() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("p10.ltr@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            cdp_enable_clipboard(browser, base_url)
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "p10.ltr@gmail.com")

            # Switch to English LTR
            toggle_locale_via_ui(browser, after_ms=350)
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="p10 ltr boot")
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            # English modal Step 1 mentions Google Flights and omits copy/home buttons
            open_booking_modal(browser)
            assert "Google Flights" in browser.text("#booking-handoff-steps .handoff-step:first-child")
            assert browser.eval("document.querySelector('#btn-handoff-copy-flights')") is None
            browser.real_click("#btn-close-booking-handoff", after_ms=250)

            # English LTR CTOS tooltip
            badge_sel = "#proposals-container .proposal-card .stub-ctos-badge"
            browser.real_click(badge_sel, after_ms=220)
            assert browser.vis(f"{badge_sel} .kpi-tooltip")
            assert browser.eval(f"getComputedStyle(document.querySelector({json.dumps(badge_sel + ' .kpi-tooltip')})).direction") == "ltr"
            browser.real_key("Escape", after_ms=200)

            # English Favorites & Hunter back-to-search
            open_favorites_view(browser)
            assert browser.vis("#m6-btn-back-to-search") and browser.eval("document.querySelector('#btn-header-back-to-search')") is None
            browser.real_click("#m6-btn-back-to-search", after_ms=300)
            browser.wait_until("!document.body.classList.contains('m6-dedicated-active')", "back in LTR", timeout_ms=8000)
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="p10 ltr end")

"""Tier 4 — Real-World Chrome CDP End-to-End Workload Scenarios (`7` pure pytest functions + `8` PNG previews).

When `FVP_ONEWAY_SCREENSHOT_DIR` is set, emits all 8 validated high-resolution PNG preview screenshots:
  01_desktop_rtl_oneway_cards.png
  02_desktop_ltr_oneway_cards.png
  03_mobile_390_rtl_oneway_cards.png
  04_mobile_360_rtl_oneway_cards.png
  05_mobile_390_ltr_oneway_cards.png
  06_desktop_rtl_alert_modal.png
  07_mobile_390_rtl_alert_modal.png
  08_desktop_rtl_guest_auth_gate.png
"""
from __future__ import annotations

import json
from urllib.parse import unquote_plus

from tests.e2e.one_way_bonus.helpers import (
    CLEAN_DEP,
    CLEAN_RET,
    SUKKOT_INBOUND_DATE,
    SUKKOT_SEARCH_DEP,
    VIEWPORT_MOBILE_360,
    VIEWPORT_MOBILE_390,
    M7TestEnv,
    OneWayCDPSession,
    OneWayDesktopCDPSession,
    alert_matches_dest,
    alert_status,
    apply_viewport,
    assert_booking_modal_geometry,
    assert_hunter_workspace_supports_inbound_only,
    assert_share_modal_pdf_download_works,
    assert_smart_date_defaults,
    assert_variation_b_card,
    capture_oneway_screenshot,
    card_selector_for,
    cdp_hover_selector,
    get_alerts,
    has_zero_of_100,
    inspect_oneway_card_dom,
    install_share_pdf_and_whatsapp_spies,
    is_matched_status,
    open_booking_modal,
    open_favorites_view,
    open_hunter_view,
    open_missing_leg_alert_modal,
    open_share_modal_for_card,
    run_browser_search_and_wait_cards,
    seed_mixed_oneway_and_rt_stream,
    set_compact_alert_dates,
    settle_and_assert_clean_ow,
    submit_compact_alert_modal,
    switch_locale_and_assert,
    sync_one_way_leg,
    toggle_alert_modal_date_mode,
    trigger_guest_alert_auth_gate,
    verify_guest_create_alert_pending_intent,
    wait_spa_boot,
)


def _scroll_results_into_view(browser: OneWayCDPSession) -> None:
    browser.eval(
        "(() => { const el = document.querySelector('#proposals-container'); if (el) { window.scrollTo(0, Math.max(0, el.getBoundingClientRect().top + window.scrollY - 72)); } return true; })()"
    )
    browser.pump(200)


def test_t4_s01_desktop_rtl_mixed_stream_variation_b_and_ctos_tooltip() -> None:
    """Scenario 1: Desktop 1440x900 Hebrew RTL — BKK INBOUND_ONLY (Sukkot LY084), FCO OUTBOUND_ONLY (LY385), ATH RT."""
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        user, _ = env.make_user_client(
            email="t4.s01@gmail.com",
            notifications_enabled=True,
            profile={
                "adults_count": 2,
                "children": [
                    {"child_age_years": 9, "framework_type": "ELEMENTARY_1_3"},
                    {"child_age_years": 6, "framework_type": "MUNICIPAL_GAN"},
                ],
            },
        )
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t4.s01@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            card_count = browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length")
            assert card_count == 3, f"Expected exact 3 deduped cards (ATH RT + BKK IN + FCO OUT), got {card_count}"

            assert_variation_b_card(
                browser,
                dest_iata="BKK",
                bonus_direction="inbound",
                lang="he",
                viewport_mode="desktop",
                expected_holiday_substr="סוכות",
                context="t4_s01_bkk",
            )
            assert_variation_b_card(
                browser,
                dest_iata="FCO",
                bonus_direction="outbound",
                lang="he",
                viewport_mode="desktop",
                context="t4_s01_fco",
            )

            # Verify ATH Round-Trip reference remains intact alongside one-way cards
            ath_txt = browser.eval(f"document.querySelector({json.dumps(card_selector_for('ATH', 'both'))})?.innerText || ''")
            assert "5 לילות" in ath_txt and "אתונה" in ath_txt

            _scroll_results_into_view(browser)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s01_capture")
            capture_oneway_screenshot(browser, "01_desktop_rtl_oneway_cards", full_page=False)

            # Verify interactive CTOS tooltip on BKK one-way card omits fabricated calendar/workday/school metrics
            bkk_sel = card_selector_for("BKK", "inbound")
            cdp_hover_selector(browser, f"{bkk_sel} .stub-ctos-badge", after_ms=250)
            tip_txt = browser.eval(
                f"(() => {{ const t = document.querySelector({json.dumps(f'{bkk_sel} .stub-ctos-badge .kpi-tooltip, {bkk_sel} .kpi-tooltip')}); return t ? (t.innerText || t.textContent || '') : ''; }})()"
            )
            assert tip_txt.strip(), "Expected CTOS tooltip text on BKK one-way card"
            assert not has_zero_of_100(tip_txt), f"Standalone 0/100 leaked in CTOS tooltip: {tip_txt!r}"
            for bad in ("ימי חופש", "חיסור מבי״ס", "טיסה רגילה", "LY_CASH"):
                assert bad not in tip_txt, f"Forbidden {bad!r} in CTOS tooltip: {tip_txt!r}"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s01_end")


def test_t4_s02_desktop_ltr_mixed_stream_english_and_flipped_arrows() -> None:
    """Scenario 2: Desktop 1440x900 English LTR — UI locale toggle, zero Hebrew, flipped LTR arrows."""
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            switch_locale_and_assert(browser, "en", context="t4_s02_en")
            assert_variation_b_card(
                browser,
                dest_iata="BKK",
                bonus_direction="inbound",
                lang="en",
                viewport_mode="desktop",
                expected_holiday_substr="Sukkot",
                context="t4_s02_bkk_en",
            )
            assert_variation_b_card(
                browser,
                dest_iata="FCO",
                bonus_direction="outbound",
                lang="en",
                viewport_mode="desktop",
                context="t4_s02_fco_en",
            )
            _scroll_results_into_view(browser)
            settle_and_assert_clean_ow(browser, expected_dir="ltr", expected_lang="en", context="t4_s02_capture")
            capture_oneway_screenshot(browser, "02_desktop_ltr_oneway_cards", full_page=False)


def test_t4_s03_mobile_390_and_360_rtl_responsive_short_copy() -> None:
    """Scenario 3: Mobile 390x844 & 360x800 Hebrew RTL — compact copy, compact alert trigger, zero overflow."""
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            desk_bkk_txt = inspect_oneway_card_dom(browser, dest_iata="BKK", bonus_direction="inbound")["endpoints"][0]["visibleTextExcludingAlertBtn"]

            # 390x844 Mobile RTL
            apply_viewport(browser, *VIEWPORT_MOBILE_390[:2], mobile=True, dpr=2, ensure_results_tab=True)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s03_390")
            mob390_bkk = assert_variation_b_card(
                browser, dest_iata="BKK", bonus_direction="inbound", lang="he", viewport_mode="mobile", context="t4_s03_390_bkk"
            )
            assert_variation_b_card(
                browser, dest_iata="FCO", bonus_direction="outbound", lang="he", viewport_mode="mobile", context="t4_s03_390_fco"
            )
            assert len(mob390_bkk["endpoints"][0]["visibleTextExcludingAlertBtn"]) < len(desk_bkk_txt)
            assert "התראה" in mob390_bkk["endpoints"][0]["alertTriggerText"]
            _scroll_results_into_view(browser)
            capture_oneway_screenshot(browser, "03_mobile_390_rtl_oneway_cards", full_page=True)

            # 360x800 Narrow Mobile RTL
            apply_viewport(browser, *VIEWPORT_MOBILE_360[:2], mobile=True, dpr=2, ensure_results_tab=True)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s03_360")
            assert_variation_b_card(
                browser, dest_iata="BKK", bonus_direction="inbound", lang="he", viewport_mode="mobile", context="t4_s03_360_bkk"
            )
            assert_variation_b_card(
                browser, dest_iata="FCO", bonus_direction="outbound", lang="he", viewport_mode="mobile", context="t4_s03_360_fco"
            )
            _scroll_results_into_view(browser)
            capture_oneway_screenshot(browser, "04_mobile_360_rtl_oneway_cards", full_page=True)


def test_t4_s04_mobile_390_ltr_responsive_short_copy_and_arrows() -> None:
    """Scenario 4: Mobile 390x844 English LTR — compact English mobile copy, Alert trigger, LTR arrows."""
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayCDPSession(width=390, height=844) as browser:
            browser.reset_for_test(base_url, width=390, height=844, mobile=True, dpr=2)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            apply_viewport(browser, *VIEWPORT_MOBILE_390[:2], mobile=True, dpr=2, ensure_results_tab=True)
            switch_locale_and_assert(browser, "en", context="t4_s04_mob_en")
            bkk_en = assert_variation_b_card(
                browser, dest_iata="BKK", bonus_direction="inbound", lang="en", viewport_mode="mobile", context="t4_s04_bkk"
            )
            assert_variation_b_card(
                browser, dest_iata="FCO", bonus_direction="outbound", lang="en", viewport_mode="mobile", context="t4_s04_fco"
            )
            assert "alert" in bkk_en["endpoints"][0]["alertTriggerText"].lower()
            _scroll_results_into_view(browser)
            settle_and_assert_clean_ow(browser, expected_dir="ltr", expected_lang="en", context="t4_s04_capture")
            capture_oneway_screenshot(browser, "05_mobile_390_ltr_oneway_cards", full_page=True)


def test_t4_s05_desktop_rtl_missing_leg_alert_modal_save_and_live_match() -> None:
    """Scenario 5: Desktop 1440x900 RTL (authed) — compact alert modal for BKK & FCO, save, hunter view, live match."""
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        user, _ = env.make_user_client(email="t4.s05@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t4.s05@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )

            # Open BKK missing-outbound modal -> verify prefill, desktop centering & smart dates < CLEAN_RET -> capture screenshot #6
            bkk_modal = open_missing_leg_alert_modal(browser, dest_iata="BKK", bonus_direction="inbound")
            assert bkk_modal["clipped"] == [], f"Clipped controls in desktop alert modal: {bkk_modal['clipped']}"
            client_w = float(browser.eval("document.documentElement.clientWidth"))
            mr = bkk_modal["rect"]
            modal_cx = (mr["x"] + mr["right"]) / 2.0
            assert abs(modal_cx - client_w / 2.0) <= 4.0, (
                f"Desktop alert modal not horizontally centered: rect={mr}, cx={modal_cx}, clientWidth={client_w}"
            )
            assert mr["x"] >= 400, f"Desktop alert modal left edge too small: rect={mr}"
            assert "בנגקוק" in bkk_modal["text"] or "BKK" in bkk_modal["text"]
            assert_smart_date_defaults(
                bkk_modal, existing_flight_date=CLEAN_RET, missing_direction="OUTBOUND_ONLY", context="t4_s05 BKK"
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s05_modal_capture")
            capture_oneway_screenshot(browser, "06_desktop_rtl_alert_modal", full_page=False)

            submit_compact_alert_modal(browser, wait_close=True)

            # Open FCO missing-inbound modal -> verify prefill & smart dates > CLEAN_DEP -> save
            fco_modal = open_missing_leg_alert_modal(browser, dest_iata="FCO", bonus_direction="outbound")
            assert_smart_date_defaults(
                fco_modal, existing_flight_date=CLEAN_DEP, missing_direction="INBOUND_ONLY", context="t4_s05 FCO"
            )
            set_compact_alert_dates(browser, "2027-05-08", "2027-05-12")
            submit_compact_alert_modal(browser, wait_close=True)

            # Verify both alerts in Alerts workspace (including INBOUND_ONLY option & rendered card) + live match
            open_hunter_view(browser)
            ws_txt = assert_hunter_workspace_supports_inbound_only(browser, context="t4_s05_hunter")
            assert ("בנגקוק" in ws_txt or "BKK" in ws_txt) and ("רומא" in ws_txt or "FCO" in ws_txt)
            assert "חזור" in ws_txt or "INBOUND" in ws_txt.upper()

            sync_one_way_leg(env, "FCO", CLEAN_RET, "INBOUND", flight_number="LY384", client=user)
            alerts = get_alerts(user)
            fco_alert = next(a for a in alerts if alert_matches_dest(a, "FCO"))
            assert fco_alert["match_direction"] == "INBOUND_ONLY"
            assert is_matched_status(alert_status(fco_alert)) or int(fco_alert.get("live_matches_count") or 0) >= 1
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s05_end")


def test_t4_s06_mobile_390_rtl_missing_leg_alert_modal_and_single_date_save() -> None:
    """Scenario 6: Mobile 390x844 RTL (authed) — compact alert modal geometry, single-date toggle & save."""
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        user, _ = env.make_user_client(email="t4.s06@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayCDPSession(width=390, height=844) as browser:
            browser.reset_for_test(base_url, width=390, height=844, mobile=True, dpr=2)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t4.s06@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )
            apply_viewport(browser, *VIEWPORT_MOBILE_390[:2], mobile=True, dpr=2, ensure_results_tab=True)

            fco_modal = open_missing_leg_alert_modal(browser, dest_iata="FCO", bonus_direction="outbound")
            assert fco_modal["clipped"] == [], f"Clipped controls in mobile alert modal: {fco_modal['clipped']}"
            assert fco_modal["scrollW"] <= fco_modal["clientW"] + 2
            assert_smart_date_defaults(
                fco_modal, existing_flight_date=CLEAN_DEP, missing_direction="INBOUND_ONLY", context="t4_s06 FCO mob"
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s06_modal_capture")
            capture_oneway_screenshot(browser, "07_mobile_390_rtl_alert_modal", full_page=False)

            toggle_alert_modal_date_mode(browser, "single")
            set_compact_alert_dates(browser, "2027-05-11", "2027-05-11")
            submit_compact_alert_modal(browser, wait_close=True)

            alerts = get_alerts(user)
            assert len(alerts) == 1
            assert alerts[0]["match_direction"] == "INBOUND_ONLY"
            assert alerts[0]["window_start_date"] == alerts[0]["window_end_date"] == "2027-05-11"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s06_end")


def test_t4_s07_guest_auth_gate_and_full_followup_flows_e2e() -> None:
    """Scenario 7: Guest alert auth gate (PNG #8) + Authed full R3 follow-ups (booking, share, favorites)."""
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        user, _ = env.make_user_client(email="t4.s07@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            # Part A: Guest triggers missing-leg alert auth gate & persists CREATE_ALERT pending action
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            trigger_guest_alert_auth_gate(browser, dest_iata="BKK", bonus_direction="inbound")
            assert browser.vis("#m6-btn-oauth-continue")
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s07_guest_gate")
            capture_oneway_screenshot(browser, "08_desktop_rtl_guest_auth_gate", full_page=False)
            verify_guest_create_alert_pending_intent(
                browser, expected_dest="BKK", expected_direction="OUTBOUND_ONLY"
            )

            # Part B: Signed-in user auto-resumes Part A's pending CREATE_ALERT intent, then exercises full R3 follow-ups
            browser.navigate(f"{base_url}/")
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t4.s07@gmail.com")
            browser.wait_until(
                "window.__fvpTest.vis('#m6-btn-back-to-search')",
                "t4_s07 auto-resumed CREATE_ALERT opened Alerts workspace with back-to-search CTA",
                timeout_ms=10000,
            )
            resumed_alerts = get_alerts(user)
            assert len(resumed_alerts) == 1, f"Expected 1 auto-resumed alert from Part A, got {resumed_alerts}"
            assert resumed_alerts[0]["match_direction"] == "OUTBOUND_ONLY", resumed_alerts[0]
            assert alert_matches_dest(resumed_alerts[0], "BKK"), resumed_alerts[0]
            browser.real_click("#m6-btn-back-to-search", after_ms=350)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )

            # 1. Booking modal on BKK INBOUND_ONLY
            open_booking_modal(browser, card_selector=card_selector_for("BKK", "inbound"))
            assert_booking_modal_geometry(browser, vw=1440, vh=900, is_mobile=False, context="t4_s07_booking_bkk")
            book_info = browser.eval(
                "(() => { const m = document.querySelector('#booking-handoff-modal'); return { txt: m.innerText, hrefs: Array.from(m.querySelectorAll('a[href]')).map((a) => a.href) }; })()"
            )
            assert "LY084" in book_info["txt"] and "טיסה רגילה" not in book_info["txt"]
            assert any("one way" in unquote_plus(u).lower() for u in book_info["hrefs"])
            browser.real_key("Escape", after_ms=250)

            # 2. Share modal + PDF artifact export + live email submission
            install_share_pdf_and_whatsapp_spies(browser)
            open_share_modal_for_card(browser, card_selector_for("BKK", "inbound"))
            share_txt = browser.eval("document.querySelector('#share-plan-modal')?.innerText || ''")
            assert "גמיש" in share_txt and "טיסה רגילה" not in share_txt
            assert_share_modal_pdf_download_works(browser, context="t4_s07_pdf")
            browser.real_click("#share-email-form button[type='submit']", after_ms=500)
            browser.wait_until(
                "Boolean(document.querySelector('#share-email-status.is-success') || /(נשלח|sent)/i.test(document.querySelector('#share-email-status')?.innerText || ''))",
                "t4_s07 share email success",
                timeout_ms=10000,
            )
            browser.real_key("Escape", after_ms=250)

            # 3. Save favorite -> view in Favorites workspace -> Back to Search
            fav_btn = f"{card_selector_for('BKK', 'inbound')} .btn-save-favorite"
            browser.real_click(fav_btn, after_ms=450)
            browser.wait_until(
                f"Boolean(document.querySelector({json.dumps(fav_btn)})?.classList.contains('is-saved'))",
                "t4_s07 favorite saved",
                timeout_ms=8000,
            )
            open_favorites_view(browser)
            fav_ws_txt = browser.eval("document.querySelector('#m6-dedicated-view')?.innerText || ''")
            assert ("בנגקוק" in fav_ws_txt or "BKK" in fav_ws_txt) and "טיסה רגילה" not in fav_ws_txt
            assert browser.vis("#m6-btn-back-to-search"), "Expected #m6-btn-back-to-search visible in Favorites workspace"
            browser.real_click("#m6-btn-back-to-search", after_ms=350)
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 3",
                "t4_s07 results preserved after back-to-search",
                timeout_ms=8000,
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t4_s07_end")

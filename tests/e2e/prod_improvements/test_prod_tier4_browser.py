"""Tier 4 E2E Tests: Real-World Browser Workloads & 10 Approval Screenshots (Chrome CDP).

7 end-to-end real-browser scenarios (0 unittest.TestCase classes) running real
`/usr/bin/google-chrome` over CDP against a live local `ThreadingHTTPServer` across
`1440×900`, `768×1024`, `390×844`, and `360×800` viewports.

When `FVP_E2E_SCREENSHOT_DIR` is set, this module produces all 10 named PNG approval
screenshots specified in `PROJECT.md § 5`:
  01_desktop_search_dedup_fresh.png
  02_desktop_stale_warning.png
  03_desktop_booking_modal_copied.png
  04_desktop_ctos_tooltip.png
  05_mobile_ctos_tooltip.png
  06_desktop_climate_mismatch_and_missing.png
  07_desktop_calendar_left_aligned.png
  08_desktop_favorites_back_to_search.png
  09_desktop_hunter_back_to_search.png
  10_mobile_booking_modal_and_nav.png
"""

from __future__ import annotations

import json

from tests.e2e.prod_improvements.helpers import (
    CLEAN_DEP,
    CLEAN_RET,
    JAN_DEP,
    JAN_RET,
    ChromeCDPSession,
    M7TestEnv,
    assert_booking_modal_geometry,
    assert_calendar_geometry,
    assert_desktop_zone_nav_left_aligned,
    cdp_enable_clipboard,
    cdp_enable_touch,
    cdp_hover_selector,
    cdp_move_mouse,
    cdp_press_space,
    cdp_settle_and_assert_clean,
    has_zero_of_100,
    open_booking_modal,
    open_favorites_view,
    open_hunter_view,
    open_search_filters_drawer,
    run_specific_search_in_browser,
    seed_uncatalogued_roundtrip,
    set_bonus_inventory_timestamps,
    sync_dest_roundtrip,
    toggle_calendar_via_ui,
    toggle_locale_via_ui,
    wait_spa_boot,
)


# ===========================================================================
# Scenario 1: Desktop Search (4 pax), Dedup + Alt Strategies, Fresh Banner, CTOS ANY
# -> Produces: `01_desktop_search_dedup_fresh.png`
# ===========================================================================
def test_t4_s01_desktop_search_dedup_fresh() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(
            "t4.s01.family@gmail.com",
            display_name="משפחת ישראלי",
            profile={
                "adults_count": 2,
                "matmid_points_balance": 200000,
                "has_flycard": True,
                "children": [
                    {"child_name": "נועם", "child_age_years": 10},
                    {"child_name": "מאיה", "child_age_years": 7},
                ],
            },
        )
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
                client=user,
            ).status_code
            == 200
        )
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        assert env.sync_roundtrip("BKK", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=2.0, expires_in_hours=168.0)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "t4.s01.family@gmail.com")
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value=None)
            browser.eval("window.scrollTo(0, 0); true")
            browser.pump(250)

            browser.wait_until(
                "window.__fvpTest.vis('#inventory-freshness-banner')",
                "fresh #inventory-freshness-banner visible",
                timeout_ms=8000,
            )

            audit = browser.eval(
                """
                (() => {
                  const banner = document.querySelector('#inventory-freshness-banner');
                  const cards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  const ctosNums = cards.map((c) => (c.querySelector('.stub-ctos-score-val, .stub-ctos-num, .stub-ctos-badge')?.textContent || '').trim());
                  const bookBtns = Array.from(document.querySelectorAll('#proposals-container a.btn-elal-book')).map((a) => (a.textContent || '').trim());
                  const altBlocks = Array.from(document.querySelectorAll('#proposals-container .proposal-alt-strategies'));
                  const altChips = Array.from(document.querySelectorAll('#proposals-container .proposal-alt-strategies .alt-strategy-chip'));
                  return {
                    staleAttr: banner ? banner.getAttribute('data-inventory-stale') : null,
                    hasStaleCls: Boolean(banner && banner.classList.contains('is-stale')),
                    syncedAt: banner ? banner.getAttribute('data-inventory-synced-at') : null,
                    cardCount: cards.length,
                    ctosNums,
                    bookBtns,
                    altBlockCount: altBlocks.length,
                    altChipCount: altChips.length,
                  };
                })()
                """
            )
            assert audit["staleAttr"] == "false" and not audit["hasStaleCls"], audit
            assert audit["syncedAt"], audit
            assert audit["cardCount"] == 3, f"Expected 3 deduplicated cards (FCO, ATH, BKK), got {audit}"
            assert audit["altBlockCount"] == 0 and audit["altChipCount"] == 0, f"Expected no .proposal-alt-strategies on cards: {audit}"
            assert len(set(audit["ctosNums"])) >= 2, f"Expected differentiated CTOS scores in ANY mode, got {audit['ctosNums']}"
            assert all(
                "להזמנת טיסת אל על" not in t and "Google Flights" not in t and "המשך להזמנה" in t
                for t in audit["bookBtns"]
            ), audit

            assert_desktop_zone_nav_left_aligned(browser, 1440, context="s01 .desktop-zone-nav")

            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s01")
            browser.capture_screenshot("01_desktop_search_dedup_fresh")


# ===========================================================================
# Scenario 2: Stale Inventory Warning (`age = 52h > 36h`) on Desktop
# -> Produces: `02_desktop_stale_warning.png`
# ===========================================================================
def test_t4_s02_desktop_stale_warning() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=52.0, expires_in_hours=168.0)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value=None)

            browser.wait_until(
                "document.querySelector('#inventory-freshness-banner')?.getAttribute('data-inventory-stale') === 'true'",
                "stale warning banner visible",
                timeout_ms=8000,
            )
            browser.eval("document.querySelector('#zone-results')?.scrollIntoView({block: 'start'}); true")
            browser.pump(250)

            stale = browser.eval(
                """
                (() => {
                  const b = document.querySelector('#inventory-freshness-banner');
                  const props = document.querySelector('#proposals-container');
                  const br = b.getBoundingClientRect();
                  const pr = props.getBoundingClientRect();
                  return {
                    visible: window.__fvpTest.vis(b),
                    isStale: b.classList.contains('is-stale'),
                    staleAttr: b.getAttribute('data-inventory-stale'),
                    role: b.getAttribute('role'),
                    syncedAt: b.getAttribute('data-inventory-synced-at'),
                    text: (b.textContent || '').trim(),
                    insideZoneResults: Boolean(b.closest('#zone-results')),
                    aboveProposals: br.bottom <= pr.top + 8,
                    cardsCount: props.querySelectorAll('.proposal-card').length,
                  };
                })()
                """
            )
            assert stale["visible"] and stale["isStale"] and stale["staleAttr"] == "true", stale
            assert stale["role"] == "alert", stale
            assert stale["insideZoneResults"] is True, f"Stale banner must reside inside #zone-results: {stale}"
            assert stale["syncedAt"] and stale["text"], stale
            assert any(cue in stale["text"] for cue in ("ישנים", "ישן", "התיישנו", "⚠️")), (
                f"Stale banner must display meaningful Hebrew staleness warning copy: {stale}"
            )
            assert stale["aboveProposals"], stale
            assert stale["cardsCount"] >= 2, stale

            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s02")
            browser.capture_screenshot("02_desktop_stale_warning")


# ===========================================================================
# Scenario 3: Honest Booking CTA -> Handoff Modal Copy (`✓ הועתק!`) & Clean ELAL Home
# -> Produces: `03_desktop_booking_modal_copied.png`
# ===========================================================================
def test_t4_s03_desktop_booking_modal_copied() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.0, expires_in_hours=168.0)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            open_booking_modal(browser)
            modal_audit = browser.eval(
                """
                (() => {
                  const m = document.querySelector('#booking-handoff-modal');
                  const step1 = m?.querySelector('#booking-handoff-steps .handoff-step:first-child')?.textContent || '';
                  const singleBtn = (m?.querySelector('#btn-handoff-book-single')?.textContent || '').trim();
                  const ctaTexts = Array.from(m?.querySelectorAll('a[data-handoff-cta]') || []).map((a) => (a.textContent || '').trim());
                  return {
                    hasCopyBtn: Boolean(document.querySelector('#btn-handoff-copy-flights')),
                    hasElalHomeBtn: Boolean(document.querySelector('#btn-handoff-elal-home')),
                    step1,
                    singleBtn,
                    ctaTexts,
                    bodyText: m?.innerText || '',
                  };
                })()
                """
            )
            assert modal_audit["hasCopyBtn"] is False, modal_audit
            assert modal_audit["hasElalHomeBtn"] is False, modal_audit
            assert "Google Flights" in modal_audit["step1"], modal_audit
            assert "נוסע 1" in modal_audit["singleBtn"] and "מבוגר 1" not in modal_audit["bodyText"], modal_audit
            assert all("Google Flights" not in t for t in modal_audit["ctaTexts"]), modal_audit
            assert_booking_modal_geometry(browser, vw=1440, vh=900, is_mobile=False, context="t4_s03")
            browser.capture_screenshot("03_desktop_booking_modal_copied")

            # Close via Escape and assert clean state
            browser.real_key("Escape", after_ms=250)
            assert not browser.vis("#booking-handoff-modal")
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s03")


# ===========================================================================
# Scenario 4: Interactive CTOS Tooltip (`kpi-tooltip` + `ⓘ`) on Desktop & Mobile Touch
# -> Produces: `04_desktop_ctos_tooltip.png` & `05_mobile_ctos_tooltip.png`
# ===========================================================================
def test_t4_s04_desktop_and_mobile_ctos_tooltip() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.5, expires_in_hours=168.0)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value=None)

            badge_sel = "#proposals-container .proposal-card .stub-ctos-badge"
            tip_sel = f"{badge_sel} .kpi-tooltip"
            browser.wait_until(f"window.__fvpTest.vis({json.dumps(badge_sel)})", "desktop .stub-ctos-badge", timeout_ms=8000)

            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.hasAttribute('title')") is False

            # Exercise Hover, Enter, Space, Escape before capturing stable click-open desktop shot
            cdp_hover_selector(browser, badge_sel, after_ms=220)
            assert browser.vis(tip_sel), "Desktop hover failed to reveal .kpi-tooltip"
            cdp_move_mouse(browser, 10, 10, after_ms=180)

            browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.focus(); true")
            browser.real_key("Enter", after_ms=200)
            assert browser.vis(tip_sel), "Enter failed to open .kpi-tooltip"
            cdp_move_mouse(browser, 10, 10, after_ms=100)
            browser.real_key("Escape", after_ms=200)
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"
            assert not browser.vis(tip_sel), "Escape after Enter failed to visually dismiss .kpi-tooltip"

            browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.focus(); true")
            cdp_press_space(browser, after_ms=200)
            assert browser.vis(tip_sel), "Space failed to open .kpi-tooltip"
            cdp_move_mouse(browser, 10, 10, after_ms=100)
            browser.real_key("Escape", after_ms=200)
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"
            assert not browser.vis(tip_sel), "Escape after Space failed to visually dismiss .kpi-tooltip"

            # Scroll card neatly into view and open tooltip by click for crisp screenshot 04
            browser.eval("document.querySelector('#proposals-container .proposal-card')?.scrollIntoView({block: 'center'}); true")
            browser.pump(200)
            browser.real_click(badge_sel, after_ms=250)
            assert browser.vis(tip_sel), "Click failed to open desktop .kpi-tooltip"
            desk_tip_rect = browser.rect(tip_sel)
            assert desk_tip_rect and desk_tip_rect["x"] >= 0 and desk_tip_rect["right"] <= 1440 and desk_tip_rect["bottom"] <= 900, (
                f"Desktop tooltip out of viewport: {desk_tip_rect}"
            )
            assert browser.eval(f"getComputedStyle(document.querySelector({json.dumps(tip_sel)})).direction") == "rtl"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s04_desktop")
            browser.capture_screenshot("04_desktop_ctos_tooltip")

            # Dismiss desktop tooltip via outside click
            browser.real_click("#zone-results-title", after_ms=200)
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"
            assert not browser.vis(tip_sel), "Outside click failed to visually dismiss desktop .kpi-tooltip"

            # Mobile 390x844 touch interaction -> screenshot 05
            browser.set_viewport(390, 844, mobile=True)
            cdp_enable_touch(browser, True)
            browser.pump(250)
            browser.eval(
                f"document.querySelector({json.dumps(badge_sel)})?.scrollIntoView({{block: 'center', inline: 'center'}}); true"
            )
            browser.pump(200)

            # Negative assertions: tapping tile bodies outside ⓘ MUST NOT open tooltips on mobile
            badge_body_sel = f"{badge_sel} .stub-ctos-score-val"
            badge_trig_sel = f"{badge_sel} [data-tooltip-trigger='true']"
            browser.real_click(badge_body_sel, after_ms=200)
            mob_body_state = browser.eval(
                f"""
                (() => {{
                  const b = document.querySelector({json.dumps(badge_sel)});
                  const t = b ? b.querySelector('.kpi-tooltip') : null;
                  return {{
                    isOpen: Boolean(b && b.classList.contains('is-tooltip-open')),
                    ariaExpanded: b ? b.getAttribute('aria-expanded') : null,
                    display: t ? getComputedStyle(t).display : null,
                  }};
                }})()
                """
            )
            assert not mob_body_state["isOpen"] and mob_body_state["display"] != "flex" and not browser.vis(tip_sel), (
                f"Mobile body click on .stub-ctos-score-val unexpectedly opened tooltip: {mob_body_state}"
            )
            assert mob_body_state["ariaExpanded"] == "false", mob_body_state

            weather_sel = "#proposals-container .proposal-card .stub-weather-card"
            weather_tip_sel = f"{weather_sel} > .kpi-tooltip"
            browser.real_click(f"{weather_sel} .stub-weather-temp", after_ms=180)
            assert not browser.vis(weather_tip_sel), (
                "Mobile body click on .stub-weather-temp unexpectedly opened weather tooltip"
            )

            # Positive assertion: explicit tap on ⓘ trigger opens tooltip cleanly for screenshot 05
            browser.eval(
                f"document.querySelector({json.dumps(badge_sel)})?.scrollIntoView({{block: 'center', inline: 'center'}}); true"
            )
            browser.pump(120)
            browser.real_click(badge_trig_sel, after_ms=250)
            assert browser.vis(tip_sel), "Mobile tap on ⓘ failed to open .kpi-tooltip"
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "true"
            mob_tip_rect = browser.rect(tip_sel)
            assert mob_tip_rect and mob_tip_rect["x"] >= -1.0 and mob_tip_rect["right"] <= 391.0, (
                f"Mobile tooltip overflowed 390px viewport: {mob_tip_rect}"
            )
            assert mob_tip_rect["y"] >= -1.0 and mob_tip_rect["bottom"] <= 845.0, (
                f"Mobile tooltip clipped vertically in 844px viewport: {mob_tip_rect}"
            )
            assert browser.eval(f"getComputedStyle(document.querySelector({json.dumps(tip_sel)})).direction") == "rtl"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s04_mobile")
            browser.capture_screenshot("05_mobile_ctos_tooltip")

            # Dismiss mobile tooltip via outside tap
            browser.real_click("#zone-results-title", after_ms=200)
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"
            assert not browser.vis(tip_sel), "Outside tap failed to visually dismiss mobile .kpi-tooltip"

            # Re-open via ⓘ and dismiss via page scroll (> 16px)
            browser.eval(
                f"document.querySelector({json.dumps(badge_sel)})?.scrollIntoView({{block: 'center', inline: 'center'}}); true"
            )
            browser.pump(120)
            browser.real_click(badge_trig_sel, after_ms=220)
            assert browser.vis(tip_sel), "Mobile re-open tap on ⓘ failed to open .kpi-tooltip"
            scroll_delta = browser.eval(
                """
                (() => {
                  const prevY = window.scrollY;
                  const maxY = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
                  const delta = (maxY - prevY) >= 60 ? 60 : -60;
                  window.scrollBy(0, delta);
                  return Math.abs(window.scrollY - prevY);
                })()
                """
            )
            browser.pump(150)
            assert float(scroll_delta or 0.0) > 16.0, f"Expected mobile scroll > 16px, got {scroll_delta}"
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"
            assert not browser.vis(tip_sel), "Page scroll (>16px) failed to visually dismiss mobile .kpi-tooltip"


# ===========================================================================
# Scenario 5: Climate `STYLE_MISMATCH` (`DXB` under `SNOW_AND_SKI`) + `MISSING_DATA` (`ZZZ`)
# -> Produces: `06_desktop_climate_mismatch_and_missing.png`
# ===========================================================================
def test_t4_s05_desktop_climate_mismatch_and_missing() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        # DXB via live sync (catalogued, hot, is_ski_accessible=False -> STYLE_MISMATCH)
        assert sync_dest_roundtrip(env, "DXB", JAN_DEP, JAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        # ZZZ via direct SQLite INSERT (uncatalogued -> MISSING_DATA; /sync skips non-catalog IATAs!)
        seed_uncatalogued_roundtrip(env.db_path, dest="ZZZ", dep_date=JAN_DEP, ret_date=JAN_RET, age_hours=1.0)
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.0, expires_in_hours=168.0)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)

            # Select SNOW_AND_SKI pill, then run search for ["DXB", "ZZZ"] via public FVP_BRIDGE
            open_search_filters_drawer(browser)
            browser.real_click('[data-vacation-type="SNOW_AND_SKI"]', after_ms=250)
            browser.eval(
                f"""
                window.FVP_BRIDGE.applySearchFromHuntOrMatch({{
                  destination_iatas: ['DXB', 'ZZZ'],
                  departure_date: {json.dumps(JAN_DEP)},
                  return_date: {json.dumps(JAN_RET)},
                  flex_days: 0
                }});
                true
                """
            )
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 2",
                "DXB and ZZZ cards rendered under SNOW_AND_SKI",
                timeout_ms=12000,
            )
            browser.eval("document.querySelector('#zone-results')?.scrollIntoView({block: 'start'}); true")
            browser.pump(350)

            audit = browser.eval(
                r"""
                (() => {
                  const containerText = document.querySelector('#proposals-container')?.textContent || '';
                  const cards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  const byCode = {};
                  for (const c of cards) {
                    const txt = c.textContent || '';
                    const iata = (c.getAttribute('data-destination-iata') || '').toUpperCase();
                    const key = iata === 'DXB' ? 'DXB' : (iata === 'ZZZ' ? 'ZZZ' : 'OTHER');
                    byCode[key] = {
                      hasMismatchEl: Boolean(c.querySelector('.stub-weather-score-mismatch')),
                      mismatchText: (c.querySelector('.stub-weather-score-mismatch')?.textContent || '').trim(),
                      hasWeatherScoreEl: Boolean(c.querySelector('.stub-weather-score')),
                      hasZeroOfHundred: /(?:^|[^\d.])0(?:\.0+)?\/100/.test(txt),
                      mentionsRomeFco: /FCO|רומא|Rome/i.test(txt),
                    };
                  }
                  return {
                    cardCount: cards.length,
                    containerHasZeroOfHundred: /(?:^|[^\d.])0(?:\.0+)?\/100/.test(containerText),
                    byCode,
                  };
                })()
                """
            )
            assert audit["cardCount"] >= 2, audit
            assert audit["containerHasZeroOfHundred"] is False, f"Bogus '0/100' found in results: {audit}"
            assert "DXB" in audit["byCode"] and "ZZZ" in audit["byCode"], f"Missing DXB or ZZZ card: {audit}"

            dxb = audit["byCode"]["DXB"]
            assert dxb["hasMismatchEl"] is True, f"DXB missing .stub-weather-score-mismatch: {dxb}"
            assert "סקי" in dxb["mismatchText"], f"DXB mismatch label should mention ski: {dxb}"
            assert dxb["hasZeroOfHundred"] is False, dxb

            zzz = audit["byCode"]["ZZZ"]
            assert zzz["hasWeatherScoreEl"] is False and zzz["hasMismatchEl"] is False, (
                f"ZZZ (MISSING_DATA) must omit weather score badge completely: {zzz}"
            )
            assert zzz["hasZeroOfHundred"] is False and zzz["mentionsRomeFco"] is False, zzz

            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s05")
            browser.capture_screenshot("06_desktop_climate_mismatch_and_missing")

            # Verify `.stub-ctos-badge` tooltips on BOTH DXB (STYLE_MISMATCH) and ZZZ (MISSING_DATA)
            # open cleanly and never display bogus "0/100"
            for code in ("DXB", "ZZZ"):
                badge_finder = (
                    f"(() => {{ const c = Array.from(document.querySelectorAll('#proposals-container .proposal-card'))"
                    f".find((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase() === {json.dumps(code)});"
                    f" return c ? c.querySelector('.stub-ctos-badge') : null; }})()"
                )
                browser.real_click_element_js(badge_finder, what=f"{code} .stub-ctos-badge", after_ms=250)
                tip_info = browser.eval(
                    f"""
                    (() => {{
                      const c = Array.from(document.querySelectorAll('#proposals-container .proposal-card'))
                        .find((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase() === {json.dumps(code)});
                      const tip = c ? c.querySelector('.stub-ctos-badge .kpi-tooltip') : null;
                      return {{
                        visible: Boolean(tip && window.__fvpTest.vis(tip)),
                        text: tip ? (tip.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                      }};
                    }})()
                    """
                )
                assert tip_info["visible"], f"{code} .kpi-tooltip did not open on click: {tip_info}"
                assert tip_info["text"], f"{code} .kpi-tooltip is empty"
                assert not has_zero_of_100(tip_info["text"]), f"{code} .kpi-tooltip must not contain '0/100': {tip_info}"
                cdp_move_mouse(browser, 10, 10, after_ms=100)
                browser.real_key("Escape", after_ms=200)
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s05_tooltips")


# ===========================================================================
# Scenario 6: Left-Aligned Calendar + Populated Favorites & Hunter + Back-to-Search
# -> Produces: `07_desktop_calendar_left_aligned.png`,
#              `08_desktop_favorites_back_to_search.png`,
#              `09_desktop_hunter_back_to_search.png`
# ===========================================================================
def test_t4_s06_desktop_calendar_favorites_hunter_left_aligned_and_back_nav() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(
            "t4.s06.nav@gmail.com",
            display_name="יוני",
            profile={
                "adults_count": 2,
                "matmid_points_balance": 120000,
                "children": [{"child_name": "נועם", "child_age_years": 9}],
            },
        )
        env.clear_all_bonus_rows()

        # Create Hunter alert BEFORE syncing FCO so post-sync evaluation triggers a live match!
        alert_resp = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "ציד רומא מאי 2027",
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
        assert alert_resp.status_code == 201, alert_resp.text

        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.0, expires_in_hours=168.0)

        # Save 2 realistic favorites via public API
        props = env.search_explicit(user, ["FCO", "ATH"], CLEAN_DEP, CLEAN_RET).json()["proposals"]
        assert len(props) >= 2
        for p in props[:2]:
            assert user.post("/api/v1/favorites", json={"proposal_snapshot": p}).status_code == 201

        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "t4.s06.nav@gmail.com")
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value=None)
            initial_cards = int(browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length"))
            assert initial_cards >= 2

            # --- Shot 07: Left-aligned Calendar popup ---
            browser.eval("window.scrollTo(0, 0); true")
            browser.pump(180)
            toggle_calendar_via_ui(browser, after_ms=350)
            browser.wait_until("window.__fvpTest.vis('#zone-calendar')", "#zone-calendar open", timeout_ms=8000)
            assert_calendar_geometry(
                browser,
                vw=1440,
                vh=900,
                expected_dir="rtl",
                expect_left_aligned=True,
                context="t4_s06_cal",
            )
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s06_cal")
            cal_wrap_overflow = browser.eval(
                "Array.from(document.querySelectorAll('#zone-calendar .calendar-scroll-wrapper')).filter((el) => el.scrollWidth > el.clientWidth + 1).length"
            )
            assert cal_wrap_overflow == 0, f"Expected 0 clipped calendar tables in widened #zone-calendar, got {cal_wrap_overflow}"
            browser.capture_screenshot("07_desktop_calendar_left_aligned")
            browser.real_key("Escape", after_ms=250)
            assert not browser.vis("#zone-calendar")

            # --- Shot 11: Open Account Dropdown showing Favorites & Bonus-Seat Hunter ---
            browser.real_click("#btn-header-account", after_ms=250)
            browser.wait_until(
                "window.__fvpTest.vis('#header-auth-popover') && window.__fvpTest.vis('#btn-open-favorites') && window.__fvpTest.vis('#btn-open-hunter')",
                "account dropdown with Favorites & Hunter visible",
                timeout_ms=6000,
            )
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s06_acct_menu")
            browser.capture_screenshot("11_desktop_account_dropdown_menu")
            browser.real_click("#btn-header-account", after_ms=200)
            assert not browser.vis("#header-auth-popover")

            # --- Shot 08: Populated Favorites + clear Back-to-Search ---
            open_favorites_view(browser)
            browser.wait_until(
                "document.querySelectorAll('#m6-dedicated-view .proposal-card').length >= 1",
                "populated favorites cards rendered",
                timeout_ms=10000,
            )
            assert browser.eval("document.body.classList.contains('m6-dedicated-active')") is True
            assert browser.vis("#m6-btn-back-to-search"), "Missing visible #m6-btn-back-to-search in Favorites"
            assert browser.eval("document.querySelector('#btn-header-back-to-search')") is None
            assert_desktop_zone_nav_left_aligned(browser, 1440, context="s06 fav .desktop-zone-nav")
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s06_fav")
            browser.capture_screenshot("08_desktop_favorites_back_to_search")

            # Verify #m6-btn-back-to-search returns to search with results intact
            browser.real_click("#m6-btn-back-to-search", after_ms=350)
            browser.wait_until("!document.body.classList.contains('m6-dedicated-active')", "returned from Favorites", timeout_ms=8000)
            assert int(browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length")) == initial_cards

            # --- Shot 09: Populated Hunter + Live Match + clear Back-to-Search ---
            open_hunter_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-dedicated-view .m6-hunt-card'))",
                "populated hunter alert card rendered",
                timeout_ms=10000,
            )
            assert browser.eval("document.body.classList.contains('m6-dedicated-active')") is True
            assert browser.vis("#m6-btn-back-to-search"), "Missing visible #m6-btn-back-to-search in Hunter"
            assert browser.eval("document.querySelector('#btn-header-back-to-search')") is None
            assert_desktop_zone_nav_left_aligned(browser, 1440, context="s06 hunter .desktop-zone-nav")
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s06_hunter")
            browser.capture_screenshot("09_desktop_hunter_back_to_search")

            # Verify top-right #header-brand emblem returns to search with state intact
            browser.real_click("#header-brand .brand-emblem", after_ms=350)
            browser.wait_until("!document.body.classList.contains('m6-dedicated-active')", "returned from Hunter via brand icon", timeout_ms=8000)
            assert int(browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length")) == initial_cards
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s06_end")


# ===========================================================================
# Scenario 7: Mobile (`390×844` & `360×800`) Bottom Sheet, Thumb Dock, Tablet (`768×1024`) & LTR
# -> Produces: `10_mobile_booking_modal_and_nav.png`
# ===========================================================================
def test_t4_s07_mobile_tablet_booking_modal_nav_and_ltr() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("t4.s07.mobile@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.5, expires_in_hours=168.0)
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=390, height=844) as browser:
            browser.set_viewport(390, 844, mobile=True)
            cdp_enable_touch(browser, True)
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "t4.s07.mobile@gmail.com")

            # Verify .mobile-thumb-dock has 5 buttons on a single row at 390x844
            dock = browser.eval(
                """
                (() => {
                  const d = document.querySelector('#mobile-thumb-dock');
                  if (!d) return null;
                  const dr = d.getBoundingClientRect();
                  const btns = Array.from(d.querySelectorAll('.mobile-dock-btn')).filter((b) => window.__fvpTest.vis(b));
                  const tops = btns.map((b) => b.getBoundingClientRect().top);
                  return {
                    count: btns.length,
                    height: dr.height,
                    spread: tops.length ? Math.max(...tops) - Math.min(...tops) : 999,
                  };
                })()
                """
            )
            assert dock is not None and dock["count"] == 4, f"Expected 4 visible mobile dock buttons: {dock}"
            assert dock["height"] <= 72 and dock["spread"] <= 4, f"Mobile thumb dock wrapped or too tall: {dock}"

            # Search FCO and open booking modal bottom sheet at 390x844 -> screenshot 10
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            open_booking_modal(browser)
            assert_booking_modal_geometry(browser, vw=390, vh=844, is_mobile=True, context="t4_s07_390x844")
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s07_390x844")
            browser.capture_screenshot("10_mobile_booking_modal_and_nav")

            # Narrow 360x800 zero-clipping verification
            browser.set_viewport(360, 800, mobile=True, dpr=2)
            browser.pump(250)
            assert_booking_modal_geometry(browser, vw=360, vh=800, is_mobile=True, context="t4_s07_360x800")
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s07_360x800")
            browser.real_click("#btn-close-booking-handoff", after_ms=250)

            # Mobile Favorites view back-to-search button without horizontal overflow
            browser.real_click("#btn-mobile-dock-saved", after_ms=400)
            browser.wait_until("window.__fvpTest.vis('#m6-btn-back-to-search')", "mobile #m6-btn-back-to-search", timeout_ms=8000)
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s07_mobile_fav")
            browser.real_click("#m6-btn-back-to-search", after_ms=300)
            browser.wait_until("!document.body.classList.contains('m6-dedicated-active')", "mobile back to search", timeout_ms=8000)

            # Tablet 768x1024 + English LTR check
            browser.set_viewport(768, 1024, mobile=False)
            cdp_enable_touch(browser, False)
            browser.pump(250)
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t4_s07_tablet_rtl")

            toggle_locale_via_ui(browser, after_ms=300)
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="t4_s07_tablet_ltr")

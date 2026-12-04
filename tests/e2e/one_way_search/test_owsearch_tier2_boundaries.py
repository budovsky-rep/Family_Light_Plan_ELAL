"""Tier 2 Boundary, Mode-Transition, Persistence & 360x640 Geometry E2E Tests for Stage 4 (Feature 3B).

Pure `pytest` functions only (ZERO `unittest.TestCase`).
"""

from __future__ import annotations

from datetime import date, timedelta

from backend.app.storage_cache.seed_data import DESTINATION_CATALOG
from tests.e2e.one_way_bonus.helpers import (
    M7TestEnv,
    OneWayCDPSession,
    OneWayDesktopCDPSession,
    clear_env_bonus_rows,
    open_hunter_view,
    settle_and_assert_clean_ow,
    sync_one_way_leg,
    wait_spa_boot,
)
from tests.e2e.prod_improvements.helpers import toggle_locale_via_ui
from tests.test_elal_tuesday_deal import FIXTURE_24_11_2026_TEXT


def _wait_tuesday_active(browser: OneWayCDPSession) -> None:
    browser.wait_until(
        """
        (() => {
          const el = document.getElementById('tuesday-deal-strip');
          return Boolean(el && !el.hidden && el.getBoundingClientRect().height >= 40);
        })()
        """,
        "active Tuesday deal strip visible",
        timeout_ms=10000,
    )


def test_t2_ow_window_boundaries_truncation_note_and_zero_results_radar() -> None:
    """Boundaries: single day, exact 31-day valid vs 32-day rejected, >36 ANYWHERE truncation note + honest top-N button, zero-result OW empty state + prefilled radar card."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        clear_env_bonus_rows(env)

        # Seed 40 distinct destinations on 2027-04-12 OUTBOUND -> triggers 36-cap truncation note!
        dests_40 = [d for d in sorted(DESTINATION_CATALOG.keys()) if len(d) == 3][:40]
        rows_40 = [
            {
                "origin_iata": "TLV",
                "destination_iata": d_code,
                "direction": "OUTBOUND",
                "flight_date": "2027-04-12",
                "flight_number": f"LY{200 + idx}",
                "operating_carrier": "LY",
                "departure_time_local": "08:00",
                "arrival_time_local": "11:30",
                "economy_seats": "2+",
                "premium_seats": 0,
                "business_seats": 0,
                "source_url": "https://www.elal.com/rbddataclients/#live",
            }
            for idx, d_code in enumerate(dests_40)
        ]
        r_sync = guest.post(
            "/api/v1/elal-bonus/sync",
            json={
                "origin": "TLV",
                "destinations": dests_40,
                "start_date": "2027-04-01",
                "end_date": "2027-05-10",
                "force_refresh": True,
                "rbd_payload": rows_40,
            },
        )
        assert r_sync.status_code == 200, r_sync.text

        # HTTP boundary check: 31 inclusive days valid, 32 rejected
        r31 = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "OUTBOUND_ONLY",
                "destination_iatas": ["ANYWHERE"],
                "specific_departure_date": "2027-04-01",
                "specific_return_date": "2027-05-01",
            },
        )
        assert r31.status_code == 200 and r31.json()["count"] == 36 and r31.json()["total_proposals_before_cap"] == 40
        r32 = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "OUTBOUND_ONLY",
                "destination_iatas": ["ANYWHERE"],
                "specific_departure_date": "2027-04-01",
                "specific_return_date": "2027-05-02",
            },
        )
        assert r32.status_code == 422

        # Browser check: ANYWHERE OW truncation note + honest top-36 button (NO "כל"/"all") + zero-results OW empty state + radar card
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900)
            wait_spa_boot(browser)

            browser.real_click("#tab-mode-oneway", after_ms=250)
            browser.eval(
                """
                (() => {
                  const dep = document.getElementById('input-dep-date');
                  const ret = document.getElementById('input-ret-date');
                  dep.value = '2027-04-12';
                  ret.value = '2027-04-12';
                  dep.dispatchEvent(new Event('input', { bubbles: true }));
                  ret.dispatchEvent(new Event('input', { bubbles: true }));
                })()
                """
            )
            browser.real_click("#btn-run-search", after_ms=500)
            browser.wait_until(
                "Boolean(document.querySelector('.results-truncation-note')) && Boolean(document.querySelector('[data-toggle-all-proposals]'))",
                "truncation note and top-36 expand button rendered",
                timeout_ms=12000,
            )
            trunc_he = browser.eval(
                """
                (() => ({
                  note: (document.querySelector('.results-truncation-note')?.innerText || '').trim(),
                  btn: (document.querySelector('[data-toggle-all-proposals]')?.innerText || '').trim(),
                  owHeader: (document.querySelector('.results-oneway-header')?.innerText || '').trim(),
                  dividers: document.querySelectorAll('.results-group-divider').length,
                  scoreHeaders: document.querySelectorAll('.stub-score-header').length,
                }))()
                """
            )
            assert "36" in trunc_he["note"] and "40" in trunc_he["note"], trunc_he
            assert "36" in trunc_he["btn"] and "המובילות" in trunc_he["btn"] and "את כל" not in trunc_he["btn"], trunc_he
            assert "נקודות" not in trunc_he["owHeader"], f"v3 violation: points mentioned in OW header: {trunc_he}"
            assert trunc_he["dividers"] == 0, trunc_he
            assert trunc_he["scoreHeaders"] == 0, trunc_he

            # Toggle to EN and verify EN truncation note + top-36 button + v3 subtitle without "points"
            toggle_locale_via_ui(browser)
            trunc_en = browser.eval(
                """
                (() => ({
                  note: (document.querySelector('.results-truncation-note')?.innerText || '').trim(),
                  btn: (document.querySelector('[data-toggle-all-proposals]')?.innerText || '').trim(),
                  owHeader: (document.querySelector('.results-oneway-header')?.innerText || '').trim(),
                }))()
                """
            )
            assert "Showing 36 of 40 results" in trunc_en["note"], trunc_en
            assert "Show the top 36 proposals" in trunc_en["btn"] and "Show all" not in trunc_en["btn"], trunc_en
            assert "points" not in trunc_en["owHeader"].lower(), trunc_en
            toggle_locale_via_ui(browser)

            # Switch to INBOUND_ONLY on same date (0 inbound rows seeded) -> OW empty state + radar card with single date (no d–d)
            browser.real_click("#btn-ow-dir-inbound", after_ms=200)
            browser.real_click("#btn-run-search", after_ms=500)
            browser.wait_until(
                "Boolean(document.querySelector('.awaiting-flights-headline')) && Boolean(document.querySelector('#m6-zero-bonus-radar-card'))",
                "OW empty state and zero-bonus radar card rendered",
                timeout_ms=10000,
            )
            empty_info = browser.eval(
                """
                (() => ({
                  headline: (document.querySelector('.awaiting-flights-headline')?.innerText || '').trim(),
                  sub: (document.querySelector('.awaiting-flights-sub')?.innerText || '').trim(),
                  radarText: (document.querySelector('#m6-zero-bonus-radar-card')?.innerText || '').trim(),
                  sugDir: window.FVP_BRIDGE.getState().zeroBonusAlertSuggestion?.match_direction || null,
                }))()
                """
            )
            assert empty_info["headline"] == "אין מושבי בונוס בחלון הזה", empty_info
            assert "בחזרה לישראל" in empty_info["sub"], empty_info
            assert empty_info["sugDir"] == "INBOUND_ONLY", empty_info
            assert "12/04–12/04" not in empty_info["radarText"], f"Single-day radar should not duplicate date: {empty_info}"

            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_ow_boundaries")


def test_t2_ow_mode_transitions_reload_oauth_and_hunter_match_view_search() -> None:
    """Mode transitions reset OW cleanly; browser.reload() & OAuth preserve OW; hunter one-way match 'הצג בחיפוש' opens OW on exact match date."""
    with M7TestEnv() as env:
        user, _sess = env.make_user_client(email="ow.t2@gmail.com", display_name="OW Tester")
        clear_env_bonus_rows(env)
        sync_one_way_leg(env, "FCO", "2027-04-12", "OUTBOUND", flight_number="LY385", economy_seats="2+", client=user)
        sync_one_way_leg(env, "FCO", "2027-04-15", "INBOUND", flight_number="LY386", economy_seats="2+", client=user)

        # Create an INBOUND_ONLY alert that matches 2027-04-15 FCO
        r_al = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-04-14",
                "window_end_date": "2027-04-18",
                "required_seats": 2,
                "match_direction": "INBOUND_ONLY",
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert r_al.status_code in (200, 201), r_al.text

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900)
            wait_spa_boot(browser)

            # Default boot MUST leave sessionStorage & localStorage empty
            boot_storage = browser.eval("({ ls: localStorage.length, ss: sessionStorage.length })")
            assert boot_storage == {"ls": 0, "ss": 0}, f"Default boot leaked storage: {boot_storage}"

            # Enter ONE_WAY_SEARCH, select INBOUND_ONLY, set 2027-04-14..2027-04-18
            browser.real_click("#tab-mode-oneway", after_ms=250)
            browser.real_click("#btn-ow-dir-inbound", after_ms=200)
            browser.eval(
                """
                (() => {
                  const dep = document.getElementById('input-dep-date');
                  const ret = document.getElementById('input-ret-date');
                  dep.value = '2027-04-14';
                  ret.value = '2027-04-18';
                  dep.dispatchEvent(new Event('input', { bubbles: true }));
                  ret.dispatchEvent(new Event('input', { bubbles: true }));
                })()
                """
            )
            browser.pump(150)

            # 1. Page reload preserves ONE_WAY_SEARCH + INBOUND_ONLY + exact dates
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            after_reload = browser.eval(
                """
                (() => ({
                  uiMode: window.FVP_BRIDGE.getUiDateMode(),
                  dir: window.FVP_BRIDGE.getState().searchDirection,
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  tabActive: document.getElementById('tab-mode-oneway')?.classList.contains('active'),
                  inActive: document.getElementById('btn-ow-dir-inbound')?.classList.contains('active'),
                }))()
                """
            )
            assert after_reload == {
                "uiMode": "ONE_WAY_SEARCH",
                "dir": "INBOUND_ONLY",
                "dep": "2027-04-14",
                "ret": "2027-04-18",
                "tabActive": True,
                "inActive": True,
            }, after_reload

            # 2. Switching back to SPECIFIC_DATES removes fvp_oneway_ui_state_v1 from sessionStorage and resets to ROUND_TRIP
            browser.real_click("#tab-mode-specific", after_ms=250)
            after_leave = browser.eval(
                """
                (() => ({
                  uiMode: window.FVP_BRIDGE.getUiDateMode(),
                  dir: window.FVP_BRIDGE.getState().searchDirection,
                  ssHasKey: sessionStorage.getItem('fvp_oneway_ui_state_v1') !== null,
                }))()
                """
            )
            assert after_leave == {"uiMode": "SPECIFIC_DATES", "dir": "ROUND_TRIP", "ssHasKey": False}, after_leave

            # 3. Presearch preset resets from OW to ROUND_TRIP
            browser.real_click("#tab-mode-oneway", after_ms=200)
            assert browser.eval("window.FVP_BRIDGE.getState().searchDirection") == "INBOUND_ONLY"
            has_preset = browser.eval("Boolean(document.querySelector('[data-presearch-preset]'))")
            if has_preset:
                browser.real_click("[data-presearch-preset]", after_ms=400)
                assert browser.eval("window.FVP_BRIDGE.getState().searchDirection") == "ROUND_TRIP"

            # 3b. Tuesday deal prefill resets OW to ROUND_TRIP
            browser.real_click("#tab-mode-oneway", after_ms=200)
            assert browser.eval("window.FVP_BRIDGE.getState().searchDirection") == "INBOUND_ONLY"
            td_res = browser.eval(
                "window.FVP_BRIDGE.applyTuesdayDealToSearchForm({ destinationIata: 'ATH', periodStart: '2027-04-12', periodEnd: '2027-04-16' })"
            )
            assert td_res and td_res.get("applied") is True, td_res
            browser.pump(250)
            assert browser.eval("window.FVP_BRIDGE.getState().searchDirection") == "ROUND_TRIP"

            # 3c. Guest OAuth pending intent snapshot/restore preserves ONE_WAY_SEARCH + direction + single-day date
            browser.real_click("#tab-mode-oneway", after_ms=200)
            browser.real_click("#btn-ow-dir-inbound", after_ms=150)
            browser.eval(
                """
                (() => {
                  const dep = document.getElementById('input-dep-date');
                  const ret = document.getElementById('input-ret-date');
                  dep.value = '2027-04-15';
                  ret.value = '2027-04-15';
                  dep.dispatchEvent(new Event('input', { bubbles: true }));
                  ret.dispatchEvent(new Event('input', { bubbles: true }));
                  const criteria = window.FVP_BRIDGE.getCurrentSearchCriteria();
                  const envObj = {
                    version: 2,
                    created_at_ms: Date.now(),
                    ttl_ms: 900000,
                    profile_draft: { adults_count: 2, matmid_points_balance: 0, children: [] },
                    search_state: {
                      dateSelectionMode: criteria.dateSelectionMode,
                      uiDateMode: criteria.uiDateMode,
                      searchDirection: criteria.searchDirection,
                      depDate: criteria.departureDate,
                      retDate: criteria.returnDate,
                      destinations: criteria.destinationIatas,
                      selectedCabins: criteria.preferredCabins,
                    },
                    pending_action: { type: 'RESUME_SEARCH_ONLY' },
                  };
                  sessionStorage.setItem('fvp_pending_oauth_intent_v2', JSON.stringify(envObj));
                  sessionStorage.removeItem('fvp_oneway_ui_state_v1');
                })()
                """
            )
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/?resume_intent=1")
            wait_spa_boot(browser)
            browser.wait_until(
                "window.FVP_BRIDGE.getUiDateMode() === 'ONE_WAY_SEARCH'",
                "OAuth resume_intent restored ONE_WAY_SEARCH mode",
                timeout_ms=10000,
            )
            oauth_restored = browser.eval(
                """
                (() => ({
                  uiMode: window.FVP_BRIDGE.getUiDateMode(),
                  dir: window.FVP_BRIDGE.getState().searchDirection,
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                }))()
                """
            )
            assert oauth_restored == {
                "uiMode": "ONE_WAY_SEARCH",
                "dir": "INBOUND_ONLY",
                "dep": "2027-04-15",
                "ret": "2027-04-15",
            }, oauth_restored

            # 4. Hunter match "הצג בחיפוש" -> opens ONE_WAY_SEARCH INBOUND_ONLY on exact match date 2027-04-15 (NO invented -5d/+5d!)
            browser.real_click("#tab-mode-specific", after_ms=200)
            open_hunter_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-match-view-search'))",
                "hunter match view-search button visible",
                timeout_ms=10000,
            )
            browser.real_click(".m6-match-view-search", after_ms=600)
            browser.wait_until(
                "window.FVP_BRIDGE.getUiDateMode() === 'ONE_WAY_SEARCH' && document.querySelectorAll('.proposal-card').length >= 1",
                "hunter OW match opened ONE_WAY_SEARCH with results",
                timeout_ms=10000,
            )
            from_match = browser.eval(
                """
                (() => ({
                  uiMode: window.FVP_BRIDGE.getUiDateMode(),
                  dir: window.FVP_BRIDGE.getState().searchDirection,
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  lastDir: window.FVP_BRIDGE.getState().lastSearchQuery?.search_direction,
                }))()
                """
            )
            assert from_match == {
                "uiMode": "ONE_WAY_SEARCH",
                "dir": "INBOUND_ONLY",
                "dep": "2027-04-15",
                "ret": "2027-04-15",
                "lastDir": "INBOUND_ONLY",
            }, from_match

            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_ow_transitions")


def test_t2_ow_mobile_360x640_single_row_tabs_and_cta_above_dock_he_and_en() -> None:
    """Live Chrome 360x640 (HE RTL & EN LTR, active Tuesday strip): all 3 tabs on 1 row, zero horizontal overflow, #btn-run-search strictly above #mobile-thumb-dock across ALL 3 tabs."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        # Seed active Tuesday deal for 2026-11-24
        r_td = guest.post(
            "/api/v1/elal-tuesday-deal/sync",
            json={
                "raw_text": FIXTURE_24_11_2026_TEXT,
                "ingestion_method": "browser_extension",
            },
        )
        assert r_td.status_code == 200, f"Tuesday seed failed: {r_td.status_code} {r_td.text}"

        base_url, _ = env.start_live_server()
        with OneWayCDPSession(width=360, height=640) as browser:
            browser.reset_for_test(base_url, width=360, height=640, mobile=True, dpr=2)
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            wait_spa_boot(browser)
            _wait_tuesday_active(browser)

            for locale in ("he", "en"):
                if locale == "en":
                    toggle_locale_via_ui(browser)
                    browser.pump(250)

                for tab_id in ("tab-mode-specific", "tab-mode-holiday", "tab-mode-oneway"):
                    browser.real_click(f"#{tab_id}", after_ms=260)
                    geom = browser.eval(
                        """
                        (() => {
                          const tabs = Array.from(document.querySelectorAll('.mode-tab-btn')).map((b) => {
                            const r = b.getBoundingClientRect();
                            return { id: b.id, top: r.top, bottom: r.bottom, height: r.height, width: r.width };
                          });
                          const btn = document.getElementById('btn-run-search')?.getBoundingClientRect();
                          const dock = document.getElementById('mobile-thumb-dock')?.getBoundingClientRect();
                          const tue = document.getElementById('tuesday-deal-strip')?.getBoundingClientRect();
                          const owDirs = Array.from(document.querySelectorAll('#controls-one-way-direction .ow-dir-btn')).map((b) => {
                            const r = b.getBoundingClientRect();
                            return { id: b.id, top: r.top, height: r.height, width: r.width };
                          });
                          return {
                            tabs,
                            owDirs,
                            tueH: tue ? tue.height : 0,
                            btnBottom: btn ? btn.bottom : 9999,
                            btnH: btn ? btn.height : 0,
                            dockTop: dock ? dock.top : 0,
                            clearance: (dock && btn) ? (dock.top - btn.bottom) : -999,
                            scrollWidth: document.documentElement.scrollWidth,
                            clientWidth: document.documentElement.clientWidth,
                          };
                        })()
                        """
                    )
                    tops = [t["top"] for t in geom["tabs"]]
                    heights = [t["height"] for t in geom["tabs"]]
                    assert max(tops) - min(tops) <= 2.0, f"{locale}/{tab_id} tabs wrapped to >1 row: {geom}"
                    assert max(heights) <= 42.0, f"{locale}/{tab_id} tab height inflated: {geom}"
                    assert geom["scrollWidth"] <= geom["clientWidth"], f"{locale}/{tab_id} horizontal overflow: {geom}"
                    assert geom["tueH"] >= 40, f"{locale}/{tab_id} Tuesday strip missing: {geom}"
                    assert geom["btnH"] >= 44, f"{locale}/{tab_id} CTA too short: {geom}"
                    assert geom["btnBottom"] <= geom["dockTop"], (
                        f"{locale}/{tab_id} #btn-run-search overlaps #mobile-thumb-dock at 360x640! geom={geom}"
                    )

            settle_and_assert_clean_ow(browser, expected_dir="ltr", expected_lang="en", context="t2_ow_360x640")


def test_t2_desktop_sidebar_three_mode_tabs_never_overflow() -> None:
    """At 2-column desktop widths (1180px, 1440px), the 412-416px sidebar must fit all 3 tabs cleanly without overflow."""
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        for width, height in ((1180, 800), (1440, 900)):
            with OneWayDesktopCDPSession(width=width, height=height) as browser:
                browser.navigate(f"{base_url}/")
                wait_spa_boot(browser)
                for locale in ("he", "en"):
                    if locale == "en":
                        toggle_locale_via_ui(browser)
                        browser.pump(250)
                    tabs = browser.eval(
                        """
                        (() => Array.from(document.querySelectorAll('.mode-tab-btn')).map((b) => {
                          const r = b.getBoundingClientRect();
                          return {
                            id: b.id,
                            top: r.top,
                            height: r.height,
                            clientWidth: b.clientWidth,
                            scrollWidth: b.scrollWidth,
                          };
                        }))()
                        """
                    )
                    assert len(tabs) == 3, tabs
                    tops = [t["top"] for t in tabs]
                    assert max(tops) - min(tops) <= 2.0, f"{width}px/{locale} tabs wrapped: {tabs}"
                    for t in tabs:
                        assert t["scrollWidth"] <= t["clientWidth"] + 1, (
                            f"{width}px/{locale} tab {t['id']} overflows its pill: {t}"
                        )


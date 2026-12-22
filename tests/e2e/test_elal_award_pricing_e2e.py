"""Browser E2E & Visual Acceptance Tests for Official EL AL Award Pricing,
Option B Guest Separation, Guest-to-Gmail FLY CARD Conversion + Undo,
Authenticated Balance Filtering & Sort, Booking Handoff Modal, and Admin Quarterly Expiry Alerts.

Pure `pytest` functions ONLY (zero `unittest.TestCase` classes) so `tests/e2e/run_e2e.py`
continues discovering the exact legacy tests undisturbed.
Uses isolated temporary SQLite databases via `M7TestEnv` and headless Chrome CDP via
`ChromeCDPSession`, with ZERO live network traffic to `elal.com`.
"""

from __future__ import annotations

from datetime import date, timedelta
import json
from typing import Any
from zoneinfo import ZoneInfo

from backend.app.pricing import AWARD_CHART_SYNC_PAGE_URL
from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_RET,
    ChromeCDPSession,
    M7TestEnv,
    toggle_locale_via_ui,
)
from tests.test_elal_award_chart_pricing import _build_club_air_rates_payload

ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")


def _assert_clean_layout(browser: ChromeCDPSession, label: str) -> None:
    metrics = browser.eval(
        """
        (() => ({
          innerWidth: window.innerWidth,
          clientWidth: document.documentElement.clientWidth,
          scrollWidth: document.documentElement.scrollWidth,
          bodyScrollWidth: document.body ? document.body.scrollWidth : 0
        }))()
        """
    )
    assert metrics["scrollWidth"] <= metrics["clientWidth"], (
        f"Horizontal overflow on {label}: scrollWidth={metrics['scrollWidth']} > clientWidth={metrics['clientWidth']}"
    )
    assert browser.js_errors() == [], f"JS errors on {label}: {browser.js_errors()}"


def _wait_spa_ready(browser: ChromeCDPSession) -> None:
    browser.wait_until(
        "Boolean(window.__fvpTest && document.getElementById('btn-run-search'))",
        "SPA booted and search button ready",
        timeout_ms=15000,
    )
    browser.pump(250)


def _run_specific_search(
    browser: ChromeCDPSession,
    *,
    dests: list[str],
    dep_date: str = CLEAN_DEP,
    ret_date: str = CLEAN_RET,
    wait_cards: bool = True,
) -> None:
    # Ensure mobile search tab is active if mobile layout
    browser.eval(
        """
        (() => {
          const searchTab = document.getElementById('btn-mobile-dock-search');
          if (searchTab && window.__fvpTest.vis(searchTab)) {
            searchTab.click();
          }
          const tabSpec = document.getElementById('tab-mode-specific');
          if (tabSpec) tabSpec.click();
          const exactBtn = document.querySelector('[data-date-window-mode="EXACT_DATES"]');
          if (exactBtn) exactBtn.click();
        })()
        """
    )
    browser.pump(150)
    browser.eval(
        f"""
        (() => {{
          const depEl = document.getElementById('input-dep-date');
          const retEl = document.getElementById('input-ret-date');
          const flexEl = document.getElementById('input-flex-days');
          if (depEl) {{
            depEl.value = {json.dumps(dep_date)};
            depEl.dispatchEvent(new Event('change', {{ bubbles: true }}));
          }}
          if (retEl) {{
            retEl.value = {json.dumps(ret_date)};
            retEl.dispatchEvent(new Event('change', {{ bubbles: true }}));
          }}
          if (flexEl) {{
            flexEl.value = '0';
            flexEl.dispatchEvent(new Event('change', {{ bubbles: true }}));
          }}
          const sel = document.getElementById('select-destination');
          if (sel) {{
            const wanted = new Set({json.dumps(dests)});
            Array.from(sel.options).forEach((o) => {{
              o.selected = wanted.has(o.value);
            }});
            sel.dispatchEvent(new Event('change', {{ bubbles: true }}));
          }}
        }})()
        """
    )
    browser.pump(150)
    browser.real_click("#btn-run-search", after_ms=450)
    if wait_cards:
        browser.wait_until(
            "document.querySelectorAll('.proposal-card').length >= 1",
            f"Proposal cards rendered for {dests}",
            timeout_ms=15000,
        )
    else:
        browser.wait_until(
            "(() => { const btn = document.getElementById('btn-run-search'); return Boolean(btn && !btn.disabled); })()",
            f"Search settled for {dests}",
            timeout_ms=15000,
        )
    browser.pump(300)


# ---------------------------------------------------------------------------
# 1. Guest Desktop (1440x900) & Mobile (390x844), HE (RTL) & EN (LTR)
# ---------------------------------------------------------------------------
def test_guest_desktop_and_mobile_rtl_ltr_card_pricing_nudge_and_profile_lock() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        viewports = [
            ("desktop", 1440, 900, False, 1),
            ("mobile", 390, 844, True, 2),
        ]
        for vp_name, width, height, is_mobile, dpr in viewports:
            with ChromeCDPSession(width=width, height=height) as browser:
                if is_mobile:
                    browser.set_viewport(width, height, mobile=True, dpr=dpr)
                browser.navigate(f"{base_url}/")
                _wait_spa_ready(browser)
                _run_specific_search(browser, dests=["ROM"])

                for expected_lang, expected_dir, expected_cta_tok in (
                    ("he", "rtl", "למחזיקי FLY CARD"),
                    ("en", "ltr", "FLY CARD holders"),
                ):
                    if browser.eval("document.documentElement.lang") != expected_lang:
                        toggle_locale_via_ui(browser, after_ms=350)
                        browser.wait_until(
                            f"document.documentElement.lang === {json.dumps(expected_lang)}",
                            f"Locale switched to {expected_lang}",
                            timeout_ms=8000,
                        )
                        browser.pump(250)

                    assert browser.eval("document.documentElement.getAttribute('dir')") == expected_dir
                    _assert_clean_layout(browser, f"guest-{vp_name}-{expected_lang}-results")

                    card_info = browser.eval(
                        """
                        (() => {
                          const cell = document.querySelector('.proposal-card [data-kpi="bonus-points"]');
                          const nudge = cell ? cell.querySelector('[data-guest-flycard-cta="true"]') : null;
                          return {
                            hasCell: Boolean(cell),
                            cellVis: Boolean(cell && window.__fvpTest.vis(cell)),
                            tier: cell ? cell.getAttribute('data-points-tier') : null,
                            activePts: cell ? cell.getAttribute('data-active-points') : null,
                            cellText: cell ? cell.textContent.replace(/\\s+/g, ' ').trim() : '',
                            hasNudge: Boolean(nudge),
                            nudgeVis: Boolean(nudge && window.__fvpTest.vis(nudge)),
                            nudgePts: nudge ? nudge.getAttribute('data-flycard-points') : null,
                            nudgeText: nudge ? nudge.textContent.replace(/\\s+/g, ' ').trim() : ''
                          };
                        })()
                        """
                    )
                    assert card_info["hasCell"] is True and card_info["cellVis"] is True, card_info
                    assert card_info["tier"] == "MATMID", card_info
                    assert card_info["activePts"] == "48000", card_info
                    assert "48,000" in card_info["cellText"], card_info
                    assert card_info["hasNudge"] is True and card_info["nudgeVis"] is True, card_info
                    assert card_info["nudgePts"] == "38400", card_info
                    assert "38,400" in card_info["nudgeText"], card_info
                    assert expected_cta_tok in card_info["nudgeText"], card_info
                    assert "-20%" not in card_info["cellText"], card_info
                    assert browser.eval("window.__fvpTest.vis('#guest-personalize-banner')") is True

                    # Open #zone-profile -> Option B guest lock visible, #prof-matmid-points hidden
                    if is_mobile:
                        browser.real_click("#btn-mobile-dock-search", after_ms=250)
                        browser.wait_until(
                            "window.__fvpTest.vis('#btn-open-profile-sheet')",
                            "#btn-open-profile-sheet visible on mobile search tab",
                            timeout_ms=8000,
                        )
                    browser.real_click("#btn-open-profile-sheet", after_ms=300)
                    browser.wait_until(
                        "window.__fvpTest.vis('#zone-profile')",
                        "#zone-profile opened",
                        timeout_ms=8000,
                    )
                    prof_info = browser.eval(
                        """
                        (() => ({
                          lockVis: window.__fvpTest.vis('#profile-matmid-guest-lock'),
                          unlockBtnVis: window.__fvpTest.vis('#btn-profile-gmail-unlock'),
                          matmidInputVis: window.__fvpTest.vis('#prof-matmid-points'),
                          flycardToggleVis: window.__fvpTest.vis('#profile-flycard-toggle')
                        }))()
                        """
                    )
                    assert prof_info["lockVis"] is True, prof_info
                    assert prof_info["unlockBtnVis"] is True, prof_info
                    assert prof_info["matmidInputVis"] is False, prof_info
                    assert prof_info["flycardToggleVis"] is False, prof_info
                    _assert_clean_layout(browser, f"guest-{vp_name}-{expected_lang}-profile")

                    browser.real_click("#btn-close-profile-sheet", after_ms=250)
                    browser.wait_until(
                        "!window.__fvpTest.vis('#zone-profile')",
                        "#zone-profile closed",
                        timeout_ms=8000,
                    )
                    if is_mobile:
                        browser.real_click("#btn-mobile-dock-results", after_ms=250)
                        browser.wait_until(
                            "window.__fvpTest.vis('.proposal-card')",
                            "Proposal card visible on mobile results tab",
                            timeout_ms=8000,
                        )


# ---------------------------------------------------------------------------
# 2. Guest FLY CARD Nudge -> OAuth Conversion -> Auto-Enable -> 1-Click Undo
# ---------------------------------------------------------------------------
def test_guest_flycard_nudge_oauth_conversion_and_one_click_undo() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            _wait_spa_ready(browser)
            _run_specific_search(browser, dests=["ROM"])

            # Verify card initially shows Matmid 48,000 + brass nudge 38,400
            assert browser.eval("document.querySelector('[data-kpi=\"bonus-points\"]')?.getAttribute('data-active-points')") == "48000"

            # Click guest FLY CARD nudge CTA -> persists activate_flycard: true in sessionStorage and navigates to /api/v1/auth/google/login
            browser.real_click('[data-guest-flycard-cta="true"]', after_ms=500)
            browser.wait_until(
                "Boolean(window.sessionStorage.getItem('fvp_pending_oauth_draft'))",
                "fvp_pending_oauth_draft saved to sessionStorage",
                timeout_ms=10000,
            )
            raw_draft = browser.eval("window.sessionStorage.getItem('fvp_pending_oauth_draft')")
            draft = json.loads(raw_draft)
            assert draft["activate_flycard"] is True
            assert draft["source"] == "card_flycard_cta"
            assert isinstance(draft.get("last_search_snapshot"), dict)

            # Complete local test OAuth login and return to `/` on same origin (preserving sessionStorage)
            user, _ = env.make_user_client("flycard.oauth.convert@gmail.com")
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")

            # Returning user automatically gets FLY CARD (-20%) persisted, cards updated to 38,400, and Undo banner visible
            browser.wait_until(
                "window.__fvpTest.vis('#flycard-undo-banner') && "
                "document.querySelector('[data-kpi=\"bonus-points\"]')?.getAttribute('data-active-points') === '38400'",
                "Authenticated return activated FLY CARD (38,400) and displayed #flycard-undo-banner",
                timeout_ms=15000,
            )
            browser.pump(250)

            after_conv = browser.eval(
                """
                (() => {
                  const cell = document.querySelector('[data-kpi="bonus-points"]');
                  return {
                    tier: cell ? cell.getAttribute('data-points-tier') : null,
                    activePts: cell ? cell.getAttribute('data-active-points') : null,
                    cellText: cell ? cell.textContent.replace(/\\s+/g, ' ').trim() : '',
                    hasStruck: Boolean(cell && cell.querySelector('.points-regular-struck')),
                    bannerText: (document.getElementById('flycard-undo-banner')?.textContent || '').trim(),
                    guestBannerVis: window.__fvpTest.vis('#guest-personalize-banner'),
                    hasUndoBtn: window.__fvpTest.vis('#btn-undo-flycard-activation'),
                    draftConsumed: window.sessionStorage.getItem('fvp_pending_oauth_draft') === null
                  };
                })()
                """
            )
            assert after_conv["tier"] == "FLYCARD", after_conv
            assert after_conv["activePts"] == "38400", after_conv
            assert "FLY CARD" in after_conv["bannerText"], after_conv
            assert "-20%" not in after_conv["bannerText"], after_conv
            assert "-20%" not in after_conv["cellText"], after_conv
            assert "חוסך" not in after_conv["cellText"], after_conv
            assert "Saves" not in after_conv["cellText"], after_conv
            assert after_conv["hasStruck"] is False, after_conv
            assert after_conv["guestBannerVis"] is False, after_conv
            assert after_conv["hasUndoBtn"] is True, after_conv
            assert after_conv["draftConsumed"] is True, after_conv

            # Confirm persisted in SQLite
            prof_after = user.get("/api/v1/profile").json()
            assert prof_after["has_flycard"] is True
            assert prof_after["flycard_tier"] == "FLY_CARD"
            _assert_clean_layout(browser, "oauth-flycard-converted")

            # Click 1-click Undo -> reverts to regular Matmid (48,000), hides banner, persists to SQLite, and shows NO FLY CARD prompt on regular authed card
            browser.real_click("#btn-undo-flycard-activation", after_ms=500)
            browser.wait_until(
                "!window.__fvpTest.vis('#flycard-undo-banner') && "
                "document.querySelector('[data-kpi=\"bonus-points\"]')?.getAttribute('data-active-points') === '48000'",
                "Undo reverted card back to 48,000 Matmid and hid banner",
                timeout_ms=15000,
            )
            reg_cell_text = browser.eval(
                "(document.querySelector('[data-kpi=\"bonus-points\"]')?.textContent || '').trim()"
            )
            assert "FLY CARD" not in reg_cell_text, f"Authed regular Matmid card should not nag about FLY CARD: {reg_cell_text}"
            prof_reverted = user.get("/api/v1/profile").json()
            assert prof_reverted["has_flycard"] is False
            assert prof_reverted["flycard_tier"] == "NONE"
            _assert_clean_layout(browser, "oauth-flycard-undone")


# ---------------------------------------------------------------------------
# 3. Authenticated Balance Filter, Smart Empty/Filtered State & Sort Toggle
# ---------------------------------------------------------------------------
def test_authenticated_balance_filtering_smart_empty_state_and_sort_toggle() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("auth.balance.sort@gmail.com")
        env.clear_all_bonus_rows()
        # ATH Summer: 25,500 Matmid / 20,400 FLY CARD
        # FCO Summer: 48,000 Matmid / 38,400 FLY CARD
        # CDG Summer: 60,000 Matmid / 48,000 FLY CARD
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        assert env.sync_roundtrip("CDG", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_ready(browser)

            # Open #zone-profile: authenticated user sees #profile-flycard-toggle & #prof-matmid-points (guest lock hidden)
            browser.real_click("#btn-open-profile-sheet", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#prof-matmid-points')", "#prof-matmid-points visible", timeout_ms=8000)
            assert browser.eval("window.__fvpTest.vis('#profile-matmid-guest-lock')") is False
            assert browser.eval("window.__fvpTest.vis('#profile-flycard-toggle')") is True

            # Set balance = 40,000 (keeps ATH 25,500; filters FCO 48,000 [FC unlockable 38,400] & CDG 60,000)
            browser.eval(
                """
                (() => {
                  const inp = document.getElementById('prof-matmid-points');
                  inp.value = '40000';
                  inp.dispatchEvent(new Event('input', { bubbles: true }));
                  inp.dispatchEvent(new Event('change', { bubbles: true }));
                })()
                """
            )
            browser.pump(150)
            browser.real_click("#btn-apply-profile-sheet", after_ms=400)
            browser.wait_until("!window.__fvpTest.vis('#zone-profile')", "#zone-profile closed after save", timeout_ms=8000)

            # Search ATH + ROM (FCO) + PAR (CDG) -> shows points-budget banner with flycard_unlockable_count and #btn-show-over-budget
            _run_specific_search(browser, dests=["ATH", "ROM", "PAR"], wait_cards=True)
            browser.wait_until(
                "window.__fvpTest.vis('#points-budget-banner') && window.__fvpTest.vis('#btn-show-over-budget')",
                "Smart points-budget banner rendered with show-over-budget button",
                timeout_ms=10000,
            )
            banner_info = browser.eval(
                """
                (() => ({
                  bannerText: (document.getElementById('points-budget-banner')?.textContent || '').trim(),
                  hasEnableFc: window.__fvpTest.vis('#btn-enable-flycard-from-empty'),
                  showOverBtnText: (document.getElementById('btn-show-over-budget')?.textContent || '').trim(),
                  cardsPts: Array.from(document.querySelectorAll('.proposal-card [data-kpi="bonus-points"]'))
                    .map((el) => Number(el.getAttribute('data-active-points')))
                }))()
                """
            )
            assert banner_info["cardsPts"] == [25500], banner_info
            assert banner_info["hasEnableFc"] is True, banner_info
            assert "הצג גם מעל היתרה" in banner_info["showOverBtnText"], banner_info
            assert "FLY CARD" in banner_info["bannerText"], banner_info

            # Click "הצג גם מעל היתרה" -> restores all 3 cards (ATH, FCO, CDG)
            browser.real_click("#btn-show-over-budget", after_ms=500)
            browser.wait_until(
                "document.querySelectorAll('.proposal-card [data-kpi=\"bonus-points\"]').length === 3",
                "All 3 priced cards visible after show-over-budget",
                timeout_ms=12000,
            )

            # Click sort toggle `🪙 הכי מעט נקודות` -> reorders ascending [25500, 48000, 60000]
            browser.wait_until("window.__fvpTest.vis('#results-sort-bar')", "#results-sort-bar visible", timeout_ms=8000)
            browser.real_click('#results-sort-bar [data-sort-by="POINTS_LOW_TO_HIGH"]', after_ms=500)
            browser.wait_until(
                "document.querySelector('#results-sort-bar [data-sort-by=\"POINTS_LOW_TO_HIGH\"]')?.getAttribute('aria-checked') === 'true'",
                "Sort toggled to POINTS_LOW_TO_HIGH",
                timeout_ms=8000,
            )
            browser.pump(350)
            sorted_pts = browser.eval(
                "Array.from(document.querySelectorAll('.proposal-card [data-kpi=\"bonus-points\"]')).map((el) => Number(el.getAttribute('data-active-points')))"
            )
            assert sorted_pts == [25500, 48000, 60000], f"Expected ascending points, got {sorted_pts}"

            # Toggle FLY CARD ON inside #zone-profile -> resets ignorePointsBudget, FCO (38,400 <= 40,000) now unlocks!
            browser.real_click("#btn-open-profile-sheet", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#profile-flycard-toggle')", "Profile toggle visible", timeout_ms=8000)
            browser.real_click('#profile-flycard-toggle [data-flycard-choice="true"]', after_ms=200)
            browser.real_click("#btn-apply-profile-sheet", after_ms=500)
            browser.wait_until(
                "(() => { const pts = Array.from(document.querySelectorAll('.proposal-card [data-kpi=\"bonus-points\"]')).map((e) => Number(e.getAttribute('data-active-points'))); return pts.length === 2 && pts[0] === 20400 && pts[1] === 38400; })()",
                "FLY CARD enabled unlocked ATH (20,400) & FCO (38,400) within 40,000 balance",
                timeout_ms=15000,
            )
            _assert_clean_layout(browser, "auth-balance-flycard-sort")


# ---------------------------------------------------------------------------
# 4. Booking Handoff Modal Official Pricing & Exact 3 Steps Invariant
# ---------------------------------------------------------------------------
def test_booking_handoff_modal_official_pricing_preserves_3_steps() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            _wait_spa_ready(browser)
            _run_specific_search(browser, dests=["ROM"])

            browser.real_click(".proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#booking-handoff-modal')",
                "Booking handoff modal opened",
                timeout_ms=8000,
            )
            modal_info = browser.eval(
                """
                (() => {
                  const modal = document.getElementById('booking-handoff-modal');
                  const strip = modal ? modal.querySelector('.handoff-cheatsheet .handoff-award-pricing-strip') : null;
                  const steps = modal ? modal.querySelectorAll('ol.handoff-steps > li.handoff-step') : [];
                  return {
                    hasStrip: Boolean(strip),
                    stripVis: Boolean(strip && window.__fvpTest.vis(strip)),
                    stripText: strip ? strip.textContent.replace(/\\s+/g, ' ').trim() : '',
                    stepCount: steps.length
                  };
                })()
                """
            )
            assert modal_info["hasStrip"] is True and modal_info["stripVis"] is True, modal_info
            assert "48,000" in modal_info["stripText"], modal_info
            assert "24,000" in modal_info["stripText"], modal_info
            assert "38,400" in modal_info["stripText"], modal_info
            assert modal_info["stepCount"] == 3, f"Expected exact 3 handoff steps, got {modal_info['stepCount']}"
            _assert_clean_layout(browser, "booking-handoff-modal")


# ---------------------------------------------------------------------------
# 5. Admin Quarterly Expiry Status (EXPIRED, WARNING, OK) & Non-Admin/Guest Isolation
# ---------------------------------------------------------------------------
def test_admin_quarterly_expiry_banner_states_and_non_admin_guest_isolation() -> None:
    with M7TestEnv(admin_email="admin.chart.e2e@gmail.com", smtp_test_mode=True) as env:
        guest = env.make_guest_client()
        regular_user, _ = env.make_user_client("nonadmin.chart.e2e@gmail.com")
        admin_user, _ = env.make_admin_client()
        base_url, _ = env.start_live_server()

        # Israel local today
        from datetime import datetime, timezone

        today_il = datetime.now(timezone.utc).astimezone(ISRAEL_TZ).date()

        # Sync snapshots in strictly increasing sale_end_day order so each sync becomes the active latest snapshot:
        # 1) EXPIRED (sale_end_day = today - 2d)
        # 2) WARNING (sale_end_day = today + 2d)
        # 3) OK      (sale_end_day = today + 60d)
        states_plan = [
            ("EXPIRED", today_il - timedelta(days=90), today_il - timedelta(days=2)),
            ("WARNING", today_il - timedelta(days=88), today_il + timedelta(days=2)),
            ("OK", today_il - timedelta(days=10), today_il + timedelta(days=60)),
        ]

        with ChromeCDPSession(width=1440, height=900) as browser:
            # First verify guest & non-admin see ZERO admin panel DOM
            browser.navigate(f"{base_url}/")
            _wait_spa_ready(browser)
            assert browser.eval("document.getElementById('admin-bonus-sync-panel') === null") is True
            assert browser.eval("document.getElementById('admin-award-chart-status') === null") is True

            browser.inject_session_cookie(base_url, regular_user)
            browser.navigate(f"{base_url}/")
            _wait_spa_ready(browser)
            assert browser.eval("document.getElementById('admin-bonus-sync-panel') === null") is True
            assert browser.eval("document.getElementById('admin-award-chart-status') === null") is True

            # Now log in as admin and verify EXPIRED, WARNING, and OK states
            browser.inject_session_cookie(base_url, admin_user)
            for expected_level, start_d, end_d in states_plan:
                payload = _build_club_air_rates_payload(
                    sale_start_day=f"{start_d.isoformat()}T00:00:00",
                    sale_end_day=f"{end_d.isoformat()}T00:00:00",
                )
                r_sync = admin_user.post("/api/v1/elal-award-chart/sync", json={"clubAirRates": payload})
                assert r_sync.status_code == 200, r_sync.text

                browser.navigate(f"{base_url}/")
                browser.wait_until(
                    f"(() => {{ const el = document.getElementById('admin-award-chart-status'); "
                    f"return Boolean(el && el.getAttribute('data-award-chart-level') === {json.dumps(expected_level)}); }})()",
                    f"Admin #admin-award-chart-status rendered with level {expected_level}",
                    timeout_ms=15000,
                )
                browser.eval("const p = document.getElementById('admin-bonus-sync-panel'); if (p) p.open = true;")
                browser.pump(200)

                admin_dom = browser.eval(
                    """
                    (() => {
                      const el = document.getElementById('admin-award-chart-status');
                      const link = el ? el.querySelector('a.admin-award-chart-link') : null;
                      return {
                        vis: Boolean(el && window.__fvpTest.vis(el)),
                        level: el ? el.getAttribute('data-award-chart-level') : null,
                        text: el ? el.textContent.replace(/\\s+/g, ' ').trim() : '',
                        href: link ? link.getAttribute('href') : null
                      };
                    })()
                    """
                )
                assert admin_dom["vis"] is True, admin_dom
                assert admin_dom["level"] == expected_level, admin_dom
                assert admin_dom["href"] == AWARD_CHART_SYNC_PAGE_URL, admin_dom
                assert end_d.strftime("%d.%m.%Y") in admin_dom["text"], admin_dom
                _assert_clean_layout(browser, f"admin-chart-{expected_level.lower()}")


# ---------------------------------------------------------------------------
# 6. Regression: Unsaved FLY CARD Toggle Never Mislabels Cached MATMID Cards
# ---------------------------------------------------------------------------
def test_regression_unsaved_flycard_toggle_never_mislabels_cached_matmid_cards() -> None:
    """Clicking FLY CARD in #zone-profile without saving, then closing & toggling HE<->EN,
    must NEVER mislabel already-rendered MATMID (48,000) cards with a `✓ FLY CARD` badge
    or `חוסך 9,600` / `Saves 9,600 pts` strip.
    """
    with M7TestEnv() as env:
        user, _ = env.make_user_client("unsaved.toggle@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_ready(browser)
            _run_specific_search(browser, dests=["ROM"])

            # Verify initial cached card is MATMID 48,000
            assert browser.eval("document.querySelector('[data-kpi=\"bonus-points\"]')?.getAttribute('data-points-tier')") == "MATMID"
            assert browser.eval("document.querySelector('[data-kpi=\"bonus-points\"]')?.getAttribute('data-active-points')") == "48000"

            # Open #zone-profile, click FLY CARD (-20%) WITHOUT saving, then close via #btn-close-profile-sheet
            browser.real_click("#btn-open-profile-sheet", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#profile-flycard-toggle')", "Profile toggle visible", timeout_ms=8000)
            browser.real_click('#profile-flycard-toggle [data-flycard-choice="true"]', after_ms=200)
            browser.real_click("#btn-close-profile-sheet", after_ms=300)
            browser.wait_until("!window.__fvpTest.vis('#zone-profile')", "#zone-profile closed", timeout_ms=8000)

            # Toggle locale HE -> EN -> HE to trigger client-side re-render of cached proposals
            for target_lang in ("en", "he"):
                toggle_locale_via_ui(browser, after_ms=350)
                browser.wait_until(
                    f"document.documentElement.lang === {json.dumps(target_lang)}",
                    f"Locale toggled to {target_lang}",
                    timeout_ms=8000,
                )
                browser.pump(250)
                card_snap = browser.eval(
                    """
                    (() => {
                      const cell = document.querySelector('.proposal-card [data-kpi="bonus-points"]');
                      return {
                        tier: cell ? cell.getAttribute('data-points-tier') : null,
                        activePts: cell ? cell.getAttribute('data-active-points') : null,
                        text: cell ? cell.textContent.replace(/\\s+/g, ' ').trim() : '',
                        hasStatusStrip: Boolean(cell && cell.querySelector('.points-flycard-status-strip'))
                      };
                    })()
                    """
                )
                assert card_snap["tier"] == "MATMID", f"[{target_lang}] {card_snap}"
                assert card_snap["activePts"] == "48000", f"[{target_lang}] {card_snap}"
                assert "48,000" in card_snap["text"], f"[{target_lang}] {card_snap}"
                assert "✓ FLY CARD" not in card_snap["text"], f"[{target_lang}] {card_snap}"
                assert "חוסך 9,600" not in card_snap["text"], f"[{target_lang}] {card_snap}"
                assert "Saves 9,600" not in card_snap["text"], f"[{target_lang}] {card_snap}"
                assert card_snap["hasStatusStrip"] is False, f"[{target_lang}] {card_snap}"
                _assert_clean_layout(browser, f"unsaved-flycard-toggle-{target_lang}")


# ---------------------------------------------------------------------------
# 7. Regression: Persisted FLY CARD User OAuth Return Preserves Profile & Hides Undo Banner
# ---------------------------------------------------------------------------
def test_regression_persisted_flycard_user_oauth_return_preserves_profile_and_hides_undo_banner() -> None:
    """A returning persisted user who ALREADY has `has_flycard=True`, custom travelers,
    and saved `matmid_points_balance` signs out, clicks the guest card's FLY CARD nudge,
    and signs back in -> saved profile is preserved 100% and NO no-op `#flycard-undo-banner` appears.
    """
    with M7TestEnv() as env:
        user, _ = env.make_user_client("persisted.flycard@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200

        # Persist custom household profile with has_flycard=True & balance=95,000
        r_put = user.put(
            "/api/v1/profile",
            json={
                "adults_count": 3,
                "has_flycard": True,
                "flycard_tier": "FLY_CARD",
                "matmid_points_balance": 95000,
                "children": [
                    {"child_age_years": 8, "framework_type": "ELEMENTARY_1_3"},
                ],
            },
        )
        assert r_put.status_code == 200, r_put.text
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            # Start signed in, then sign out cleanly via UI to become a guest
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_ready(browser)
            browser.real_click("#btn-header-account", after_ms=250)
            browser.wait_until("window.__fvpTest.vis('#btn-signout')", "#btn-signout visible", timeout_ms=8000)
            browser.real_click("#btn-signout", after_ms=400)
            browser.wait_until(
                "(() => { const p = document.getElementById('auth-guest-panel'); return Boolean(p && !p.hasAttribute('hidden')); })()",
                "Signed out to guest state",
                timeout_ms=10000,
            )

            # As guest, search ROM -> click card's FLY CARD nudge CTA (saves activate_flycard: true + guest defaults)
            _run_specific_search(browser, dests=["ROM"])
            assert browser.eval("document.querySelector('[data-kpi=\"bonus-points\"]')?.getAttribute('data-active-points')") == "48000"
            browser.real_click('[data-guest-flycard-cta="true"]', after_ms=500)
            browser.wait_until(
                "Boolean(window.sessionStorage.getItem('fvp_pending_oauth_draft'))",
                "fvp_pending_oauth_draft persisted",
                timeout_ms=10000,
            )

            # Sign back in as the same persisted FLY CARD user via fresh session cookie & return to `/`
            user_returning, _ = env.make_user_client("persisted.flycard@gmail.com")
            browser.inject_session_cookie(base_url, user_returning)
            browser.navigate(f"{base_url}/")

            # Wait for restored ROM search to render at 38,400 FLYCARD
            browser.wait_until(
                "document.querySelector('[data-kpi=\"bonus-points\"]')?.getAttribute('data-active-points') === '38400'",
                "Returning persisted FLY CARD user sees 38,400 FLYCARD card",
                timeout_ms=15000,
            )
            browser.pump(300)

            ret_snap = browser.eval(
                """
                (() => ({
                  undoBannerVis: window.__fvpTest.vis('#flycard-undo-banner'),
                  draftConsumed: window.sessionStorage.getItem('fvp_pending_oauth_draft') === null,
                  tier: document.querySelector('[data-kpi="bonus-points"]')?.getAttribute('data-points-tier'),
                  activePts: document.querySelector('[data-kpi="bonus-points"]')?.getAttribute('data-active-points'),
                  hhSummary: (document.getElementById('household-summary-text')?.textContent || '').trim()
                }))()
                """
            )
            assert ret_snap["undoBannerVis"] is False, f"No-op undo banner must NOT appear: {ret_snap}"
            assert ret_snap["draftConsumed"] is True, ret_snap
            assert ret_snap["tier"] == "FLYCARD", ret_snap
            assert ret_snap["activePts"] == "38400", ret_snap
            assert "95,000" in ret_snap["hhSummary"], ret_snap

            # Verify persisted DB profile was NOT overwritten by guest defaults
            db_prof = user_returning.get("/api/v1/profile").json()
            assert db_prof["adults_count"] == 3
            assert len(db_prof["children"]) == 1
            assert db_prof["children"][0]["child_age_years"] == 8
            assert db_prof["matmid_points_balance"] == 95000
            assert db_prof["has_flycard"] is True
            _assert_clean_layout(browser, "persisted-flycard-oauth-return")


# ---------------------------------------------------------------------------
# 8. Authenticated Regular Matmid: Clickable Rate Chip & Handoff FLY CARD Link
# ---------------------------------------------------------------------------
def test_authenticated_regular_matmid_chip_and_handoff_profile_switch() -> None:
    """Authenticated users with `has_flycard=False` see a clear, clickable `מתמיד רגיל` /
    `Regular Matmid` chip (zero card clutter, no FLY CARD nag text) that opens `#zone-profile`
    focused on the FLY CARD toggle, and see the FLY CARD rate + profile switch button inside
    the Booking Handoff Modal right before navigating to EL AL.
    """
    with M7TestEnv() as env:
        user, _ = env.make_user_client("authed.regular.matmid@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_ready(browser)
            _run_specific_search(browser, dests=["ROM"])

            for expected_lang, expected_chip, expected_switch_lbl in (
                ("he", "מתמיד רגיל", "הפעל בפרופיל"),
                ("en", "Regular Matmid", "Enable in profile"),
            ):
                if browser.eval("document.documentElement.lang") != expected_lang:
                    toggle_locale_via_ui(browser, after_ms=350)
                    browser.wait_until(
                        f"document.documentElement.lang === {json.dumps(expected_lang)}",
                        f"Locale switched to {expected_lang}",
                        timeout_ms=8000,
                    )
                    browser.pump(250)

                card_snap = browser.eval(
                    """
                    (() => {
                      const cell = document.querySelector('.proposal-card [data-kpi="bonus-points"]');
                      const chip = cell ? cell.querySelector('button.points-chip-matmid[data-open-profile-flycard="true"]') : null;
                      return {
                        tier: cell ? cell.getAttribute('data-points-tier') : null,
                        activePts: cell ? cell.getAttribute('data-active-points') : null,
                        cellText: cell ? cell.textContent.replace(/\\s+/g, ' ').trim() : '',
                        hasChipBtn: Boolean(chip && window.__fvpTest.vis(chip)),
                        chipText: chip ? chip.textContent.trim() : '',
                        chipHeight: chip ? chip.getBoundingClientRect().height : 999
                      };
                    })()
                    """
                )
                assert card_snap["tier"] == "MATMID", card_snap
                assert card_snap["activePts"] == "48000", card_snap
                assert card_snap["hasChipBtn"] is True, card_snap
                assert card_snap["chipText"] == expected_chip, card_snap
                assert card_snap["chipHeight"] <= 26, f"Slim capsule expected (<=26px), got {card_snap['chipHeight']}"
                assert "FLY CARD" not in card_snap["cellText"], card_snap

                # Clicking the `מתמיד רגיל` / `Regular Matmid` chip opens #zone-profile focused on FLY CARD
                browser.real_click('button.points-chip-matmid[data-open-profile-flycard="true"]', after_ms=350)
                browser.wait_until(
                    "window.__fvpTest.vis('#zone-profile') && window.__fvpTest.vis('#profile-flycard-toggle')",
                    "Clicking regular Matmid chip opened profile sheet with FLY CARD toggle",
                    timeout_ms=8000,
                )
                browser.real_click("#btn-close-profile-sheet", after_ms=250)
                browser.wait_until("!window.__fvpTest.vis('#zone-profile')", "Profile sheet closed", timeout_ms=8000)

                # Open Booking Handoff Modal -> shows FLY CARD price + switch button, still exact 3 steps
                browser.real_click(".proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=350)
                browser.wait_until(
                    "window.__fvpTest.vis('#booking-handoff-modal')",
                    "Booking handoff modal opened for authenticated regular Matmid user",
                    timeout_ms=8000,
                )
                modal_snap = browser.eval(
                    """
                    (() => {
                      const modal = document.getElementById('booking-handoff-modal');
                      const strip = modal ? modal.querySelector('.handoff-cheatsheet .handoff-award-pricing-strip') : null;
                      const switchBtn = strip ? strip.querySelector('button.handoff-flycard-switch-btn[data-open-profile-flycard="true"]') : null;
                      const steps = modal ? modal.querySelectorAll('ol.handoff-steps > li.handoff-step') : [];
                      return {
                        stripText: strip ? strip.textContent.replace(/\\s+/g, ' ').trim() : '',
                        hasSwitchBtn: Boolean(switchBtn && window.__fvpTest.vis(switchBtn)),
                        switchBtnText: switchBtn ? switchBtn.textContent.trim() : '',
                        switchBtnHeight: switchBtn ? switchBtn.getBoundingClientRect().height : 999,
                        stepCount: steps.length
                      };
                    })()
                    """
                )
                assert "48,000" in modal_snap["stripText"], modal_snap
                assert "38,400" in modal_snap["stripText"], modal_snap
                assert modal_snap["hasSwitchBtn"] is True, modal_snap
                assert modal_snap["switchBtnText"] == expected_switch_lbl, modal_snap
                assert modal_snap["switchBtnHeight"] <= 26, f"Compact inline link expected (<=26px), got {modal_snap['switchBtnHeight']}"
                assert modal_snap["stepCount"] == 3, modal_snap
                _assert_clean_layout(browser, f"authed-regular-matmid-handoff-{expected_lang}")

                # Clicking `הפעל בפרופיל` closes handoff modal and opens #zone-profile
                browser.real_click('button.handoff-flycard-switch-btn[data-open-profile-flycard="true"]', after_ms=350)
                browser.wait_until(
                    "!window.__fvpTest.vis('#booking-handoff-modal') && window.__fvpTest.vis('#zone-profile')",
                    "Handoff FLY CARD switch closed modal and opened profile sheet",
                    timeout_ms=8000,
                )
                browser.real_click("#btn-close-profile-sheet", after_ms=250)
                browser.wait_until("!window.__fvpTest.vis('#zone-profile')", "Profile sheet closed", timeout_ms=8000)


# ---------------------------------------------------------------------------
# 9. Tuesday 50% Deal Direct Handoff -> EL AL Weekly Points Promo Page
# ---------------------------------------------------------------------------
def test_tuesday_deal_direct_handoff_routes_to_elal_promo_page() -> None:
    """When a flight participates in EL AL's active Tuesday 50% Deal, FLY CARD holders and guests
    route directly to EL AL's `weekly_points` promo page (single primary CTA, no Google Flights
    secondary button), while Regular Matmid authenticated users and non-deal flights keep Google Flights.
    """
    from unittest.mock import patch
    from datetime import datetime, timezone

    tuesday_dt = datetime(2026, 12, 22, 10, 0, 0, tzinfo=timezone.utc)  # Tuesday in Asia/Jerusalem
    deal_url = "https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points"

    with M7TestEnv() as env:
        fc_user, _ = env.make_user_client(
            "tue.handoff.fc@gmail.com",
            profile={"has_flycard": True, "adults_count": 2},
        )
        reg_user, _ = env.make_user_client(
            "tue.handoff.reg@gmail.com",
            profile={"has_flycard": False, "adults_count": 2},
        )
        env.clear_all_bonus_rows()
        # Seed MAD (in Tuesday deal) and FCO (NOT in Tuesday deal)
        assert env.sync_roundtrip("MAD", "2027-03-18", "2027-03-24", out_econ="2+", in_econ="2+", client=fc_user).status_code == 200
        assert env.sync_roundtrip("FCO", "2027-03-18", "2027-03-24", out_econ="2+", in_econ="2+", client=fc_user).status_code == 200
        fc_user.router.repository.set_elal_tuesday_deal_feature_enabled(True)
        fc_user.router.repository.upsert_elal_tuesday_deal(
            {
                "deal_date": "2026-12-22",
                "discount_pct": 50,
                "headline_he": "50% הנחה על הנקודות",
                "subtitle_he": "למחזיקי FLY CARD",
                "source_url": deal_url,
                "ingestion_method": "manual_api",
                "periods": [
                    {
                        "start_date": "2027-03-01",
                        "end_date": "2027-03-31",
                        "economy_destinations": [
                            {"search_code": "MAD", "airport_iatas": ["MAD"], "city_he": "מדריד", "city_en": "Madrid"}
                        ],
                        "premium_destinations": [],
                        "business_destinations": [],
                    }
                ],
            }
        )
        base_url, _ = env.start_live_server()

        with patch("backend.app.tuesday_deal_service.datetime") as mock_dt:
            mock_dt.now.return_value = tuesday_dt
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            mock_dt.strptime.side_effect = datetime.strptime

            with ChromeCDPSession(width=1440, height=900) as browser:
                # 1. Authenticated FLY CARD user on Tuesday Deal flight (MAD) -> direct to weekly_points
                browser.inject_session_cookie(base_url, fc_user)
                browser.navigate(f"{base_url}/?now=2026-12-22T10:00:00Z")
                _wait_spa_ready(browser)
                _run_specific_search(browser, dep_date="2027-03-18", ret_date="2027-03-24", dests=["MAD"])

                card_href = browser.eval(
                    "document.querySelector('.proposal-card a.btn-elal-book[data-elal-book-link=\"true\"]')?.getAttribute('href') || ''"
                )
                assert card_href == deal_url, f"Expected card href to point to Tuesday deal URL, got {card_href!r}"

                browser.real_click(".proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=350)
                browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "Tuesday handoff modal opened", timeout_ms=8000)
                tue_modal = browser.eval(
                    """
                    (() => {
                      const modal = document.getElementById('booking-handoff-modal');
                      const steps = modal ? modal.querySelectorAll('ol.handoff-steps > li.handoff-step') : [];
                      const step1 = steps[0] ? steps[0].textContent.replace(/\\s+/g, ' ').trim() : '';
                      const ctas = Array.from(modal ? modal.querySelectorAll('#booking-handoff-cta-group a[data-handoff-cta]') : []).map(a => ({
                        id: a.id,
                        cta: a.getAttribute('data-handoff-cta'),
                        href: a.getAttribute('href'),
                        text: a.textContent.replace(/\\s+/g, ' ').trim()
                      }));
                      return { stepCount: steps.length, step1, ctas };
                    })()
                    """
                )
                assert tue_modal["stepCount"] == 3, tue_modal
                assert "מבצע יום שלישי" in tue_modal["step1"], tue_modal
                assert len(tue_modal["ctas"]) == 1, f"Expected single clean primary CTA without Google Flights secondary, got {tue_modal['ctas']}"
                assert tue_modal["ctas"][0]["cta"] == "tuesday-deal-direct", tue_modal
                assert tue_modal["ctas"][0]["href"] == deal_url, tue_modal
                _assert_clean_layout(browser, "tuesday-deal-direct-handoff")
                browser.real_click("#btn-close-booking-handoff", after_ms=250)

                # 2. Same FLY CARD user on NON-Tuesday flight (FCO) -> still routes via Google Flights
                _run_specific_search(browser, dep_date="2027-03-18", ret_date="2027-03-24", dests=["ROM"])
                fco_href = browser.eval(
                    "document.querySelector('.proposal-card a.btn-elal-book[data-elal-book-link=\"true\"]')?.getAttribute('href') || ''"
                )
                assert "google.com/travel/flights" in fco_href, f"Non-deal flight must still use Google Flights, got {fco_href!r}"

                # 3. Authenticated Regular Matmid user (FLY CARD off) on MAD -> still routes via Google Flights
                browser.inject_session_cookie(base_url, reg_user)
                browser.navigate(f"{base_url}/?now=2026-12-22T10:00:00Z")
                _wait_spa_ready(browser)
                _run_specific_search(browser, dep_date="2027-03-18", ret_date="2027-03-24", dests=["MAD"])
                reg_href = browser.eval(
                    "document.querySelector('.proposal-card a.btn-elal-book[data-elal-book-link=\"true\"]')?.getAttribute('href') || ''"
                )
                assert "google.com/travel/flights" in reg_href, f"Regular Matmid user must stay on Google Flights, got {reg_href!r}"

            # 4. Guest user on MAD Tuesday Deal flight -> also routes directly to weekly_points
            with ChromeCDPSession(width=1440, height=900) as guest_browser:
                guest_browser.navigate(f"{base_url}/?now=2026-12-22T10:00:00Z")
                _wait_spa_ready(guest_browser)
                _run_specific_search(guest_browser, dep_date="2027-03-18", ret_date="2027-03-24", dests=["MAD"])
                guest_href = guest_browser.eval(
                    "document.querySelector('.proposal-card a.btn-elal-book[data-elal-book-link=\"true\"]')?.getAttribute('href') || ''"
                )
                assert guest_href == deal_url, f"Guest on Tuesday deal flight must route to weekly_points, got {guest_href!r}"


# ---------------------------------------------------------------------------
# 10. Tuesday Deal: One-Way Fallback & One-Way Tab NEVER Get -50% or weekly_points
# ---------------------------------------------------------------------------
def test_tuesday_one_way_fallback_and_one_way_tab_never_show_tuesday_badge_or_weekly_points() -> None:
    """On an active Tuesday 50% Deal day for a participating destination (MAD):
    1. A regular search returning a one-way fallback card (only OUTBOUND live inventory)
       shows regular/FLY CARD pricing WITHOUT `.points-chip-tuesday` (`-50% שלישי`) and
       its Booking Handoff modal does NOT direct to `weekly_points` (for both FLY CARD user & guest).
    2. Searching in the One-Way tab (`#tab-mode-oneway`) renders regular/FLY CARD cards
       WITHOUT `-50% שלישי` or `weekly_points`, and shows NO extra Tuesday notice banner (Decision 2).
    """
    from unittest.mock import patch
    from datetime import datetime, timezone

    tuesday_dt = datetime(2026, 12, 22, 10, 0, 0, tzinfo=timezone.utc)  # Tuesday in Asia/Jerusalem
    deal_url = "https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points"

    def _assert_one_way_card_and_handoff_not_tuesday(
        browser: ChromeCDPSession,
        *,
        expected_tier: str,
        expected_points: str,
        label: str,
    ) -> None:
        card_snap = browser.eval(
            """
            (() => {
              const card = document.querySelector('.proposal-card');
              const cell = card ? card.querySelector('[data-kpi="bonus-points"]') : null;
              const bookLink = card ? card.querySelector('a.btn-elal-book[data-elal-book-link="true"]') : null;
              return {
                hasCard: Boolean(card),
                hasTuesdayBadge: Boolean(card && card.querySelector('.points-chip-tuesday')),
                cardText: card ? card.textContent.replace(/\\s+/g, ' ').trim() : '',
                tier: cell ? cell.getAttribute('data-points-tier') : null,
                activePts: cell ? cell.getAttribute('data-active-points') : null,
                bookHref: bookLink ? (bookLink.getAttribute('href') || '') : ''
              };
            })()
            """
        )
        assert card_snap["hasCard"] is True, f"[{label}] {card_snap}"
        assert card_snap["hasTuesdayBadge"] is False, f"[{label}] Unexpected Tuesday badge: {card_snap}"
        assert "-50%" not in card_snap["cardText"], f"[{label}] Unexpected -50% text: {card_snap}"
        assert "שלישי" not in card_snap["cardText"], f"[{label}] Unexpected Tuesday text on OW card: {card_snap}"
        assert card_snap["tier"] == expected_tier, f"[{label}] {card_snap}"
        assert card_snap["activePts"] == expected_points, f"[{label}] {card_snap}"
        assert "weekly_points" not in card_snap["bookHref"], f"[{label}] OW card must not link to weekly_points: {card_snap}"

        # Open Booking Handoff modal and verify it does NOT direct to weekly_points
        browser.real_click(".proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=350)
        browser.wait_until(
            "window.__fvpTest.vis('#booking-handoff-modal')",
            f"Booking handoff modal opened ({label})",
            timeout_ms=8000,
        )
        modal_snap = browser.eval(
            """
            (() => {
              const modal = document.getElementById('booking-handoff-modal');
              const ctas = Array.from(modal ? modal.querySelectorAll('#booking-handoff-cta-group a[data-handoff-cta]') : []).map(a => ({
                cta: a.getAttribute('data-handoff-cta'),
                href: a.getAttribute('href') || ''
              }));
              return {
                ctas,
                text: modal ? modal.textContent.replace(/\\s+/g, ' ').trim() : ''
              };
            })()
            """
        )
        assert modal_snap["ctas"], f"[{label}] Expected at least one handoff CTA: {modal_snap}"
        for cta in modal_snap["ctas"]:
            assert cta["cta"] != "tuesday-deal-direct", f"[{label}] OW modal used tuesday-deal-direct: {modal_snap}"
            assert "weekly_points" not in cta["href"], f"[{label}] OW modal linked to weekly_points: {modal_snap}"
        _assert_clean_layout(browser, f"{label}-handoff")
        browser.real_click("#btn-close-booking-handoff", after_ms=250)
        browser.wait_until(
            "!window.__fvpTest.vis('#booking-handoff-modal')",
            f"Booking handoff modal closed ({label})",
            timeout_ms=8000,
        )

    def _run_one_way_tab_search(browser: ChromeCDPSession, *, dest: str, flight_date: str) -> None:
        browser.real_click("#tab-mode-oneway", after_ms=250)
        browser.eval(
            f"""
            (() => {{
              const dep = document.getElementById('input-dep-date');
              const ret = document.getElementById('input-ret-date');
              if (dep) {{
                dep.value = {json.dumps(flight_date)};
                dep.dispatchEvent(new Event('input', {{ bubbles: true }}));
                dep.dispatchEvent(new Event('change', {{ bubbles: true }}));
              }}
              if (ret) {{
                ret.value = {json.dumps(flight_date)};
                ret.dispatchEvent(new Event('input', {{ bubbles: true }}));
                ret.dispatchEvent(new Event('change', {{ bubbles: true }}));
              }}
              const sel = document.getElementById('select-destination');
              if (sel) {{
                const wanted = new Set([{json.dumps(dest)}]);
                Array.from(sel.options).forEach((o) => {{ o.selected = wanted.has(o.value); }});
                sel.dispatchEvent(new Event('change', {{ bubbles: true }}));
              }}
            }})()
            """
        )
        browser.pump(150)
        browser.real_click("#btn-run-search", after_ms=450)
        browser.wait_until(
            "!window.FVP_BRIDGE.getState().isSearching "
            "&& window.FVP_BRIDGE.getState().lastSearchQuery?.search_direction === 'OUTBOUND_ONLY' "
            "&& document.querySelectorAll('.proposal-card').length >= 1",
            f"One-Way tab card rendered for {dest}",
            timeout_ms=15000,
        )
        browser.pump(250)

    with M7TestEnv() as env:
        fc_user, _ = env.make_user_client(
            "tue.ow.e2e.fc@gmail.com",
            profile={"has_flycard": True, "adults_count": 2},
        )
        env.clear_all_bonus_rows()
        # Seed ONLY OUTBOUND MAD on 2027-03-18 (Winter: 24,500 Matmid / 19,600 FLY CARD)
        assert (
            env.sync_flights(
                [env.flight_row("MAD", "2027-03-18", "OUTBOUND", economy_seats="2+")],
                destinations=["MAD"],
                start_date="2027-03-01",
                end_date="2027-03-31",
                client=fc_user,
            ).status_code
            == 200
        )
        fc_user.router.repository.set_elal_tuesday_deal_feature_enabled(True)
        fc_user.router.repository.upsert_elal_tuesday_deal(
            {
                "deal_date": "2026-12-22",
                "discount_pct": 50,
                "headline_he": "50% הנחה על הנקודות",
                "subtitle_he": "למחזיקי FLY CARD",
                "source_url": deal_url,
                "ingestion_method": "manual_api",
                "periods": [
                    {
                        "start_date": "2027-03-01",
                        "end_date": "2027-03-31",
                        "economy_destinations": [
                            {"search_code": "MAD", "airport_iatas": ["MAD"], "city_he": "מדריד", "city_en": "Madrid"}
                        ],
                        "premium_destinations": [],
                        "business_destinations": [],
                    }
                ],
            }
        )
        base_url, _ = env.start_live_server()

        with patch("backend.app.tuesday_deal_service.datetime") as mock_dt:
            mock_dt.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            mock_dt.now.return_value = tuesday_dt
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            mock_dt.strptime.side_effect = datetime.strptime

            # 1. Authenticated FLY CARD user: regular search OW fallback + One-Way tab + stale defense-in-depth
            with ChromeCDPSession(width=1440, height=900) as browser:
                browser.inject_session_cookie(base_url, fc_user)
                browser.navigate(f"{base_url}/?now=2026-12-22T10:00:00Z")
                _wait_spa_ready(browser)
                _run_specific_search(browser, dep_date="2027-03-18", ret_date="2027-03-24", dests=["MAD"])
                _assert_one_way_card_and_handoff_not_tuesday(
                    browser,
                    expected_tier="FLYCARD",
                    expected_points="19600",
                    label="fc-regular-search-ow-fallback",
                )

                # Switch to One-Way tab -> regular FLY CARD price, no Tuesday badge/link, NO extra notice banner (Decision 2)
                _run_one_way_tab_search(browser, dest="MAD", flight_date="2027-03-18")
                _assert_one_way_card_and_handoff_not_tuesday(
                    browser,
                    expected_tier="FLYCARD",
                    expected_points="19600",
                    label="fc-one-way-tab",
                )
                ow_notice_check = browser.eval(
                    """
                    (() => ({
                      tuesdayPrefillVis: window.__fvpTest.vis('#tuesday-prefilled-notice'),
                      searchZoneText: (document.getElementById('zone-search')?.textContent || '').replace(/\\s+/g, ' ')
                    }))()
                    """
                )
                assert ow_notice_check["tuesdayPrefillVis"] is False, ow_notice_check
                assert "50%" not in ow_notice_check["searchZoneText"], (
                    f"Decision 2 violation: extra Tuesday notice banner in One-Way tab: {ow_notice_check}"
                )
                assert "יום שלישי" not in ow_notice_check["searchZoneText"], (
                    f"Decision 2 violation: extra Tuesday notice text in One-Way tab: {ow_notice_check}"
                )

                # Defense-in-depth regression: synthetic stale one-way itinerary carrying legacy Tuesday -50% fields
                # MUST NEVER render .points-chip-tuesday / -50% שלישי / FLYCARD_TUESDAY_50 / weekly_points / 10,600
                stale_card_snap = browser.eval(
                    """
                    (() => {
                      const base = window.FVP_BRIDGE.getState().proposals[0];
                      const stale = JSON.parse(JSON.stringify(base));
                      stale.itinerary.is_one_way = true;
                      stale.itinerary.bonus_direction_coverage = 'OUTBOUND_ONLY';
                      stale.itinerary.min_points_per_bonus_ticket = 10600;
                      stale.itinerary.elal_award_pricing = {
                        ...(stale.itinerary.elal_award_pricing || {}),
                        basis: 'ONE_WAY',
                        tuesday_deal_applied: true,
                        active_rate_tier: 'FLYCARD_TUESDAY_50',
                        tuesday_flycard_points: 10600,
                        flycard_points: 21200,
                        regular_points: 26500,
                        active_points: 10600,
                        outbound_leg: {
                          ...((stale.itinerary.elal_award_pricing && stale.itinerary.elal_award_pricing.outbound_leg) || { iata: 'MAD', cabin: 'ECONOMY', season: 'WINTER' }),
                          tuesday_deal_applied: true,
                          tuesday_flycard_points: 10600,
                          flycard_points: 21200,
                          regular_points: 26500
                        },
                        inbound_leg: null
                      };
                      window.__staleOwProposal = stale;
                      const html = window.FVP_BRIDGE.renderProposalCardHtml(stale);
                      const wrap = document.createElement('div');
                      wrap.innerHTML = html;
                      const cell = wrap.querySelector('[data-kpi="bonus-points"]');
                      const bookLink = wrap.querySelector('a.btn-elal-book[data-elal-book-link="true"]');
                      return {
                        hasTuesdayBadge: Boolean(wrap.querySelector('.points-chip-tuesday')),
                        tier: cell ? cell.getAttribute('data-points-tier') : null,
                        activePts: cell ? cell.getAttribute('data-active-points') : null,
                        cellText: cell ? cell.textContent.replace(/\\s+/g, ' ').trim() : '',
                        cardText: wrap.textContent.replace(/\\s+/g, ' ').trim(),
                        bookHref: bookLink ? (bookLink.getAttribute('href') || '') : ''
                      };
                    })()
                    """
                )
                assert stale_card_snap["hasTuesdayBadge"] is False, stale_card_snap
                assert stale_card_snap["tier"] != "FLYCARD_TUESDAY_50", stale_card_snap
                assert stale_card_snap["tier"] == "FLYCARD", stale_card_snap
                assert stale_card_snap["activePts"] == "21200", stale_card_snap
                assert "21,200" in stale_card_snap["cellText"], stale_card_snap
                assert "10,600" not in stale_card_snap["cardText"], stale_card_snap
                assert "-50%" not in stale_card_snap["cardText"], stale_card_snap
                assert "שלישי" not in stale_card_snap["cardText"], stale_card_snap
                assert "weekly_points" not in stale_card_snap["bookHref"], stale_card_snap

                browser.eval("window.FVP_BRIDGE.openBookingGuide(window.__staleOwProposal)")
                browser.wait_until(
                    "window.__fvpTest.vis('#booking-handoff-modal')",
                    "Stale OW defense-in-depth handoff modal opened",
                    timeout_ms=8000,
                )
                stale_modal_snap = browser.eval(
                    """
                    (() => {
                      const modal = document.getElementById('booking-handoff-modal');
                      const strip = modal ? modal.querySelector('.handoff-award-pricing-strip') : null;
                      const ctas = Array.from(modal ? modal.querySelectorAll('#booking-handoff-cta-group a[data-handoff-cta]') : []).map(a => ({
                        cta: a.getAttribute('data-handoff-cta'),
                        href: a.getAttribute('href') || ''
                      }));
                      return {
                        stripText: strip ? strip.textContent.replace(/\\s+/g, ' ').trim() : '',
                        modalText: modal ? modal.textContent.replace(/\\s+/g, ' ').trim() : '',
                        ctas
                      };
                    })()
                    """
                )
                assert stale_modal_snap["ctas"], stale_modal_snap
                for cta in stale_modal_snap["ctas"]:
                    assert cta["cta"] != "tuesday-deal-direct", stale_modal_snap
                    assert "weekly_points" not in cta["href"], stale_modal_snap
                assert "21,200" in stale_modal_snap["stripText"], stale_modal_snap
                assert "10,600" not in stale_modal_snap["modalText"], stale_modal_snap
                assert "-50%" not in stale_modal_snap["modalText"], stale_modal_snap
                browser.real_click("#btn-close-booking-handoff", after_ms=250)
                browser.wait_until(
                    "!window.__fvpTest.vis('#booking-handoff-modal')",
                    "Stale OW handoff modal closed",
                    timeout_ms=8000,
                )
                assert browser.js_errors() == []

            # 2. Guest user: regular search OW fallback on Tuesday -> regular Matmid (24,500), no Tuesday badge/weekly_points
            with ChromeCDPSession(width=1440, height=900) as guest_browser:
                guest_browser.navigate(f"{base_url}/?now=2026-12-22T10:00:00Z")
                _wait_spa_ready(guest_browser)
                _run_specific_search(guest_browser, dep_date="2027-03-18", ret_date="2027-03-24", dests=["MAD"])
                _assert_one_way_card_and_handoff_not_tuesday(
                    guest_browser,
                    expected_tier="MATMID",
                    expected_points="24500",
                    label="guest-regular-search-ow-fallback",
                )
                assert guest_browser.js_errors() == []




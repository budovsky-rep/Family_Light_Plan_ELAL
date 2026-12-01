"""Browser E2E & Visual Verification Tests for the El Al Tuesday 50% Points Deal Feature.

Pure `pytest` functions ONLY (zero `unittest.TestCase` classes) so `tests/e2e/run_e2e.py`
continues discovering the exact 400 legacy tests undisturbed.
Uses isolated temporary SQLite databases via `M7TestEnv` and headless Chrome CDP via
`ChromeCDPSession`, with ZERO live network traffic to `elal.com`.
"""

from __future__ import annotations

import base64
import json
import os
import pathlib

from tests.e2e.m7_upgrade.harness import ChromeCDPSession, M7TestEnv
from tests.test_elal_tuesday_deal import FIXTURE_24_11_2026_TEXT


def _wait_tuesday_strip_ready(browser: ChromeCDPSession, expected_state: str) -> None:
    browser.wait_until(
        f"(() => {{ const s = document.getElementById('tuesday-deal-strip'); "
        f"return Boolean(s && s.getAttribute('data-tuesday-state') === {json.dumps(expected_state)}); }})()",
        f"tuesday-deal-strip state == {expected_state}",
        timeout_ms=15000,
    )
    browser.pump(250)


def _assert_clean_layout(browser: ChromeCDPSession, label: str) -> None:
    metrics = browser.eval(
        """
        (() => ({
          innerWidth: window.innerWidth,
          scrollWidth: document.documentElement.scrollWidth,
          bodyScrollWidth: document.body ? document.body.scrollWidth : 0
        }))()
        """
    )
    assert metrics["scrollWidth"] <= metrics["innerWidth"] + 1, (
        f"Horizontal overflow on {label}: scrollWidth={metrics['scrollWidth']} > innerWidth={metrics['innerWidth']}"
    )


def _maybe_save_screenshot(browser: ChromeCDPSession, name: str) -> None:
    out_dir = os.environ.get("FVP_TUESDAY_SCREENSHOT_DIR", "").strip()
    if not out_dir:
        return
    p = pathlib.Path(out_dir)
    p.mkdir(parents=True, exist_ok=True)
    res = browser.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
    b64_data = (res.get("result") or {}).get("data") or ""
    assert b64_data, f"Page.captureScreenshot returned empty data for {name}"
    (p / f"{name}.png").write_bytes(base64.b64decode(b64_data))


def test_tuesday_loaded_popup_and_economy_only() -> None:
    """On Tuesday (including Mon 22:30Z = Tue 00:30 IST), active strip opens popup with 3 periods & Economy-only cities."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        sync_resp = guest.post(
            "/api/v1/elal-tuesday-deal/sync",
            json={
                "raw_text": FIXTURE_24_11_2026_TEXT,
                "ingestion_method": "browser_extension",
            },
        )
        assert sync_resp.status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            # Monday 22:30 UTC == Tuesday 00:30 Asia/Jerusalem (IST)
            browser.navigate(f"{base_url}/?as_of=2026-11-23T22:30:00Z")
            _wait_tuesday_strip_ready(browser, "active")

            strip_info = browser.eval(
                """
                (() => {
                  const btn = document.getElementById('btn-tuesday-deal');
                  return {
                    disabled: Boolean(btn && btn.disabled),
                    text: btn ? btn.textContent.trim() : ''
                  };
                })()
                """
            )
            assert strip_info["disabled"] is False
            assert "יום שלישי" in strip_info["text"]
            assert "50%" in strip_info["text"]
            assert "למילוי מהיר" not in strip_info["text"]

            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal') && document.querySelectorAll('.tuesday-period-card').length === 3",
                "Tuesday deal modal open with 3 period cards",
                timeout_ms=10000,
            )

            modal_summary = browser.eval(
                """
                (() => {
                  const cards = Array.from(document.querySelectorAll('.tuesday-period-card')).map((c) => ({
                    start: c.getAttribute('data-period-start'),
                    end: c.getAttribute('data-period-end'),
                    rangeText: (c.querySelector('.tuesday-period-range') || {}).textContent || '',
                    codes: Array.from(c.querySelectorAll('.tuesday-dest-chip[data-tuesday-iata]'))
                      .map((b) => b.getAttribute('data-tuesday-iata')),
                    chipTexts: Array.from(c.querySelectorAll('.tuesday-dest-chip[data-tuesday-iata]'))
                      .map((b) => b.textContent.trim())
                  }));
                  const modal = document.getElementById('tuesday-deal-modal');
                  return {
                    role: modal ? modal.getAttribute('role') : null,
                    ariaModal: modal ? modal.getAttribute('aria-modal') : null,
                    text: modal ? modal.textContent : '',
                    destCodeCount: document.querySelectorAll('#tuesday-deal-modal .tuesday-dest-code').length,
                    destActionCount: document.querySelectorAll('#tuesday-deal-modal .tuesday-dest-action').length,
                    hasPasteDetails: Boolean(document.querySelector('#tuesday-deal-modal .tuesday-paste-details')),
                    hasRefreshBtn: Boolean(document.getElementById('btn-tuesday-refresh')),
                    cards
                  };
                })()
                """
            )
            assert modal_summary["role"] == "dialog"
            assert modal_summary["ariaModal"] == "true"
            assert len(modal_summary["cards"]) == 3
            assert modal_summary["cards"][0]["codes"] == ["WAW", "TIA", "LON"]
            assert modal_summary["cards"][1]["codes"] == ["SOF", "WAW", "TIA", "SZG", "FRA", "PAR", "AMS"]
            assert modal_summary["cards"][2]["codes"] == ["OTP", "SOF", "WAW", "TIA", "SZG", "LIS", "MAD"]
            # R3 UX invariants: clean Hebrew dates, no IATA/↵ on chips, single "מחלקת תיירים", no admin tools for guest
            assert modal_summary["destCodeCount"] == 0
            assert modal_summary["destActionCount"] == 0
            assert modal_summary["hasPasteDetails"] is False
            assert modal_summary["hasRefreshBtn"] is False
            assert modal_summary["text"].count("מחלקת תיירים") <= 1
            assert modal_summary["cards"][0]["rangeText"] == "20 בדצמבר – 31 בדצמבר 2026"
            assert modal_summary["cards"][1]["rangeText"] == "1 בינואר – 31 בינואר 2027"
            assert modal_summary["cards"][2]["rangeText"] == "1 בפברואר – 28 בפברואר 2027"
            assert "20.12.26-31.12.26" not in modal_summary["text"]
            for card in modal_summary["cards"]:
                for txt in card["chipTexts"]:
                    assert "↵" not in txt
                    for iata in ("WAW", "LON", "PAR", "AMS", "MAD"):
                        assert iata not in txt
            # Business-only city ("וינה" / "VIE") must NEVER appear in the popup
            assert "וינה" not in modal_summary["text"]
            assert "VIE" not in modal_summary["text"]

            # Escape closes modal cleanly
            browser.real_key("Escape", after_ms=250)
            browser.wait_until(
                "!window.__fvpTest.vis('#tuesday-deal-modal')",
                "Tuesday deal modal closed on Escape",
                timeout_ms=6000,
            )
            assert browser.js_errors() == []


def test_tuesday_unloaded_hidden_until_synced() -> None:
    """On Tuesday before sync, banner stays hidden; once synced, banner appears and opens 3-period Economy modal."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "unsynced")

            hidden_before = browser.eval(
                """
                (() => {
                  const s = document.getElementById('tuesday-deal-strip');
                  return {
                    hiddenAttr: Boolean(s && s.hasAttribute('hidden')),
                    visible: window.__fvpTest.vis('#tuesday-deal-strip'),
                    state: s ? s.getAttribute('data-tuesday-state') : null
                  };
                })()
                """
            )
            assert hidden_before["hiddenAttr"] is True
            assert hidden_before["visible"] is False
            assert hidden_before["state"] == "unsynced"

            # Sync deal via API (as Chrome extension / iOS Safari userscript does)
            sync_resp = guest.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={
                    "raw_text": FIXTURE_24_11_2026_TEXT,
                    "ingestion_method": "browser_extension",
                },
            )
            assert sync_resp.status_code == 200

            # Refresh status -> banner becomes visible and active
            browser.eval("window.__fvpRefreshTuesdayDeal()")
            _wait_tuesday_strip_ready(browser, "active")
            assert browser.eval("window.__fvpTest.vis('#tuesday-deal-strip')") is True

            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "document.querySelectorAll('.tuesday-period-card').length === 3",
                "3 period cards rendered after sync",
                timeout_ms=10000,
            )
            codes_count = browser.eval(
                "document.querySelectorAll('.tuesday-dest-chip[data-tuesday-iata]').length"
            )
            assert codes_count == 17  # 3 + 7 + 7 chips across 3 periods
            assert browser.js_errors() == []


def test_non_tuesday_banner_hidden_and_midnight_boundary() -> None:
    """On non-Tuesday (including Mon 21:30Z = Mon 23:30 IST and Tue 22:30Z = Wed 00:30 IST), strip is completely hidden."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        assert (
            guest.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1440, height=900) as browser:
            for as_of in (
                "2026-11-23T21:30:00Z",
                "2026-11-24T22:30:00Z",
            ):
                browser.navigate(f"{base_url}/?as_of={as_of}")
                _wait_tuesday_strip_ready(browser, "waiting")

                state_info = browser.eval(
                    """
                    (() => {
                      const strip = document.getElementById('tuesday-deal-strip');
                      const btn = document.getElementById('btn-tuesday-deal');
                      return {
                        hiddenAttr: Boolean(strip && strip.hasAttribute('hidden')),
                        stripVisible: window.__fvpTest.vis('#tuesday-deal-strip'),
                        disabled: Boolean(btn && btn.disabled),
                        modalVisible: window.__fvpTest.vis('#tuesday-deal-modal')
                      };
                    })()
                    """
                )
                assert state_info["hiddenAttr"] is True
                assert state_info["stripVisible"] is False
                assert state_info["disabled"] is True
                assert state_info["modalVisible"] is False

            assert browser.js_errors() == []


def test_admin_tuesday_deal_feature_toggle_controls_banner() -> None:
    """Admin can disable and re-enable the Tuesday deal feature from both /admin/analytics and the inline admin drawer."""
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        assert (
            admin.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, admin)
            # 1. On active synced Tuesday, banner is visible and admin sees paste/refresh controls in modal
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            assert browser.eval("window.__fvpTest.vis('#tuesday-deal-strip')") is True
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal') && Boolean(document.querySelector('#tuesday-deal-modal .tuesday-paste-details'))",
                "Admin sees paste details inside Tuesday modal",
                timeout_ms=8000,
            )
            assert browser.eval("Boolean(document.getElementById('btn-tuesday-refresh'))") is True
            browser.real_key("Escape", after_ms=250)

            # 2. Navigate to /admin/analytics and verify Tuesday feature toggle is ON
            browser.navigate(f"{base_url}/admin/analytics?as_of=2026-11-24")
            browser.wait_until(
                "window.__fvpTest.vis('#atc-toggle-tuesday-deal')",
                "Admin analytics Tuesday deal toggle visible",
                timeout_ms=12000,
            )
            browser.pump(250)
            assert browser.eval("document.getElementById('atc-toggle-tuesday-deal').getAttribute('aria-checked')") == "true"
            _assert_clean_layout(browser, "admin-analytics-tuesday-on")
            _maybe_save_screenshot(browser, "desktop_he_admin_toggle_on")

            # 3. Click toggle OFF inside /admin/analytics
            browser.real_click("#atc-toggle-tuesday-deal", after_ms=450)
            browser.wait_until(
                "(() => { const b = document.getElementById('atc-toggle-tuesday-deal'); return Boolean(b && b.getAttribute('aria-checked') === 'false'); })()",
                "Admin analytics Tuesday deal toggle switched OFF",
                timeout_ms=10000,
            )
            browser.pump(250)
            _maybe_save_screenshot(browser, "desktop_he_admin_toggle_off")

            # 4. Return to main planner on the same synced Tuesday -> banner MUST be hidden!
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "disabled")
            assert browser.eval("window.__fvpTest.vis('#tuesday-deal-strip')") is False

            # 5. Re-enable via inline admin drawer button on main page -> banner immediately re-appears!
            browser.wait_until(
                "Boolean(document.getElementById('admin-bonus-sync-panel'))",
                "Inline admin drawer rendered",
                timeout_ms=10000,
            )
            browser.eval("document.getElementById('admin-bonus-sync-panel').open = true")
            browser.pump(200)
            assert browser.eval("document.getElementById('btn-toggle-tuesday-deal-admin').getAttribute('aria-pressed')") == "false"
            browser.real_click("#btn-toggle-tuesday-deal-admin", after_ms=450)
            _wait_tuesday_strip_ready(browser, "active")
            assert browser.eval("window.__fvpTest.vis('#tuesday-deal-strip')") is True
            assert browser.eval("document.getElementById('btn-toggle-tuesday-deal-admin').getAttribute('aria-pressed')") == "true"
            assert browser.js_errors() == []


def test_tuesday_r3_quick_click_populates_form_and_auto_searches() -> None:
    """Clicking any destination chip fills destination + dates, shows confirmation & toast, and immediately auto-searches."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        assert (
            guest.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            browser.wait_until(
                "document.querySelector('#proposals-container') !== null",
                "initial SPA render settled",
                timeout_ms=15000,
            )
            browser.pump(500)

            # Instrument window.fetch to count ANY subsequent /api/v1/vacations/search calls
            browser.eval(
                """
                (() => {
                  window.__searchCallCount = 0;
                  const origFetch = window.fetch.bind(window);
                  window.fetch = function(input, init) {
                    const url = typeof input === 'string' ? input : (input && input.url) || '';
                    if (url.includes('/api/v1/vacations/search')) {
                      window.__searchCallCount += 1;
                    }
                    return origFetch(input, init);
                  };
                })()
                """
            )

            # 1. Click Warsaw (WAW) in period 20.12.26-31.12.26 -> fills AND immediately runs search
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal')",
                "Tuesday modal open for WAW quick-search",
                timeout_ms=8000,
            )
            browser.real_click(
                ".tuesday-period-card[data-period-start='2026-12-20'] .tuesday-dest-chip[data-tuesday-iata='WAW']",
                after_ms=500,
            )
            browser.wait_until(
                "!window.__fvpTest.vis('#tuesday-deal-modal') && window.__searchCallCount >= 1",
                "Tuesday modal closed and search auto-triggered for WAW",
                timeout_ms=10000,
            )
            browser.pump(300)

            form_state = browser.eval(
                """
                (() => {
                  const sel = document.getElementById('select-destination');
                  const selectedCodes = sel ? Array.from(sel.selectedOptions).map((o) => o.value) : [];
                  const toastRoot = document.getElementById('m6-toast-root');
                  const notice = document.getElementById('tuesday-prefilled-notice');
                  return {
                    mode: window.FVP_BRIDGE.getState().dateSelectionMode,
                    selectedCodes,
                    depDate: document.getElementById('input-dep-date').value,
                    retDate: document.getElementById('input-ret-date').value,
                    userEditedManualDates: window.FVP_BRIDGE.getState().userEditedManualDates,
                    noticeVisible: window.__fvpTest.vis('#tuesday-prefilled-notice'),
                    noticeText: notice ? notice.textContent.trim() : '',
                    toastCount: toastRoot ? toastRoot.querySelectorAll('.m6-toast').length : 0,
                    searchCalls: window.__searchCallCount
                  };
                })()
                """
            )
            assert form_state["mode"] == "SPECIFIC_DATES"
            assert form_state["selectedCodes"] == ["WAW"]
            assert form_state["depDate"] == "2026-12-20"
            assert form_state["retDate"] == "2026-12-25"
            assert form_state["retDate"] > form_state["depDate"]
            assert form_state["userEditedManualDates"] is True
            assert form_state["noticeVisible"] is True
            assert "WAW" not in form_state["noticeText"]
            assert form_state["toastCount"] >= 1
            assert form_state["searchCalls"] >= 1, "R3 MUST immediately auto-trigger /api/v1/vacations/search!"

            # 2. Verify Metro code quick-search: Paris (PAR) in 01.01.27-31.01.27
            prev_calls = form_state["searchCalls"]
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.real_click(
                ".tuesday-period-card[data-period-start='2027-01-01'] .tuesday-dest-chip[data-tuesday-iata='PAR']",
                after_ms=500,
            )
            browser.wait_until(
                f"window.__searchCallCount > {prev_calls}",
                "Search auto-triggered for PAR",
                timeout_ms=10000,
            )
            form_par = browser.eval(
                """
                (() => {
                  const sel = document.getElementById('select-destination');
                  return {
                    selectedCodes: sel ? Array.from(sel.selectedOptions).map((o) => o.value) : [],
                    depDate: document.getElementById('input-dep-date').value,
                    retDate: document.getElementById('input-ret-date').value,
                    searchCalls: window.__searchCallCount
                  };
                })()
                """
            )
            assert form_par["selectedCodes"] == ["PAR"]
            assert form_par["depDate"] == "2027-01-01"
            assert form_par["retDate"] == "2027-01-06"
            assert form_par["searchCalls"] > prev_calls

            assert browser.js_errors() == []


def test_tuesday_visual_verification_desktop_mobile_rtl_ltr() -> None:
    """Visual & geometric check across Desktop (1440x900) and Mobile (390x844 & 360x800) in Hebrew RTL & English LTR."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        assert (
            guest.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        # 1. Desktop 1440x900 — Hebrew RTL & English LTR (active strip + modal + waiting strip)
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            _assert_clean_layout(browser, "desktop-he-strip")
            _maybe_save_screenshot(browser, "desktop_he_rtl_strip")

            browser.real_click("#btn-tuesday-deal", after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal')",
                "desktop HE modal open",
                timeout_ms=8000,
            )
            _assert_clean_layout(browser, "desktop-he-modal")
            _maybe_save_screenshot(browser, "desktop_he_rtl_modal")

            # Close, toggle to English LTR via unified desktop menu, capture strip & modal
            browser.real_click("#btn-close-tuesday-deal", after_ms=250)
            browser.real_click("#btn-desktop-menu", after_ms=250)
            browser.wait_until(
                "window.__fvpTest.vis('#btn-toggle-locale')",
                "desktop menu locale toggle visible",
                timeout_ms=6000,
            )
            browser.real_click("#btn-toggle-locale", after_ms=300)
            assert browser.eval("document.documentElement.getAttribute('dir')") == "ltr"
            _assert_clean_layout(browser, "desktop-en-strip")
            _maybe_save_screenshot(browser, "desktop_en_ltr_strip")

            browser.real_click("#btn-tuesday-deal", after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal')",
                "desktop EN modal open",
                timeout_ms=8000,
            )
            _assert_clean_layout(browser, "desktop-en-modal")
            _maybe_save_screenshot(browser, "desktop_en_ltr_modal")

            # Non-Tuesday waiting state Desktop HE RTL
            browser.navigate(f"{base_url}/?as_of=2026-11-30")
            _wait_tuesday_strip_ready(browser, "waiting")
            _assert_clean_layout(browser, "desktop-he-waiting")
            _maybe_save_screenshot(browser, "desktop_he_rtl_waiting")

            assert browser.js_errors() == []

        # 2. Mobile 390x844 Hebrew RTL
        with ChromeCDPSession(width=390, height=844) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            mobile_strip_h = browser.eval(
                "document.getElementById('btn-tuesday-deal').getBoundingClientRect().height"
            )
            assert mobile_strip_h >= 48, f"Expected mobile Tuesday strip >= 48px, got {mobile_strip_h}"
            _assert_clean_layout(browser, "mobile-390-he-strip")
            _maybe_save_screenshot(browser, "mobile_390_he_rtl_strip")

            browser.real_click("#btn-tuesday-deal", after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal')",
                "mobile 390 HE modal open",
                timeout_ms=8000,
            )
            _assert_clean_layout(browser, "mobile-390-he-modal")
            _maybe_save_screenshot(browser, "mobile_390_he_rtl_modal")
            assert browser.js_errors() == []

        # 3. Mobile 360x800 English LTR
        with ChromeCDPSession(width=360, height=800) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            browser.real_click("#btn-mobile-dock-more", after_ms=250)
            browser.wait_until(
                "window.__fvpTest.vis('#btn-mobile-more-locale')",
                "mobile more sheet locale button visible",
                timeout_ms=6000,
            )
            browser.real_click("#btn-mobile-more-locale", after_ms=300)
            assert browser.eval("document.documentElement.getAttribute('dir')") == "ltr"
            _assert_clean_layout(browser, "mobile-360-en-strip")
            _maybe_save_screenshot(browser, "mobile_360_en_ltr_strip")

            browser.real_click("#btn-tuesday-deal", after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal')",
                "mobile 360 EN modal open",
                timeout_ms=8000,
            )
            _assert_clean_layout(browser, "mobile-360-en-modal")
            _maybe_save_screenshot(browser, "mobile_360_en_ltr_modal")
            assert browser.js_errors() == []

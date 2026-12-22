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
          clientWidth: document.documentElement.clientWidth,
          scrollWidth: document.documentElement.scrollWidth,
          bodyScrollWidth: document.body ? document.body.scrollWidth : 0
        }))()
        """
    )
    assert metrics["scrollWidth"] <= metrics["clientWidth"], (
        f"Horizontal overflow on {label}: scrollWidth={metrics['scrollWidth']} > clientWidth={metrics['clientWidth']}"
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
    """On Tuesday (Mon 22:30Z = Tue 00:30 IST), multi-cabin strip & modal render Cabin Rail, Cabin Lanes, Business filtering, and ALL reset."""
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
            assert "12" in strip_info["text"]
            assert "תיירים ועסקים" in strip_info["text"]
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
                  const rail = document.querySelector('#tuesday-deal-modal .tuesday-cabin-rail');
                  const tabs = rail ? Array.from(rail.querySelectorAll('.tuesday-cabin-tab')).map((t) => ({
                    filter: t.getAttribute('data-tuesday-cabin-filter'),
                    role: t.getAttribute('role'),
                    selected: t.getAttribute('aria-selected'),
                    text: t.textContent.trim(),
                    count: (t.querySelector('.tuesday-cabin-tab-count')?.textContent || '').trim()
                  })) : [];
                  const cards = Array.from(document.querySelectorAll('.tuesday-period-card')).map((c) => {
                    const chips = Array.from(c.querySelectorAll('.tuesday-dest-chip[data-tuesday-iata]'));
                    return {
                      start: c.getAttribute('data-period-start'),
                      end: c.getAttribute('data-period-end'),
                      rangeText: (c.querySelector('.tuesday-period-range')?.textContent || '').trim(),
                      countText: (c.querySelector('.tuesday-period-count')?.textContent || '').trim(),
                      laneHeaders: Array.from(c.querySelectorAll('.tuesday-cabin-lane-header')).map((h) => h.textContent.trim()),
                      econCodes: chips.filter((b) => b.getAttribute('data-tuesday-cabin') === 'ECONOMY').map((b) => b.getAttribute('data-tuesday-iata')),
                      premCodes: chips.filter((b) => b.getAttribute('data-tuesday-cabin') === 'PREMIUM').map((b) => b.getAttribute('data-tuesday-iata')),
                      bizCodes: chips.filter((b) => b.getAttribute('data-tuesday-cabin') === 'BUSINESS').map((b) => b.getAttribute('data-tuesday-iata')),
                      chips: chips.map((b) => ({
                        iata: b.getAttribute('data-tuesday-iata'),
                        cabin: b.getAttribute('data-tuesday-cabin'),
                        text: b.textContent.trim(),
                        ariaLabel: b.getAttribute('aria-label') || ''
                      }))
                    };
                  });
                  const modal = document.getElementById('tuesday-deal-modal');
                  return {
                    role: modal ? modal.getAttribute('role') : null,
                    ariaModal: modal ? modal.getAttribute('aria-modal') : null,
                    railRole: rail ? rail.getAttribute('role') : null,
                    tabs,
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
            assert modal_summary["railRole"] == "tablist"
            assert [(t["filter"], t["count"], t["selected"]) for t in modal_summary["tabs"]] == [
                ("ALL", "12", "true"),
                ("ECONOMY", "11", "false"),
                ("BUSINESS", "5", "false"),
            ]
            assert "הכל" in modal_summary["tabs"][0]["text"]
            assert "תיירים" in modal_summary["tabs"][1]["text"]
            assert "עסקים" in modal_summary["tabs"][2]["text"]

            assert len(modal_summary["cards"]) == 3
            c1, c2, c3 = modal_summary["cards"]
            assert c1["econCodes"] == ["WAW", "TIA", "LON"]
            assert c1["bizCodes"] == []
            assert c1["premCodes"] == []
            assert c1["laneHeaders"] == []
            assert "3" in c1["countText"]

            assert c2["econCodes"] == ["SOF", "WAW", "TIA", "SZG", "FRA", "PAR", "AMS"]
            assert c2["bizCodes"] == ["OTP", "VIE", "MAD"]
            assert len(c2["laneHeaders"]) == 2
            assert "10" in c2["countText"]

            assert c3["econCodes"] == ["OTP", "SOF", "WAW", "TIA", "SZG", "LIS", "MAD"]
            assert c3["bizCodes"] == ["SOF", "OTP", "PAR"]
            assert len(c3["laneHeaders"]) == 2
            # 7 unique Economy cities + PAR (Business) = 8 unique cities in Feb
            assert "8" in c3["countText"]

            # Clean UX invariants: Hebrew dates, no IATA/↵ or repeated cabin names on chips, no admin tools for guest
            assert modal_summary["destCodeCount"] == 0
            assert modal_summary["destActionCount"] == 0
            assert modal_summary["hasPasteDetails"] is False
            assert modal_summary["hasRefreshBtn"] is False
            assert c1["rangeText"] == "20 בדצמבר – 31 בדצמבר 2026"
            assert c2["rangeText"] == "1 בינואר – 31 בינואר 2027"
            assert c3["rangeText"] == "1 בפברואר – 28 בפברואר 2027"
            assert "20.12.26-31.12.26" not in modal_summary["text"]
            for card in modal_summary["cards"]:
                for ch in card["chips"]:
                    assert "↵" not in ch["text"]
                    assert "תיירים" not in ch["text"]
                    assert "עסקים" not in ch["text"]
                    for iata in ("WAW", "LON", "PAR", "AMS", "MAD", "VIE", "OTP"):
                        assert iata not in ch["text"]
                    if ch["cabin"] == "BUSINESS":
                        assert "עסקים" in ch["ariaLabel"]
                    else:
                        assert "תיירים" in ch["ariaLabel"]

            # Filter to BUSINESS -> Dec period hidden, only Jan (OTP/VIE/MAD) and Feb (SOF/OTP/PAR) shown
            browser.real_click(".tuesday-cabin-tab[data-tuesday-cabin-filter='BUSINESS']", after_ms=250)
            browser.wait_until(
                "document.querySelectorAll('.tuesday-period-card').length === 2",
                "Business filter hides empty Dec period",
                timeout_ms=8000,
            )
            biz_view = browser.eval(
                """
                (() => ({
                  bizSelected: document.querySelector(".tuesday-cabin-tab[data-tuesday-cabin-filter='BUSINESS']")?.getAttribute('aria-selected'),
                  allSelected: document.querySelector(".tuesday-cabin-tab[data-tuesday-cabin-filter='ALL']")?.getAttribute('aria-selected'),
                  cards: Array.from(document.querySelectorAll('.tuesday-period-card')).map((c) => ({
                    start: c.getAttribute('data-period-start'),
                    countText: (c.querySelector('.tuesday-period-count')?.textContent || '').trim(),
                    laneHeaderCount: c.querySelectorAll('.tuesday-cabin-lane-header').length,
                    codes: Array.from(c.querySelectorAll('.tuesday-dest-chip[data-tuesday-iata]')).map((b) => ({
                      iata: b.getAttribute('data-tuesday-iata'),
                      cabin: b.getAttribute('data-tuesday-cabin'),
                      text: (b.querySelector('span:not([aria-hidden])')?.textContent || b.textContent).trim()
                    }))
                  }))
                }))()
                """
            )
            assert biz_view["bizSelected"] == "true"
            assert biz_view["allSelected"] == "false"
            assert [c["start"] for c in biz_view["cards"]] == ["2027-01-01", "2027-02-01"]
            assert [x["iata"] for x in biz_view["cards"][0]["codes"]] == ["OTP", "VIE", "MAD"]
            assert [x["text"] for x in biz_view["cards"][0]["codes"]] == ["בוקרשט", "וינה", "מדריד"]
            assert all(x["cabin"] == "BUSINESS" for x in biz_view["cards"][0]["codes"])
            assert "3" in biz_view["cards"][0]["countText"]
            assert biz_view["cards"][0]["laneHeaderCount"] == 0

            assert [x["iata"] for x in biz_view["cards"][1]["codes"]] == ["SOF", "OTP", "PAR"]
            assert [x["text"] for x in biz_view["cards"][1]["codes"]] == ["סופיה", "בוקרשט", "פריז"]
            assert all(x["cabin"] == "BUSINESS" for x in biz_view["cards"][1]["codes"])
            assert "3" in biz_view["cards"][1]["countText"]
            assert biz_view["cards"][1]["laneHeaderCount"] == 0

            # Escape closes modal; re-opening ALWAYS resets cabin filter back to ALL
            browser.real_key("Escape", after_ms=250)
            browser.wait_until(
                "!window.__fvpTest.vis('#tuesday-deal-modal')",
                "Tuesday deal modal closed on Escape",
                timeout_ms=6000,
            )
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal') && document.querySelectorAll('.tuesday-period-card').length === 3",
                "Re-opening modal resets cabin filter to ALL with 3 period cards",
                timeout_ms=8000,
            )
            assert (
                browser.eval(
                    "document.querySelector(\".tuesday-cabin-tab[data-tuesday-cabin-filter='ALL']\")?.getAttribute('aria-selected')"
                )
                == "true"
            )
            assert browser.js_errors() == []


def test_tuesday_economy_only_hides_rail_and_stale_filter_reset() -> None:
    """Economy-only deal hides Cabin Selector Rail & Cabin Lanes, and live refresh while filtered defensively resets stale cabin filter."""
    econ_only_text = (
        "תקף לרכישה היום: 24.11.2026\n"
        "20.12.26-31.12.26\n"
        "תיירים: ורשה, טירנה, לונדון\n"
    )
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        assert (
            guest.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": econ_only_text, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")

            strip_txt = browser.eval("(document.getElementById('btn-tuesday-deal')?.textContent || '').trim()")
            assert "3" in strip_txt
            assert "מחלקת תיירים" in strip_txt

            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal') && document.querySelectorAll('.tuesday-period-card').length === 1",
                "Economy-only modal open",
                timeout_ms=8000,
            )
            econ_only_dom = browser.eval(
                """
                (() => ({
                  hasRail: Boolean(document.querySelector('#tuesday-deal-modal .tuesday-cabin-rail')),
                  laneHeaderCount: document.querySelectorAll('#tuesday-deal-modal .tuesday-cabin-lane-header').length,
                  codes: Array.from(document.querySelectorAll('#tuesday-deal-modal .tuesday-dest-chip[data-tuesday-iata]')).map((b) => ({
                    iata: b.getAttribute('data-tuesday-iata'),
                    cabin: b.getAttribute('data-tuesday-cabin')
                  }))
                }))()
                """
            )
            assert econ_only_dom["hasRail"] is False
            assert econ_only_dom["laneHeaderCount"] == 0
            assert econ_only_dom["codes"] == [
                {"iata": "WAW", "cabin": "ECONOMY"},
                {"iata": "TIA", "cabin": "ECONOMY"},
                {"iata": "LON", "cabin": "ECONOMY"},
            ]

            # Now sync multi-cabin deal, filter to BUSINESS while open, then refresh back to Economy-only
            assert (
                guest.post(
                    "/api/v1/elal-tuesday-deal/sync",
                    json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
                ).status_code
                == 200
            )
            browser.eval("window.__fvpRefreshTuesdayDeal()")
            browser.wait_until(
                "Boolean(document.querySelector('#tuesday-deal-modal .tuesday-cabin-rail'))",
                "Cabin rail appeared after multi-cabin refresh",
                timeout_ms=8000,
            )
            browser.real_click(".tuesday-cabin-tab[data-tuesday-cabin-filter='BUSINESS']", after_ms=250)
            browser.wait_until(
                "document.querySelectorAll('.tuesday-period-card').length === 2",
                "Filtered to BUSINESS (2 cards)",
                timeout_ms=8000,
            )

            # Re-sync Economy-only deal while modal is STILL open & filtered on BUSINESS
            assert (
                guest.post(
                    "/api/v1/elal-tuesday-deal/sync",
                    json={"raw_text": econ_only_text, "ingestion_method": "browser_extension"},
                ).status_code
                == 200
            )
            browser.eval("window.__fvpRefreshTuesdayDeal()")
            browser.wait_until(
                "!document.querySelector('#tuesday-deal-modal .tuesday-cabin-rail') && document.querySelectorAll('.tuesday-period-card').length === 1",
                "Defensive reset restored Economy-only period card & hid rail",
                timeout_ms=8000,
            )
            recovered = browser.eval(
                """
                (() => ({
                  cabinFilter: window.FVP_BRIDGE.getState().tuesdayDealCabinFilter,
                  codes: Array.from(document.querySelectorAll('#tuesday-deal-modal .tuesday-dest-chip[data-tuesday-iata]'))
                    .map((b) => b.getAttribute('data-tuesday-iata'))
                }))()
                """
            )
            assert recovered["cabinFilter"] == "ALL"
            assert recovered["codes"] == ["WAW", "TIA", "LON"]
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
            chip_counts = browser.eval(
                """
                (() => ({
                  total: document.querySelectorAll('.tuesday-dest-chip[data-tuesday-iata]').length,
                  economy: document.querySelectorAll('.tuesday-dest-chip[data-tuesday-iata][data-tuesday-cabin="ECONOMY"]').length,
                  business: document.querySelectorAll('.tuesday-dest-chip[data-tuesday-iata][data-tuesday-cabin="BUSINESS"]').length
                }))()
                """
            )
            assert chip_counts == {"total": 23, "economy": 17, "business": 6}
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

            # 2. Navigate to /admin/analytics, open Settings tab, and verify Tuesday feature toggle is ON
            browser.navigate(f"{base_url}/admin/analytics?as_of=2026-11-24")
            browser.wait_until(
                "window.__fvpTest.vis('#atc-tab-settings')",
                "Admin analytics Settings tab visible",
                timeout_ms=12000,
            )
            browser.real_click("#atc-tab-settings", after_ms=250)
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

            # 4. Return to main planner on the same synced Tuesday -> banner AND inline admin panel MUST be hidden!
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "disabled")
            assert browser.eval("window.__fvpTest.vis('#tuesday-deal-strip')") is False
            assert browser.eval("Boolean(document.getElementById('admin-bonus-sync-panel'))") is False

            # 5. Re-open Admin Console from the main "Menu" dropdown (#btn-desktop-menu -> #btn-menu-admin)
            #    and re-enable Tuesday deal inside Settings -> returning to planner restores the banner!
            browser.real_click("#btn-desktop-menu", after_ms=220)
            browser.wait_until(
                "window.__fvpTest.vis('#btn-menu-admin')",
                "Admin menu entry visible inside main dropdown menu",
                timeout_ms=8000,
            )
            browser.real_click("#btn-menu-admin", after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#atc-tab-settings')",
                "Admin analytics Settings tab visible after clicking menu admin item",
                timeout_ms=12000,
            )
            browser.real_click("#atc-tab-settings", after_ms=250)
            browser.wait_until(
                "window.__fvpTest.vis('#atc-toggle-tuesday-deal') && window.__fvpTest.vis('#admin-bonus-sync-panel')",
                "Admin analytics Tuesday deal toggle and sync telemetry visible inside Settings tab",
                timeout_ms=10000,
            )
            assert browser.eval("document.getElementById('atc-toggle-tuesday-deal').getAttribute('aria-checked')") == "false"
            browser.real_click("#atc-toggle-tuesday-deal", after_ms=450)
            browser.wait_until(
                "(() => { const b = document.getElementById('atc-toggle-tuesday-deal'); return Boolean(b && b.getAttribute('aria-checked') === 'true'); })()",
                "Admin analytics Tuesday deal toggle switched back ON",
                timeout_ms=10000,
            )
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            assert browser.eval("window.__fvpTest.vis('#tuesday-deal-strip')") is True
            assert browser.js_errors() == []


def test_tuesday_r3_quick_click_populates_form_and_auto_searches() -> None:
    """Clicking any destination chip activates FLEXIBLE_RANGE over deal period (clamped to israel_date), sets cabin filter, auto-searches, and shows cabin+period notice & toast."""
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

        def _install_search_spy(browser: ChromeCDPSession) -> None:
            browser.eval(
                """
                (() => {
                  window.__searchPayloads = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = function(input, init) {
                    const url = typeof input === 'string' ? input : (input && input.url) || '';
                    if (url.includes('/api/v1/vacations/search') && init && typeof init.body === 'string') {
                      try {
                        window.__searchPayloads.push(JSON.parse(init.body));
                      } catch (_e) {
                        window.__searchPayloads.push({});
                      }
                    }
                    return origFetch(input, init);
                  };
                })()
                """
            )

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            browser.wait_until(
                "document.querySelector('#proposals-container') !== null",
                "initial SPA render settled",
                timeout_ms=15000,
            )
            browser.pump(500)
            _install_search_spy(browser)

            # 1. Click Vienna (VIE, BUSINESS) in 01.01.27-31.01.27 -> FLEXIBLE_RANGE + preferred_cabins=["BUSINESS"]
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal')",
                "Tuesday modal open for VIE Business quick-search",
                timeout_ms=8000,
            )
            browser.real_click(
                ".tuesday-period-card[data-period-start='2027-01-01'] "
                ".tuesday-dest-chip[data-tuesday-iata='VIE'][data-tuesday-cabin='BUSINESS']",
                after_ms=500,
            )
            browser.wait_until(
                "!window.__fvpTest.vis('#tuesday-deal-modal') && window.__searchPayloads.length >= 1",
                "Tuesday modal closed and Business FLEXIBLE_RANGE search auto-triggered for VIE",
                timeout_ms=10000,
            )
            browser.pump(300)

            form_vie = browser.eval(
                """
                (() => {
                  const st = window.FVP_BRIDGE.getState();
                  const sel = document.getElementById('select-destination');
                  const selectedCodes = sel ? Array.from(sel.selectedOptions).map((o) => o.value) : [];
                  const toastRoot = document.getElementById('m6-toast-root');
                  const toastTexts = toastRoot
                    ? Array.from(toastRoot.querySelectorAll('.m6-toast')).map((t) => t.textContent.trim())
                    : [];
                  const notice = document.getElementById('tuesday-prefilled-notice');
                  return {
                    mode: st.dateSelectionMode,
                    dateWindowMode: st.dateWindowMode,
                    flexWindowStart: st.flexWindowStart,
                    flexWindowEnd: st.flexWindowEnd,
                    selectedCabins: Array.isArray(st.selectedCabins) ? st.selectedCabins.slice() : st.selectedCabins,
                    selectedCodes,
                    depDate: document.getElementById('input-dep-date').value,
                    retDate: document.getElementById('input-ret-date').value,
                    userEditedManualDates: st.userEditedManualDates,
                    noticeVisible: window.__fvpTest.vis('#tuesday-prefilled-notice'),
                    noticeText: notice ? notice.textContent.trim() : '',
                    toastTexts,
                    lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                    searchCount: window.__searchPayloads.length
                  };
                })()
                """
            )
            assert form_vie["mode"] == "SPECIFIC_DATES"
            assert form_vie["dateWindowMode"] == "FLEXIBLE_RANGE"
            assert form_vie["flexWindowStart"] == "2027-01-01"
            assert form_vie["flexWindowEnd"] == "2027-01-31"
            assert form_vie["depDate"] == "2027-01-01"
            assert form_vie["retDate"] == "2027-01-31"
            assert form_vie["selectedCodes"] == ["VIE"]
            assert form_vie["selectedCabins"] == ["BUSINESS"]
            assert form_vie["userEditedManualDates"] is True
            assert form_vie["noticeVisible"] is True
            assert "וינה" in form_vie["noticeText"]
            assert "מחלקת עסקים" in form_vie["noticeText"]
            assert "1 בינואר – 31 בינואר 2027" in form_vie["noticeText"]
            assert "VIE" not in form_vie["noticeText"]
            assert form_vie["toastTexts"], "Expected toast on Tuesday quick-click"
            assert any("וינה" in t and "מחלקת עסקים" in t for t in form_vie["toastTexts"])
            assert form_vie["lastPayload"]["date_window_mode"] == "FLEXIBLE_RANGE"
            assert form_vie["lastPayload"]["specific_departure_date"] == "2027-01-01"
            assert form_vie["lastPayload"]["specific_return_date"] == "2027-01-31"
            assert form_vie["lastPayload"]["preferred_cabins"] == ["BUSINESS"]

            # 2. Click Warsaw (WAW, ECONOMY) in 20.12.26-31.12.26 -> switches to ECONOMY + FLEXIBLE_RANGE
            prev_calls = form_vie["searchCount"]
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.real_click(
                ".tuesday-period-card[data-period-start='2026-12-20'] "
                ".tuesday-dest-chip[data-tuesday-iata='WAW'][data-tuesday-cabin='ECONOMY']",
                after_ms=500,
            )
            browser.wait_until(
                f"window.__searchPayloads.length > {prev_calls}",
                "Economy FLEXIBLE_RANGE search auto-triggered for WAW",
                timeout_ms=10000,
            )
            form_waw = browser.eval(
                """
                (() => {
                  const st = window.FVP_BRIDGE.getState();
                  const sel = document.getElementById('select-destination');
                  const notice = document.getElementById('tuesday-prefilled-notice');
                  return {
                    dateWindowMode: st.dateWindowMode,
                    flexWindowStart: st.flexWindowStart,
                    flexWindowEnd: st.flexWindowEnd,
                    selectedCabins: Array.isArray(st.selectedCabins) ? st.selectedCabins.slice() : st.selectedCabins,
                    selectedCodes: sel ? Array.from(sel.selectedOptions).map((o) => o.value) : [],
                    noticeText: notice ? notice.textContent.trim() : '',
                    lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                    searchCount: window.__searchPayloads.length
                  };
                })()
                """
            )
            assert form_waw["dateWindowMode"] == "FLEXIBLE_RANGE"
            assert form_waw["flexWindowStart"] == "2026-12-20"
            assert form_waw["flexWindowEnd"] == "2026-12-31"
            assert form_waw["selectedCodes"] == ["WAW"]
            assert form_waw["selectedCabins"] == ["ECONOMY"]
            assert "ורשה" in form_waw["noticeText"]
            assert "מחלקת תיירים" in form_waw["noticeText"]
            assert "WAW" not in form_waw["noticeText"]
            assert form_waw["lastPayload"]["date_window_mode"] == "FLEXIBLE_RANGE"
            assert form_waw["lastPayload"]["specific_departure_date"] == "2026-12-20"
            assert form_waw["lastPayload"]["specific_return_date"] == "2026-12-31"
            assert form_waw["lastPayload"]["preferred_cabins"] == ["ECONOMY"]

            # 3. Verify Metro code quick-search: Paris (PAR, BUSINESS) in 01.02.27-28.02.27
            prev_calls2 = form_waw["searchCount"]
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.real_click(
                ".tuesday-period-card[data-period-start='2027-02-01'] "
                ".tuesday-dest-chip[data-tuesday-iata='PAR'][data-tuesday-cabin='BUSINESS']",
                after_ms=500,
            )
            browser.wait_until(
                f"window.__searchPayloads.length > {prev_calls2}",
                "Business FLEXIBLE_RANGE search auto-triggered for PAR",
                timeout_ms=10000,
            )
            form_par = browser.eval(
                """
                (() => {
                  const st = window.FVP_BRIDGE.getState();
                  const sel = document.getElementById('select-destination');
                  return {
                    selectedCodes: sel ? Array.from(sel.selectedOptions).map((o) => o.value) : [],
                    selectedCabins: Array.isArray(st.selectedCabins) ? st.selectedCabins.slice() : st.selectedCabins,
                    flexWindowStart: st.flexWindowStart,
                    flexWindowEnd: st.flexWindowEnd,
                    lastPayload: window.__searchPayloads.slice(-1)[0] || null
                  };
                })()
                """
            )
            assert form_par["selectedCodes"] == ["PAR"]
            assert form_par["selectedCabins"] == ["BUSINESS"]
            assert form_par["flexWindowStart"] == "2027-02-01"
            assert form_par["flexWindowEnd"] == "2027-02-28"
            assert form_par["lastPayload"]["preferred_cabins"] == ["BUSINESS"]
            assert form_par["lastPayload"]["date_window_mode"] == "FLEXIBLE_RANGE"

            # 4. Mid-period clamping: on Tuesday 2027-01-12, clicking Jan period (01.01.27-31.01.27) clamps start to 2027-01-12
            assert (
                guest.post(
                    "/api/v1/elal-tuesday-deal/sync",
                    json={
                        "deal_date": "2027-01-12",
                        "raw_text": FIXTURE_24_11_2026_TEXT,
                        "ingestion_method": "browser_extension",
                    },
                ).status_code
                == 200
            )
            browser.navigate(f"{base_url}/?as_of=2027-01-12")
            _wait_tuesday_strip_ready(browser, "active")
            browser.pump(350)
            _install_search_spy(browser)
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal')",
                "Tuesday modal open on 2027-01-12",
                timeout_ms=8000,
            )
            browser.real_click(
                ".tuesday-period-card[data-period-start='2027-01-01'] "
                ".tuesday-dest-chip[data-tuesday-iata='VIE'][data-tuesday-cabin='BUSINESS']",
                after_ms=500,
            )
            browser.wait_until(
                "!window.__fvpTest.vis('#tuesday-deal-modal') && window.__searchPayloads.length >= 1",
                "Clamped FLEXIBLE_RANGE search auto-triggered on 2027-01-12",
                timeout_ms=10000,
            )
            clamped = browser.eval(
                """
                (() => {
                  const st = window.FVP_BRIDGE.getState();
                  return {
                    dateWindowMode: st.dateWindowMode,
                    flexWindowStart: st.flexWindowStart,
                    flexWindowEnd: st.flexWindowEnd,
                    lastPayload: window.__searchPayloads.slice(-1)[0] || null
                  };
                })()
                """
            )
            assert clamped["dateWindowMode"] == "FLEXIBLE_RANGE"
            assert clamped["flexWindowStart"] == "2027-01-12"
            assert clamped["flexWindowEnd"] == "2027-01-31"
            assert clamped["lastPayload"]["date_window_mode"] == "FLEXIBLE_RANGE"
            assert clamped["lastPayload"]["specific_departure_date"] == "2027-01-12"
            assert clamped["lastPayload"]["specific_return_date"] == "2027-01-31"
            assert clamped["lastPayload"]["preferred_cabins"] == ["BUSINESS"]

            assert browser.js_errors() == []


def test_tuesday_visual_verification_desktop_mobile_rtl_ltr() -> None:
    """Visual & geometric check across Desktop (1440x900) and Mobile (390x844 & 360x800) in HE RTL & EN LTR across all 4 states."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        # Seed live VIE Business round-trip inside 2027-01-01..2027-01-31 (7 nights, Sun->Sun)
        assert (
            env.sync_roundtrip(
                "VIE",
                "2027-01-10",
                "2027-01-17",
                out_econ=0,
                in_econ=0,
                out_biz=2,
                in_biz=2,
                client=guest,
            ).status_code
            == 200
        )
        assert (
            guest.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        def _capture_four_states(
            browser: ChromeCDPSession,
            prefix: str,
            expected_dir: str,
            *,
            check_mobile_strip_height: bool = False,
        ) -> None:
            assert browser.eval("document.documentElement.getAttribute('dir')") == expected_dir
            if check_mobile_strip_height:
                mobile_strip_h = browser.eval(
                    "document.getElementById('btn-tuesday-deal').getBoundingClientRect().height"
                )
                assert mobile_strip_h >= 48, f"Expected mobile Tuesday strip >= 48px, got {mobile_strip_h}"

            # State 1: Active banner with unique destination count (12)
            _assert_clean_layout(browser, f"{prefix}-strip")
            _maybe_save_screenshot(browser, f"{prefix}_strip")

            # State 2: Modal in ALL mode with Cabin Selector Rail + Cabin Lanes
            browser.real_click("#btn-tuesday-deal", after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal') && document.querySelectorAll('.tuesday-period-card').length === 3",
                f"{prefix} modal ALL open",
                timeout_ms=8000,
            )
            _assert_clean_layout(browser, f"{prefix}-modal")
            _maybe_save_screenshot(browser, f"{prefix}_modal")

            # State 3: Modal filtered to BUSINESS (Dec hidden, 2 cards visible)
            browser.real_click(".tuesday-cabin-tab[data-tuesday-cabin-filter='BUSINESS']", after_ms=300)
            browser.wait_until(
                "document.querySelectorAll('.tuesday-period-card').length === 2",
                f"{prefix} modal BUSINESS filtered",
                timeout_ms=8000,
            )
            _assert_clean_layout(browser, f"{prefix}-modal-business")
            _maybe_save_screenshot(browser, f"{prefix}_modal_business")

            # State 4: Click VIE (BUSINESS) -> live Business results + .results-filter-chip + confirmation banner
            browser.real_click(
                ".tuesday-period-card[data-period-start='2027-01-01'] "
                ".tuesday-dest-chip[data-tuesday-iata='VIE'][data-tuesday-cabin='BUSINESS']",
                after_ms=500,
            )
            browser.wait_until(
                "!window.__fvpTest.vis('#tuesday-deal-modal') "
                "&& document.querySelectorAll('#proposals-container .proposal-card').length >= 1 "
                "&& Boolean(document.querySelector('.results-filter-chip')) "
                "&& window.__fvpTest.vis('#tuesday-prefilled-notice')",
                f"{prefix} live Business search results rendered",
                timeout_ms=15000,
            )
            browser.pump(300)
            res_info = browser.eval(
                """
                (() => ({
                  chipText: (document.querySelector('.results-filter-chip')?.textContent || '').trim(),
                  noticeText: (document.getElementById('tuesday-prefilled-notice')?.textContent || '').trim(),
                  dateWindowMode: window.FVP_BRIDGE.getState().dateWindowMode
                }))()
                """
            )
            assert res_info["dateWindowMode"] == "FLEXIBLE_RANGE"
            if expected_dir == "rtl":
                assert "עסקים" in res_info["chipText"]
                assert "מחלקת עסקים" in res_info["noticeText"]
            else:
                assert "Business" in res_info["chipText"]
                assert "Business Class" in res_info["noticeText"]
            _assert_clean_layout(browser, f"{prefix}-results-business")
            _maybe_save_screenshot(browser, f"{prefix}_results_business")

        def _switch_locale_desktop(browser: ChromeCDPSession) -> None:
            browser.wait_until(
                "window.__fvpTest.vis('#btn-header-locale')",
                "desktop header locale toggle visible",
                timeout_ms=6000,
            )
            browser.real_click("#btn-header-locale", after_ms=300)
            browser.wait_until(
                "document.documentElement.getAttribute('dir') === 'ltr'",
                "desktop switched to EN LTR",
                timeout_ms=6000,
            )
            browser.pump(200)

        def _switch_locale_mobile(browser: ChromeCDPSession) -> None:
            browser.wait_until(
                "window.__fvpTest.vis('#btn-header-locale')",
                "mobile header locale button visible",
                timeout_ms=6000,
            )
            browser.real_click("#btn-header-locale", after_ms=300)
            browser.wait_until(
                "document.documentElement.getAttribute('dir') === 'ltr'",
                "mobile switched to EN LTR",
                timeout_ms=6000,
            )
            browser.pump(200)

        # 1. Desktop 1440x900 — Hebrew RTL (+ waiting state) & English LTR
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            _capture_four_states(browser, "desktop_he_rtl", "rtl")

            # Non-Tuesday waiting state Desktop HE RTL (captured before toggling locale to EN)
            browser.navigate(f"{base_url}/?as_of=2026-11-30")
            _wait_tuesday_strip_ready(browser, "waiting")
            assert browser.eval("document.documentElement.getAttribute('dir')") == "rtl"
            _assert_clean_layout(browser, "desktop-he-waiting")
            _maybe_save_screenshot(browser, "desktop_he_rtl_waiting")

            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            _switch_locale_desktop(browser)
            _capture_four_states(browser, "desktop_en_ltr", "ltr")
            assert browser.js_errors() == []

        # 2. Mobile 390x844 — Hebrew RTL & English LTR
        with ChromeCDPSession(width=390, height=844) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            _capture_four_states(browser, "mobile_390_he_rtl", "rtl", check_mobile_strip_height=True)

            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            _switch_locale_mobile(browser)
            _capture_four_states(browser, "mobile_390_en_ltr", "ltr", check_mobile_strip_height=True)
            assert browser.js_errors() == []

        # 3. Mobile 360x800 — Hebrew RTL & English LTR
        with ChromeCDPSession(width=360, height=800) as browser:
            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            _capture_four_states(browser, "mobile_360_he_rtl", "rtl")

            browser.navigate(f"{base_url}/?as_of=2026-11-24")
            _wait_tuesday_strip_ready(browser, "active")
            _switch_locale_mobile(browser)
            _capture_four_states(browser, "mobile_360_en_ltr", "ltr")
            assert browser.js_errors() == []


def test_tuesday_deal_popup_round_trip_only_empty_state_refinements_and_oneway_fallback() -> None:
    """Tuesday Deal popup enforces round-trip only (`allow_one_way_fallback: false`),
    renders dedicated round-trip-only empty state (never shadowed by cabin filter),
    preserves `allow_one_way_fallback: false` across duration & sort refinements,
    resets on one-way fallback CTA or manual search, and never shows `-50% שלישי` on one-way cards.
    """
    from datetime import datetime, timezone
    from unittest.mock import patch

    tuesday_dt = datetime(2026, 11, 24, 10, 0, 0, tzinfo=timezone.utc)  # Tuesday in Asia/Jerusalem

    with M7TestEnv() as env:
        fc_user, _ = env.make_user_client(
            "tue.popup.rtonly@gmail.com",
            profile={"has_flycard": True, "adults_count": 2},
        )
        env.clear_all_bonus_rows()
        # 1. VIE Business in Jan 2027: ONLY OUTBOUND (no round-trip!) -> triggers Tuesday RT-only empty state
        # 2. WAW Economy in Jan 2027: multiple round-trips (short + week) -> allows in-place sort refinement
        # 3. FCO Economy in Jan 2027: round-trip for manual destination switch check
        assert (
            env.sync_flights(
                [
                    env.flight_row(
                        "VIE",
                        "2027-01-10",
                        "OUTBOUND",
                        economy_seats=0,
                        business_seats=2,
                    ),
                    env.flight_row("WAW", "2027-01-10", "OUTBOUND", flight_number="LY563", economy_seats="2+"),
                    env.flight_row("WAW", "2027-01-11", "OUTBOUND", flight_number="LY563", economy_seats="2+"),
                    env.flight_row("WAW", "2027-01-13", "INBOUND", flight_number="LY564", economy_seats="2+"),
                    env.flight_row("WAW", "2027-01-14", "INBOUND", flight_number="LY564", economy_seats="2+"),
                    env.flight_row("WAW", "2027-01-17", "INBOUND", flight_number="LY564", economy_seats="2+"),
                    env.flight_row("WAW", "2027-01-18", "INBOUND", flight_number="LY564", economy_seats="2+"),
                    env.flight_row("FCO", "2027-01-10", "OUTBOUND", economy_seats="2+"),
                    env.flight_row("FCO", "2027-01-17", "INBOUND", economy_seats="2+"),
                ],
                destinations=["VIE", "WAW", "FCO"],
                start_date="2027-01-01",
                end_date="2027-01-31",
                client=fc_user,
            ).status_code
            == 200
        )
        assert (
            fc_user.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with patch("backend.app.tuesday_deal_service.datetime") as mock_dt:
            mock_dt.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            mock_dt.now.return_value = tuesday_dt
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            mock_dt.strptime.side_effect = datetime.strptime

            with ChromeCDPSession(width=1440, height=900) as browser:
                browser.inject_session_cookie(base_url, fc_user)
                browser.navigate(f"{base_url}/?as_of=2026-11-24")
                _wait_tuesday_strip_ready(browser, "active")
                browser.wait_until(
                    "document.querySelector('#proposals-container') !== null",
                    "SPA booted",
                    timeout_ms=15000,
                )
                browser.pump(400)

                # Install fetch spy tracking both request payloads and settled responses
                browser.eval(
                    """
                    (() => {
                      window.__searchPayloads = [];
                      window.__searchSettled = 0;
                      const origFetch = window.fetch.bind(window);
                      window.fetch = function(input, init) {
                        const url = typeof input === 'string' ? input : (input && input.url) || '';
                        const isSearch = url.includes('/api/v1/vacations/search');
                        if (isSearch && init && typeof init.body === 'string') {
                          try {
                            window.__searchPayloads.push(JSON.parse(init.body));
                          } catch (_e) {
                            window.__searchPayloads.push({});
                          }
                        }
                        const p = origFetch(input, init);
                        if (isSearch && p && typeof p.finally === 'function') {
                          return p.finally(() => { window.__searchSettled += 1; });
                        }
                        return p;
                      };
                    })()
                    """
                )

                # 1. Click VIE (BUSINESS) in Tuesday popup (only one-way inventory exists, cabin filter active)
                browser.real_click("#btn-tuesday-deal", after_ms=300)
                browser.wait_until(
                    "window.__fvpTest.vis('#tuesday-deal-modal')",
                    "Tuesday modal opened",
                    timeout_ms=8000,
                )
                browser.real_click(
                    ".tuesday-period-card[data-period-start='2027-01-01'] "
                    ".tuesday-dest-chip[data-tuesday-iata='VIE'][data-tuesday-cabin='BUSINESS']",
                    after_ms=500,
                )
                browser.wait_until(
                    "!window.__fvpTest.vis('#tuesday-deal-modal') "
                    "&& window.__searchSettled >= 1 "
                    "&& !window.FVP_BRIDGE.getState().isSearching "
                    "&& window.__fvpTest.vis('[data-tuesday-fallback-oneway=\"true\"]')",
                    "Dedicated Tuesday round-trip-only empty state rendered with one-way fallback CTA",
                    timeout_ms=15000,
                )
                browser.pump(250)

                empty_he = browser.eval(
                    """
                    (() => ({
                      lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                      searchCount: window.__searchPayloads.length,
                      settledCount: window.__searchSettled,
                      cardCount: document.querySelectorAll('#proposals-container .proposal-card').length,
                      noticeVis: window.__fvpTest.vis('#tuesday-prefilled-notice'),
                      noticeText: (document.getElementById('tuesday-prefilled-notice')?.textContent || '').trim(),
                      emptyText: (document.querySelector('#proposals-container .awaiting-flights-showcase')?.textContent || '').replace(/\\s+/g, ' ').trim(),
                      hasFallbackBtn: window.__fvpTest.vis('[data-tuesday-fallback-oneway="true"]'),
                      hasShowAllCabinsBtn: window.__fvpTest.vis('#btn-empty-show-all-cabins'),
                      rtOnlyFlag: window.FVP_BRIDGE.getState().tuesdayDealRoundTripOnly
                    }))()
                    """
                )
                assert empty_he["lastPayload"]["allow_one_way_fallback"] is False, empty_he
                assert empty_he["lastPayload"]["preferred_cabins"] == ["BUSINESS"], empty_he
                assert empty_he["cardCount"] == 0, empty_he
                assert empty_he["rtOnlyFlag"] is True, empty_he
                assert empty_he["noticeVis"] is True, empty_he
                assert "הלוך־חזור בלבד" in empty_he["noticeText"], empty_he
                assert "מבצע יום שלישי · הלוך־חזור בלבד" in empty_he["emptyText"], empty_he
                assert "לא נמצאו טיסות הלוך־חזור במבצע" in empty_he["emptyText"], empty_he
                assert empty_he["hasFallbackBtn"] is True, empty_he
                assert empty_he["hasShowAllCabinsBtn"] is False, (
                    f"Cabin-filtered empty state must NOT shadow Tuesday round-trip-only empty state: {empty_he}"
                )
                _assert_clean_layout(browser, "tuesday-rt-only-empty-he")

                # Verify EN localization of notice & dedicated empty state, then switch back to HE
                browser.real_click("#btn-header-locale", after_ms=300)
                browser.wait_until(
                    "document.documentElement.getAttribute('dir') === 'ltr'",
                    "Switched to EN LTR",
                    timeout_ms=6000,
                )
                browser.pump(200)
                empty_en = browser.eval(
                    """
                    (() => ({
                      noticeText: (document.getElementById('tuesday-prefilled-notice')?.textContent || '').trim(),
                      emptyText: (document.querySelector('#proposals-container .awaiting-flights-showcase')?.textContent || '').replace(/\\s+/g, ' ').trim(),
                      hasFallbackBtn: window.__fvpTest.vis('[data-tuesday-fallback-oneway="true"]')
                    }))()
                    """
                )
                assert "round-trip only" in empty_en["noticeText"], empty_en
                assert "Tuesday Deal · Round-trip only" in empty_en["emptyText"], empty_en
                assert empty_en["hasFallbackBtn"] is True, empty_en
                _assert_clean_layout(browser, "tuesday-rt-only-empty-en")

                browser.real_click("#btn-header-locale", after_ms=300)
                browser.wait_until(
                    "document.documentElement.getAttribute('dir') === 'rtl'",
                    "Switched back to HE RTL",
                    timeout_ms=6000,
                )
                browser.pump(200)

                # 2. Adjusting duration (SHORT 2-4 nights) & clicking #btn-run-search on same Tuesday destination
                #    MUST preserve allow_one_way_fallback: false and #tuesday-prefilled-notice
                prev_settled = empty_he["settledCount"]
                browser.real_click('.flex-dur-pill[data-flex-dur="SHORT"]', after_ms=200)
                browser.real_click("#btn-run-search", after_ms=500)
                browser.wait_until(
                    f"window.__searchSettled > {prev_settled} && !window.FVP_BRIDGE.getState().isSearching",
                    "Duration refinement search settled",
                    timeout_ms=12000,
                )
                browser.pump(250)
                after_dur = browser.eval(
                    """
                    (() => ({
                      lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                      settledCount: window.__searchSettled,
                      noticeVis: window.__fvpTest.vis('#tuesday-prefilled-notice'),
                      rtOnlyFlag: window.FVP_BRIDGE.getState().tuesdayDealRoundTripOnly,
                      hasFallbackBtn: window.__fvpTest.vis('[data-tuesday-fallback-oneway="true"]')
                    }))()
                    """
                )
                assert after_dur["lastPayload"]["allow_one_way_fallback"] is False, after_dur
                assert after_dur["lastPayload"]["min_trip_nights"] == 2, after_dur
                assert after_dur["lastPayload"]["max_trip_nights"] == 4, after_dur
                assert after_dur["noticeVis"] is True, after_dur
                assert after_dur["rtOnlyFlag"] is True, after_dur
                assert after_dur["hasFallbackBtn"] is True, after_dur

                # 3. Clicking [data-tuesday-fallback-oneway="true"] clears tuesdayDealRoundTripOnly,
                #    sends allow_one_way_fallback: true, and displays VIE Business one-way card WITHOUT -50% badge
                prev_settled2 = after_dur["settledCount"]
                browser.real_click('[data-tuesday-fallback-oneway="true"]', after_ms=500)
                browser.wait_until(
                    f"window.__searchSettled > {prev_settled2} "
                    "&& !window.FVP_BRIDGE.getState().isSearching "
                    "&& document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
                    "One-way fallback search returned VIE one-way card",
                    timeout_ms=15000,
                )
                browser.pump(250)
                after_fallback = browser.eval(
                    """
                    (() => {
                      const card = document.querySelector('#proposals-container .proposal-card');
                      const cell = card ? card.querySelector('[data-kpi="bonus-points"]') : null;
                      return {
                        lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                        settledCount: window.__searchSettled,
                        rtOnlyFlag: window.FVP_BRIDGE.getState().tuesdayDealRoundTripOnly,
                        noticeVis: window.__fvpTest.vis('#tuesday-prefilled-notice'),
                        hasTuesdayBadge: Boolean(card && card.querySelector('.points-chip-tuesday')),
                        cardText: card ? card.textContent.replace(/\\s+/g, ' ').trim() : '',
                        tier: cell ? cell.getAttribute('data-points-tier') : null,
                        activePts: cell ? cell.getAttribute('data-active-points') : null
                      };
                    })()
                    """
                )
                assert after_fallback["lastPayload"]["allow_one_way_fallback"] is True, after_fallback
                assert after_fallback["rtOnlyFlag"] is False, after_fallback
                assert after_fallback["noticeVis"] is False, after_fallback
                assert after_fallback["hasTuesdayBadge"] is False, after_fallback
                assert "-50%" not in after_fallback["cardText"], after_fallback
                assert after_fallback["tier"] == "FLYCARD", after_fallback
                assert after_fallback["activePts"] == "36000", after_fallback
                _assert_clean_layout(browser, "tuesday-after-oneway-fallback")

                # 4. In-place refinement (sorting results) while in Tuesday Deal search preserves allow_one_way_fallback: false,
                #    while switching to a manual search resets to allow_one_way_fallback: true
                prev_settled3 = after_fallback["settledCount"]
                browser.real_click("#btn-tuesday-deal", after_ms=300)
                browser.wait_until(
                    "window.__fvpTest.vis('#tuesday-deal-modal')",
                    "Tuesday modal reopened for WAW round-trip test",
                    timeout_ms=8000,
                )
                browser.real_click(
                    ".tuesday-period-card[data-period-start='2027-01-01'] "
                    ".tuesday-dest-chip[data-tuesday-iata='WAW'][data-tuesday-cabin='ECONOMY']",
                    after_ms=500,
                )
                browser.wait_until(
                    f"window.__searchSettled > {prev_settled3} "
                    "&& !window.FVP_BRIDGE.getState().isSearching "
                    "&& document.querySelectorAll('#proposals-container .proposal-card').length >= 2 "
                    "&& window.__fvpTest.vis('#results-sort-bar')",
                    "WAW Tuesday Deal round-trip results & sort bar rendered",
                    timeout_ms=15000,
                )
                browser.pump(250)
                before_sort = browser.eval(
                    """
                    (() => ({
                      lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                      settledCount: window.__searchSettled
                    }))()
                    """
                )
                assert before_sort["lastPayload"]["allow_one_way_fallback"] is False, before_sort

                # Click sort bar -> in-place refinement MUST preserve allow_one_way_fallback: false & notice
                browser.real_click('#results-sort-bar [data-sort-by="POINTS_LOW_TO_HIGH"]', after_ms=500)
                browser.wait_until(
                    f"window.__searchSettled > {before_sort['settledCount']} "
                    "&& !window.FVP_BRIDGE.getState().isSearching "
                    "&& document.querySelector('#results-sort-bar [data-sort-by=\"POINTS_LOW_TO_HIGH\"]')?.getAttribute('aria-checked') === 'true'",
                    "In-place sort refinement settled",
                    timeout_ms=12000,
                )
                browser.pump(200)
                after_sort = browser.eval(
                    """
                    (() => ({
                      lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                      settledCount: window.__searchSettled,
                      rtOnlyFlag: window.FVP_BRIDGE.getState().tuesdayDealRoundTripOnly,
                      noticeVis: window.__fvpTest.vis('#tuesday-prefilled-notice')
                    }))()
                    """
                )
                assert after_sort["lastPayload"]["allow_one_way_fallback"] is False, after_sort
                assert after_sort["lastPayload"]["sort_by"] == "POINTS_LOW_TO_HIGH", after_sort
                assert after_sort["rtOnlyFlag"] is True, after_sort
                assert after_sort["noticeVis"] is True, after_sort

                # Switch to a manual search (different destination ROM) -> resets to allow_one_way_fallback: true
                browser.eval(
                    """
                    (() => {
                      const sel = document.getElementById('select-destination');
                      if (sel) {
                        Array.from(sel.options).forEach((o) => { o.selected = (o.value === 'ROM'); });
                        sel.dispatchEvent(new Event('change', { bubbles: true }));
                      }
                    })()
                    """
                )
                browser.pump(150)
                browser.real_click("#btn-run-search", after_ms=500)
                browser.wait_until(
                    f"window.__searchSettled > {after_sort['settledCount']} && !window.FVP_BRIDGE.getState().isSearching",
                    "Manual search after destination change settled",
                    timeout_ms=12000,
                )
                browser.pump(200)
                after_manual = browser.eval(
                    """
                    (() => ({
                      lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                      rtOnlyFlag: window.FVP_BRIDGE.getState().tuesdayDealRoundTripOnly,
                      noticeVis: window.__fvpTest.vis('#tuesday-prefilled-notice')
                    }))()
                    """
                )
                assert after_manual["lastPayload"]["allow_one_way_fallback"] is True, after_manual
                assert after_manual["rtOnlyFlag"] is False, after_manual
                assert after_manual["noticeVis"] is False, after_manual
                assert browser.js_errors() == []


def test_tuesday_deal_prefill_resets_on_cabin_dates_and_oneway_sort_regressions() -> None:
    """Permanent regression checks for Tuesday Deal round-trip state reset boundaries:
    1. Changing cabin away from the Tuesday prefill cabin (BUSINESS -> ECONOMY) and running search
       clears `tuesdayDealRoundTripOnly` & `#tuesday-prefilled-notice` and sends `allow_one_way_fallback: true`.
    2. Changing dates completely outside the Tuesday deal window and running search
       clears `tuesdayDealRoundTripOnly` & `#tuesday-prefilled-notice` and sends `allow_one_way_fallback: true`.
    3. Switching to One-Way tab (`#tab-mode-oneway`) and clicking a sort pill (`#results-sort-bar [data-sort-by]`)
       clears `#tuesday-prefilled-notice` and `tuesdayDealRoundTripOnly` (Decision 2).
    """
    from datetime import datetime, timezone
    from unittest.mock import patch

    tuesday_dt = datetime(2026, 11, 24, 10, 0, 0, tzinfo=timezone.utc)

    with M7TestEnv() as env:
        fc_user, _ = env.make_user_client(
            "tue.regressions@gmail.com",
            profile={"has_flycard": True, "adults_count": 2},
        )
        env.clear_all_bonus_rows()
        assert (
            env.sync_flights(
                [
                    env.flight_row("VIE", "2027-01-10", "OUTBOUND", economy_seats="2+", business_seats=2),
                    env.flight_row("WAW", "2027-01-10", "OUTBOUND", flight_number="LY563", economy_seats="2+"),
                    env.flight_row("WAW", "2027-01-11", "OUTBOUND", flight_number="LY563", economy_seats="2+"),
                    env.flight_row("WAW", "2027-01-17", "INBOUND", flight_number="LY564", economy_seats="2+"),
                    env.flight_row("WAW", "2027-01-18", "INBOUND", flight_number="LY564", economy_seats="2+"),
                    env.flight_row("WAW", "2027-05-03", "OUTBOUND", flight_number="LY563", economy_seats="2+"),
                ],
                destinations=["VIE", "WAW"],
                start_date="2027-01-01",
                end_date="2027-05-31",
                client=fc_user,
            ).status_code
            == 200
        )
        assert (
            fc_user.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with patch("backend.app.tuesday_deal_service.datetime") as mock_dt:
            mock_dt.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            mock_dt.now.return_value = tuesday_dt
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            mock_dt.strptime.side_effect = datetime.strptime

            with ChromeCDPSession(width=1440, height=900) as browser:
                browser.inject_session_cookie(base_url, fc_user)
                browser.navigate(f"{base_url}/?as_of=2026-11-24")
                _wait_tuesday_strip_ready(browser, "active")
                browser.wait_until(
                    "document.querySelector('#proposals-container') !== null",
                    "SPA booted",
                    timeout_ms=15000,
                )
                browser.pump(350)

                browser.eval(
                    """
                    (() => {
                      window.__searchPayloads = [];
                      window.__searchSettled = 0;
                      const origFetch = window.fetch.bind(window);
                      window.fetch = function(input, init) {
                        const url = typeof input === 'string' ? input : (input && input.url) || '';
                        const isSearch = url.includes('/api/v1/vacations/search');
                        if (isSearch && init && typeof init.body === 'string') {
                          try {
                            window.__searchPayloads.push(JSON.parse(init.body));
                          } catch (_e) {
                            window.__searchPayloads.push({});
                          }
                        }
                        const p = origFetch(input, init);
                        if (isSearch && p && typeof p.finally === 'function') {
                          return p.finally(() => { window.__searchSettled += 1; });
                        }
                        return p;
                      };
                    })()
                    """
                )

                # --- Regression 1: Changing cabin away from Tuesday prefill cabin (BUSINESS -> ECONOMY) ---
                browser.real_click("#btn-tuesday-deal", after_ms=300)
                browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal open", timeout_ms=8000)
                browser.real_click(
                    ".tuesday-period-card[data-period-start='2027-01-01'] "
                    ".tuesday-dest-chip[data-tuesday-iata='VIE'][data-tuesday-cabin='BUSINESS']",
                    after_ms=500,
                )
                browser.wait_until(
                    "window.__searchSettled >= 1 && !window.FVP_BRIDGE.getState().isSearching "
                    "&& window.__fvpTest.vis('#tuesday-prefilled-notice')",
                    "VIE Business Tuesday search settled",
                    timeout_ms=15000,
                )
                prev_settled = int(browser.eval("window.__searchSettled"))
                is_drawer_open = browser.eval(
                    "Boolean(document.getElementById('search-secondary-drawer') && !document.getElementById('search-secondary-drawer').hidden)"
                )
                if not is_drawer_open:
                    browser.real_click("#btn-toggle-search-filters", after_ms=250)
                browser.wait_until(
                    "Boolean(document.getElementById('search-secondary-drawer') && !document.getElementById('search-secondary-drawer').hidden)",
                    "Filters drawer open",
                    timeout_ms=8000,
                )
                # Switch cabin from BUSINESS to ECONOMY
                browser.real_click("#cabin-filter-selector [data-cabin='ECONOMY']", after_ms=150)
                browser.real_click("#cabin-filter-selector [data-cabin='BUSINESS']", after_ms=150)
                browser.real_click("#btn-run-search", after_ms=500)
                browser.wait_until(
                    f"window.__searchSettled > {prev_settled} && !window.FVP_BRIDGE.getState().isSearching",
                    "Cabin-changed search settled",
                    timeout_ms=15000,
                )
                browser.pump(200)
                after_cabin_change = browser.eval(
                    """
                    (() => ({
                      lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                      settledCount: window.__searchSettled,
                      rtOnlyFlag: window.FVP_BRIDGE.getState().tuesdayDealRoundTripOnly,
                      noticeVis: window.__fvpTest.vis('#tuesday-prefilled-notice')
                    }))()
                    """
                )
                assert after_cabin_change["lastPayload"]["allow_one_way_fallback"] is True, after_cabin_change
                assert after_cabin_change["lastPayload"]["preferred_cabins"] == ["ECONOMY"], after_cabin_change
                assert after_cabin_change["rtOnlyFlag"] is False, after_cabin_change
                assert after_cabin_change["noticeVis"] is False, after_cabin_change

                # --- Regression 2: Changing dates completely outside Tuesday deal window ---
                prev_settled2 = after_cabin_change["settledCount"]
                browser.real_click("#btn-tuesday-deal", after_ms=300)
                browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal open for WAW", timeout_ms=8000)
                browser.real_click(
                    ".tuesday-period-card[data-period-start='2027-01-01'] "
                    ".tuesday-dest-chip[data-tuesday-iata='WAW'][data-tuesday-cabin='ECONOMY']",
                    after_ms=500,
                )
                browser.wait_until(
                    f"window.__searchSettled > {prev_settled2} "
                    "&& !window.FVP_BRIDGE.getState().isSearching "
                    "&& window.__fvpTest.vis('#tuesday-prefilled-notice')",
                    "WAW Economy Tuesday search settled",
                    timeout_ms=15000,
                )
                prev_settled3 = int(browser.eval("window.__searchSettled"))
                browser.real_click("#btn-dw-mode-exact", after_ms=200)
                browser.eval(
                    """
                    (() => {
                      const dep = document.getElementById('input-dep-date');
                      const ret = document.getElementById('input-ret-date');
                      dep.value = '2027-05-03';
                      ret.value = '2027-05-10';
                      dep.dispatchEvent(new Event('input', { bubbles: true }));
                      dep.dispatchEvent(new Event('change', { bubbles: true }));
                      ret.dispatchEvent(new Event('input', { bubbles: true }));
                      ret.dispatchEvent(new Event('change', { bubbles: true }));
                    })()
                    """
                )
                browser.pump(150)
                browser.real_click("#btn-run-search", after_ms=500)
                browser.wait_until(
                    f"window.__searchSettled > {prev_settled3} && !window.FVP_BRIDGE.getState().isSearching",
                    "Out-of-window date search settled",
                    timeout_ms=15000,
                )
                browser.pump(200)
                after_date_change = browser.eval(
                    """
                    (() => ({
                      lastPayload: window.__searchPayloads.slice(-1)[0] || null,
                      settledCount: window.__searchSettled,
                      rtOnlyFlag: window.FVP_BRIDGE.getState().tuesdayDealRoundTripOnly,
                      noticeVis: window.__fvpTest.vis('#tuesday-prefilled-notice')
                    }))()
                    """
                )
                assert after_date_change["lastPayload"]["allow_one_way_fallback"] is True, after_date_change
                assert after_date_change["rtOnlyFlag"] is False, after_date_change
                assert after_date_change["noticeVis"] is False, after_date_change

                # --- Regression 3: Switching to One-Way tab and clicking a sort pill clears #tuesday-prefilled-notice ---
                prev_settled4 = after_date_change["settledCount"]
                browser.real_click("#btn-tuesday-deal", after_ms=300)
                browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal open for WAW sort", timeout_ms=8000)
                browser.real_click(
                    ".tuesday-period-card[data-period-start='2027-01-01'] "
                    ".tuesday-dest-chip[data-tuesday-iata='WAW'][data-tuesday-cabin='ECONOMY']",
                    after_ms=500,
                )
                browser.wait_until(
                    f"window.__searchSettled > {prev_settled4} "
                    "&& !window.FVP_BRIDGE.getState().isSearching "
                    "&& window.__fvpTest.vis('#tuesday-prefilled-notice') "
                    "&& window.__fvpTest.vis('#results-sort-bar')",
                    "WAW Tuesday search with sort bar & notice ready",
                    timeout_ms=15000,
                )
                prev_settled5 = int(browser.eval("window.__searchSettled"))
                browser.real_click("#tab-mode-oneway", after_ms=200)
                browser.real_click('#results-sort-bar [data-sort-by="POINTS_LOW_TO_HIGH"]', after_ms=500)
                browser.wait_until(
                    f"window.__searchSettled > {prev_settled5} && !window.FVP_BRIDGE.getState().isSearching",
                    "Sort click in One-Way tab settled",
                    timeout_ms=15000,
                )
                browser.pump(200)
                after_ow_sort = browser.eval(
                    """
                    (() => ({
                      rtOnlyFlag: window.FVP_BRIDGE.getState().tuesdayDealRoundTripOnly,
                      noticeVis: window.__fvpTest.vis('#tuesday-prefilled-notice')
                    }))()
                    """
                )
                assert after_ow_sort["rtOnlyFlag"] is False, after_ow_sort
                assert after_ow_sort["noticeVis"] is False, after_ow_sort
                assert browser.js_errors() == []



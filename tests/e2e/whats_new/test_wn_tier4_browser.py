"""Tier 4 Real Headless-Chrome Browser E2E Tests for Feature 1 ("What's New").

Pure pytest module — ZERO unittest.TestCase subclasses.
Uses a local ChromeCDPSession subclass without modifying tests/e2e/m7_upgrade/harness.py.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any, Optional

from tests.e2e.m7_upgrade.harness import (
    ChromeCDPSession,
    M7TestEnv,
    _CDP_HELPER_LIB_JS,
)
from tests.e2e.prod_improvements.helpers import assert_desktop_zone_nav_left_aligned

HEBREW_RE = re.compile(r"[\u0590-\u05ff]")
REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_top_whats_new_entry() -> dict[str, Any]:
    data = json.loads((REPO_ROOT / "frontend/public/whats_new.json").read_text(encoding="utf-8"))
    entries = data["entries"]
    assert entries and entries[0]["id"] == "tuesday-deal-multi-cabin", f"Unexpected newest entry: {entries[:2]}"
    return entries[0]


def _expected_en_banner_title(title_en: str) -> str:
    clean = str(title_en or "").strip()
    if re.match(r"^[A-Z][a-z]", clean):
        return clean[0].lower() + clean[1:]
    return clean


class WhatsNewCDPSession(ChromeCDPSession):
    """ChromeCDPSession extension supporting real Service Worker activation and CDP 404 stubbing."""

    def __init__(
        self,
        width: int = 1440,
        height: int = 900,
        *,
        enable_real_sw: bool = False,
        whats_new_status_404: bool = False,
    ) -> None:
        self._enable_real_sw = bool(enable_real_sw)
        self._whats_new_status_404 = bool(whats_new_status_404)
        self._console_api_errors: list[str] = []
        super().__init__(width=width, height=height)
        if self._whats_new_status_404:
            self.call(
                "Fetch.enable",
                {
                    "patterns": [
                        {"urlPattern": "*/whats_new.json*", "requestStage": "Request"},
                    ]
                },
            )

    def call(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if (
            self._enable_real_sw
            and method == "Page.addScriptToEvaluateOnNewDocument"
            and isinstance(params, dict)
            and "source" in params
        ):
            # Strip ONLY the navigator.serviceWorker.register stub so real /sw.js activates cleanly
            src = str(params["source"])
            patched = re.sub(
                r"try\s*\{\s*if\s*\(\s*navigator\.serviceWorker\s*\)[\s\S]*?catch\s*\(_\)\s*\{\}",
                "/* real serviceWorker enabled */",
                src,
                count=1,
            )
            assert "/* real serviceWorker enabled */" in patched, "Failed to strip SW stub"
            params = {**params, "source": patched}
        return super().call(method, params)

    def _handle_event(self, ev: dict[str, Any]) -> None:
        method = ev.get("method")
        params = ev.get("params") or {}
        if method == "Fetch.requestPaused" and self._whats_new_status_404:
            req_id = params.get("requestId")
            if req_id:
                body_b64 = base64.b64encode(b"Not Found").decode("ascii")
                self._msg_id += 1
                self._ws_send(
                    {
                        "id": self._msg_id,
                        "method": "Fetch.fulfillRequest",
                        "params": {
                            "requestId": req_id,
                            "responseCode": 404,
                            "responseHeaders": [
                                {"name": "Content-Type", "value": "text/plain; charset=utf-8"},
                                {"name": "Cache-Control", "value": "no-cache"},
                            ],
                            "body": body_b64,
                        },
                    }
                )
            return

        if method == "Runtime.consoleAPICalled":
            if params.get("type") == "error":
                args = params.get("args") or []
                msg = " ".join(str(a.get("value") or a.get("description") or "") for a in args)
                self._console_api_errors.append(msg)
            return

        if method == "Log.entryAdded" and self._whats_new_status_404:
            entry = params.get("entry") or {}
            url = str(entry.get("url") or "")
            source = str(entry.get("source") or "")
            if source == "network" and "/whats_new.json" in url:
                # Chromium always emits a browser-level network log entry for HTTP 404
                return

        super()._handle_event(ev)

    def normal_reload(self, *, timeout_ms: int = 15000) -> None:
        """Reload with ignoreCache=False so an active Service Worker keeps controlling the page."""
        self.call("Page.reload", {"ignoreCache": False})
        self.wait_until("document.readyState === 'complete'", "normal reload", timeout_ms=timeout_ms)
        self.eval(_CDP_HELPER_LIB_JS)

    def console_api_errors(self) -> list[str]:
        return list(self._console_api_errors)


def _wait_whats_new_ready(browser: ChromeCDPSession) -> None:
    browser.wait_until(
        "Boolean(window.FVP_WHATS_NEW && window.FVP_WHATS_NEW.getState().initialized)",
        "FVP_WHATS_NEW initialized",
        timeout_ms=10000,
    )


def _assert_zero_errors(browser: WhatsNewCDPSession) -> None:
    assert browser.js_errors() == [], f"Unexpected JS/CDP errors: {browser.js_errors()}"
    assert browser.console_api_errors() == [], (
        f"Unexpected console.error calls: {browser.console_api_errors()}"
    )


def test_wn_t4_first_visit_seeds_seen_key_and_reload_stays_clean() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with WhatsNewCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            _wait_whats_new_ready(browser)

            state = browser.eval(
                """(() => ({
                  seen: localStorage.getItem('fvp_whats_new_seen_v1'),
                  btnVis: window.__fvpTest.vis('#btn-whats-new'),
                  dotVis: window.__fvpTest.vis('#whats-new-dot'),
                  bannerVis: window.__fvpTest.vis('#whats-new-banner'),
                  btnText: (document.querySelector('#btn-whats-new')?.textContent || '').trim(),
                }))()"""
            )
            assert state["btnVis"] is True
            assert state["btnText"] == "מה חדש"
            assert "🛫" not in state["btnText"]
            assert state["dotVis"] is False
            assert state["bannerVis"] is False
            assert state["seen"] == "tuesday-deal-multi-cabin"

            # Reloading in the same visit must stay clean (no dot, no banner)
            browser.normal_reload()
            _wait_whats_new_ready(browser)
            after_reload = browser.eval(
                """(() => ({
                  seen: localStorage.getItem('fvp_whats_new_seen_v1'),
                  dotVis: window.__fvpTest.vis('#whats-new-dot'),
                  bannerVis: window.__fvpTest.vis('#whats-new-banner'),
                }))()"""
            )
            assert after_reload["seen"] == "tuesday-deal-multi-cabin"
            assert after_reload["dotVis"] is False
            assert after_reload["bannerVis"] is False
            _assert_zero_errors(browser)


def test_wn_t4_returning_visitor_with_older_seen_key_and_dialog_clears_unread() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with WhatsNewCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            _wait_whats_new_ready(browser)

            # Simulate returning visitor who previously saw only the oldest entry
            browser.eval("localStorage.setItem('fvp_whats_new_seen_v1', 'award-available-guide')")
            browser.normal_reload()
            _wait_whats_new_ready(browser)

            returning = browser.eval(
                """(() => ({
                  dotVis: window.__fvpTest.vis('#whats-new-dot'),
                  bannerVis: window.__fvpTest.vis('#whats-new-banner'),
                  bannerText: (document.querySelector('#whats-new-banner')?.textContent || '').trim(),
                  seenBeforeOpen: localStorage.getItem('fvp_whats_new_seen_v1'),
                }))()"""
            )
            top_entry = _load_top_whats_new_entry()
            assert returning["dotVis"] is True
            assert returning["bannerVis"] is True
            assert f"חדש: {top_entry['title_he']}" in returning["bannerText"]
            assert "הבנתי" in returning["bannerText"]
            assert returning["seenBeforeOpen"] == "award-available-guide"

            # Opening dialog clears dot & banner and updates seen key to newest entry
            browser.real_click("#btn-whats-new", after_ms=250)
            opened = browser.eval(
                """(() => ({
                  dialogOpen: Boolean(document.querySelector('#whats-new-dialog')?.open),
                  title: (document.querySelector('#whats-new-dialog-title')?.textContent || '').trim(),
                  rowCount: document.querySelectorAll('#whats-new-board-list .wn-board-row').length,
                  dotVis: window.__fvpTest.vis('#whats-new-dot'),
                  bannerVis: window.__fvpTest.vis('#whats-new-banner'),
                  seenAfterOpen: localStorage.getItem('fvp_whats_new_seen_v1'),
                }))()"""
            )
            assert opened["dialogOpen"] is True
            assert opened["title"] == "מה חדש ב-breezyflights"
            assert opened["rowCount"] == 9
            assert opened["dotVis"] is False
            assert opened["bannerVis"] is False
            assert opened["seenAfterOpen"] == "tuesday-deal-multi-cabin"
            _assert_zero_errors(browser)


def test_wn_t4_returning_launch_visitor_real_service_worker() -> None:
    """Load state 2: real /sw.js controls the page, no seen key -> launch visitor sees dot & banner."""
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with WhatsNewCDPSession(width=1440, height=900, enable_real_sw=True) as browser:
            # Load 1: fresh visitor, real /sw.js registers, activates, and claims the client
            browser.navigate(f"{base_url}/")
            _wait_whats_new_ready(browser)
            browser.wait_until(
                "Boolean(navigator.serviceWorker && navigator.serviceWorker.controller)",
                "real service worker controller claimed",
                timeout_ms=10000,
            )

            # First load must NOT have seen SW controller at boot (no race false positive!)
            load1 = browser.eval(
                """(() => ({
                  hadSwAtBoot: window.FVP_WHATS_NEW.getState().hadSwControllerAtBoot,
                  dotVis: window.__fvpTest.vis('#whats-new-dot'),
                  bannerVis: window.__fvpTest.vis('#whats-new-banner'),
                }))()"""
            )
            assert load1["hadSwAtBoot"] is False
            assert load1["dotVis"] is False
            assert load1["bannerVis"] is False

            # Simulate an existing pre-launch user: SW already controls origin, no seen key in storage
            browser.eval("localStorage.removeItem('fvp_whats_new_seen_v1')")
            browser.normal_reload()
            _wait_whats_new_ready(browser)

            launch_state = browser.eval(
                """(() => ({
                  hasControllerNow: Boolean(navigator.serviceWorker && navigator.serviceWorker.controller),
                  hadSwAtBoot: window.FVP_WHATS_NEW.getState().hadSwControllerAtBoot,
                  dotVis: window.__fvpTest.vis('#whats-new-dot'),
                  bannerVis: window.__fvpTest.vis('#whats-new-banner'),
                  seenKey: localStorage.getItem('fvp_whats_new_seen_v1'),
                }))()"""
            )
            assert launch_state["hasControllerNow"] is True
            assert launch_state["hadSwAtBoot"] is True
            assert launch_state["dotVis"] is True
            assert launch_state["bannerVis"] is True
            # Key is NOT written until user opens dialog or clicks "הבנתי"
            assert launch_state["seenKey"] is None
            _assert_zero_errors(browser)


def test_wn_t4_dismiss_banner_and_signout_preserves_seen_key() -> None:
    with M7TestEnv() as env:
        user_client, _sess = env.make_user_client("wn_signout@gmail.com", display_name="Test User")
        base_url, _ = env.start_live_server()

        with WhatsNewCDPSession(width=1440, height=900, enable_real_sw=True) as browser:
            browser.inject_session_cookie(base_url, user_client)
            browser.navigate(f"{base_url}/")
            _wait_whats_new_ready(browser)
            browser.wait_until(
                "Boolean(navigator.serviceWorker && navigator.serviceWorker.controller)",
                "SW controller active",
                timeout_ms=10000,
            )

            # Force returning-visitor banner, then click "הבנתי"
            browser.eval("localStorage.setItem('fvp_whats_new_seen_v1', 'award-available-guide')")
            browser.normal_reload()
            _wait_whats_new_ready(browser)
            assert browser.eval("window.__fvpTest.vis('#whats-new-banner')") is True

            browser.real_click("#btn-whats-new-dismiss", after_ms=200)
            after_dismiss = browser.eval(
                """(() => ({
                  bannerVis: window.__fvpTest.vis('#whats-new-banner'),
                  dotVis: window.__fvpTest.vis('#whats-new-dot'),
                  seen: localStorage.getItem('fvp_whats_new_seen_v1'),
                }))()"""
            )
            assert after_dismiss["bannerVis"] is False
            assert after_dismiss["dotVis"] is False
            assert after_dismiss["seen"] == "tuesday-deal-multi-cabin"

            # Sign out through real UI (#btn-header-account -> #btn-signout)
            browser.wait_until("window.__fvpTest.vis('#btn-header-account')", "account button visible")
            browser.real_click("#btn-header-account", after_ms=200)
            browser.wait_until("window.__fvpTest.vis('#btn-signout')", "signout button visible")
            browser.real_click("#btn-signout", after_ms=400)
            browser.wait_until("window.__fvpTest.vis('#btn-header-auth')", "guest auth button visible")

            # Seen key MUST survive scrubBrowserClientState()
            assert browser.eval("localStorage.getItem('fvp_whats_new_seen_v1')") == "tuesday-deal-multi-cabin"

            # Reloading after sign-out must NOT re-announce old entries even though SW controls page
            browser.normal_reload()
            _wait_whats_new_ready(browser)
            after_signout_reload = browser.eval(
                """(() => ({
                  bannerVis: window.__fvpTest.vis('#whats-new-banner'),
                  dotVis: window.__fvpTest.vis('#whats-new-dot'),
                  seen: localStorage.getItem('fvp_whats_new_seen_v1'),
                }))()"""
            )
            assert after_signout_reload["bannerVis"] is False
            assert after_signout_reload["dotVis"] is False
            assert after_signout_reload["seen"] == "tuesday-deal-multi-cabin"

            # Also verify signing out when key was absent leaves it absent (never synthesized)
            user_client2, _ = env.make_user_client("wn_signout2@gmail.com", display_name="Test User 2")
            browser.inject_session_cookie(base_url, user_client2)
            browser.normal_reload()
            _wait_whats_new_ready(browser)
            browser.wait_until("window.__fvpTest.vis('#btn-header-account')", "account button visible 2")
            browser.eval("localStorage.removeItem('fvp_whats_new_seen_v1')")
            browser.real_click("#btn-header-account", after_ms=200)
            browser.wait_until("window.__fvpTest.vis('#btn-signout')", "signout button visible 2")
            browser.real_click("#btn-signout", after_ms=400)
            browser.wait_until("window.__fvpTest.vis('#btn-header-auth')", "guest auth button visible 2")
            assert browser.eval("localStorage.getItem('fvp_whats_new_seen_v1')") is None
            _assert_zero_errors(browser)


def test_wn_t4_dialog_ctas_no_cta_for_award_guide_and_escape_focus() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with WhatsNewCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            _wait_whats_new_ready(browser)

            # Open desktop filters drawer FIRST, then open What's New dialog and press Escape:
            # Escape must close ONLY the dialog, leave drawer open, and restore focus to #btn-whats-new
            browser.real_click("#btn-toggle-search-filters", after_ms=200)
            assert browser.eval("window.__fvpTest.vis('#search-secondary-drawer')") is True

            browser.real_click("#btn-whats-new", after_ms=250)
            assert browser.eval("Boolean(document.querySelector('#whats-new-dialog')?.open)") is True

            # Verify award-available-guide has ZERO CTA button, and the 3 others have exact actions
            cta_map = browser.eval(
                """(() => {
                  const rows = Array.from(document.querySelectorAll('#whats-new-board-list .wn-board-row'));
                  return rows.map((row) => ({
                    id: row.getAttribute('data-entry-id'),
                    action: row.querySelector('.wn-row-cta')?.getAttribute('data-wn-action') || null,
                  }));
                })()"""
            )
            assert cta_map == [
                {"id": "tuesday-deal-multi-cabin", "action": None},
                {"id": "demand-heatmap", "action": None},
                {"id": "smart-search-weekends", "action": None},
                {"id": "flexible-range-search", "action": None},
                {"id": "feedback-report", "action": "OPEN_FEEDBACK"},
                {"id": "one-way-search", "action": "OPEN_ONE_WAY_SEARCH"},
                {"id": "cabin-filter", "action": "OPEN_CABIN_FILTER"},
                {"id": "one-click-alert", "action": "OPEN_ALERTS"},
                {"id": "award-available-guide", "action": None},
            ]

            # Dispatch real Escape key via CDP
            browser.call(
                "Input.dispatchKeyEvent",
                {"type": "keyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27},
            )
            browser.call(
                "Input.dispatchKeyEvent",
                {"type": "keyUp", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27},
            )
            browser.pump(200)
            after_esc = browser.eval(
                """(() => ({
                  dialogOpen: Boolean(document.querySelector('#whats-new-dialog')?.open),
                  drawerStillOpen: window.__fvpTest.vis('#search-secondary-drawer'),
                  activeId: document.activeElement?.id || null,
                }))()"""
            )
            assert after_esc["dialogOpen"] is False
            assert after_esc["drawerStillOpen"] is True
            assert after_esc["activeId"] == "btn-whats-new"

            # Close filters drawer so we can test OPEN_CABIN_FILTER CTA cleanly
            browser.real_click("#btn-toggle-search-filters", after_ms=200)
            assert browser.eval("window.__fvpTest.vis('#search-secondary-drawer')") is False

            # 1. OPEN_CABIN_FILTER CTA
            browser.real_click("#btn-whats-new", after_ms=250)
            browser.real_click('#whats-new-dialog [data-wn-action="OPEN_CABIN_FILTER"]', after_ms=250)
            after_cabin = browser.eval(
                """(() => ({
                  dialogOpen: Boolean(document.querySelector('#whats-new-dialog')?.open),
                  drawerVis: window.__fvpTest.vis('#search-secondary-drawer'),
                  cabinFocused: Boolean(document.querySelector('#cabin-filter-selector')?.contains(document.activeElement)),
                }))()"""
            )
            assert after_cabin["dialogOpen"] is False
            assert after_cabin["drawerVis"] is True
            assert after_cabin["cabinFocused"] is True

            # 2. OPEN_ONE_WAY_SEARCH CTA
            browser.real_click("#btn-whats-new", after_ms=250)
            browser.real_click('#whats-new-dialog [data-wn-action="OPEN_ONE_WAY_SEARCH"]', after_ms=250)
            after_ow = browser.eval(
                """(() => ({
                  dialogOpen: Boolean(document.querySelector('#whats-new-dialog')?.open),
                  owSelected: document.querySelector('#tab-mode-oneway')?.getAttribute('aria-selected'),
                  owDirVis: window.__fvpTest.vis('#controls-one-way-direction'),
                }))()"""
            )
            assert after_ow["dialogOpen"] is False
            assert after_ow["owSelected"] == "true"
            assert after_ow["owDirVis"] is True

            # 3. OPEN_ALERTS CTA (opens Hunter view), then verify OPEN_ONE_WAY_SEARCH from dedicated view!
            browser.real_click("#btn-whats-new", after_ms=250)
            browser.real_click('#whats-new-dialog [data-wn-action="OPEN_ALERTS"]', after_ms=300)
            after_alerts = browser.eval(
                """(() => ({
                  dialogOpen: Boolean(document.querySelector('#whats-new-dialog')?.open),
                  dedicatedActive: document.body.classList.contains('m6-dedicated-active'),
                  urlSearch: window.location.search,
                }))()"""
            )
            assert after_alerts["dialogOpen"] is False
            assert after_alerts["dedicatedActive"] is True
            assert "view=hunter" in after_alerts["urlSearch"]

            # From dedicated Hunter view, OPEN_CABIN_FILTER must close dedicated workspace and open cabin drawer
            browser.real_click("#btn-whats-new", after_ms=250)
            browser.real_click('#whats-new-dialog [data-wn-action="OPEN_CABIN_FILTER"]', after_ms=300)
            after_back = browser.eval(
                """(() => ({
                  dedicatedActive: document.body.classList.contains('m6-dedicated-active'),
                  drawerVis: window.__fvpTest.vis('#search-secondary-drawer'),
                }))()"""
            )
            assert after_back["dedicatedActive"] is False
            assert after_back["drawerVis"] is True
            _assert_zero_errors(browser)


def test_wn_t4_mobile_more_sheet_dock_invariants_and_360_cta_above_dock() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with WhatsNewCDPSession(width=390, height=844) as browser:
            browser.set_viewport(390, 844, mobile=True, dpr=2)
            browser.navigate(f"{base_url}/")
            _wait_whats_new_ready(browser)

            # Make visitor returning so mobile dots appear
            browser.eval("localStorage.setItem('fvp_whats_new_seen_v1', 'award-available-guide')")
            browser.normal_reload()
            _wait_whats_new_ready(browser)

            mobile_state = browser.eval(
                """(() => {
                  const dock = document.querySelector('#mobile-thumb-dock');
                  const visControls = Array.from(dock.querySelectorAll('button, a')).filter((el) => window.__fvpTest.vis(el));
                  const dockDot = document.querySelector('#whats-new-mobile-dot');
                  return {
                    desktopBtnVis: window.__fvpTest.vis('#btn-whats-new'),
                    dockCount: visControls.length,
                    dockIds: visControls.map((el) => el.id),
                    dockDotTag: dockDot?.tagName || null,
                    dockDotVis: window.__fvpTest.vis('#whats-new-mobile-dot'),
                    headerHeight: document.querySelector('#app-header')?.getBoundingClientRect().height || 0,
                  };
                })()"""
            )
            assert mobile_state["desktopBtnVis"] is False
            assert mobile_state["dockCount"] == 4
            assert set(mobile_state["dockIds"]) == {
                "btn-mobile-dock-search",
                "btn-mobile-dock-results",
                "btn-mobile-dock-saved",
                "btn-mobile-dock-more",
            }
            assert mobile_state["dockDotTag"] == "SPAN"
            assert mobile_state["dockDotVis"] is True
            assert mobile_state["headerHeight"] <= 68

            # Open "More" sheet -> verify #btn-mobile-more-whats-new -> click it -> sheet closes & dialog opens
            browser.real_click("#btn-mobile-dock-more", after_ms=250)
            sheet_state = browser.eval(
                """(() => ({
                  sheetVis: window.__fvpTest.vis('#mobile-more-sheet'),
                  wnItemVis: window.__fvpTest.vis('#btn-mobile-more-whats-new'),
                  wnItemDotVis: window.__fvpTest.vis('#whats-new-mobile-more-dot'),
                }))()"""
            )
            assert sheet_state["sheetVis"] is True
            assert sheet_state["wnItemVis"] is True
            assert sheet_state["wnItemDotVis"] is True

            browser.real_click("#btn-mobile-more-whats-new", after_ms=250)
            after_open = browser.eval(
                """(() => {
                  const dlg = document.querySelector('#whats-new-dialog');
                  const surface = document.querySelector('.wn-dialog-surface');
                  const r = surface ? surface.getBoundingClientRect() : null;
                  return {
                    sheetVis: window.__fvpTest.vis('#mobile-more-sheet'),
                    dialogOpen: Boolean(dlg?.open),
                    dockDotVis: window.__fvpTest.vis('#whats-new-mobile-dot'),
                    surfaceBottom: r ? r.bottom : 0,
                    viewportHeight: window.innerHeight,
                  };
                })()"""
            )
            assert after_open["sheetVis"] is False
            assert after_open["dialogOpen"] is True
            assert after_open["dockDotVis"] is False
            # Bottom-sheet alignment on mobile
            assert abs(after_open["surfaceBottom"] - after_open["viewportHeight"]) <= 4

            # Close dialog and verify 360x640 primary CTA remains above mobile dock
            browser.real_click("#btn-whats-new-close", after_ms=200)
            browser.set_viewport(360, 640, mobile=True, dpr=2)
            browser.pump(200)
            geo360 = browser.eval(
                """(() => {
                  const cta = document.querySelector('#btn-run-search')?.getBoundingClientRect();
                  const dock = document.querySelector('#mobile-thumb-dock')?.getBoundingClientRect();
                  return {
                    ctaBottom: cta ? cta.bottom : 9999,
                    dockTop: dock ? dock.top : 0,
                    overflowX: document.documentElement.scrollWidth - window.innerWidth,
                  };
                })()"""
            )
            assert geo360["ctaBottom"] <= geo360["dockTop"] + 1
            assert geo360["overflowX"] <= 1
            _assert_zero_errors(browser)


def test_wn_t4_locale_switch_he_en_zero_hebrew_in_en() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with WhatsNewCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            _wait_whats_new_ready(browser)

            # Set returning state so banner + dot + dialog all render
            browser.eval("localStorage.setItem('fvp_whats_new_seen_v1', 'award-available-guide')")
            browser.normal_reload()
            _wait_whats_new_ready(browser)

            # Switch to English via desktop menu -> #btn-toggle-locale
            browser.real_click("#btn-desktop-menu", after_ms=200)
            browser.real_click("#btn-toggle-locale", after_ms=250)

            en_before_dialog = browser.eval(
                """(() => ({
                  lang: document.documentElement.getAttribute('lang'),
                  btnText: (document.querySelector('#btn-whats-new')?.textContent || '').trim(),
                  dotAria: document.querySelector('#whats-new-dot')?.getAttribute('aria-label') || '',
                  bannerText: (document.querySelector('#whats-new-banner')?.textContent || '').trim(),
                  dismissText: (document.querySelector('#btn-whats-new-dismiss')?.textContent || '').trim(),
                }))()"""
            )
            top_entry = _load_top_whats_new_entry()
            assert en_before_dialog["lang"] == "en"
            assert en_before_dialog["btnText"] == "What's new"
            assert en_before_dialog["dotAria"] == "New update available"
            assert (
                f"New: {_expected_en_banner_title(top_entry['title_en'])}"
                in en_before_dialog["bannerText"]
            )
            assert en_before_dialog["dismissText"] == "Got it"
            assert not HEBREW_RE.search(en_before_dialog["btnText"])
            assert not HEBREW_RE.search(en_before_dialog["dotAria"])
            assert not HEBREW_RE.search(en_before_dialog["bannerText"])

            # Open dialog in English and confirm zero Hebrew in visible text and aria-labels
            browser.real_click("#btn-whats-new", after_ms=250)
            en_dialog = browser.eval(
                """(() => {
                  const dlg = document.querySelector('#whats-new-dialog');
                  const badges = Array.from(dlg.querySelectorAll('.wn-status-badge')).map((el) => el.textContent.trim());
                  return {
                    title: (document.querySelector('#whats-new-dialog-title')?.textContent || '').trim(),
                    closeAria: document.querySelector('#btn-whats-new-close')?.getAttribute('aria-label') || '',
                    text: (dlg?.textContent || '').trim(),
                    badges,
                  };
                })()"""
            )
            assert en_dialog["title"] == "What's new on breezyflights"
            assert en_dialog["closeAria"] == "Close"
            assert "New" in en_dialog["badges"]
            assert "Improved" in en_dialog["badges"]
            assert not HEBREW_RE.search(en_dialog["text"])
            assert not HEBREW_RE.search(en_dialog["closeAria"])

            # Close dialog, switch back to Hebrew, verify Hebrew copy returns cleanly
            browser.real_click("#btn-whats-new-close", after_ms=200)
            browser.real_click("#btn-desktop-menu", after_ms=200)
            browser.real_click("#btn-toggle-locale", after_ms=250)
            he_back = browser.eval(
                """(() => ({
                  lang: document.documentElement.getAttribute('lang'),
                  btnText: (document.querySelector('#btn-whats-new')?.textContent || '').trim(),
                }))()"""
            )
            assert he_back["lang"] == "he"
            assert he_back["btnText"] == "מה חדש"
            _assert_zero_errors(browser)


def test_wn_t4_desktop_geometry_header_alignment_and_zero_shift() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with WhatsNewCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            _wait_whats_new_ready(browser)

            # Force returning state so banner is visible in #zone-results
            browser.eval("localStorage.setItem('fvp_whats_new_seen_v1', 'award-available-guide')")
            browser.normal_reload()
            _wait_whats_new_ready(browser)
            assert browser.eval("window.__fvpTest.vis('#whats-new-banner')") is True

            # Existing desktop zone nav alignment contract at 1440px
            assert_desktop_zone_nav_left_aligned(browser, 1440)

            before_dismiss = browser.eval(
                """(() => {
                  const r = (sel) => {
                    const el = document.querySelector(sel);
                    if (!el) return null;
                    const b = el.getBoundingClientRect();
                    return { x: b.left, y: b.top, w: b.width, h: b.height };
                  };
                  return {
                    header: r('#app-header'),
                    hero: r('#vacation-hero'),
                    tuesday: r('#tuesday-deal-strip'),
                    search: r('#zone-search'),
                  };
                })()"""
            )
            assert before_dismiss["header"]["h"] <= 68

            # Dismiss banner and confirm 0px shift on header, hero, tuesday strip, and search form
            browser.real_click("#btn-whats-new-dismiss", after_ms=200)
            assert browser.eval("window.__fvpTest.vis('#whats-new-banner')") is False

            after_dismiss = browser.eval(
                """(() => {
                  const r = (sel) => {
                    const el = document.querySelector(sel);
                    if (!el) return null;
                    const b = el.getBoundingClientRect();
                    return { x: b.left, y: b.top, w: b.width, h: b.height };
                  };
                  return {
                    header: r('#app-header'),
                    hero: r('#vacation-hero'),
                    tuesday: r('#tuesday-deal-strip'),
                    search: r('#zone-search'),
                  };
                })()"""
            )
            for key in ("header", "hero", "tuesday", "search"):
                for axis in ("x", "y", "w", "h"):
                    diff = abs(before_dismiss[key][axis] - after_dismiss[key][axis])
                    assert diff <= 0.5, f"Element {key}.{axis} shifted by {diff}px on banner toggle"
            _assert_zero_errors(browser)


def test_wn_t4_graceful_degradation_on_404_and_network_block() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()

        # Case 1: HTTP 404 via CDP Fetch interception
        with WhatsNewCDPSession(width=1440, height=900, whats_new_status_404=True) as browser:
            browser.navigate(f"{base_url}/")
            browser.pump(400)
            dom_404 = browser.eval(
                """(() => ({
                  initialized: Boolean(window.FVP_WHATS_NEW && window.FVP_WHATS_NEW.getState().initialized),
                  btn: Boolean(document.querySelector('#btn-whats-new')),
                  dot: Boolean(document.querySelector('#whats-new-dot')),
                  mobileBtn: Boolean(document.querySelector('#btn-mobile-more-whats-new')),
                  mobileDot: Boolean(document.querySelector('#whats-new-mobile-dot')),
                  banner: Boolean(document.querySelector('#whats-new-banner')),
                  dialog: Boolean(document.querySelector('#whats-new-dialog')),
                }))()"""
            )
            assert all(v is False for v in dom_404.values()), f"Expected empty DOM on 404: {dom_404}"
            _assert_zero_errors(browser)

        # Case 2: Network failure via Network.setBlockedURLs
        with WhatsNewCDPSession(width=1440, height=900) as browser:
            browser.call(
                "Network.setBlockedURLs",
                {"urls": ["*fonts.googleapis.com*", "*fonts.gstatic.com*", "*/whats_new.json*"]},
            )
            browser.navigate(f"{base_url}/")
            browser.pump(400)
            dom_blk = browser.eval(
                """(() => ({
                  initialized: Boolean(window.FVP_WHATS_NEW && window.FVP_WHATS_NEW.getState().initialized),
                  btn: Boolean(document.querySelector('#btn-whats-new')),
                  dot: Boolean(document.querySelector('#whats-new-dot')),
                  banner: Boolean(document.querySelector('#whats-new-banner')),
                  dialog: Boolean(document.querySelector('#whats-new-dialog')),
                }))()"""
            )
            assert all(v is False for v in dom_blk.values()), f"Expected empty DOM on block: {dom_blk}"
            _assert_zero_errors(browser)

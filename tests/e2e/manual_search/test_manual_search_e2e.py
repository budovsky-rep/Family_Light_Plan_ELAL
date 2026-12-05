"""Black-box Browser E2E Tests for Manual Search (R1), Dirty 'Update Results' CTA (R2),
and Immediate Shortcut Exceptions (R3).

Pure `pytest` functions ONLY (ZERO `unittest.TestCase` classes) so `tests/e2e/run_e2e.py`
continues collecting the exact 400 legacy tests undisturbed.
Uses isolated temporary SQLite databases via `M7TestEnv` and headless Chrome CDP via
`ChromeCDPSession`, with ZERO external network traffic.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_RET,
    ChromeCDPSession,
    M7TestEnv,
    open_search_filters_drawer,
    toggle_locale_via_ui,
)
from tests.e2e.prod_improvements.helpers import (
    cdp_move_mouse,
    cdp_settle_and_assert_clean,
    sync_dest_roundtrip,
    wait_spa_boot,
)
from tests.test_elal_tuesday_deal import FIXTURE_24_11_2026_TEXT


# ---------------------------------------------------------------------------
# Black-Box Helpers
# ---------------------------------------------------------------------------
def _install_network_spy(browser: ChromeCDPSession) -> None:
    """Spy on `window.fetch` for `/api/v1/vacations/search` and `/api/v1/elal-bonus/sync`."""
    browser.eval(
        """
        (() => {
          window.__msSearchRequests = [];
          window.__msSyncRequests = [];
          if (window.__msFetchInstalled) return true;
          window.__msFetchInstalled = true;
          const origFetch = window.fetch.bind(window);
          window.fetch = function(input, init) {
            try {
              const url = typeof input === 'string' ? input : (input && input.url) || '';
              const method = ((init && init.method) || 'GET').toUpperCase();
              let parsedBody = null;
              if (init && typeof init.body === 'string') {
                try { parsedBody = JSON.parse(init.body); } catch (_e) {}
              }
              if (method === 'POST' && url.includes('/api/v1/vacations/search')) {
                window.__msSearchRequests.push({ url, method, body: parsedBody, ts: Date.now() });
              } else if (method === 'POST' && url.includes('/api/v1/elal-bonus/sync')) {
                window.__msSyncRequests.push({ url, method, body: parsedBody, ts: Date.now() });
              }
            } catch (_e) {}
            return origFetch.apply(this, arguments);
          };
          return true;
        })()
        """
    )


def _search_requests(browser: ChromeCDPSession) -> list[dict[str, Any]]:
    return list(browser.eval("window.__msSearchRequests || []") or [])


def _sync_requests(browser: ChromeCDPSession) -> list[dict[str, Any]]:
    return list(browser.eval("window.__msSyncRequests || []") or [])


def _count_search_executed_rows(db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.execute(
            "SELECT COUNT(*) FROM usage_events WHERE event_type = 'search_executed'"
        )
        row = cur.fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def _wait_fonts_and_raf(browser: ChromeCDPSession) -> None:
    browser.eval(
        """
        (async () => {
          if (document.fonts && document.fonts.ready) {
            try { await document.fonts.ready; } catch (_e) {}
          }
          await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
          return true;
        })()
        """
    )


_DESKTOP_CHROME_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
_MOBILE_CHROME_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)


def _set_real_browser_ua(browser: ChromeCDPSession, *, mobile: bool = False) -> None:
    """Use a non-headless Chrome UA so backend analytics_service persists real `search_executed` rows."""
    browser.call(
        "Network.setUserAgentOverride",
        {"userAgent": _MOBILE_CHROME_UA if mobile else _DESKTOP_CHROME_UA},
    )


def _park_pointer(browser: ChromeCDPSession) -> None:
    """Move virtual cursor to top-left corner so stray :hover does not sit on #btn-run-search."""
    cdp_move_mouse(browser, 2, 2, after_ms=60)


def _save_judge_screenshot(browser: ChromeCDPSession, stem: str) -> None:
    """Capture clean screenshot for Agent-as-Judge when `FVP_E2E_SCREENSHOT_DIR` is set."""
    _park_pointer(browser)
    _wait_fonts_and_raf(browser)
    browser.capture_screenshot(stem, full_page=False)


def _inspect_cta(browser: ChromeCDPSession) -> dict[str, Any]:
    _park_pointer(browser)
    return dict(
        browser.eval(
            """
            (() => {
              const btn = document.getElementById('btn-run-search');
              if (!btn) return { found: false };
              const cs = getComputedStyle(btn);
              const rect = btn.getBoundingClientRect();
              const dock = document.getElementById('mobile-thumb-dock');
              const dockVis = Boolean(
                dock && !dock.hidden && getComputedStyle(dock).display !== 'none' && dock.getBoundingClientRect().height > 0
              );
              const dockRect = dockVis ? dock.getBoundingClientRect() : null;

              // Measure text line wrapping on the pure text leaf
              let lineCount = 1;
              try {
                const range = document.createRange();
                range.selectNodeContents(btn);
                const rects = Array.from(range.getClientRects()).filter((r) => r.width > 0.5 && r.height > 0.5);
                if (rects.length > 0) {
                  const uniqueTops = [];
                  for (const r of rects) {
                    if (!uniqueTops.some((t) => Math.abs(t - r.top) <= 3)) {
                      uniqueTops.push(r.top);
                    }
                  }
                  lineCount = uniqueTops.length;
                }
              } catch (_e) {}

              return {
                found: true,
                visible: window.__fvpTest.vis('#btn-run-search'),
                hasDirtyClass: btn.classList.contains('is-search-dirty'),
                dataDirty: btn.getAttribute('data-search-dirty'),
                text: (btn.textContent || '').replace(/\\s+/g, ' ').trim(),
                ariaLabel: btn.getAttribute('aria-label'),
                childElementCount: btn.childElementCount,
                backgroundImage: cs.backgroundImage,
                color: cs.color,
                scrollWidth: btn.scrollWidth,
                clientWidth: btn.clientWidth,
                width: rect.width,
                height: rect.height,
                top: rect.top,
                bottom: rect.bottom,
                lineCount,
                dir: document.documentElement.getAttribute('dir'),
                lang: document.documentElement.getAttribute('lang'),
                docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                dockVis,
                dockTop: dockRect ? dockRect.top : null,
                overlapsDock: Boolean(dockRect && rect.bottom > dockRect.top + 1 && rect.top < dockRect.bottom - 1),
              };
            })()
            """
        )
    )


def _assert_dirty_visual_and_geometry(
    cta: dict[str, Any],
    *,
    expected_text: str,
    context: str,
    check_dock_clearance: bool = False,
) -> None:
    assert cta["found"] is True and cta["visible"] is True, f"[{context}] CTA missing/hidden: {cta}"
    assert cta["hasDirtyClass"] is True, f"[{context}] Expected .is-search-dirty: {cta}"
    assert cta["dataDirty"] == "true", f"[{context}] Expected data-search-dirty='true': {cta}"
    assert cta["text"] == expected_text, f"[{context}] Expected text {expected_text!r}, got {cta['text']!r}"
    assert cta["childElementCount"] == 0, f"[{context}] #btn-run-search MUST remain a pure text leaf: {cta}"
    assert cta["ariaLabel"] and cta["ariaLabel"].startswith(expected_text), (
        f"[{context}] WCAG 2.5.3 Label in Name violation on aria-label: {cta['ariaLabel']!r}"
    )
    bg_img = str(cta["backgroundImage"] or "")
    assert "rgb(246, 190, 79)" in bg_img and "rgb(229, 160, 36)" in bg_img, (
        f"[{context}] Expected Marigold Brass gradient rgb(246, 190, 79) -> rgb(229, 160, 36), got: {bg_img!r}"
    )
    assert cta["color"] == "rgb(11, 31, 58)", (
        f"[{context}] Expected Flight-Deck ink rgb(11, 31, 58), got: {cta['color']!r}"
    )
    assert cta["scrollWidth"] <= cta["clientWidth"] + 1, f"[{context}] CTA text overflow: {cta}"
    assert cta["lineCount"] == 1, f"[{context}] CTA text wrapped onto {cta['lineCount']} lines: {cta}"
    assert cta["height"] >= 44.0, f"[{context}] CTA height < 44px touch target: {cta}"
    assert cta["docOverflow"] <= 0, f"[{context}] Document horizontal overflow: {cta}"
    if check_dock_clearance and cta["dockVis"]:
        assert cta["overlapsDock"] is False, f"[{context}] Dirty CTA overlaps .mobile-thumb-dock: {cta}"


def _assert_clean_cta(cta: dict[str, Any], *, expected_text: str, context: str) -> None:
    assert cta["found"] is True, f"[{context}] CTA missing: {cta}"
    assert cta["hasDirtyClass"] is False, f"[{context}] Expected NO .is-search-dirty: {cta}"
    assert cta["dataDirty"] in (None, "false"), f"[{context}] Expected data-search-dirty!='true': {cta}"
    assert cta["text"] == expected_text, f"[{context}] Expected clean text {expected_text!r}, got {cta['text']!r}"
    assert cta["ariaLabel"] is None, f"[{context}] Clean CTA should remove override aria-label: {cta}"
    assert cta["childElementCount"] == 0, f"[{context}] #btn-run-search MUST remain a pure text leaf: {cta}"


def _set_specific_dates(browser: ChromeCDPSession, dep: str, ret: str) -> None:
    browser.real_click("#tab-mode-specific", after_ms=160)
    browser.eval(
        f"""
        (() => {{
          const d = document.getElementById('input-dep-date');
          const r = document.getElementById('input-ret-date');
          if (d) {{ d.value = {json.dumps(dep)}; d.dispatchEvent(new Event('change', {{ bubbles: true }})); }}
          if (r) {{ r.value = {json.dumps(ret)}; r.dispatchEvent(new Event('change', {{ bubbles: true }})); }}
          return true;
        }})()
        """
    )
    browser.pump(120)


def _open_dest_picker(browser: ChromeCDPSession) -> None:
    if not browser.vis("#dest-picker-popover"):
        browser.real_click("#btn-dest-picker-toggle", after_ms=180)
        browser.wait_until(
            "window.__fvpTest.vis('#dest-picker-popover')",
            "#dest-picker-popover visible",
            timeout_ms=6000,
        )


def _seed_standard_inventory(env: M7TestEnv, guest: Any) -> None:
    env.clear_all_bonus_rows()
    for dest, out_biz, in_biz in (
        ("FCO", 2, 2),
        ("ATH", 2, 2),
        ("LHR", 2, 2),
        ("CDG", 0, 0),
    ):
        resp = sync_dest_roundtrip(
            env,
            dest,
            CLEAN_DEP,
            CLEAN_RET,
            out_econ="2+",
            in_econ="2+",
            out_biz=out_biz,
            in_biz=in_biz,
            client=guest,
        )
        assert resp.status_code == 200, f"Sync failed for {dest}: {resp.status_code} {resp.text}"


# ===========================================================================
# R1: Zero Auto-Search Before & After First Search (Desktop & Mobile)
# ===========================================================================
def test_r1_no_auto_search_desktop_and_mobile_all_controls() -> None:
    """R1: Changing destinations, filters, holiday, dates, one-way flex, or travelers
    NEVER fires `POST /api/v1/vacations/search` or records `search_executed` until
    the user explicitly clicks `#btn-run-search` — before AND after the first search,
    uniformly on desktop (1440x900) and mobile (390x844).
    """
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        _seed_standard_inventory(env, guest)
        base_url, _ = env.start_live_server()

        # -------------------------------------------------------------------
        # Part A: Desktop 1440x900 (before first search AND after first search)
        # -------------------------------------------------------------------
        with ChromeCDPSession(width=1440, height=900) as browser:
            _set_real_browser_ua(browser, mobile=False)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_network_spy(browser)
            browser.pump(300)

            assert len(_search_requests(browser)) == 0, "SPA boot must not auto-search"
            assert _count_search_executed_rows(env.db_path) == 0

            # --- Phase 1: BEFORE first search — exercise every destination & filter control ---
            # 1a. Destinations: data-dest-option, data-dest-quick, btn-dest-popover-done,
            #     data-remove-dest, btn-dest-clear-all, btn-dest-popover-reset, select-destination change
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="ROM"]', after_ms=140)
            browser.real_click('[data-dest-quick="ATH"]', after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=180)
            browser.real_click('.dest-chip[data-remove-dest="ATH"]', after_ms=140)
            browser.real_click("#btn-dest-clear-all", after_ms=140)
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="LON"]', after_ms=140)
            browser.real_click("#btn-dest-popover-reset", after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=140)
            browser.eval(
                """
                (() => {
                  const sel = document.getElementById('select-destination');
                  if (sel) {
                    Array.from(sel.options).forEach((o) => { o.selected = o.value === 'ROM'; });
                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                    Array.from(sel.options).forEach((o) => { o.selected = o.value === 'ANYWHERE'; });
                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                  }
                  return true;
                })()
                """
            )
            browser.pump(160)

            # 1b. Filters (Specific Dates + Workplace 0-children):
            #     workday-budget-presets, input-max-workdays-off, btn-clear-workdays-budget,
            #     date-flex-presets, data-vacation-type, cabin-filter
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            open_search_filters_drawer(browser)
            browser.real_click('#workday-budget-presets [data-budget-preset="2"]', after_ms=140)
            browser.eval(
                """
                (() => {
                  const inp = document.getElementById('input-max-workdays-off');
                  if (inp) {
                    inp.value = '4';
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                    inp.dispatchEvent(new Event('change', { bubbles: true }));
                  }
                  return true;
                })()
                """
            )
            browser.pump(120)
            browser.eval("document.getElementById('btn-clear-workdays-budget')?.click(); true")
            browser.pump(120)
            browser.real_click('#date-flex-presets [data-flex-preset="4"]', after_ms=140)
            browser.real_click('#date-flex-presets [data-flex-preset="0"]', after_ms=140)
            browser.real_click('[data-vacation-type="URBAN_CULTURE"]', after_ms=140)
            browser.real_click('[data-vacation-type="ANY"]', after_ms=140)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=140)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=140)

            # 1c. Holiday mode + #select-direct-holiday + #duration-presets
            browser.real_click("#tab-mode-holiday", after_ms=160)
            browser.eval(
                """
                (() => {
                  const sel = document.getElementById('select-direct-holiday');
                  if (sel && sel.options.length > 1) {
                    sel.selectedIndex = 1;
                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                  }
                  return true;
                })()
                """
            )
            browser.pump(120)
            open_search_filters_drawer(browser)
            browser.real_click('#duration-presets [data-duration-preset="SHORT"]', after_ms=140)

            # 1d. One-Way mode + #ow-flex-pills
            browser.real_click("#tab-mode-oneway", after_ms=160)
            browser.real_click('#ow-flex-pills button[data-ow-flex="1"]', after_ms=140)
            browser.real_click("#tab-mode-specific", after_ms=160)
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)

            # 1e. Travelers (childless Workplace mode: adults stepper + close with ✕)
            browser.real_click("#btn-open-profile-sheet", after_ms=200)
            browser.wait_until("window.__fvpTest.vis('#zone-profile')", "profile sheet open", timeout_ms=6000)
            browser.real_click(".btn-stepper-adults-plus", after_ms=140)
            browser.real_click(".btn-stepper-adults-minus", after_ms=140)
            browser.real_click("#btn-close-profile-sheet", after_ms=180)

            browser.pump(350)
            assert len(_search_requests(browser)) == 0, (
                f"Expected 0 auto-searches before first search, got: {_search_requests(browser)}"
            )
            assert _count_search_executed_rows(env.db_path) == 0, "Expected 0 search_executed rows before first search"
            # Before first search, CTA MUST NOT enter dirty state
            cta_before = _inspect_cta(browser)
            _assert_clean_cta(cta_before, expected_text="✈️ מצא לי חופשות", context="desktop_before_first_search")

            # --- Phase 2: Explicit click on #btn-run-search executes EXACTLY 1 search ---
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "(window.__msSearchRequests || []).length === 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 2",
                "first manual search completed with results",
                timeout_ms=12000,
            )
            assert len(_search_requests(browser)) == 1
            assert _count_search_executed_rows(env.db_path) == 1

            # --- Phase 3: AFTER first search — exercise every control again, assert ZERO auto-searches ---
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="ROM"]', after_ms=140)
            browser.real_click('[data-dest-quick="ATH"]', after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=180)
            browser.real_click('.dest-chip[data-remove-dest="ATH"]', after_ms=140)
            browser.real_click("#btn-dest-clear-all", after_ms=140)
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="LON"]', after_ms=140)
            browser.real_click("#btn-dest-popover-reset", after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=140)
            browser.eval(
                """
                (() => {
                  const sel = document.getElementById('select-destination');
                  if (sel) {
                    Array.from(sel.options).forEach((o) => { o.selected = o.value === 'ATH'; });
                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                  }
                  return true;
                })()
                """
            )
            browser.pump(120)

            open_search_filters_drawer(browser)
            browser.real_click('#workday-budget-presets [data-budget-preset="2"]', after_ms=140)
            browser.eval(
                """
                (() => {
                  const inp = document.getElementById('input-max-workdays-off');
                  if (inp) {
                    inp.value = '4';
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                    inp.dispatchEvent(new Event('change', { bubbles: true }));
                  }
                  return true;
                })()
                """
            )
            browser.pump(100)
            browser.eval("document.getElementById('btn-clear-workdays-budget')?.click(); true")
            browser.pump(100)
            browser.real_click('#date-flex-presets [data-flex-preset="4"]', after_ms=140)
            browser.real_click('[data-vacation-type="URBAN_CULTURE"]', after_ms=140)
            browser.real_click('[data-vacation-type="ANY"]', after_ms=140)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=140)

            # Holiday + duration presets
            browser.real_click("#tab-mode-holiday", after_ms=160)
            browser.eval(
                """
                (() => {
                  const sel = document.getElementById('select-direct-holiday');
                  if (sel && sel.options.length > 1) {
                    sel.selectedIndex = 1;
                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                  }
                  return true;
                })()
                """
            )
            browser.pump(120)
            open_search_filters_drawer(browser)
            browser.real_click('#duration-presets [data-duration-preset="SHORT"]', after_ms=140)

            # One-Way flex
            browser.real_click("#tab-mode-oneway", after_ms=160)
            browser.real_click('#ow-flex-pills button[data-ow-flex="7"]', after_ms=140)

            # Back to Specific Dates + travelers (both childless AND with child, closed via ✕)
            browser.real_click("#tab-mode-specific", after_ms=160)
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            browser.real_click("#btn-open-profile-sheet", after_ms=200)
            browser.real_click(".btn-stepper-adults-plus", after_ms=120)
            browser.real_click("#btn-close-profile-sheet", after_ms=160)
            # Also add a child and close via ✕
            browser.real_click("#btn-open-profile-sheet", after_ms=200)
            browser.real_click(".btn-stepper-children-plus", after_ms=140)
            browser.real_click(".btn-stepper-children-minus", after_ms=120)
            browser.real_click(".btn-stepper-adults-minus", after_ms=120)
            browser.real_click("#btn-close-profile-sheet", after_ms=160)

            # Select ROM specifically (keeping BUSINESS cabin selected above)
            browser.real_click("#btn-dest-clear-all", after_ms=120)
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="ROM"]', after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=160)

            browser.pump(350)
            assert len(_search_requests(browser)) == 1, (
                f"Expected STILL 1 search (0 auto-searches after first search), got {len(_search_requests(browser))}"
            )
            assert _count_search_executed_rows(env.db_path) == 1, (
                f"Expected STILL 1 SQLite search_executed row, got {_count_search_executed_rows(env.db_path)}"
            )

            # Click #btn-run-search -> executes EXACTLY 1 new search with latest ROM + BUSINESS criteria
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "(window.__msSearchRequests || []).length === 2 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
                "second manual search completed with updated ROM Business results",
                timeout_ms=12000,
            )
            reqs = _search_requests(browser)
            assert len(reqs) == 2
            assert _count_search_executed_rows(env.db_path) == 2
            assert reqs[-1]["body"]["destination_iatas"] == ["ROM"], reqs[-1]
            assert reqs[-1]["body"]["preferred_cabins"] == ["BUSINESS"], reqs[-1]
            card_dests = browser.eval(
                "Array.from(document.querySelectorAll('#proposals-container .proposal-card')).map((c) => c.getAttribute('data-destination-iata'))"
            )
            assert card_dests and all(d == "FCO" for d in card_dests), f"Expected FCO cards only, got {card_dests}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="r1_desktop")

        # -------------------------------------------------------------------
        # Part B: Mobile 390x844 (before first search AND after first search)
        # -------------------------------------------------------------------
        db_before_mobile = _count_search_executed_rows(env.db_path)
        with ChromeCDPSession(width=390, height=844) as browser:
            _set_real_browser_ua(browser, mobile=True)
            browser.set_viewport(390, 844, mobile=True, dpr=2)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_network_spy(browser)
            browser.pump(250)

            # Before first search on mobile: select dates, destination, cabin filter (close with ✕), travelers (close with ✕)
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="ROM"]', after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=160)
            open_search_filters_drawer(browser)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=140)
            browser.real_click("#btn-close-search-filters", after_ms=180)
            browser.real_click("#btn-open-profile-sheet", after_ms=180)
            browser.real_click(".btn-stepper-adults-plus", after_ms=120)
            browser.real_click(".btn-stepper-adults-minus", after_ms=120)
            browser.real_click("#btn-close-profile-sheet", after_ms=180)

            browser.pump(300)
            assert len(_search_requests(browser)) == 0, "Mobile must NOT auto-search before first search"
            assert _count_search_executed_rows(env.db_path) == db_before_mobile

            # Click #btn-run-search -> executes 1 search and shows Rome Business
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "(window.__msSearchRequests || []).length === 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
                "mobile first manual search completed",
                timeout_ms=12000,
            )
            assert _count_search_executed_rows(env.db_path) == db_before_mobile + 1

            # After first search on mobile: switch to search tab, change dest to ATH -> 0 auto-searches
            browser.real_click("#btn-mobile-dock-search", after_ms=220)
            browser.real_click("#btn-dest-clear-all", after_ms=140)
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="ATH"]', after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=180)

            browser.pump(300)
            assert len(_search_requests(browser)) == 1, "Mobile must NOT auto-search after first search"
            assert _count_search_executed_rows(env.db_path) == db_before_mobile + 1

            # Click #btn-run-search -> executes 1 search and updates to ATH
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "(window.__msSearchRequests || []).length === 2 && Boolean(document.querySelector('#proposals-container .proposal-card[data-destination-iata=\"ATH\"]'))",
                "mobile second manual search updated to ATH",
                timeout_ms=12000,
            )
            assert _count_search_executed_rows(env.db_path) == db_before_mobile + 2
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="r1_mobile_390")


# ===========================================================================
# R2: Dirty 'Update Results' CTA Lifecycle, Geometry, A11y & 6 Screenshots
# ===========================================================================
def test_r2_dirty_cta_lifecycle_visual_geometry_a11y_and_screenshots() -> None:
    """R2 + Section 7C: Full dirty CTA lifecycle across desktop 1440x900 (HE RTL & EN LTR),
    mobile 390x844, narrow mobile 360x800 & 360x640, intact `#zone-results` DOM,
    auto-clear on revert, childless Workplace & family travelers changes, keyboard focus,
    and all 6 Agent-as-Judge screenshots when `FVP_E2E_SCREENSHOT_DIR` is set.
    """
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        _seed_standard_inventory(env, guest)
        base_url, _ = env.start_live_server()

        # -------------------------------------------------------------------
        # Part A: Desktop 1440x900 (HE RTL + EN LTR) + Screenshots 04, 05, 06
        # -------------------------------------------------------------------
        with ChromeCDPSession(width=1440, height=900) as browser:
            _set_real_browser_ua(browser, mobile=False)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_network_spy(browser)

            # Before first search: changing destination & filter MUST NOT set dirty state
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="ROM"]', after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=140)
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="pre_search_dest")
            browser.real_click("#btn-dest-clear-all", after_ms=140)
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="pre_search_clear")

            # Run first search -> results appear, CTA clean
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 3",
                "initial desktop search rendered >= 3 cards",
                timeout_ms=12000,
            )
            browser.pump(250)
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="desktop_clean_after_search")
            browser.eval("window.scrollTo(0, 0); true")
            _save_judge_screenshot(browser, "04_desktop_1440_he_clean_vs_results")

            # Capture exact DOM identity of existing results in #zone-results
            browser.eval(
                """
                (() => {
                  window.__msIntactCards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  window.__msIntactIatas = window.__msIntactCards.map((c) => c.getAttribute('data-destination-iata'));
                  return true;
                })()
                """
            )
            initial_req_count = len(_search_requests(browser))

            # Change destination -> CTA enters dirty state while #zone-results stays 100% intact
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="ROM"]', after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=220)
            browser.pump(200)

            assert len(_search_requests(browser)) == initial_req_count, "Destination change must NOT auto-search"
            cta_dirty_he = _inspect_cta(browser)
            _assert_dirty_visual_and_geometry(cta_dirty_he, expected_text="עדכן תוצאות", context="desktop_1440_he_dirty")

            intact_check = browser.eval(
                """
                (() => {
                  const now = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  const prev = window.__msIntactCards || [];
                  return {
                    resultsVisible: window.__fvpTest.vis('#zone-results'),
                    sameCount: now.length === prev.length && now.length >= 3,
                    sameNodes: now.length === prev.length && now.every((el, idx) => el === prev[idx]),
                    sameIatas: JSON.stringify(now.map((c) => c.getAttribute('data-destination-iata'))) === JSON.stringify(window.__msIntactIatas || []),
                  };
                })()
                """
            )
            assert intact_check == {
                "resultsVisible": True,
                "sameCount": True,
                "sameNodes": True,
                "sameIatas": True,
            }, f"Existing results in #zone-results were disturbed while dirty: {intact_check}"

            browser.eval("window.scrollTo(0, 0); true")
            _save_judge_screenshot(browser, "05_desktop_1440_he_dirty_with_intact_results")

            # Keyboard focus (:focus-visible) check on dirty CTA
            browser.eval("document.getElementById('btn-dest-picker-toggle')?.focus(); true")
            focused_btn = False
            for _ in range(12):
                browser.real_key("Tab", after_ms=60)
                if browser.eval("document.activeElement && document.activeElement.id === 'btn-run-search'"):
                    focused_btn = True
                    break
            assert focused_btn is True, "Could not reach dirty #btn-run-search via keyboard Tab"
            focus_info = browser.eval(
                """
                (() => {
                  const btn = document.getElementById('btn-run-search');
                  const cs = getComputedStyle(btn);
                  return {
                    matchesFocusVisible: btn.matches(':focus-visible'),
                    outlineStyle: cs.outlineStyle,
                    outlineWidth: cs.outlineWidth,
                  };
                })()
                """
            )
            assert focus_info["matchesFocusVisible"] is True, f"Expected :focus-visible on keyboard focus: {focus_info}"
            assert focus_info["outlineStyle"] != "none" and focus_info["outlineWidth"] != "0px", (
                f"Missing visible keyboard focus outline on dirty CTA: {focus_info}"
            )

            # Locale switch HE -> EN while dirty: preserves dirty state, shows "Update Results", LTR
            toggle_locale_via_ui(browser)
            cta_dirty_en = _inspect_cta(browser)
            assert cta_dirty_en["dir"] == "ltr", cta_dirty_en
            _assert_dirty_visual_and_geometry(cta_dirty_en, expected_text="Update Results", context="desktop_1440_en_dirty")
            browser.eval("window.scrollTo(0, 0); true")
            _save_judge_screenshot(browser, "06_desktop_1440_en_ltr_dirty_cta")

            # Locale switch EN -> HE while dirty: still dirty with "עדכן תוצאות"
            toggle_locale_via_ui(browser)
            _assert_dirty_visual_and_geometry(
                _inspect_cta(browser), expected_text="עדכן תוצאות", context="desktop_1440_he_after_toggle_back"
            )

            # Revert destination back to ANYWHERE -> dirty state clears AUTOMATICALLY (0 new searches!)
            browser.real_click("#btn-dest-clear-all", after_ms=180)
            assert len(_search_requests(browser)) == initial_req_count
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="desktop_revert_dest_auto_clear")

            # Test dirty + auto-clear for cabin filter, holiday, dates, and travelers (BOTH Workplace & with children)
            open_search_filters_drawer(browser)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=160)
            _assert_dirty_visual_and_geometry(_inspect_cta(browser), expected_text="עדכן תוצאות", context="dirty_on_cabin")
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=160)
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="revert_cabin_clean")

            # Holiday switch -> dirty; revert to SPECIFIC_DATES -> clean
            browser.real_click("#tab-mode-holiday", after_ms=160)
            _assert_dirty_visual_and_geometry(_inspect_cta(browser), expected_text="עדכן תוצאות", context="dirty_on_holiday_tab")
            browser.real_click("#tab-mode-specific", after_ms=160)
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="revert_specific_tab_clean")

            # Date change -> dirty; revert -> clean
            _set_specific_dates(browser, "2027-05-04", CLEAN_RET)
            _assert_dirty_visual_and_geometry(_inspect_cta(browser), expected_text="עדכן תוצאות", context="dirty_on_date_change")
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="revert_date_clean")

            # Travelers in CHILDLESS Workplace mode (early-return guard check in renderProfileControls!)
            browser.real_click("#btn-open-profile-sheet", after_ms=200)
            browser.real_click(".btn-stepper-adults-plus", after_ms=140)
            browser.real_click("#btn-close-profile-sheet", after_ms=180)
            _assert_dirty_visual_and_geometry(
                _inspect_cta(browser), expected_text="עדכן תוצאות", context="dirty_on_workplace_adults_change"
            )
            # Revert adults back to 2 -> auto-clears
            browser.real_click("#btn-open-profile-sheet", after_ms=200)
            browser.real_click(".btn-stepper-adults-minus", after_ms=140)
            browser.real_click("#btn-close-profile-sheet", after_ms=180)
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="revert_workplace_adults_clean")

            # Travelers WITH a child (MoE family mode): add child + close ✕ -> dirty -> click #btn-run-search -> clean
            browser.real_click("#btn-open-profile-sheet", after_ms=200)
            browser.real_click(".btn-stepper-children-plus", after_ms=140)
            browser.real_click("#btn-close-profile-sheet", after_ms=180)
            _assert_dirty_visual_and_geometry(
                _inspect_cta(browser), expected_text="עדכן תוצאות", context="dirty_on_add_child"
            )
            assert len(_search_requests(browser)) == initial_req_count

            # Execute search via dirty CTA -> fires exactly 1 search, updates results, clears dirty state
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                f"(window.__msSearchRequests || []).length === {initial_req_count + 1}",
                "dirty CTA click executed 1 search",
                timeout_ms=12000,
            )
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="desktop_clean_after_dirty_click")

            # With child present, changing adults + closing with ✕ ALSO sets dirty
            browser.real_click("#btn-open-profile-sheet", after_ms=200)
            browser.real_click(".btn-stepper-adults-plus", after_ms=140)
            browser.real_click("#btn-close-profile-sheet", after_ms=180)
            _assert_dirty_visual_and_geometry(
                _inspect_cta(browser), expected_text="עדכן תוצאות", context="dirty_on_family_adults_change"
            )
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="r2_desktop_complete")

        # -------------------------------------------------------------------
        # Part B: Mobile 390x844, Narrow Mobile 360x800 & 360x640 + Screenshots 01, 02, 03
        # -------------------------------------------------------------------
        with ChromeCDPSession(width=390, height=844) as browser:
            _set_real_browser_ua(browser, mobile=True)
            browser.set_viewport(390, 844, mobile=True, dpr=2)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_network_spy(browser)

            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 3",
                "mobile 390 initial search rendered cards",
                timeout_ms=12000,
            )

            # Return to Search tab -> capture clean CTA after search (Screenshot 01)
            browser.real_click("#btn-mobile-dock-search", after_ms=240)
            browser.eval("window.scrollTo(0, 0); document.getElementById('btn-run-search')?.scrollIntoView({block: 'center'}); true")
            browser.pump(200)
            cta_m390_clean = _inspect_cta(browser)
            _assert_clean_cta(cta_m390_clean, expected_text="✈️ מצא לי חופשות", context="mobile_390_clean")
            assert cta_m390_clean["height"] >= 44.0 and cta_m390_clean["scrollWidth"] <= cta_m390_clean["clientWidth"] + 1
            assert cta_m390_clean["docOverflow"] <= 0
            _save_judge_screenshot(browser, "01_mobile_390_he_clean_cta")

            # Select ROM -> dirty CTA on mobile 390x844 (Screenshot 02)
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="ROM"]', after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=220)
            browser.eval("document.getElementById('btn-run-search')?.scrollIntoView({block: 'center'}); true")
            browser.pump(220)
            cta_m390_dirty = _inspect_cta(browser)
            _assert_dirty_visual_and_geometry(
                cta_m390_dirty,
                expected_text="עדכן תוצאות",
                context="mobile_390_dirty",
                check_dock_clearance=True,
            )
            _save_judge_screenshot(browser, "02_mobile_390_he_dirty_cta")

            # Narrow mobile 360x800 with dirty CTA (Screenshot 03)
            browser.set_viewport(360, 800, mobile=True, dpr=2)
            browser.pump(250)
            browser.eval("document.getElementById('btn-run-search')?.scrollIntoView({block: 'center'}); true")
            browser.pump(220)
            cta_m360_800 = _inspect_cta(browser)
            _assert_dirty_visual_and_geometry(
                cta_m360_800,
                expected_text="עדכן תוצאות",
                context="mobile_360x800_dirty",
                check_dock_clearance=True,
            )
            _save_judge_screenshot(browser, "03_mobile_360_he_dirty_cta")

            # Ultra-compact mobile 360x640: verify zero overlap with .mobile-thumb-dock
            browser.set_viewport(360, 640, mobile=True, dpr=2)
            browser.pump(250)
            browser.eval("document.getElementById('btn-run-search')?.scrollIntoView({block: 'center'}); true")
            browser.pump(200)
            cta_m360_640 = _inspect_cta(browser)
            _assert_dirty_visual_and_geometry(
                cta_m360_640,
                expected_text="עדכן תוצאות",
                context="mobile_360x640_dirty",
                check_dock_clearance=True,
            )

            # Click dirty CTA on mobile -> fires 1 search, updates to FCO, clears dirty
            before_click = len(_search_requests(browser))
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                f"(window.__msSearchRequests || []).length === {before_click + 1} && Boolean(document.querySelector('#proposals-container .proposal-card[data-destination-iata=\"FCO\"]'))",
                "mobile dirty CTA executed search and rendered FCO",
                timeout_ms=12000,
            )
            browser.real_click("#btn-mobile-dock-search", after_ms=200)
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="mobile_clean_after_click")
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="r2_mobile_complete")


# ===========================================================================
# R3: All Four Immediate Exceptions Still Auto-Search Immediately
# ===========================================================================
def test_r3_all_four_immediate_exceptions_still_auto_search() -> None:
    """R3: Verify every immediate 1-click exception continues to trigger an immediate search
    and clears any pending dirty state:
      1. Tuesday 50% Deal chip (`applyTuesdayDealToSearchForm`)
      2. Zero-results / recovery buttons (`[data-group-action="widen-flex-4"]`,
         `#btn-empty-show-all-cabins`, `#btn-clear-cabin-filter`, `#btn-empty-clear-budget`)
      3. Alert / Favorites shortcut (`selectSingleDestinationAndSearch` & `applySearchFromHuntOrMatch`)
      4. EL AL Sync refresh (`#btn-sync-elal`)
    """
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()

        # Mixed inventory: FCO Economy-only 2-way + ATH outbound-only 1-way
        flights = [
            env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats="2+", business_seats=0),
            env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats="2+", business_seats=0),
            env.flight_row("ATH", CLEAN_DEP, "OUTBOUND", economy_seats="2+", business_seats=0),
        ]
        assert (
            env.sync_flights(
                flights,
                destinations=["FCO", "ATH"],
                start_date=CLEAN_DEP,
                end_date=CLEAN_RET,
                client=guest,
            ).status_code
            == 200
        )
        # Seed Tuesday 50% Deal
        assert (
            guest.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            # Monday 22:30Z == Tuesday 00:30 IST so Tuesday deal strip is active
            browser.navigate(f"{base_url}/?as_of=2026-11-23T22:30:00Z")
            wait_spa_boot(browser)
            _install_network_spy(browser)

            # Baseline manual search (ANYWHERE, CLEAN_DEP..CLEAN_RET, flex=2) -> mixed 2-way FCO + 1-way ATH
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "Boolean(document.querySelector('.results-group-divider [data-group-action=\"widen-flex-4\"]'))",
                "baseline search rendered mixed divider with widen-flex-4 button",
                timeout_ms=12000,
            )

            # ---------------------------------------------------------------
            # Exception 2a: `[data-group-action="widen-flex-4"]` immediately searches with flex=4
            # ---------------------------------------------------------------
            n0 = len(_search_requests(browser))
            browser.real_click('.results-group-divider [data-group-action="widen-flex-4"]', after_ms=300)
            browser.wait_until(
                f"(window.__msSearchRequests || []).length === {n0 + 1}",
                "widen-flex-4 triggered immediate search",
                timeout_ms=10000,
            )
            assert _search_requests(browser)[-1]["body"]["flex_days_plus_minus"] == 4
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="after_widen_flex_4")

            # ---------------------------------------------------------------
            # Exception 2b: `#btn-empty-show-all-cabins` AND `#btn-clear-cabin-filter`
            # ---------------------------------------------------------------
            open_search_filters_drawer(browser)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=180)
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "Boolean(document.getElementById('btn-empty-show-all-cabins'))",
                "cabin-filtered empty state with #btn-empty-show-all-cabins rendered",
                timeout_ms=10000,
            )
            n1 = len(_search_requests(browser))
            browser.real_click("#btn-empty-show-all-cabins", after_ms=300)
            browser.wait_until(
                f"(window.__msSearchRequests || []).length === {n1 + 1} && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
                "#btn-empty-show-all-cabins triggered immediate search and restored cards",
                timeout_ms=10000,
            )
            assert "preferred_cabins" not in _search_requests(browser)[-1]["body"]

            # Also verify `#btn-clear-cabin-filter` (from active Economy filter chip)
            open_search_filters_drawer(browser)
            browser.real_click('#cabin-filter-selector [data-cabin="ECONOMY"]', after_ms=180)
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "Boolean(document.getElementById('btn-clear-cabin-filter'))",
                "#btn-clear-cabin-filter chip visible",
                timeout_ms=10000,
            )
            n2 = len(_search_requests(browser))
            browser.real_click("#btn-clear-cabin-filter", after_ms=300)
            browser.wait_until(
                f"(window.__msSearchRequests || []).length === {n2 + 1} && !document.getElementById('btn-clear-cabin-filter')",
                "#btn-clear-cabin-filter triggered immediate search",
                timeout_ms=10000,
            )
            assert "preferred_cabins" not in _search_requests(browser)[-1]["body"]

            # ---------------------------------------------------------------
            # Exception 2c: `#btn-empty-clear-budget` (tight workday budget 0 on 5-workday roundtrip FCO)
            # ---------------------------------------------------------------
            _open_dest_picker(browser)
            browser.real_click('[data-dest-option="ROM"]', after_ms=140)
            browser.real_click("#btn-dest-popover-done", after_ms=160)
            open_search_filters_drawer(browser)
            browser.real_click('#workday-budget-presets [data-budget-preset="0"]', after_ms=180)
            browser.real_click("#btn-run-search", after_ms=300)
            browser.wait_until(
                "Boolean(document.getElementById('btn-empty-clear-budget'))",
                "#btn-empty-clear-budget rendered for tight 0-workday budget",
                timeout_ms=10000,
            )
            n3 = len(_search_requests(browser))
            browser.real_click("#btn-empty-clear-budget", after_ms=300)
            browser.wait_until(
                f"(window.__msSearchRequests || []).length === {n3 + 1} && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
                "#btn-empty-clear-budget triggered immediate search and restored cards",
                timeout_ms=10000,
            )
            assert _search_requests(browser)[-1]["body"].get("max_workdays_off") is None

            # ---------------------------------------------------------------
            # Exception 1: Tuesday Deal Card (`applyTuesdayDealToSearchForm`)
            # ---------------------------------------------------------------
            # Make CTA dirty first (ROM is currently selected -> switch to ATH) to verify
            # Tuesday deal both searches immediately AND clears dirty
            browser.real_click("#btn-dest-clear-all", after_ms=160)
            _assert_dirty_visual_and_geometry(_inspect_cta(browser), expected_text="עדכן תוצאות", context="before_tuesday_deal")

            browser.wait_until(
                "document.getElementById('tuesday-deal-strip')?.getAttribute('data-tuesday-state') === 'active'",
                "Tuesday deal strip active",
                timeout_ms=10000,
            )
            browser.real_click("#btn-tuesday-deal", after_ms=260)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal') && Boolean(document.querySelector('#tuesday-deal-modal .tuesday-dest-chip[data-tuesday-iata]'))",
                "Tuesday deal modal open",
                timeout_ms=8000,
            )
            n4 = len(_search_requests(browser))
            browser.real_click("#tuesday-deal-modal .tuesday-dest-chip[data-tuesday-iata]", after_ms=350)
            browser.wait_until(
                f"(window.__msSearchRequests || []).length === {n4 + 1} && !window.__fvpTest.vis('#tuesday-deal-modal')",
                "Tuesday deal chip executed immediate search and closed modal",
                timeout_ms=10000,
            )
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="after_tuesday_deal_clean")

            # ---------------------------------------------------------------
            # Exception 3: Alert / Favorites shortcuts (`selectSingleDestinationAndSearch` & `applySearchFromHuntOrMatch`)
            # ---------------------------------------------------------------
            n5 = len(_search_requests(browser))
            browser.eval("window.FVP_BRIDGE.selectSingleDestinationAndSearch('ATH'); true")
            browser.wait_until(
                f"(window.__msSearchRequests || []).length === {n5 + 1}",
                "selectSingleDestinationAndSearch triggered immediate search",
                timeout_ms=10000,
            )
            assert _search_requests(browser)[-1]["body"]["destination_iatas"] == ["ATH"]
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="after_select_single_dest")

            n6 = len(_search_requests(browser))
            browser.eval(
                f"""
                window.FVP_BRIDGE.applySearchFromHuntOrMatch({{
                  destination_iatas: ['FCO'],
                  departure_date: {json.dumps(CLEAN_DEP)},
                  return_date: {json.dumps(CLEAN_RET)},
                  flex_days: 0
                }});
                true
                """
            )
            browser.wait_until(
                f"(window.__msSearchRequests || []).length === {n6 + 1} && Boolean(document.querySelector('#proposals-container .proposal-card[data-destination-iata=\"FCO\"]'))",
                "applySearchFromHuntOrMatch triggered immediate search",
                timeout_ms=10000,
            )
            assert _search_requests(browser)[-1]["body"]["destination_iatas"] == ["FCO"]
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="after_hunt_or_match")

            # ---------------------------------------------------------------
            # Exception 4: EL AL Sync Refresh (`#btn-sync-elal`)
            # ---------------------------------------------------------------
            n7 = len(_search_requests(browser))
            sync_n0 = len(_sync_requests(browser))
            browser.eval("document.getElementById('btn-sync-elal')?.click(); true")
            browser.wait_until(
                f"(window.__msSyncRequests || []).length === {sync_n0 + 1} && (window.__msSearchRequests || []).length === {n7 + 1}",
                "#btn-sync-elal triggered sync and immediate search",
                timeout_ms=12000,
            )
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="after_sync_elal")
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="r3_all_exceptions")


# ===========================================================================
# Regression: `#input-bridge-days` (`brg`) in HOLIDAY_DIRECT_INTENT Mode
# ===========================================================================
def test_r2_regression_bridge_days_input_change_sets_and_reverts_dirty_cta() -> None:
    """Challenger regression: changing `#input-bridge-days` (via `input` OR `change`)
    in `HOLIDAY_DIRECT_INTENT` mode after a search MUST NOT auto-search, MUST immediately
    engage dirty CTA (`"עדכן תוצאות"`), and MUST auto-clear dirty when reverted to its
    last-searched value.
    """
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        _seed_standard_inventory(env, guest)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            _set_real_browser_ua(browser, mobile=False)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_network_spy(browser)

            # Switch to HOLIDAY_DIRECT_INTENT and execute 1 manual search
            browser.real_click("#tab-mode-holiday", after_ms=180)
            browser.real_click("#btn-run-search", after_ms=350)
            browser.wait_until(
                "(window.__msSearchRequests || []).length === 1",
                "initial holiday search completed",
                timeout_ms=12000,
            )
            browser.pump(250)
            _assert_clean_cta(_inspect_cta(browser), expected_text="✈️ מצא לי חופשות", context="bridge_days_after_search")

            orig_val = str(browser.eval("document.getElementById('input-bridge-days')?.value || '3'"))
            reqs_before = len(_search_requests(browser))
            db_rows_before = _count_search_executed_rows(env.db_path)

            # 1. `input` event -> value changed (e.g. '3' -> '5') sets dirty without auto-search
            new_val_input = "5" if orig_val != "5" else "1"
            browser.eval(
                f"""
                (() => {{
                  const el = document.getElementById('input-bridge-days');
                  el.value = {json.dumps(new_val_input)};
                  el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                  return true;
                }})()
                """
            )
            browser.pump(200)
            assert len(_search_requests(browser)) == reqs_before, "#input-bridge-days input must NOT auto-search"
            assert _count_search_executed_rows(env.db_path) == db_rows_before
            _assert_dirty_visual_and_geometry(
                _inspect_cta(browser),
                expected_text="עדכן תוצאות",
                context="bridge_days_input_dirty",
            )

            # Revert via `input` event -> dirty clears automatically with 0 searches
            browser.eval(
                f"""
                (() => {{
                  const el = document.getElementById('input-bridge-days');
                  el.value = {json.dumps(orig_val)};
                  el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                  return true;
                }})()
                """
            )
            browser.pump(200)
            assert len(_search_requests(browser)) == reqs_before
            assert _count_search_executed_rows(env.db_path) == db_rows_before
            _assert_clean_cta(
                _inspect_cta(browser),
                expected_text="✈️ מצא לי חופשות",
                context="bridge_days_input_reverted_clean",
            )

            # 2. `change` event -> value changed (e.g. '3' -> '1') sets dirty without auto-search
            new_val_change = "1" if orig_val != "1" else "4"
            browser.eval(
                f"""
                (() => {{
                  const el = document.getElementById('input-bridge-days');
                  el.value = {json.dumps(new_val_change)};
                  el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                  return true;
                }})()
                """
            )
            browser.pump(200)
            assert len(_search_requests(browser)) == reqs_before, "#input-bridge-days change must NOT auto-search"
            assert _count_search_executed_rows(env.db_path) == db_rows_before
            _assert_dirty_visual_and_geometry(
                _inspect_cta(browser),
                expected_text="עדכן תוצאות",
                context="bridge_days_change_dirty",
            )

            # Revert via `change` event -> dirty clears automatically with 0 searches
            browser.eval(
                f"""
                (() => {{
                  const el = document.getElementById('input-bridge-days');
                  el.value = {json.dumps(orig_val)};
                  el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                  return true;
                }})()
                """
            )
            browser.pump(200)
            assert len(_search_requests(browser)) == reqs_before
            assert _count_search_executed_rows(env.db_path) == db_rows_before
            _assert_clean_cta(
                _inspect_cta(browser),
                expected_text="✈️ מצא לי חופשות",
                context="bridge_days_change_reverted_clean",
            )
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="r2_regression_bridge_days")

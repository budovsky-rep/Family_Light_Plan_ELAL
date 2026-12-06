"""Black-box Browser E2E Tests for Search Running / Loading UX.

Pure `pytest` functions ONLY (ZERO `unittest.TestCase` classes) so `tests/e2e/run_e2e.py`
continues collecting the exact legacy tests undisturbed.
Uses isolated temporary SQLite databases via `M7TestEnv` and headless Chrome CDP via
`ChromeCDPSession`, with ZERO external network traffic.
"""

from __future__ import annotations

import json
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


def _seed_inventory(env: M7TestEnv, guest: Any) -> None:
    env.clear_all_bonus_rows()
    for dest, out_biz, in_biz in (
        ("FCO", 2, 2),
        ("ATH", 2, 2),
        ("LHR", 2, 2),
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


def _install_search_gate(browser: ChromeCDPSession) -> None:
    """Install a controllable fetch gate on `/api/v1/vacations/search` supporting AbortSignal."""
    browser.eval(
        """
        (() => {
          if (window.__slGateInstalled) {
            window.__slGateMode = 'pass';
            window.__slRequests = [];
            window.__slPending = [];
            window.__slAbortedCount = 0;
            return true;
          }
          window.__slGateInstalled = true;
          window.__slGateMode = 'pass'; // 'pass' | 'hold' | 'fail500'
          window.__slRequests = [];
          window.__slPending = [];
          window.__slAbortedCount = 0;

          const origFetch = window.fetch.bind(window);
          window.fetch = function(input, init) {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            const method = ((init && init.method) || 'GET').toUpperCase();
            if (method === 'POST' && url.includes('/api/v1/vacations/search')) {
              let bodyObj = null;
              try { bodyObj = init && init.body ? JSON.parse(init.body) : null; } catch (_e) {}
              const rec = {
                id: window.__slRequests.length + 1,
                url,
                body: bodyObj,
                aborted: false,
                resolved: false
              };
              window.__slRequests.push(rec);

              const signal = init && init.signal;
              if (window.__slGateMode === 'fail500') {
                return Promise.resolve(
                  new Response(JSON.stringify({ detail: 'Simulated 500 error' }), {
                    status: 500,
                    headers: { 'Content-Type': 'application/json' }
                  })
                );
              }
              if (window.__slGateMode === 'hold') {
                return new Promise((resolve, reject) => {
                  const finishAbort = () => {
                    if (rec.aborted || rec.resolved) return;
                    rec.aborted = true;
                    window.__slAbortedCount += 1;
                    const err = new DOMException('The operation was aborted.', 'AbortError');
                    reject(err);
                  };
                  if (signal && signal.aborted) {
                    finishAbort();
                    return;
                  }
                  if (signal && typeof signal.addEventListener === 'function') {
                    signal.addEventListener('abort', finishAbort, { once: true });
                  }
                  window.__slPending.push({
                    rec,
                    release: () => {
                      if (rec.aborted || rec.resolved) return;
                      rec.resolved = true;
                      origFetch(input, init).then(resolve, reject);
                    }
                  });
                });
              }
            }
            return origFetch.apply(this, arguments);
          };

          window.__slReleaseAll = () => {
            const list = window.__slPending.splice(0, window.__slPending.length);
            list.forEach((item) => item.release());
            return list.length;
          };
          return true;
        })()
        """
    )


def _set_gate_mode(browser: ChromeCDPSession, mode: str) -> None:
    browser.eval(f"window.__slGateMode = {json.dumps(mode)}; true")


def _release_gated_searches(browser: ChromeCDPSession) -> int:
    return int(browser.eval("window.__slReleaseAll ? window.__slReleaseAll() : 0") or 0)


def _set_specific_dates(browser: ChromeCDPSession, dep: str, ret: str) -> None:
    browser.real_click("#tab-mode-specific", after_ms=140)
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
    browser.pump(100)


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


def _snap(browser: ChromeCDPSession, stem: str) -> None:
    cdp_move_mouse(browser, 2, 2, after_ms=50)
    _wait_fonts_and_raf(browser)
    browser.capture_screenshot(stem, full_page=False)


# ===========================================================================
# 1. First Search (BEST_YEAR_MAXIMIZER): Immediate Skeletons + Live HE/EN Switch
# ===========================================================================
def test_first_search_best_year_immediate_loading_and_locale_switch() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        _seed_inventory(env, guest)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_search_gate(browser)
            _set_gate_mode(browser, "hold")

            # Click "✨ הכי משתלמת בשנה הקרובה" from pre-search welcome showcase
            browser.real_click('[data-presearch-preset="holiday_primary"]', after_ms=80)

            snap_he = browser.eval(
                """
                (() => {
                  const zone = document.getElementById('zone-results');
                  const status = document.getElementById('search-loading-status');
                  const btn = document.getElementById('btn-run-search');
                  const cancelBtn = document.getElementById('btn-cancel-active-search');
                  return {
                    zoneBusy: zone ? zone.getAttribute('aria-busy') : null,
                    statusVis: window.__fvpTest.vis('#search-loading-status'),
                    kind: status ? status.getAttribute('data-loading-kind') : null,
                    stage: status ? status.getAttribute('data-loading-stage') : null,
                    title: (status?.querySelector('.search-loading-title')?.textContent || '').trim(),
                    sub: (status?.querySelector('.search-loading-sub')?.textContent || '').trim(),
                    skeletonCount: document.querySelectorAll('#proposals-container .proposal-skeleton-card').length,
                    btnSearching: Boolean(btn && btn.classList.contains('is-searching')),
                    btnAriaBusy: btn ? btn.getAttribute('aria-busy') : null,
                    btnText: (btn?.textContent || '').trim(),
                    btnChildCount: btn ? btn.childElementCount : -1,
                    cancelHidden: Boolean(!cancelBtn || cancelBtn.hidden),
                    docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth
                  };
                })()
                """
            )
            assert snap_he["zoneBusy"] == "true", f"Expected #zone-results aria-busy=true: {snap_he}"
            assert snap_he["statusVis"] is True, f"Expected immediate #search-loading-status: {snap_he}"
            assert snap_he["kind"] == "BEST_YEAR_MAXIMIZER", f"Wrong loading kind: {snap_he}"
            assert "הכי משתלמת" in snap_he["title"], f"Expected contextual Hebrew title: {snap_he}"
            assert snap_he["skeletonCount"] == 2, f"Expected 2 boarding-pass skeletons: {snap_he}"
            assert snap_he["btnSearching"] is True and snap_he["btnAriaBusy"] == "true", snap_he
            assert snap_he["btnText"] == "מחפש...", snap_he
            assert snap_he["btnChildCount"] == 0, f"#btn-run-search must stay a pure text leaf: {snap_he}"
            assert snap_he["cancelHidden"] is True, f"Cancel button must stay hidden initially: {snap_he}"
            assert snap_he["docOverflow"] <= 0, snap_he

            _snap(browser, "01_desktop_best_year_loading_he")

            # Switch locale to EN while search is STILL in flight
            toggle_locale_via_ui(browser)
            browser.pump(120)

            snap_en = browser.eval(
                """
                (() => {
                  const status = document.getElementById('search-loading-status');
                  const btn = document.getElementById('btn-run-search');
                  return {
                    dir: document.documentElement.getAttribute('dir'),
                    statusVis: window.__fvpTest.vis('#search-loading-status'),
                    title: (status?.querySelector('.search-loading-title')?.textContent || '').trim(),
                    sub: (status?.querySelector('.search-loading-sub')?.textContent || '').trim(),
                    skeletonCount: document.querySelectorAll('#proposals-container .proposal-skeleton-card').length,
                    btnText: (btn?.textContent || '').trim(),
                    btnChildCount: btn ? btn.childElementCount : -1
                  };
                })()
                """
            )
            assert snap_en["dir"] == "ltr", snap_en
            assert snap_en["statusVis"] is True, snap_en
            assert "best-value vacation" in snap_en["title"], f"Expected EN title while in flight: {snap_en}"
            assert snap_en["skeletonCount"] == 2, f"Skeletons must survive live locale switch: {snap_en}"
            assert snap_en["btnText"] == "Searching...", snap_en
            assert snap_en["btnChildCount"] == 0, snap_en

            _snap(browser, "02_desktop_best_year_loading_en")

            # Release search and verify full cleanup
            _set_gate_mode(browser, "pass")
            assert _release_gated_searches(browser) == 1
            browser.wait_until(
                "!document.getElementById('btn-run-search')?.classList.contains('is-searching')",
                "search loading cleared after completion",
                timeout_ms=10000,
            )

            settled = browser.eval(
                """
                (() => {
                  const zone = document.getElementById('zone-results');
                  const status = document.getElementById('search-loading-status');
                  const btn = document.getElementById('btn-run-search');
                  return {
                    zoneBusy: zone ? zone.getAttribute('aria-busy') : null,
                    statusHidden: Boolean(status && status.hidden),
                    skeletonCount: document.querySelectorAll('#proposals-container .proposal-skeleton-card').length,
                    btnSearching: Boolean(btn && btn.classList.contains('is-searching')),
                    btnAriaBusy: btn ? btn.getAttribute('aria-busy') : null,
                    btnChildCount: btn ? btn.childElementCount : -1
                  };
                })()
                """
            )
            assert settled == {
                "zoneBusy": None,
                "statusHidden": True,
                "skeletonCount": 0,
                "btnSearching": False,
                "btnAriaBusy": None,
                "btnChildCount": 0,
            }, f"Incomplete loading cleanup: {settled}"
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="first-search-loading")


# ===========================================================================
# 2. Re-Search: Anti-Flicker Grace, Dimmed Cards, Progressive Reassurance & Cancel
# ===========================================================================
def test_research_anti_flicker_progressive_timers_and_cancel_abort() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        _seed_inventory(env, guest)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_search_gate(browser)

            # Seed visible results with a normal fast specific-dates search
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            browser.real_click("#btn-run-search", after_ms=250)
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
                "initial results loaded",
                timeout_ms=10000,
            )
            initial_card_count = int(
                browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length") or 0
            )
            assert initial_card_count >= 1

            # Switch to Smart Search -> BEST_YEAR_MAXIMIZER and hold request
            browser.real_click("#tab-mode-holiday", after_ms=140)
            browser.real_click("#btn-smart-best-year", after_ms=120)
            _set_gate_mode(browser, "hold")
            browser.real_click("#btn-run-search", after_ms=40)

            # Within 150ms anti-flicker window: CTA is searching immediately, results NOT dimmed yet
            early = browser.eval(
                """
                ({
                  btnSearching: document.getElementById('btn-run-search')?.classList.contains('is-searching'),
                  statusHidden: document.getElementById('search-loading-status')?.hidden,
                  refreshing: document.getElementById('proposals-container')?.classList.contains('is-search-refreshing')
                })
                """
            )
            assert early["btnSearching"] is True, early
            assert early["statusHidden"] is True, f"Anti-flicker violated (<150ms): {early}"
            assert early["refreshing"] is False, f"Results dimmed too early (<150ms): {early}"

            # Past 150ms: status banner visible & previous results dimmed
            browser.wait_until(
                "window.__fvpTest.vis('#search-loading-status') && document.getElementById('proposals-container')?.classList.contains('is-search-refreshing')",
                "re-search loading banner and dimming appeared after 150ms",
                timeout_ms=2000,
            )
            _snap(browser, "03_desktop_research_dimmed_he")

            # Past 2.5s: Cancel button appears; past 3.0s: slow reassurance copy activates
            browser.wait_until(
                "window.__fvpTest.vis('#btn-cancel-active-search')",
                "cancel button appeared after 2.5s",
                timeout_ms=5000,
            )
            browser.wait_until(
                "document.getElementById('search-loading-status')?.getAttribute('data-loading-stage') === 'slow'",
                "slow reassurance stage activated at 3s",
                timeout_ms=3000,
            )
            slow_sub = str(
                browser.eval("(document.querySelector('#search-loading-status .search-loading-sub')?.textContent || '').trim()")
                or ""
            )
            assert "הרבה יעדים ותאריכים" in slow_sub, f"Expected slow reassurance copy, got: {slow_sub!r}"
            _snap(browser, "04_desktop_slow_reassurance_cancel_he")

            # Click Cancel -> aborts fetch, restores previous cards with zero error banner
            browser.real_click("#btn-cancel-active-search", after_ms=200)
            after_cancel = browser.eval(
                """
                ({
                  abortedCount: window.__slAbortedCount || 0,
                  statusHidden: document.getElementById('search-loading-status')?.hidden,
                  refreshing: document.getElementById('proposals-container')?.classList.contains('is-search-refreshing'),
                  cardCount: document.querySelectorAll('#proposals-container .proposal-card').length,
                  errorVis: window.__fvpTest.vis('#proposals-container .status-banner-card'),
                  btnDirty: document.getElementById('btn-run-search')?.classList.contains('is-search-dirty'),
                  btnSearching: document.getElementById('btn-run-search')?.classList.contains('is-searching')
                })
                """
            )
            assert after_cancel["abortedCount"] >= 1, f"Expected AbortController.abort(): {after_cancel}"
            assert after_cancel["statusHidden"] is True, after_cancel
            assert after_cancel["refreshing"] is False, after_cancel
            assert after_cancel["cardCount"] == initial_card_count, after_cancel
            assert after_cancel["errorVis"] is False, f"Cancel must NOT show error banner: {after_cancel}"
            assert after_cancel["btnSearching"] is False, after_cancel
            assert after_cancel["btnDirty"] is True, f"Form still differs from restored results, CTA should be dirty: {after_cancel}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="research-cancel")


# ===========================================================================
# 3. Double-Click Deduplication & Filter-Change Preemption
# ===========================================================================
def test_duplicate_click_dedup_and_filter_change_preemption() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        _seed_inventory(env, guest)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_search_gate(browser)
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            _set_gate_mode(browser, "hold")

            # Rapid double-click with identical criteria -> exactly 1 in-flight request
            browser.eval(
                """
                (() => {
                  const b = document.getElementById('btn-run-search');
                  if (b) { b.click(); b.click(); }
                  return true;
                })()
                """
            )
            browser.pump(120)
            req_count_after_dbl = int(browser.eval("(window.__slRequests || []).length") or 0)
            assert req_count_after_dbl == 1, f"Expected 1 deduped search request, got {req_count_after_dbl}"

            # While 1st search is still in flight, change destination to ROM -> CTA turns dirty & allows preemption
            browser.real_click("#btn-dest-picker-toggle", after_ms=140)
            browser.real_click('[data-dest-option="ROM"]', after_ms=120)
            browser.real_click("#btn-dest-popover-done", after_ms=120)

            mid = browser.eval(
                """
                ({
                  btnDirty: document.getElementById('btn-run-search')?.classList.contains('is-search-dirty'),
                  btnText: (document.getElementById('btn-run-search')?.textContent || '').trim()
                })
                """
            )
            assert mid["btnDirty"] is True and mid["btnText"] == "עדכן תוצאות", mid

            # Click CTA -> aborts 1st search and runs 2nd search for ROM
            _set_gate_mode(browser, "pass")
            browser.real_click("#btn-run-search", after_ms=250)
            browser.wait_until(
                "!document.getElementById('btn-run-search')?.classList.contains('is-searching') && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
                "preempted ROM search settled",
                timeout_ms=10000,
            )

            final_state = browser.eval(
                """
                ({
                  totalReqs: (window.__slRequests || []).length,
                  abortedCount: window.__slAbortedCount || 0,
                  lastDests: (window.__slRequests || []).slice(-1)[0]?.body?.destination_iatas || []
                })
                """
            )
            assert final_state["totalReqs"] == 2, final_state
            assert final_state["abortedCount"] == 1, f"First search must be aborted on preemption: {final_state}"
            assert final_state["lastDests"] == ["ROM"], final_state
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="preemption")


# ===========================================================================
# 4. Mobile 390x844 Loading UX, Dock Indicator, Honest Filter Toast & HTTP 500
# ===========================================================================
def test_mobile_loading_ux_honest_toast_and_error_cleanup() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        _seed_inventory(env, guest)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=390, height=844) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_search_gate(browser)
            _set_specific_dates(browser, CLEAN_DEP, CLEAN_RET)
            _set_gate_mode(browser, "hold")

            # Tap search CTA -> switches to results tab & shows loading banner + skeletons immediately
            browser.real_click("#btn-run-search", after_ms=140)
            mob_results = browser.eval(
                """
                ({
                  tab: document.getElementById('dashboard-shell')?.getAttribute('data-mobile-tab'),
                  statusVis: window.__fvpTest.vis('#search-loading-status'),
                  skeletonCount: document.querySelectorAll('#proposals-container .proposal-skeleton-card').length,
                  dockSearching: document.getElementById('btn-mobile-dock-results')?.classList.contains('is-searching'),
                  docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth
                })
                """
            )
            assert mob_results["tab"] == "results", mob_results
            assert mob_results["statusVis"] is True, mob_results
            assert mob_results["skeletonCount"] == 2, mob_results
            assert mob_results["dockSearching"] is True, mob_results
            assert mob_results["docOverflow"] <= 0, mob_results

            _snap(browser, "05_mobile_loading_results_he")

            # Switch back to Search tab while still running -> dock indicator + searching CTA visible & above dock
            browser.real_click("#btn-mobile-dock-search", after_ms=140)
            mob_search = browser.eval(
                """
                (() => {
                  const btn = document.getElementById('btn-run-search');
                  const dock = document.getElementById('mobile-thumb-dock');
                  const br = btn ? btn.getBoundingClientRect() : null;
                  const dr = dock ? dock.getBoundingClientRect() : null;
                  return {
                    btnSearching: Boolean(btn && btn.classList.contains('is-searching')),
                    btnText: (btn?.textContent || '').trim(),
                    btnChildCount: btn ? btn.childElementCount : -1,
                    btnHeight: br ? br.height : 0,
                    overlapsDock: Boolean(br && dr && br.bottom > dr.top + 1 && br.top < dr.bottom - 1),
                    dockSearching: document.getElementById('btn-mobile-dock-results')?.classList.contains('is-searching'),
                    docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth
                  };
                })()
                """
            )
            assert mob_search["btnSearching"] is True and mob_search["btnText"] == "מחפש...", mob_search
            assert mob_search["btnChildCount"] == 0, mob_search
            assert mob_search["btnHeight"] >= 44.0, mob_search
            assert mob_search["overlapsDock"] is False, mob_search
            assert mob_search["dockSearching"] is True, mob_search
            assert mob_search["docOverflow"] <= 0, mob_search

            _snap(browser, "06_mobile_dock_and_cta_searching_he")

            # Complete first search
            _set_gate_mode(browser, "pass")
            assert _release_gated_searches(browser) == 1
            browser.wait_until(
                "!document.getElementById('btn-run-search')?.classList.contains('is-searching') && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
                "mobile initial search completed",
                timeout_ms=10000,
            )

            # Honest toast check: open filters drawer, apply while gated -> toast MUST NOT appear prematurely
            browser.real_click("#btn-mobile-dock-search", after_ms=140)
            open_search_filters_drawer(browser)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=120)
            _set_gate_mode(browser, "hold")
            browser.real_click("#btn-apply-search-filters", after_ms=120)

            toast_before = str(browser.eval("(document.getElementById('m6-toast-root')?.textContent || '').trim()") or "")
            assert "הסינון הוחל" not in toast_before, f"Toast fired prematurely before search finished: {toast_before!r}"

            _set_gate_mode(browser, "pass")
            assert _release_gated_searches(browser) == 1
            browser.wait_until(
                "(document.getElementById('m6-toast-root')?.textContent || '').includes('הסינון הוחל')",
                "honest filter toast appeared after search completed",
                timeout_ms=10000,
            )

            # HTTP 500 error resilience -> loading state clears cleanly & .status-banner-card renders
            browser.real_click("#btn-mobile-dock-search", after_ms=140)
            _set_gate_mode(browser, "fail500")
            browser.real_click("#btn-run-search", after_ms=250)
            browser.wait_until(
                "window.__fvpTest.vis('#proposals-container .status-banner-card')",
                "HTTP 500 error card rendered cleanly",
                timeout_ms=8000,
            )
            err_state = browser.eval(
                """
                ({
                  statusHidden: document.getElementById('search-loading-status')?.hidden,
                  btnSearching: document.getElementById('btn-run-search')?.classList.contains('is-searching'),
                  dockSearching: document.getElementById('btn-mobile-dock-results')?.classList.contains('is-searching'),
                  zoneBusy: document.getElementById('zone-results')?.getAttribute('aria-busy')
                })
                """
            )
            assert err_state == {
                "statusHidden": True,
                "btnSearching": False,
                "dockSearching": False,
                "zoneBusy": None,
            }, f"Loading state stuck after HTTP 500: {err_state}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="mobile-loading-500")

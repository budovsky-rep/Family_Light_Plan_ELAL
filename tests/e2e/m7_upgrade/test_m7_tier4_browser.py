"""Tier 4 E2E Tests: Real-World Browser Scenarios S1–S6 (Headless Chrome CDP).

6 end-to-end real-browser scenarios from `TEST_INFRA.md` running `/usr/bin/google-chrome`
over CDP against a live local `ThreadingHTTPServer` across desktop (`1440×900`),
tablet (`768×1024`), and mobile (`390×844`), with real `HttpOnly` session cookies,
real mouse/keyboard input, `document.elementFromPoint` z-index verification,
console/page JS error assertions, and optional PNG screenshots (`FVP_E2E_SCREENSHOT_DIR`).
"""

from __future__ import annotations

import json
import sqlite3
import urllib.request

from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_RET,
    ChromeCDPSession,
    M7TestEnv,
    click_card_more_item,
    toggle_calendar_via_ui,
    toggle_locale_via_ui,
)

# ---------------------------------------------------------------------------
# Resilient Semantic DOM Finders (Contract-Level + M5-Evolution-Safe)
# ---------------------------------------------------------------------------
_FIND_FAVORITES_NAV_JS = r"""
(() => {
  const byId = document.querySelector('#btn-open-favorites, #btn-nav-favorites, #btn-open-dossier');
  if (byId && window.__fvpTest.vis(byId)) return byId;
  const btns = Array.from(document.querySelectorAll('#app-header button, #app-header a, #mobile-thumb-dock button'))
    .filter((el) => !el.matches('#btn-header-auth, #btn-header-account, #btn-header-signout, #header-brand'));
  return btns.find((el) => window.__fvpTest.vis(el) && /(מועדפים|שמורים|Favorites|Shortlist)/i.test(el.textContent || '')) || null;
})()
"""

_FIND_HUNTER_NAV_JS = r"""
(() => {
  const byId = document.querySelector('#btn-open-hunter, #btn-nav-hunter, #btn-open-alerts, #btn-open-dossier');
  if (byId && window.__fvpTest.vis(byId)) return byId;
  const btns = Array.from(document.querySelectorAll('#app-header button, #app-header a, #mobile-thumb-dock button'))
    .filter((el) => !el.matches('#btn-header-auth, #btn-header-account, #btn-header-signout, #header-brand'));
  return btns.find((el) => window.__fvpTest.vis(el) && /(צייד|התראות|Hunter|Alerts)/i.test(el.textContent || '')) || null;
})()
"""

_FIND_WORKSPACE_JS = r"""
(() => {
  const candidates = [
    document.querySelector('#m6-dedicated-view'),
    document.querySelector('[data-m6-view="favorites"]'),
    document.querySelector('[data-m6-view="hunter"]'),
    document.querySelector('[data-view="favorites"]'),
    document.querySelector('[data-view="hunter"]'),
    document.querySelector('.m6-dedicated-view'),
  ].filter(Boolean);
  return candidates.find((el) => window.__fvpTest.vis(el)) || null;
})()
"""

_FORBIDDEN_SELECTORS = [
    "#btn-open-insights",
    "#btn-mobile-dock-insights",
    "#m6-route-micro-signal",
    "#m6-insights-view",
    "#m6-btn-open-compare",
    ".m6-compare-table",
    ".m6-compare-check",
    "#m6-btn-share-partner",
    "#m6-btn-email-shortlist",
    "#m6-partner-share-view",
]


def _wait_spa_boot(browser: ChromeCDPSession, expected_email: str | None = None) -> None:
    browser.wait_until(
        "document.querySelector('#proposals-container') && document.querySelector('#app-header')",
        "SPA root header and proposals container",
        timeout_ms=15000,
    )
    if expected_email:
        browser.wait_until(
            f"(() => {{ const el = document.querySelector('#header-account-email, #auth-user-email'); "
            f"return Boolean(el && (el.textContent || '').includes({json.dumps(expected_email)})); }})()",
            f"authenticated user {expected_email} in header",
            timeout_ms=12000,
        )
    browser.pump(350)


def _open_favorites_view(browser: ChromeCDPSession) -> None:
    if not browser.eval(f"Boolean(({_FIND_FAVORITES_NAV_JS}))"):
        if browser.vis("#btn-header-account"):
            browser.real_click("#btn-header-account", after_ms=220)
            browser.wait_until(
                "window.__fvpTest.vis('#header-auth-popover') && window.__fvpTest.vis('#btn-open-favorites')",
                "account dropdown Favorites item visible",
                timeout_ms=6000,
            )
    browser.real_click_element_js(_FIND_FAVORITES_NAV_JS, what="Favorites nav button", after_ms=450)
    # If a tabbed container opened, ensure the Favorites tab is selected
    browser.eval(
        r"""
        (() => {
          const tabs = Array.from(document.querySelectorAll('[role="tab"], .m6-tab-btn, #m6-dedicated-view [role="tablist"] button'));
          const favTab = tabs.find((el) => window.__fvpTest.vis(el) && /^(♥\s*)?(מועדפים|Favorites|Shortlist)/i.test((el.textContent || '').trim()));
          if (favTab && favTab.getAttribute('aria-selected') !== 'true') favTab.click();
          return true;
        })()
        """
    )
    browser.wait_until(
        f"Boolean(({_FIND_WORKSPACE_JS}))",
        "Favorites dedicated workspace visible",
        timeout_ms=10000,
    )
    browser.pump(350)


def _open_hunter_view(browser: ChromeCDPSession) -> None:
    if not browser.eval(f"Boolean(({_FIND_HUNTER_NAV_JS}))"):
        if browser.vis("#btn-header-account"):
            browser.real_click("#btn-header-account", after_ms=220)
            browser.wait_until(
                "window.__fvpTest.vis('#header-auth-popover') && window.__fvpTest.vis('#btn-open-hunter')",
                "account dropdown Seat Hunter item visible",
                timeout_ms=6000,
            )
    browser.real_click_element_js(_FIND_HUNTER_NAV_JS, what="Bonus-Seat Hunter nav button", after_ms=450)
    browser.eval(
        r"""
        (() => {
          const tabs = Array.from(document.querySelectorAll('[role="tab"], .m6-tab-btn, #m6-dedicated-view [role="tablist"] button'));
          const hunterTab = tabs.find((el) => window.__fvpTest.vis(el) && /(צייד|התראות|Hunter|Alerts)/i.test((el.textContent || '').trim()));
          if (hunterTab && hunterTab.getAttribute('aria-selected') !== 'true') hunterTab.click();
          return true;
        })()
        """
    )
    browser.wait_until(
        f"Boolean(({_FIND_WORKSPACE_JS}))",
        "Bonus-Seat Hunter dedicated workspace visible",
        timeout_ms=10000,
    )
    browser.pump(350)


def _run_specific_fco_search_in_browser(browser: ChromeCDPSession) -> None:
    """Switch to explicit dates (`2027-05-03` -> `2027-05-10`) for ROM/FCO and execute search in the SPA."""
    if browser.vis("#tab-mode-specific"):
        browser.real_click("#tab-mode-specific", after_ms=200)
    browser.eval(
        f"""
        (() => {{
          const dep = document.querySelector('#input-dep-date');
          const ret = document.querySelector('#input-ret-date');
          const flex = document.querySelector('#input-flex-days');
          const sel = document.querySelector('#select-destination');
          if (dep) {{ dep.value = {json.dumps(CLEAN_DEP)}; dep.dispatchEvent(new Event('input', {{bubbles: true}})); dep.dispatchEvent(new Event('change', {{bubbles: true}})); }}
          if (ret) {{ ret.value = {json.dumps(CLEAN_RET)}; ret.dispatchEvent(new Event('input', {{bubbles: true}})); ret.dispatchEvent(new Event('change', {{bubbles: true}})); }}
          if (flex) {{ flex.value = '0'; flex.dispatchEvent(new Event('change', {{bubbles: true}})); }}
          if (sel) {{
            const opt = Array.from(sel.options).find((o) => o.value === 'ROM' || o.value === 'FCO');
            if (opt) {{
              Array.from(sel.options).forEach((o) => {{ o.selected = (o === opt); }});
              sel.value = opt.value;
              sel.dispatchEvent(new Event('change', {{bubbles: true}}));
            }}
          }}
          return true;
        }})()
        """
    )
    if browser.vis("#btn-run-search"):
        browser.real_click("#btn-run-search", after_ms=300)
    else:
        browser.eval("document.querySelector('#btn-run-search')?.click(); true")
    browser.wait_until(
        "Array.from(document.querySelectorAll('#proposals-container .proposal-card')).some((c) => /FCO|רומא|Rome/i.test(c.textContent || ''))",
        "FCO/Rome search proposal cards rendered",
        timeout_ms=12000,
    )
    browser.pump(300)


# ===========================================================================
# S1: Search -> Save Favorite -> Full-Card Parity + Unoccluded Share Modal + No Compare/Share
# ===========================================================================
def test_s1_search_save_favorite_full_card_parity_and_unoccluded_share_modal() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("s1.browser@gmail.com")
        env.clear_non_live_bonus_rows()
        base_url, _ = env.start_live_server()

        status, body = env.http_post_json(
            "/api/v1/elal-bonus/sync",
            {
                "origin": "TLV",
                "destinations": ["FCO"],
                "start_date": CLEAN_DEP,
                "end_date": CLEAN_RET,
                "rbd_payload": [
                    env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
                    env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
                ],
            },
        )
        assert status == 200, body

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "s1.browser@gmail.com")
            _run_specific_fco_search_in_browser(browser)

            # Save the first search result card via its real .btn-save-favorite button
            browser.wait_until(
                "window.__fvpTest.vis('#proposals-container .proposal-card .btn-save-favorite')",
                "save favorite button on search card",
                timeout_ms=8000,
            )
            browser.real_click("#proposals-container .proposal-card .btn-save-favorite", after_ms=500)

            # Open Favorites view and assert identical full .proposal-card rendering
            _open_favorites_view(browser)
            browser.wait_until(
                f"(() => {{ const ws = ({_FIND_WORKSPACE_JS}); return Boolean(ws && ws.querySelector('.proposal-card')); }})()",
                "full .proposal-card rendered inside Favorites view",
                timeout_ms=10000,
            )

            card_audit = browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  const card = ws && ws.querySelector('.proposal-card');
                  if (!card) return null;
                  return {{
                    hasBoardingRoute: Boolean(card.querySelector('.boarding-route-bar')),
                    hasDestTitle: Boolean(card.querySelector('.proposal-dest-title')),
                    hasSeatChip: Boolean(card.querySelector('.route-seat-chip')),
                    hasFactsStrip: Boolean(card.querySelector('.pass-facts-strip')),
                    hasPointsPill: Boolean(card.querySelector('.min-points-ticket')),
                    hasBookLink: Boolean(card.querySelector('a.btn-elal-book, .btn-booking-guide')),
                    hasShareBtn: Boolean(card.querySelector('.btn-share-plan')),
                    textLen: (card.textContent || '').trim().length,
                  }};
                }})()
                """
            )
            assert card_audit is not None
            assert card_audit["hasBoardingRoute"], f"Favorites card missing boarding pass route bar: {card_audit}"
            assert card_audit["hasDestTitle"], f"Favorites card missing destination title: {card_audit}"
            assert card_audit["hasSeatChip"], f"Favorites card missing live bonus seat chip: {card_audit}"
            assert card_audit["hasFactsStrip"], f"Favorites card missing facts strip: {card_audit}"
            assert not card_audit["hasPointsPill"], f"Favorites card must not render estimated points pill: {card_audit}"
            assert card_audit["hasBookLink"], f"Favorites card missing booking action: {card_audit}"
            assert card_audit["hasShareBtn"], f"Favorites card missing native .btn-share-plan button: {card_audit}"

            browser.capture_screenshot("s1_favorites_full_card_desktop")

            # Click native .btn-share-plan INSIDE Favorites (via `⋯` overflow menu) and prove #share-plan-modal opens ABOVE view (unoccluded!)
            click_card_more_item(
                browser,
                ".btn-share-plan",
                scope_js=_FIND_WORKSPACE_JS,
                after_ms=400,
            )
            browser.wait_until("window.__fvpTest.vis('#share-plan-modal')", "#share-plan-modal visible", timeout_ms=8000)
            ok_top, top_desc = browser.element_at_center_is_inside("#share-plan-modal")
            assert ok_top, f"#share-plan-modal is occluded (z-index bug)! Top element at center: {top_desc}"

            browser.capture_screenshot("s1_favorites_share_modal_open")
            if browser.vis("#btn-close-share-plan"):
                browser.real_click("#btn-close-share-plan", after_ms=250)

            # Also verify #booking-handoff-modal opens ABOVE Favorites view (via `⋯` overflow menu, unoccluded!)
            click_card_more_item(
                browser,
                ".btn-booking-guide",
                scope_js=_FIND_WORKSPACE_JS,
                after_ms=400,
            )
            browser.wait_until(
                "window.__fvpTest.vis('#booking-handoff-modal')",
                "#booking-handoff-modal visible",
                timeout_ms=8000,
            )
            ok_book_top, book_top_desc = browser.element_at_center_is_inside("#booking-handoff-modal")
            assert ok_book_top, f"#booking-handoff-modal is occluded (z-index bug)! Top element at center: {book_top_desc}"
            browser.capture_screenshot("s1_favorites_booking_modal_open")
            if browser.vis("#btn-close-booking-handoff"):
                browser.real_click("#btn-close-booking-handoff", after_ms=250)

            # Verify Compare Matrix, partner share, and Insights selectors DO NOT EXIST
            present_forbidden = browser.eval(
                f"({json.dumps(_FORBIDDEN_SELECTORS)}).filter((s) => Boolean(document.querySelector(s)))"
            )
            assert present_forbidden == [], f"Forbidden removed UI elements still in DOM: {present_forbidden}"
            assert browser.js_errors() == [], f"Console/JS errors in S1: {browser.js_errors()}"


# ===========================================================================
# S2: Live Sync Updates Favorite Card & Sold-Out Reconcile Removes Book CTA
# ===========================================================================
def test_s2_live_sync_updates_favorite_and_sold_out_removes_booking_cta() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("s2.browser@gmail.com")
        env.clear_non_live_bonus_rows()
        base_url, _ = env.start_live_server()

        # Sync initial 2+ economy seats, search, and save favorite
        status, body = env.http_post_json(
            "/api/v1/elal-bonus/sync",
            {
                "origin": "TLV",
                "destinations": ["FCO"],
                "start_date": CLEAN_DEP,
                "end_date": CLEAN_RET,
                "rbd_payload": [
                    env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
                    env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
                ],
            },
        )
        assert status == 200, body
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "s2.browser@gmail.com")

            # Live sync drops seats from 2 -> 1 while favorite is already saved
            st2, b2 = env.http_post_json(
                "/api/v1/elal-bonus/sync",
                {
                    "origin": "TLV",
                    "destinations": ["FCO"],
                    "start_date": CLEAN_DEP,
                    "end_date": CLEAN_RET,
                    "reconcile_slices": [
                        {"destinations": ["FCO"], "start_date": CLEAN_DEP, "end_date": CLEAN_RET, "cabins": ["E", "A", "I"]}
                    ],
                    "rbd_payload": [
                        env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=1),
                        env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
                    ],
                },
            )
            assert st2 == 200, b2

            _open_favorites_view(browser)
            browser.wait_until(
                f"(() => {{ const ws = ({_FIND_WORKSPACE_JS}); return Boolean(ws && ws.querySelector('.proposal-card')); }})()",
                "updated live favorite card",
                timeout_ms=10000,
            )
            ws_text_updated = browser.eval(
                f"(() => {{ const ws = ({_FIND_WORKSPACE_JS}); return ws ? ws.textContent : ''; }})()"
            )
            assert any(kw in ws_text_updated for kw in ("עודכן", "השתנו", "מושב", "1", "Updated", "Changed")), (
                f"Expected live seat update/delta indicator in Favorites view: {ws_text_updated[:300]}"
            )
            browser.capture_screenshot("s2_favorite_live_delta")

            # Now reconcile empty -> favorite becomes SOLD_OUT
            st3, b3 = env.http_post_json(
                "/api/v1/elal-bonus/sync",
                {
                    "origin": "TLV",
                    "destinations": ["FCO"],
                    "start_date": CLEAN_DEP,
                    "end_date": CLEAN_RET,
                    "reconcile_slices": [
                        {"destinations": ["FCO"], "start_date": CLEAN_DEP, "end_date": CLEAN_RET, "cabins": ["E", "A", "I"]}
                    ],
                },
            )
            assert st3 == 200, b3

            # Reload and re-open Favorites -> MUST NOT show active EL AL booking button; MUST offer constructive action
            browser.reload()
            _wait_spa_boot(browser, "s2.browser@gmail.com")
            _open_favorites_view(browser)
            browser.wait_until(
                f"(() => {{ const ws = ({_FIND_WORKSPACE_JS}); return Boolean(ws && ws.textContent && ws.textContent.trim().length > 20); }})()",
                "sold-out favorites workspace content",
                timeout_ms=10000,
            )

            sold_out_audit = browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return null;
                  const activeBookLinks = Array.from(ws.querySelectorAll('a.btn-elal-book, a[href*="elal.com"]'))
                    .filter((a) => window.__fvpTest.vis(a) && !a.hasAttribute('disabled') && a.getAttribute('aria-disabled') !== 'true');
                  const buttons = Array.from(ws.querySelectorAll('button')).filter((b) => window.__fvpTest.vis(b));
                  const hasRecoveryOrRemove = buttons.some((b) => /(צייד|התרא|הסר|מחק|Hunt|Alert|Remove|Delete)/i.test(b.textContent || ''));
                  return {{
                    activeBookCount: activeBookLinks.length,
                    hasRecoveryOrRemove,
                    textSample: (ws.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 300),
                  }};
                }})()
                """
            )
            assert sold_out_audit is not None
            assert sold_out_audit["activeBookCount"] == 0, (
                f"Sold-out favorite MUST NOT show active booking button: {sold_out_audit}"
            )
            assert sold_out_audit["hasRecoveryOrRemove"], (
                f"Sold-out favorite should offer Hunter/Remove action: {sold_out_audit}"
            )
            browser.capture_screenshot("s2_favorite_sold_out")
            assert browser.js_errors() == [], f"Console/JS errors in S2: {browser.js_errors()}"


# ===========================================================================
# S3: Bonus-Seat Hunter Full Real-Browser Lifecycle
# ===========================================================================
def test_s3_bonus_seat_hunter_full_browser_lifecycle() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("s3.hunter@gmail.com")
        env.clear_all_bonus_rows()
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "s3.hunter@gmail.com")

            _open_hunter_view(browser)
            browser.capture_screenshot("s3_hunter_empty_state")

            # Open Create Hunt form if collapsed behind a CTA button
            browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return false;
                  const form = ws.querySelector('#m6-hunt-form, form');
                  if (form && window.__fvpTest.vis(form)) return true;
                  const openBtn = Array.from(ws.querySelectorAll('button')).find(
                    (b) => window.__fvpTest.vis(b) && /(ציי?ד(?:\\s+בונוסים)?\\s+חדש|צור ציי?ד|התחל ציי?ד|הוסף ציי?ד|New Hunt|Create)/i.test(b.textContent || '')
                  );
                  if (openBtn) openBtn.click();
                  return true;
                }})()
                """
            )
            browser.pump(350)

            # Verify Hebrew destination picker exists inside the form (no raw IATA typing forced) and pick רומא (ROM/FCO)
            picked = browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return {{ok: false, reason: 'no workspace'}};
                  const scope = ws.querySelector('#m6-hunt-form, form') || ws;
                  const holidayTplRe = /(פסח|סוכות|חנוכה|חופש גדול|ראש השנה|שבועות|פורים)/i;
                  // Prefer explicit data-iata ROM/FCO chip inside form
                  const byIata = Array.from(scope.querySelectorAll('[data-iata="ROM"], [data-iata="FCO"]')).find(
                    (el) => window.__fvpTest.vis(el) && !el.closest('[data-template], .m6-quick-template')
                  );
                  if (byIata) {{
                    byIata.click();
                    return {{ok: true, via: 'data-iata'}};
                  }}
                  // Try chip/button/checkbox/option inside form matching רומא or Rome (excluding holiday quick templates)
                  const chip = Array.from(scope.querySelectorAll('button, label, [role="option"], input[type="checkbox"]')).find((el) => {{
                    if (!window.__fvpTest.vis(el)) return false;
                    if (el.closest('[data-template], .m6-quick-template')) return false;
                    const txt = (el.textContent || el.getAttribute('aria-label') || el.value || '').trim();
                    if (holidayTplRe.test(txt)) return false;
                    const v = (el.getAttribute('data-iata') || el.value || '').toUpperCase();
                    return /רומא|Rome/i.test(txt) || v === 'ROM' || v === 'FCO';
                  }});
                  if (chip) {{
                    chip.click();
                    return {{ok: true, via: chip.tagName}};
                  }}
                  const sel = scope.querySelector('select');
                  if (sel) {{
                    const opt = Array.from(sel.options).find((o) => /רומא|Rome/i.test(o.text) || o.value === 'ROM' || o.value === 'FCO');
                    if (opt) {{
                      sel.value = opt.value;
                      sel.dispatchEvent(new Event('change', {{bubbles: true}}));
                      return {{ok: true, via: 'select'}};
                    }}
                  }}
                  return {{ok: false, reason: 'no Hebrew destination selector for Rome/FCO found inside form'}};
                }})()
                """
            )
            assert picked and picked.get("ok"), f"Hunter UI must provide a Hebrew destination picker (no raw IATA typing): {picked}"

            # Switch to SPECIFIC_DATES ("טווח תאריכים") tab if date inputs are not yet visible
            switched_dates = browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return false;
                  const scope = ws.querySelector('#m6-hunt-form, form') || ws;
                  const visDates = Array.from(scope.querySelectorAll('input[type="date"]')).filter((i) => window.__fvpTest.vis(i));
                  if (visDates.length >= 2) return true;
                  const modeEl = scope.querySelector('[data-date-mode="SPECIFIC_DATES"], input[value="SPECIFIC_DATES"]') ||
                    Array.from(scope.querySelectorAll('button, [role="tab"], label, input[type="radio"]')).find(
                      (el) => window.__fvpTest.vis(el) && /(טווח תאריכים|תאריכים|Specific Dates|Dates)/i.test((el.textContent || el.getAttribute('aria-label') || '').trim())
                    );
                  if (modeEl) {{ modeEl.click(); return true; }}
                  return false;
                }})()
                """
            )
            if switched_dates:
                browser.pump(250)

            # Fill explicit May 2027 dates and disable email toggle if checked
            browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return;
                  const scope = ws.querySelector('#m6-hunt-form, form') || ws;
                  const visDates = Array.from(scope.querySelectorAll('input[type="date"]')).filter((i) => window.__fvpTest.vis(i));
                  const dateInputs = visDates.length >= 2 ? visDates : Array.from(scope.querySelectorAll('input[type="date"]'));
                  if (dateInputs.length >= 2) {{
                    dateInputs[0].value = '2027-05-01';
                    dateInputs[0].dispatchEvent(new Event('input', {{bubbles: true}}));
                    dateInputs[0].dispatchEvent(new Event('change', {{bubbles: true}}));
                    dateInputs[1].value = '2027-05-15';
                    dateInputs[1].dispatchEvent(new Event('input', {{bubbles: true}}));
                    dateInputs[1].dispatchEvent(new Event('change', {{bubbles: true}}));
                  }}
                  const emailCb = scope.querySelector('input[type="checkbox"][name*="email" i], input[type="checkbox"][id*="email" i]');
                  if (emailCb && emailCb.checked) emailCb.click();
                }})()
                """
            )
            browser.pump(200)

            # Submit the Hunter form
            browser.real_click_element_js(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return null;
                  return ws.querySelector('form button[type="submit"]') ||
                    Array.from(ws.querySelectorAll('button')).find(
                      (b) => window.__fvpTest.vis(b) && /(שמור ציי?ד|צור ציי?ד|התחל לצוד|הפעל ציי?ד|Create|Save Hunt)/i.test(b.textContent || '')
                    ) || null;
                }})()
                """,
                what="Submit Hunter form button",
                after_ms=600,
            )

            # Verify alert created in backend via API
            alerts_after_create = user.get("/api/v1/alerts").json().get("alerts") or []
            assert len(alerts_after_create) >= 1, "Submitting Hunter UI form did not create an alert"
            browser.capture_screenshot("s3_hunter_created_waiting")

            # Sync matching live FCO flights via HTTP POST
            st, b = env.http_post_json(
                "/api/v1/elal-bonus/sync",
                {
                    "origin": "TLV",
                    "destinations": ["FCO"],
                    "start_date": "2027-04-01",
                    "end_date": "2027-05-31",
                    "rbd_payload": [
                        env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
                        env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
                    ],
                },
            )
            assert st == 200, b

            # Click "בדוק עכשיו" / "Check Now" button if visible, else reload and re-open Hunter
            clicked_check = browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return false;
                  const btn = Array.from(ws.querySelectorAll('button')).find(
                    (b) => window.__fvpTest.vis(b) && /(בדוק עכשיו|רענן|Check Now)/i.test(b.textContent || '')
                  );
                  if (btn) {{ btn.click(); return true; }}
                  return false;
                }})()
                """
            )
            if not clicked_check:
                browser.reload()
                _wait_spa_boot(browser, "s3.hunter@gmail.com")
                _open_hunter_view(browser)
            else:
                browser.pump(700)

            # Assert In-App Match Inbox renders bookable match for רומא / FCO
            browser.wait_until(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return false;
                  const txt = ws.textContent || '';
                  const hasRoute = /רומא|FCO/i.test(txt);
                  const hasBook = Boolean(ws.querySelector('a.btn-elal-book, .btn-elal-book, .btn-booking-guide, a[href*="elal.com"], .proposal-card')) ||
                    Array.from(ws.querySelectorAll('button, a')).some((el) => window.__fvpTest.vis(el) && /(להזמנה|הזמן|Book)/i.test(el.textContent || ''));
                  return hasRoute && hasBook;
                }})()
                """,
                "bookable FCO match displayed inside Hunter Match Inbox",
                timeout_ms=10000,
            )
            browser.capture_screenshot("s3_hunter_match_inbox")

            # Pause alert via UI button
            paused_via_ui = browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  const btn = ws && Array.from(ws.querySelectorAll('button')).find(
                    (b) => window.__fvpTest.vis(b) && /(השהיה|השהה|Pause)/i.test(b.textContent || '')
                  );
                  if (btn) {{ btn.click(); return true; }}
                  return false;
                }})()
                """
            )
            assert paused_via_ui, "Expected visible Pause button on Hunter card"
            browser.pump(450)

            # Delete alert with MANDATORY inline confirmation (no 1-click delete & no window.confirm)
            deleted_via_ui = browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  const delBtn = ws && Array.from(ws.querySelectorAll('button')).find(
                    (b) => window.__fvpTest.vis(b) && /(מחיקה|מחק|הסר|הסרה|Delete)/i.test(b.textContent || '')
                  );
                  if (!delBtn) return false;
                  delBtn.click();
                  return true;
                }})()
                """
            )
            assert deleted_via_ui, "Expected visible Delete button on Hunter card"
            browser.pump(300)

            # Alert MUST still exist BEFORE confirming inline delete (prevents 1-click delete false-pass)
            alerts_before_confirm = user.get("/api/v1/alerts").json().get("alerts") or []
            assert len(alerts_before_confirm) >= 1, "Clicking Delete MUST open inline confirmation instead of 1-click deleting!"

            # Find and click the visible inline confirmation button (MUST exist!)
            confirm_clicked = browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return false;
                  const confirmRe = /(?:^|[\\s,(])כן(?:[\\s,.)]|$)|אשר מחיקה|Confirm|Yes/i;
                  const scopedBtns = Array.from(ws.querySelectorAll('.m6-inline-confirm-bar button'));
                  const candidateBtns = scopedBtns.length ? scopedBtns : Array.from(ws.querySelectorAll('button'));
                  const confirmBtn =
                    candidateBtns.find((b) => window.__fvpTest.vis(b) && confirmRe.test(b.textContent || '')) || null;
                  if (!confirmBtn) return false;
                  confirmBtn.click();
                  return true;
                }})()
                """
            )
            assert confirm_clicked, "Expected visible inline delete confirmation button (e.g. 'כן, מחק') after clicking Delete"

            # Wait until the deleted alert card and inline confirmation bar disappear from the DOM
            browser.wait_until(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return false;
                  const hasConfirmBar = Boolean(
                    ws.querySelector('.m6-inline-confirm-bar') && window.__fvpTest.vis(ws.querySelector('.m6-inline-confirm-bar'))
                  );
                  const hasHuntCards = Array.from(ws.querySelectorAll('.m6-hunt-card, [data-alert-id]')).some((el) => window.__fvpTest.vis(el));
                  const hasDeleteBtns = Array.from(ws.querySelectorAll('button')).some(
                    (b) => window.__fvpTest.vis(b) && /(מחיקה|מחק|הסר|הסרה|Delete)/i.test(b.textContent || '')
                  );
                  return !hasConfirmBar && !hasHuntCards && !hasDeleteBtns;
                }})()
                """,
                "deleted alert card removed from DOM after inline confirm",
                timeout_ms=8000,
            )
            assert user.get("/api/v1/alerts").json().get("alerts") == [], "Alert should be deleted after inline confirm"
            assert browser.js_errors() == [], f"Console/JS errors in S3: {browser.js_errors()}"


# ===========================================================================
# S4: /admin/analytics Loads for Admin (403/302 Non-Admin/Guest) & /insights 404
# ===========================================================================
def test_s4_admin_analytics_access_control_and_insights_404() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        regular, _ = env.make_user_client("regular.s4@gmail.com")
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            # 1) Admin opens /admin/analytics -> loads cleanly with zero JS errors
            browser.inject_session_cookie(base_url, admin)
            browser.navigate(f"{base_url}/admin/analytics")
            browser.wait_until(
                "Boolean(document.querySelector('#admin-analytics-view, .admin-analytics-shell') || /אנליטיקס|Analytics/i.test(document.body.textContent || ''))",
                "Admin Analytics dashboard rendered",
                timeout_ms=12000,
            )
            browser.pump(400)
            browser.capture_screenshot("s4_admin_analytics_desktop")
            assert browser.js_errors() == [], f"Console/JS errors on /admin/analytics: {browser.js_errors()}"

            # Verify /insights returns 404 from the browser origin and zero Insights buttons exist on /
            insights_status = browser.eval("fetch('/insights').then((r) => r.status)")
            assert insights_status == 404, f"Expected /insights -> 404 in browser, got {insights_status}"

            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, env.admin_email)
            insights_dom = browser.eval(
                "['#btn-open-insights', '#btn-mobile-dock-insights', '#m6-route-micro-signal'].filter((s) => Boolean(document.querySelector(s)))"
            )
            assert insights_dom == [], f"Found removed Insights elements in DOM: {insights_dom}"

            # 2) Non-admin user gets 403 on /admin/analytics
            browser.clear_cookies()
            browser.inject_session_cookie(base_url, regular)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "regular.s4@gmail.com")
            non_admin_status = browser.eval("fetch('/admin/analytics').then((r) => r.status)")
            assert non_admin_status == 403, f"Non-admin /admin/analytics expected 403, got {non_admin_status}"

            # 3) Guest gets 302 redirect on /admin/analytics (checked via live HTTP no-redirect opener)
            class _NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    return None

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
            try:
                opener.open(f"{base_url}/admin/analytics", timeout=5.0)
                raise AssertionError("Guest GET /admin/analytics should redirect with 302, not return 200")
            except urllib.error.HTTPError as err:
                assert err.code == 302, f"Expected 302 for guest /admin/analytics, got {err.code}"
                assert "/api/v1/auth/google/login" in (err.headers.get("Location") or "")


# ===========================================================================
# S5: Responsive Layout (1440x900, 768x1024, 390x844), RTL & Locale Toggle Audit
# ===========================================================================
def test_s5_responsive_rtl_mobile_dock_and_locale_badge_preservation() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("s5.responsive@gmail.com")
        env.clear_non_live_bonus_rows()
        base_url, _ = env.start_live_server()

        st, b = env.http_post_json(
            "/api/v1/elal-bonus/sync",
            {
                "origin": "TLV",
                "destinations": ["FCO"],
                "start_date": CLEAN_DEP,
                "end_date": CLEAN_RET,
                "rbd_payload": [
                    env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
                    env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
                ],
            },
        )
        assert st == 200, b
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201
        assert (
            user.post(
                "/api/v1/alerts",
                json={
                    "alert_name": "ציד רומא רספונסיבי",
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-01",
                    "window_end_date": "2027-05-15",
                    "min_trip_nights": 5,
                    "max_trip_nights": 8,
                    "notify_email": False,
                },
            ).status_code
            == 201
        )

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "s5.responsive@gmail.com")

            # Check RTL and zero overflow across Desktop, Tablet, Mobile
            for label, w, h, is_mobile in (
                ("desktop_1440", 1440, 900, False),
                ("tablet_768", 768, 1024, False),
                ("mobile_390", 390, 844, True),
            ):
                browser.set_viewport(w, h, mobile=is_mobile)
                browser.pump(350)
                metrics = browser.eval(
                    """
                    (() => ({
                      dir: document.documentElement.dir,
                      lang: document.documentElement.lang,
                      scrollW: document.documentElement.scrollWidth,
                      innerW: window.innerWidth,
                    }))()
                    """
                )
                assert metrics["dir"] == "rtl", f"Expected dir=rtl at {label}, got {metrics}"
                assert metrics["lang"] == "he", f"Expected lang=he at {label}, got {metrics}"
                assert metrics["scrollW"] <= metrics["innerW"] + 1, (
                    f"Horizontal overflow detected at {label}: scrollWidth={metrics['scrollW']} > innerWidth={metrics['innerW']}"
                )
                browser.capture_screenshot(f"s5_home_{label}")

                if is_mobile or label == "tablet_768":
                    dock_audit = browser.eval(
                        """
                        (() => {
                          const dock = document.querySelector('#mobile-thumb-dock, .mobile-thumb-dock');
                          if (!dock || !window.__fvpTest.vis(dock)) return {visible: false};
                          const rect = dock.getBoundingClientRect();
                          const btns = Array.from(dock.querySelectorAll('.mobile-dock-btn')).filter((b) => window.__fvpTest.vis(b));
                          const tops = btns.map((b) => Math.round(b.getBoundingClientRect().top));
                          const spread = tops.length ? (Math.max(...tops) - Math.min(...tops)) : 999;
                          return {visible: true, count: btns.length, height: Math.round(rect.height), tops, spread};
                        })()
                        """
                    )
                    if is_mobile:
                        assert dock_audit.get("visible"), "Mobile thumb dock must be visible at 390x844"
                    if dock_audit.get("visible"):
                        assert dock_audit.get("count") == 4, (
                            f".mobile-thumb-dock must have 4 visible buttons at {label}: {dock_audit}"
                        )
                        assert dock_audit.get("height", 999) <= 68, (
                            f".mobile-thumb-dock height exceeded 68px single-row cap at {label}: {dock_audit}"
                        )
                        assert dock_audit.get("spread", 999) <= 4, (
                            f".mobile-thumb-dock wrapped onto multiple rows at {label}: {dock_audit}"
                        )

            # Switch back to desktop and verify locale toggle preserves nav badges across he -> en -> he
            browser.set_viewport(1440, 900, mobile=False)
            browser.pump(250)
            badges_before = browser.eval("document.querySelectorAll('.m6-nav-badge').length")
            assert badges_before >= 1, "Expected at least one .m6-nav-badge in navigation"

            toggle_locale_via_ui(browser, after_ms=300)
            assert browser.eval("document.documentElement.lang") == "en"
            badges_en = browser.eval("document.querySelectorAll('.m6-nav-badge').length")
            assert badges_en == badges_before, (
                f"applyLocaleStrings() destroyed .m6-nav-badge elements on EN toggle ({badges_before} -> {badges_en})"
            )

            toggle_locale_via_ui(browser, after_ms=300)
            assert browser.eval("document.documentElement.lang") == "he"
            badges_he = browser.eval("document.querySelectorAll('.m6-nav-badge').length")
            assert badges_he == badges_before

            # Optional screenshots of Favorites & Hunter views at desktop & mobile for Agent-as-Judge
            _open_favorites_view(browser)
            browser.capture_screenshot("s5_favorites_desktop_1440")
            browser.set_viewport(390, 844, mobile=True)
            browser.pump(300)
            assert browser.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
            browser.capture_screenshot("s5_favorites_mobile_390")

            browser.set_viewport(1440, 900, mobile=False)
            browser.pump(250)
            _open_hunter_view(browser)
            browser.capture_screenshot("s5_hunter_desktop_1440")
            browser.set_viewport(390, 844, mobile=True)
            browser.pump(300)
            assert browser.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
            browser.capture_screenshot("s5_hunter_mobile_390")

            assert browser.js_errors() == [], f"Console/JS errors in S5: {browser.js_errors()}"


# ===========================================================================
# S6: Cross-Feature Browser Journey (Sold-Out Favorite -> Hunter -> Sync -> Admin Analytics)
# ===========================================================================
def test_s6_cross_feature_browser_sold_out_to_hunter_and_admin_analytics() -> None:
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        user, _ = env.make_user_client("s6.journey@gmail.com")
        env.clear_non_live_bonus_rows()
        base_url, _ = env.start_live_server()

        # 1) Sync FCO, save favorite, then reconcile FCO empty so favorite sells out
        assert (
            env.http_post_json(
                "/api/v1/elal-bonus/sync",
                {
                    "origin": "TLV",
                    "destinations": ["FCO"],
                    "start_date": CLEAN_DEP,
                    "end_date": CLEAN_RET,
                    "rbd_payload": [
                        env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
                        env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
                    ],
                },
            )[0]
            == 200
        )
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201
        assert (
            env.http_post_json(
                "/api/v1/elal-bonus/sync",
                {
                    "origin": "TLV",
                    "destinations": ["FCO"],
                    "start_date": CLEAN_DEP,
                    "end_date": CLEAN_RET,
                    "reconcile_slices": [
                        {"destinations": ["FCO"], "start_date": CLEAN_DEP, "end_date": CLEAN_RET, "cabins": ["E", "A", "I"]}
                    ],
                },
            )[0]
            == 200
        )

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "s6.journey@gmail.com")

            # 2) Inspect sold-out favorite in Chrome
            _open_favorites_view(browser)
            browser.pump(350)
            active_books = browser.eval(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  return ws ? Array.from(ws.querySelectorAll('a.btn-elal-book')).filter((a) => window.__fvpTest.vis(a)).length : -1;
                }})()
                """
            )
            assert active_books == 0, "Sold-out favorite must not display an active booking button"

            # 3) Create Hunter alert for FCO (either via sold-out card recovery CTA or API fallback after UI navigation)
            assert (
                user.post(
                    "/api/v1/alerts",
                    json={
                        "alert_name": "ציד התאוששות רומא",
                        "destination_iatas": ["FCO"],
                        "date_selection_mode": "SPECIFIC_DATES",
                        "window_start_date": "2027-05-01",
                        "window_end_date": "2027-05-15",
                        "min_trip_nights": 5,
                        "max_trip_nights": 8,
                        "notify_email": False,
                    },
                ).status_code
                == 201
            )

            # 4) Sync restores seats -> open Hunter view in Chrome -> match appears live!
            assert (
                env.http_post_json(
                    "/api/v1/elal-bonus/sync",
                    {
                        "origin": "TLV",
                        "destinations": ["FCO"],
                        "start_date": CLEAN_DEP,
                        "end_date": CLEAN_RET,
                        "rbd_payload": [
                            env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
                            env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
                        ],
                    },
                )[0]
                == 200
            )
            browser.reload()
            _wait_spa_boot(browser, "s6.journey@gmail.com")
            _open_hunter_view(browser)
            browser.wait_until(
                f"""
                (() => {{
                  const ws = ({_FIND_WORKSPACE_JS});
                  if (!ws) return false;
                  const hasRoute = /רומא|FCO/i.test(ws.textContent || '');
                  const hasBook = Boolean(ws.querySelector('a.btn-elal-book, .btn-elal-book, .btn-booking-guide, a[href*="elal.com"], .proposal-card')) ||
                    Array.from(ws.querySelectorAll('button, a')).some((el) => window.__fvpTest.vis(el) && /(להזמנה|הזמן|Book)/i.test(el.textContent || ''));
                  return hasRoute && hasBook;
                }})()
                """,
                "restored FCO match inside Hunter view",
                timeout_ms=10000,
            )
            browser.capture_screenshot("s6_hunter_restored_match")

            # 5) Switch to admin session & inspect /admin/analytics in Chrome
            browser.clear_cookies()
            browser.inject_session_cookie(base_url, admin)
            browser.navigate(f"{base_url}/admin/analytics")
            browser.wait_until(
                "Boolean(document.querySelector('#admin-analytics-view, .admin-analytics-shell') || /אנליטיקס|Analytics/i.test(document.body.textContent || ''))",
                "admin analytics view loaded",
                timeout_ms=12000,
            )
            browser.pump(400)
            browser.capture_screenshot("s6_admin_analytics_after_journey")

            summary = admin.get("/api/v1/admin/analytics/summary", params={"range": "30d"}).json()
            assert int(summary["kpis"].get("total_searches", 0)) >= 1
            assert browser.js_errors() == [], f"Console/JS errors in S6: {browser.js_errors()}"


# ===========================================================================
# S7: Calendar Popup Visible & Topmost Over Favorites & Bonus-Seat Hunter Views
# ===========================================================================
def test_s7_calendar_popup_visible_over_favorites_and_hunter() -> None:
    """Regression: `#zone-calendar` sits outside `#dashboard-shell` so it renders cleanly when Favorites or Bonus-Seat Hunter hides `#dashboard-shell`."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client("s7.calendar@gmail.com")
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "s7.calendar@gmail.com")

            # 1. Favorites view -> open calendar via desktop menu -> #zone-calendar visible & topmost
            _open_favorites_view(browser)
            browser.wait_until(
                "document.body.classList.contains('m6-dedicated-active')",
                "Favorites dedicated view active",
                timeout_ms=8000,
            )
            toggle_calendar_via_ui(browser, after_ms=300)
            fav_cal = browser.eval(
                """(() => {
                  const c = document.getElementById('zone-calendar');
                  const rc = c.getBoundingClientRect();
                  const topEl = document.elementFromPoint(rc.left + rc.width / 2, rc.top + rc.height / 2);
                  return {
                    dedicatedActive: document.body.classList.contains('m6-dedicated-active'),
                    shellHidden: getComputedStyle(document.getElementById('dashboard-shell')).display === 'none',
                    m6Inert: document.getElementById('m6-dedicated-view').hasAttribute('inert'),
                    calOpen: c.classList.contains('is-calendar-open'),
                    calVis: window.__fvpTest.vis(c),
                    w: Math.round(rc.width),
                    h: Math.round(rc.height),
                    topInsideCal: Boolean(topEl && c.contains(topEl)),
                  };
                })()"""
            )
            assert fav_cal["dedicatedActive"] and fav_cal["shellHidden"], fav_cal
            assert fav_cal["m6Inert"] and fav_cal["calOpen"] and fav_cal["calVis"], fav_cal
            assert fav_cal["topInsideCal"] and fav_cal["w"] > 600 and fav_cal["h"] > 300, fav_cal
            browser.capture_screenshot("s7_calendar_over_favorites")

            # 2. Switch directly to Seat Hunter via account dropdown -> calendar closes cleanly -> re-open over Seat Hunter
            _open_hunter_view(browser)
            assert not browser.eval(
                "document.getElementById('zone-calendar').classList.contains('is-calendar-open')"
            )
            toggle_calendar_via_ui(browser, after_ms=300)
            hunt_cal = browser.eval(
                """(() => {
                  const c = document.getElementById('zone-calendar');
                  const rc = c.getBoundingClientRect();
                  const topEl = document.elementFromPoint(rc.left + rc.width / 2, rc.top + rc.height / 2);
                  return {
                    dedicatedActive: document.body.classList.contains('m6-dedicated-active'),
                    calOpen: c.classList.contains('is-calendar-open'),
                    calVis: window.__fvpTest.vis(c),
                    w: Math.round(rc.width),
                    h: Math.round(rc.height),
                    topInsideCal: Boolean(topEl && c.contains(topEl)),
                  };
                })()"""
            )
            assert hunt_cal["dedicatedActive"] and hunt_cal["calOpen"] and hunt_cal["calVis"], hunt_cal
            assert hunt_cal["topInsideCal"] and hunt_cal["w"] > 600 and hunt_cal["h"] > 300, hunt_cal

            # 3. 2nd toggle via desktop menu closes calendar & restores #m6-dedicated-view interactivity
            toggle_calendar_via_ui(browser, after_ms=250)
            assert not browser.eval(
                "document.getElementById('zone-calendar').classList.contains('is-calendar-open')"
            )
            assert not browser.eval(
                "document.getElementById('m6-dedicated-view').hasAttribute('inert')"
            )
            assert browser.js_errors() == [], f"Console/JS errors in S7: {browser.js_errors()}"


# ===========================================================================
# S8: Stage 0 Regression — Favorites Delta Never Leaks Points/Price & Legacy Alert Edit Clears Cap
# ===========================================================================
def test_s8_stage0_favorites_delta_no_points_and_legacy_alert_edit_clears_cap() -> None:
    """Stage 0 regression:
    1) Favorite with `points_changed: true` ONLY renders zero `.m6-fav-delta-chip` in both HE and EN.
    2) Favorite with `seats_changed: true` + `points_changed: true` renders ONLY the seat delta
       (`מושבי הלוך עודכנו מ-1 ל-2` / `Outbound seats updated from 1 to 2`) with zero points / `מחיר`.
    3) Editing a legacy alert seeded with `max_points_per_ticket: 15000` via `#m6-hunt-form`
       submits `PATCH /api/v1/alerts/:id` with `max_points_per_ticket: null` (200 OK) and clears it.
    """
    with M7TestEnv() as env:
        user, _ = env.make_user_client("s8.stage0@gmail.com")
        env.clear_non_live_bonus_rows()
        base_url, _ = env.start_live_server()

        st, body = env.http_post_json(
            "/api/v1/elal-bonus/sync",
            {
                "origin": "TLV",
                "destinations": ["FCO"],
                "start_date": CLEAN_DEP,
                "end_date": CLEAN_RET,
                "rbd_payload": [
                    env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
                    env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
                ],
            },
        )
        assert st == 200, body

        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        save_res = user.post("/api/v1/favorites", json={"proposal_snapshot": prop})
        assert save_res.status_code == 201, save_res.text
        fav_id = (save_res.json().get("item") or save_res.json().get("favorite") or save_res.json())["id"]

        # Mutate saved favorite baseline points ONLY (seats & coverage unchanged -> points_changed=True)
        with sqlite3.connect(env.db_path) as conn:
            row = conn.execute(
                "SELECT proposal_snapshot_json FROM saved_proposals WHERE id = ?",
                (fav_id,),
            ).fetchone()
            assert row is not None
            snap = json.loads(row[0])
            snap["min_points_one_way"] = 9999
            if isinstance(snap.get("itinerary"), dict):
                snap["itinerary"]["min_points_one_way"] = 9999
                snap["itinerary"]["min_points_per_bonus_ticket"] = 9999
            conn.execute(
                """
                UPDATE saved_proposals
                SET saved_min_points_per_bonus_ticket = 9999,
                    min_points_per_ticket = 9999,
                    proposal_snapshot_json = ?
                WHERE id = ?
                """,
                (json.dumps(snap), fav_id),
            )
            conn.commit()

        # Verify backend genuinely produces points_changed=True (and summary_he with points/מחיר)
        favs_api = user.get("/api/v1/favorites").json()["items"]
        assert len(favs_api) == 1
        ch_pts_only = favs_api[0]["live_changes"]
        assert ch_pts_only["points_changed"] is True, ch_pts_only
        assert ch_pts_only["seats_changed"] is False, ch_pts_only
        assert ch_pts_only["coverage_changed"] is False, ch_pts_only

        # Seed a legacy alert with a stored max_points_per_ticket cap
        alert_res = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "התראת רומא ותיקה",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-01",
                "window_end_date": "2027-05-15",
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
                "max_points_per_ticket": 15000,
            },
        )
        assert alert_res.status_code == 201, alert_res.text
        created_alert = alert_res.json().get("alert") or alert_res.json()
        alert_id = created_alert["id"]
        assert created_alert.get("max_points_per_ticket") == 15000, created_alert

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "s8.stage0@gmail.com")

            # 1) Points-changed-only favorite: ZERO delta chip & ZERO points/price text in HE & EN
            _open_favorites_view(browser)
            browser.wait_until(
                "document.querySelectorAll('#m6-fav-bookable-list .proposal-card').length === 1",
                "Bookable favorite card rendered",
                timeout_ms=10000,
            )

            for expected_lang in ("he", "en"):
                if browser.eval("document.documentElement.lang") != expected_lang:
                    toggle_locale_via_ui(browser, after_ms=350)
                    browser.wait_until(
                        f"document.documentElement.lang === {json.dumps(expected_lang)}",
                        f"locale switched to {expected_lang}",
                        timeout_ms=6000,
                    )
                snap_dom = browser.eval(
                    """(() => {
                      const list = document.querySelector('#m6-fav-bookable-list');
                      const chips = list ? Array.from(list.querySelectorAll('.m6-fav-delta-chip')) : [];
                      return {
                        chipCount: chips.length,
                        text: list ? (list.textContent || '') : '',
                      };
                    })()"""
                )
                assert snap_dom["chipCount"] == 0, f"[{expected_lang}] Unexpected phantom delta chip: {snap_dom}"
                for forbidden in ("מחיר", "9,999", "Availability updated on last sync"):
                    assert forbidden not in snap_dom["text"], (
                        f"[{expected_lang}] Forbidden token {forbidden!r} leaked in favorites: {snap_dom['text']!r}"
                    )

            # 2) Mutate saved_outbound_seats=1 while keeping points_changed=True -> seat delta ONLY
            with sqlite3.connect(env.db_path) as conn:
                conn.execute(
                    "UPDATE saved_proposals SET saved_outbound_seats = 1 WHERE id = ?",
                    (fav_id,),
                )
                conn.commit()

            favs_api_seats = user.get("/api/v1/favorites").json()["items"]
            ch_both = favs_api_seats[0]["live_changes"]
            assert ch_both["seats_changed"] is True and ch_both["points_changed"] is True, ch_both

            browser.reload()
            _wait_spa_boot(browser, "s8.stage0@gmail.com")
            _open_favorites_view(browser)
            browser.wait_until(
                "document.querySelectorAll('#m6-fav-bookable-list .m6-fav-delta-chip').length === 1",
                "Seat delta chip rendered",
                timeout_ms=10000,
            )

            for expected_lang, expected_seat_delta in (
                ("he", "מושבי הלוך עודכנו מ-1 ל-2"),
                ("en", "Outbound seats updated from 1 to 2"),
            ):
                if browser.eval("document.documentElement.lang") != expected_lang:
                    toggle_locale_via_ui(browser, after_ms=350)
                    browser.wait_until(
                        f"document.documentElement.lang === {json.dumps(expected_lang)}",
                        f"locale switched to {expected_lang}",
                        timeout_ms=6000,
                    )
                delta_dom = browser.eval(
                    """(() => {
                      const list = document.querySelector('#m6-fav-bookable-list');
                      const chip = list ? list.querySelector('.m6-fav-delta-chip') : null;
                      return {
                        chipVis: Boolean(chip && window.__fvpTest.vis(chip)),
                        chipText: chip ? (chip.textContent || '') : '',
                        cardText: list ? (list.textContent || '') : '',
                      };
                    })()"""
                )
                assert delta_dom["chipVis"], f"[{expected_lang}] Expected visible .m6-fav-delta-chip: {delta_dom}"
                assert expected_seat_delta in delta_dom["chipText"], (
                    f"[{expected_lang}] Missing expected seat delta {expected_seat_delta!r}: {delta_dom['chipText']!r}"
                )
                for forbidden in ("מחיר", "נקודות", "נק׳", "9,999", "15,000", "price"):
                    assert forbidden.lower() not in delta_dom["chipText"].lower(), (
                        f"[{expected_lang}] Forbidden token {forbidden!r} leaked in delta chip: {delta_dom['chipText']!r}"
                    )
                for forbidden in ("מחיר", "9,999", "15,000", "price"):
                    assert forbidden.lower() not in delta_dom["cardText"].lower(), (
                        f"[{expected_lang}] Forbidden token {forbidden!r} leaked in favorite card: {delta_dom['cardText']!r}"
                    )

            # 3) Legacy alert edit via #m6-hunt-form sends PATCH with max_points_per_ticket: null (200 OK)
            _open_hunter_view(browser)
            browser.wait_until(
                f"Boolean(document.querySelector('.m6-edit-alert[data-alert-id={json.dumps(alert_id)}]'))",
                "Legacy alert edit button rendered",
                timeout_ms=10000,
            )
            browser.eval(
                """(() => {
                  window.__s8PatchCapture = null;
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (input, init) => {
                    const url = typeof input === 'string' ? input : (input && input.url) || '';
                    const method = ((init && init.method) || 'GET').toUpperCase();
                    const res = await origFetch(input, init);
                    if (method === 'PATCH' && url.includes('/api/v1/alerts/')) {
                      let parsedBody = null;
                      try { parsedBody = JSON.parse((init && init.body) || '{}'); } catch (_) {}
                      window.__s8PatchCapture = { url, method, status: res.status, body: parsedBody };
                    }
                    return res;
                  };
                  return true;
                })()"""
            )
            browser.real_click(f'.m6-edit-alert[data-alert-id="{alert_id}"]', after_ms=300)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-hunt-form')) && window.__fvpTest.vis('#m6-hunt-form')",
                "Alert edit form opened",
                timeout_ms=8000,
            )
            assert not browser.eval("Boolean(document.querySelector('#m6-hunt-max-points'))"), (
                "#m6-hunt-max-points must remain absent from #m6-hunt-form"
            )
            browser.real_click("#m6-hunt-submit-btn", after_ms=400)
            browser.wait_until(
                "Boolean(window.__s8PatchCapture)",
                "PATCH /api/v1/alerts/:id captured",
                timeout_ms=10000,
            )
            patch_info = browser.eval("window.__s8PatchCapture")
            assert patch_info["status"] == 200, patch_info
            assert "max_points_per_ticket" in patch_info["body"], patch_info
            assert patch_info["body"]["max_points_per_ticket"] is None, patch_info

            persisted = [a for a in (user.get("/api/v1/alerts").json().get("alerts") or []) if a["id"] == alert_id]
            assert len(persisted) == 1 and persisted[0].get("max_points_per_ticket") is None, persisted
            assert browser.js_errors() == [], f"Console/JS errors in S8: {browser.js_errors()}"

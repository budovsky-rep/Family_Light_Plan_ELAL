"""Tier 4 Browser E2E Tests for Stage 3A (Feature 3A: One-Click Alert with Undo & Group-Level Actions).

Pure `pytest` functions only (ZERO `unittest.TestCase` classes, preserving exact 400 legacy
unittest count in `tests/e2e/run_e2e.py --tier all`). Runs strictly offline against isolated
temporary SQLite databases via headless Chrome CDP (`OneWayDesktopCDPSession`).
"""

from __future__ import annotations

import json
import re

from tests.e2e.one_way_bonus.helpers import (
    CLEAN_DEP,
    CLEAN_RET,
    M7TestEnv,
    OneWayDesktopCDPSession,
    alert_matches_dest,
    clear_env_bonus_rows,
    clear_m6_toasts,
    click_action_toast_button,
    find_missing_leg_alert_trigger_js,
    get_alerts,
    inspect_compact_alert_modal,
    open_favorites_view,
    open_hunter_view,
    run_browser_search_and_wait_cards,
    seed_mixed_oneway_and_rt_stream,
    set_compact_alert_dates,
    set_compact_alert_notify_email,
    settle_and_assert_clean_ow,
    shift_iso_date,
    submit_compact_alert_modal,
    sync_one_way_leg,
    sync_roundtrip_reference,
    verify_guest_create_alert_pending_intent,
    wait_for_action_toast,
    wait_spa_boot,
)
from tests.e2e.prod_improvements.helpers import toggle_locale_via_ui

_HEBREW_RE = re.compile(r"[\u0590-\u05ff]")


def _install_alert_fetch_spy(browser: OneWayDesktopCDPSession) -> None:
    """Install a deterministic fetch spy/fault-injector for `/api/v1/alerts` and `/api/v1/vacations/search`."""
    browser.eval(
        """
        (() => {
          if (window.__ow3aSpyInstalled) {
            window.__ow3aLog = [];
            window.__ow3aConfig = { postDelayMs: 0, deleteMode: 'pass' };
            return true;
          }
          window.__ow3aSpyInstalled = true;
          window.__ow3aLog = [];
          window.__ow3aConfig = { postDelayMs: 0, deleteMode: 'pass' };
          const origFetch = window.fetch.bind(window);
          window.fetch = async function(input, init) {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            const method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
            let parsedBody = null;
            if (init && typeof init.body === 'string') {
              try { parsedBody = JSON.parse(init.body); } catch (_e) { parsedBody = init.body; }
            }
            const isAlertUrl = url.includes('/api/v1/alerts');
            const isSearchUrl = url.includes('/api/v1/vacations/search');
            const entry = { method, url, body: parsedBody, status: null };
            if (isAlertUrl || isSearchUrl) {
              window.__ow3aLog.push(entry);
            }
            const cfg = window.__ow3aConfig || {};
            if (isAlertUrl && method === 'POST' && Number(cfg.postDelayMs || 0) > 0) {
              await new Promise((r) => setTimeout(r, Number(cfg.postDelayMs)));
            }
            if (isAlertUrl && method === 'DELETE') {
              if (cfg.deleteMode === 'networkError') {
                entry.status = 'NETWORK_ERROR';
                throw new TypeError('Simulated network offline during undo');
              }
              if (cfg.deleteMode === 'status401') {
                entry.status = 401;
                return new Response(
                  JSON.stringify({ error_code: 'unauthorized', detail: 'Session expired' }),
                  { status: 401, headers: { 'Content-Type': 'application/json' } }
                );
              }
              if (cfg.deleteMode === 'status404') {
                entry.status = 404;
                return new Response(
                  JSON.stringify({ error_code: 'not_found', detail: 'Alert not found.' }),
                  { status: 404, headers: { 'Content-Type': 'application/json' } }
                );
              }
            }
            const resp = await origFetch(input, init);
            entry.status = resp.status;
            return resp;
          };
          return true;
        })()
        """
    )


def _reset_spy(browser: OneWayDesktopCDPSession, *, post_delay_ms: int = 0, delete_mode: str = "pass") -> None:
    browser.eval(
        f"""
        (() => {{
          window.__ow3aLog = [];
          window.__ow3aConfig = {{ postDelayMs: {int(post_delay_ms)}, deleteMode: {json.dumps(delete_mode)} }};
          return true;
        }})()
        """
    )


def _get_spy_log(browser: OneWayDesktopCDPSession) -> list[dict]:
    return browser.eval("window.__ow3aLog || []")


def _wait_plain_toast_text(browser: OneWayDesktopCDPSession, substring: str, *, timeout_ms: int = 6000) -> dict:
    browser.wait_until(
        f"""
        (() => {{
          const toasts = Array.from(document.querySelectorAll('#m6-toast-root .m6-toast:not(.is-action-toast)'));
          return toasts.some((el) => (el.textContent || '').includes({json.dumps(substring)}));
        }})()
        """,
        f"plain toast containing {substring!r}",
        timeout_ms=timeout_ms,
    )
    return browser.eval(
        f"""
        (() => {{
          const toasts = Array.from(document.querySelectorAll('#m6-toast-root .m6-toast:not(.is-action-toast)'));
          const hit = toasts.find((el) => (el.textContent || '').includes({json.dumps(substring)}));
          return hit ? {{ text: (hit.textContent || '').trim(), isError: hit.classList.contains('is-error') }} : null;
        }})()
        """
    )


def _open_filters_drawer(browser: OneWayDesktopCDPSession) -> None:
    is_open = browser.eval(
        "Boolean(document.getElementById('search-secondary-drawer') && !document.getElementById('search-secondary-drawer').hidden)"
    )
    if not is_open:
        browser.real_click("#btn-toggle-search-filters", after_ms=260)
    browser.wait_until(
        "Boolean(document.getElementById('search-secondary-drawer') && !document.getElementById('search-secondary-drawer').hidden)",
        "search-secondary-drawer open",
        timeout_ms=8000,
    )


def _toggle_locale_while_modal_open(browser: OneWayDesktopCDPSession) -> None:
    """Invoke `#btn-toggle-locale` directly while an overlay backdrop covers the desktop header menu."""
    clicked = browser.eval(
        """
        (() => {
          const btn = document.querySelector('#btn-toggle-locale, #btn-mobile-more-locale');
          if (!btn) return false;
          btn.click();
          return true;
        })()
        """
    )
    assert clicked is True, "Locale toggle button not found in DOM"
    browser.pump(250)


# ---------------------------------------------------------------------------
# 1. One-click creation, honest email channels, live matches & Undo paths
# ---------------------------------------------------------------------------
def test_t4_s3a_one_click_create_channels_live_matches_and_undo_paths() -> None:
    """Scenarios #1 & #2: 1-click alert creation, honest channel copy, live-matches prefix, and Undo (200/404/401/offline)."""
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        opted_in_user, _ = env.make_user_client(email="s3a.optedin@gmail.com", notifications_enabled=True)
        no_email_user, _ = env.make_user_client(email="s3a.inapp@gmail.com", notifications_enabled=False)
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            # --- Part A: Opted-in verified user (HE) ---
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, opted_in_user)
            browser.reload()
            wait_spa_boot(browser, expected_email="s3a.optedin@gmail.com")
            _install_alert_fetch_spy(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )

            fco_trigger_js = find_missing_leg_alert_trigger_js("FCO", "outbound")
            _reset_spy(browser)
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO missing-return 1-click trigger", after_ms=300)

            toast = wait_for_action_toast(browser)
            assert inspect_compact_alert_modal(browser).get("open") is False, (
                "1-click trigger must NOT open #m6-oneway-alert-modal"
            )
            assert toast["hasChange"] is True and toast["hasUndo"] is True, toast
            msg = toast["messageText"]
            assert "🔔 נוצרה התראה:" in msg, msg
            assert "חזור מרומא" in msg, msg
            assert "2 מושבים" in msg, msg
            assert "נעדכן גם במייל" in msg, msg
            assert "עדכון באתר בלבד" not in msg, msg

            # Verify POST payload explicit notify_email=true & enable_notifications=false
            posts = [e for e in _get_spy_log(browser) if e["method"] == "POST" and "/api/v1/alerts" in e["url"]]
            assert len(posts) == 1 and posts[0]["status"] == 201, posts
            assert "notify_email" in posts[0]["body"] and posts[0]["body"]["notify_email"] is True, posts[0]
            assert posts[0]["body"].get("enable_notifications") is False, posts[0]

            alerts = get_alerts(opted_in_user)
            assert len(alerts) == 1 and alerts[0]["match_direction"] == "INBOUND_ONLY", alerts
            assert alert_matches_dest(alerts[0], "FCO") and alerts[0]["notify_email"] is True, alerts

            # Undo happy path (200)
            click_action_toast_button(browser, "undo")
            removed_toast = _wait_plain_toast_text(browser, "ההתראה בוטלה.")
            assert removed_toast["isError"] is False, removed_toast
            assert get_alerts(opted_in_user) == [], f"Expected alert deleted on Undo, got {get_alerts(opted_in_user)}"
            dels = [e for e in _get_spy_log(browser) if e["method"] == "DELETE" and "/api/v1/alerts/" in e["url"]]
            assert len(dels) == 1 and dels[0]["status"] == 200, dels

            # Undo 404 treated as success
            _reset_spy(browser, delete_mode="status404")
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO 1-click for 404 undo", after_ms=300)
            wait_for_action_toast(browser)
            created_for_404 = get_alerts(opted_in_user)
            assert len(created_for_404) == 1
            click_action_toast_button(browser, "undo")
            toast_404 = _wait_plain_toast_text(browser, "ההתראה בוטלה.")
            assert toast_404["isError"] is False, toast_404
            # Clean up actual DB row since 404 was simulated in fetch spy
            assert opted_in_user.delete(f"/api/v1/alerts/{created_for_404[0]['id']}").status_code == 200

            # Undo 401 failure keeps alert active and shows explicit Hebrew recovery message
            _reset_spy(browser, delete_mode="status401")
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO 1-click for 401 undo", after_ms=300)
            wait_for_action_toast(browser)
            click_action_toast_button(browser, "undo")
            err_401 = _wait_plain_toast_text(
                browser, "הביטול לא הצליח. ההתראה עדיין פעילה, ואפשר למחוק אותה ברשימת ההתראות."
            )
            assert err_401["isError"] is True, err_401
            still_there_401 = get_alerts(opted_in_user)
            assert len(still_there_401) == 1, still_there_401
            assert opted_in_user.delete(f"/api/v1/alerts/{still_there_401[0]['id']}").status_code == 200

            # Undo network failure in EN keeps alert active and shows explicit English recovery message
            toggle_locale_via_ui(browser)
            _reset_spy(browser, delete_mode="networkError")
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO 1-click for EN offline undo", after_ms=300)
            en_toast = wait_for_action_toast(browser)
            assert "🔔 Alert created:" in en_toast["messageText"], en_toast
            assert "return from Rome" in en_toast["messageText"], en_toast
            assert "we'll also email you" in en_toast["messageText"], en_toast
            click_action_toast_button(browser, "undo")
            err_net = _wait_plain_toast_text(
                browser, "Undo didn't go through. The alert is still active; you can delete it in your alerts list."
            )
            assert err_net["isError"] is True, err_net
            still_there_net = get_alerts(opted_in_user)
            assert len(still_there_net) == 1, still_there_net
            assert opted_in_user.delete(f"/api/v1/alerts/{still_there_net[0]['id']}").status_code == 200

            # Live-matches prefix: seed an FCO INBOUND flight inside the smart default window (CLEAN_DEP + 5d)
            # AFTER the search cards are already rendered so 1-click alert returns live_matches_count >= 1
            sync_one_way_leg(
                env,
                "FCO",
                shift_iso_date(CLEAN_DEP, 5),
                "INBOUND",
                flight_number="LY386",
                economy_seats="2+",
                client=opted_in_user,
            )
            _reset_spy(browser, delete_mode="pass")
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO 1-click with live match (EN)", after_ms=300)
            live_en = wait_for_action_toast(browser)
            assert "🎉 Alert created, and" in live_en["messageText"] and "matching flight" in live_en["messageText"], live_en
            assert live_en["hasChange"] is True and live_en["hasUndo"] is True, live_en
            click_action_toast_button(browser, "undo")
            _wait_plain_toast_text(browser, "Alert removed.")

            # Switch back to HE and verify Hebrew live-matches prefix
            toggle_locale_via_ui(browser)
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO 1-click with live match (HE)", after_ms=300)
            live_he = wait_for_action_toast(browser)
            assert "🎉 נוצרה התראה, וכבר נמצא" in live_he["messageText"], live_he
            assert "נעדכן גם במייל" in live_he["messageText"], live_he
            click_action_toast_button(browser, "undo")
            _wait_plain_toast_text(browser, "ההתראה בוטלה.")
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="s3a_t1_opted_in")

            # --- Part B: Non-opted-in user (notifications_enabled=False) in HE & EN ---
            clear_env_bonus_rows(env)
            seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, no_email_user)
            browser.reload()
            wait_spa_boot(browser, expected_email="s3a.inapp@gmail.com")
            _install_alert_fetch_spy(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )

            _reset_spy(browser)
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="non-opted-in HE 1-click", after_ms=300)
            inapp_he = wait_for_action_toast(browser)
            assert "עדכון באתר בלבד" in inapp_he["messageText"], inapp_he
            assert "נעדכן גם במייל" not in inapp_he["messageText"], inapp_he

            inapp_posts = [e for e in _get_spy_log(browser) if e["method"] == "POST" and "/api/v1/alerts" in e["url"]]
            assert len(inapp_posts) == 1 and inapp_posts[0]["status"] == 201, inapp_posts
            assert "notify_email" in inapp_posts[0]["body"] and inapp_posts[0]["body"]["notify_email"] is False, inapp_posts[0]
            assert inapp_posts[0]["body"].get("enable_notifications") is False, inapp_posts[0]

            # Account notifications_enabled MUST remain False (never silently opted in)
            sess_r = no_email_user.get("/api/v1/auth/session")
            assert sess_r.status_code == 200
            assert bool((sess_r.json().get("user") or {}).get("notifications_enabled")) is False, sess_r.json()

            click_action_toast_button(browser, "undo")
            _wait_plain_toast_text(browser, "ההתראה בוטלה.")

            toggle_locale_via_ui(browser)
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="non-opted-in EN 1-click", after_ms=300)
            inapp_en = wait_for_action_toast(browser)
            assert "updates on the site only" in inapp_en["messageText"], inapp_en
            assert "email you" not in inapp_en["messageText"], inapp_en
            settle_and_assert_clean_ow(browser, expected_dir="ltr", expected_lang="en", context="s3a_t1_inapp")


# ---------------------------------------------------------------------------
# 2. Change -> edit modal (PATCH, email opt-in, live locale toggle, focus restore)
# ---------------------------------------------------------------------------
def test_t4_s3a_change_edit_modal_patch_email_optin_and_focus_restore() -> None:
    """Scenario #3: 'שינוי'/'Change' opens edit modal with saved values, PATCHes in place (no duplicate), supports email opt-in & restores focus."""
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        user, _ = env.make_user_client(email="s3a.edit@gmail.com", notifications_enabled=False)
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="s3a.edit@gmail.com")
            _install_alert_fetch_spy(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )

            fco_trigger_js = find_missing_leg_alert_trigger_js("FCO", "outbound")
            _reset_spy(browser)
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO 1-click before edit", after_ms=300)
            wait_for_action_toast(browser)

            created_before = get_alerts(user)
            assert len(created_before) == 1 and created_before[0]["notify_email"] is False, created_before
            aid_1 = created_before[0]["id"]

            click_action_toast_button(browser, "change")
            browser.wait_until(
                "Boolean(document.querySelector('#m6-oneway-alert-modal'))",
                "edit modal open from action toast",
                timeout_ms=8000,
            )

            he_edit = browser.eval(
                """
                (() => ({
                  title: (document.querySelector('#m6-ow-modal-title')?.innerText || '').trim(),
                  submitText: (document.querySelector('#m6-ow-alert-submit')?.innerText || '').trim(),
                  start: document.querySelector('#m6-ow-date-start')?.value || '',
                  end: document.querySelector('#m6-ow-date-end')?.value || '',
                  notifyChecked: Boolean(document.querySelector('#m6-ow-notify-email')?.checked),
                  editId: document.querySelector('#m6-oneway-alert-modal')?.getAttribute('data-edit-alert-id') || '',
                }))()
                """
            )
            assert "שינוי ההתראה" in he_edit["title"], he_edit
            assert "שמירת השינוי" in he_edit["submitText"], he_edit
            assert he_edit["start"] == created_before[0]["window_start_date"], he_edit
            assert he_edit["end"] == created_before[0]["window_end_date"], he_edit
            assert he_edit["notifyChecked"] is False, he_edit
            assert he_edit["editId"] == aid_1, he_edit

            # Live toggle HE -> EN preserves edit mode copy & editAlertId
            _toggle_locale_while_modal_open(browser)
            browser.wait_until(
                "document.documentElement.lang === 'en' && Boolean(document.querySelector('#m6-oneway-alert-modal'))",
                "edit modal translated to EN while open",
                timeout_ms=8000,
            )
            en_edit = browser.eval(
                """
                (() => ({
                  title: (document.querySelector('#m6-ow-modal-title')?.innerText || '').trim(),
                  submitText: (document.querySelector('#m6-ow-alert-submit')?.innerText || '').trim(),
                  editId: document.querySelector('#m6-oneway-alert-modal')?.getAttribute('data-edit-alert-id') || '',
                }))()
                """
            )
            assert "Change alert" in en_edit["title"], en_edit
            assert "Save change" in en_edit["submitText"], en_edit
            assert en_edit["editId"] == aid_1, en_edit
            _toggle_locale_while_modal_open(browser)
            browser.wait_until(
                "document.documentElement.lang === 'he' && Boolean(document.querySelector('#m6-oneway-alert-modal'))",
                "edit modal translated back to HE while open",
                timeout_ms=8000,
            )

            # Edit dates AND opt into email, then submit -> must send PATCH (zero extra POST)
            _reset_spy(browser)
            set_compact_alert_dates(browser, "2027-05-08", "2027-05-12")
            set_compact_alert_notify_email(browser, True)
            submit_compact_alert_modal(browser, wait_close=True)

            log = _get_spy_log(browser)
            patch_calls = [e for e in log if e["method"] == "PATCH" and f"/api/v1/alerts/{aid_1}" in e["url"]]
            post_calls = [e for e in log if e["method"] == "POST" and "/api/v1/alerts" in e["url"]]
            assert len(patch_calls) == 1 and patch_calls[0]["status"] == 200, log
            assert post_calls == [], f"Edit mode must NOT POST a duplicate alert: {log}"
            assert patch_calls[0]["body"].get("enable_notifications") is True, patch_calls[0]

            after_edit = get_alerts(user)
            assert len(after_edit) == 1, after_edit
            assert after_edit[0]["id"] == aid_1, after_edit
            assert after_edit[0]["window_start_date"] == "2027-05-08", after_edit
            assert after_edit[0]["window_end_date"] == "2027-05-12", after_edit
            assert after_edit[0]["notify_email"] is True, after_edit
            sess_after = user.get("/api/v1/auth/session")
            assert bool((sess_after.json().get("user") or {}).get("notifications_enabled")) is True, sess_after.json()

            # Focus restoration: BKK trigger -> Change -> Escape restores focus to BKK .route-alert-trigger
            bkk_trigger_js = find_missing_leg_alert_trigger_js("BKK", "inbound")
            clear_m6_toasts(browser)
            browser.real_click_element_js(bkk_trigger_js, what="BKK 1-click for focus restore", after_ms=300)
            wait_for_action_toast(browser)
            click_action_toast_button(browser, "change")
            browser.wait_until(
                "Boolean(document.querySelector('#m6-oneway-alert-modal'))",
                "BKK edit modal open",
                timeout_ms=8000,
            )
            browser.real_key("Escape", after_ms=250)
            restore = browser.eval(
                """
                (() => ({
                  closed: !document.querySelector('#m6-oneway-alert-modal'),
                  activeClasses: document.activeElement ? document.activeElement.className : '',
                  activeInCard: Boolean(document.activeElement && document.activeElement.closest('.proposal-card')),
                }))()
                """
            )
            assert restore["closed"] is True, restore
            assert restore["activeInCard"] is True and "route-alert-trigger" in restore["activeClasses"], restore
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="s3a_t2_edit_patch")


# ---------------------------------------------------------------------------
# 3. Filtered cabin propagation, double-click guard & favorites card flow
# ---------------------------------------------------------------------------
def test_t4_s3a_filtered_cabin_propagation_double_click_guard_and_favorites() -> None:
    """Scenarios #4, #5 & #6: filtered cabin in payload, rapid double-click guard (aria-busy/disabled), and favorites 1-click + Change + Undo."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="s3a.cabfav@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)
        # FCO OUTBOUND_ONLY with both Economy & Business seats, BKK INBOUND_ONLY (Friday morning pre-14:00) with Business seats
        sync_one_way_leg(
            env,
            "FCO",
            CLEAN_DEP,
            "OUTBOUND",
            flight_number="LY385",
            dep_time="07:15",
            arr_time="10:00",
            economy_seats="2+",
            business_seats="2+",
            client=user,
        )
        sync_one_way_leg(
            env,
            "BKK",
            CLEAN_RET,
            "INBOUND",
            flight_number="LY084",
            dep_time="06:15",
            arr_time="13:05",
            economy_seats=0,
            business_seats="2+",
            client=user,
        )
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="s3a.cabfav@gmail.com")
            _install_alert_fetch_spy(browser)

            # Set SPECIFIC_DATES first, then filter search to BUSINESS cabin only
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=2
            )
            _reset_spy(browser)
            _open_filters_drawer(browser)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=400)
            browser.wait_until(
                "Boolean(document.querySelector('.results-filter-chip')) && document.querySelectorAll('#proposals-container .proposal-card').length >= 2",
                "Business filtered search completed with 2 one-way cards",
                timeout_ms=10000,
            )

            # 1-click on FCO card must propagate preferred_cabins=["BUSINESS"]
            fco_trigger_js = find_missing_leg_alert_trigger_js("FCO", "outbound")
            _reset_spy(browser)
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO Business filtered 1-click", after_ms=300)
            biz_toast = wait_for_action_toast(browser)
            assert "עסקים" in biz_toast["messageText"], biz_toast
            posts = [e for e in _get_spy_log(browser) if e["method"] == "POST" and "/api/v1/alerts" in e["url"]]
            assert len(posts) == 1 and posts[0]["body"]["preferred_cabins"] == ["BUSINESS"], posts
            assert posts[0]["body"]["notify_email"] is True and posts[0]["body"]["enable_notifications"] is False, posts
            fco_alerts = [a for a in get_alerts(user) if alert_matches_dest(a, "FCO")]
            assert len(fco_alerts) == 1 and fco_alerts[0]["preferred_cabins"] == ["BUSINESS"], fco_alerts

            # Double-click guard on BKK trigger with artificial POST delay
            bkk_trigger_js = find_missing_leg_alert_trigger_js("BKK", "inbound")
            _reset_spy(browser, post_delay_ms=250)
            clear_m6_toasts(browser)
            busy_state = browser.eval(
                f"""
                (() => {{
                  const btn = ({bkk_trigger_js});
                  if (!btn) return null;
                  btn.click();
                  const midDisabled = Boolean(btn.disabled);
                  const midAriaBusy = btn.getAttribute('aria-busy');
                  btn.click();
                  return {{ midDisabled, midAriaBusy }};
                }})()
                """
            )
            assert busy_state is not None and busy_state["midDisabled"] is True and busy_state["midAriaBusy"] == "true", (
                busy_state
            )
            wait_for_action_toast(browser)
            bkk_posts = [e for e in _get_spy_log(browser) if e["method"] == "POST" and "/api/v1/alerts" in e["url"]]
            assert len(bkk_posts) == 1 and bkk_posts[0]["status"] == 201, bkk_posts
            post_busy = browser.eval(
                f"""
                (() => {{
                  const btn = ({bkk_trigger_js});
                  return {{ disabled: Boolean(btn.disabled), ariaBusy: btn.getAttribute('aria-busy') }};
                }})()
                """
            )
            assert post_busy["disabled"] is False and post_busy["ariaBusy"] is None, post_busy
            bkk_alerts = [a for a in get_alerts(user) if alert_matches_dest(a, "BKK")]
            assert len(bkk_alerts) == 1, bkk_alerts

            # Favorites card 1-click + Change (PATCH) + Undo (DELETE)
            for existing in get_alerts(user):
                assert user.delete(f"/api/v1/alerts/{existing['id']}").status_code == 200
            _reset_spy(browser, post_delay_ms=0)
            # Save the Business FCO card to favorites
            browser.real_click('.proposal-card[data-bonus-directions="outbound"] .btn-save-favorite', after_ms=400)
            browser.pump(300)

            open_favorites_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-fav-card-wrap .route-alert-trigger'))",
                "favorites one-way card alert trigger visible",
                timeout_ms=10000,
            )
            clear_m6_toasts(browser)
            browser.real_click(".m6-fav-card-wrap .route-alert-trigger", after_ms=300)
            fav_toast = wait_for_action_toast(browser)
            assert "רומא" in fav_toast["messageText"] and "עסקים" in fav_toast["messageText"], fav_toast
            fav_alerts = get_alerts(user)
            assert len(fav_alerts) == 1 and fav_alerts[0]["preferred_cabins"] == ["BUSINESS"], fav_alerts
            fav_aid = fav_alerts[0]["id"]

            # Change from favorites card toast -> PATCH updates in place
            click_action_toast_button(browser, "change")
            browser.wait_until("Boolean(document.querySelector('#m6-oneway-alert-modal'))", "fav edit modal open", timeout_ms=8000)
            set_compact_alert_dates(browser, "2027-05-09", "2027-05-14")
            submit_compact_alert_modal(browser, wait_close=True)
            fav_after_patch = get_alerts(user)
            assert len(fav_after_patch) == 1 and fav_after_patch[0]["id"] == fav_aid, fav_after_patch
            assert fav_after_patch[0]["window_start_date"] == "2027-05-09", fav_after_patch

            # Clear alert, re-trigger from favorites card, and Undo
            assert user.delete(f"/api/v1/alerts/{fav_aid}").status_code == 200
            clear_m6_toasts(browser)
            browser.real_click(".m6-fav-card-wrap .route-alert-trigger", after_ms=300)
            wait_for_action_toast(browser)
            assert len(get_alerts(user)) == 1
            click_action_toast_button(browser, "undo")
            _wait_plain_toast_text(browser, "ההתראה בוטלה.")
            assert get_alerts(user) == []
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="s3a_t3_cab_fav")


# ---------------------------------------------------------------------------
# 4. Guest 1-click direct rich value sheet + OAuth consent resume
# ---------------------------------------------------------------------------
def test_t4_s3a_guest_one_click_rich_value_sheet_and_oauth_consent_resume() -> None:
    """Scenario #7: Guest skips form straight to openContextualValueSheet with rich bilingual title, then OAuth resumes into openAlertConsentModal."""
    with M7TestEnv() as env:
        guest_client = env.make_guest_client()
        new_user, _ = env.make_user_client(email="s3a.guestresume@gmail.com", notifications_enabled=False)
        clear_env_bonus_rows(env)
        sync_one_way_leg(
            env,
            "FCO",
            CLEAN_DEP,
            "OUTBOUND",
            flight_number="LY385",
            dep_time="07:15",
            arr_time="10:00",
            economy_seats="2+",
            business_seats="2+",
            client=guest_client,
        )
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)

            # Set SPECIFIC_DATES first, then filter search to BUSINESS so guest value sheet reflects Business cabin
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM", min_cards=1
            )
            _open_filters_drawer(browser)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=400)
            browser.wait_until(
                "Boolean(document.querySelector('.results-filter-chip')) && Boolean(document.querySelector('.proposal-card[data-destination-iata=\"FCO\"][data-bonus-directions=\"outbound\"]'))",
                "guest Business filtered FCO one-way card rendered",
                timeout_ms=10000,
            )

            fco_trigger_js = find_missing_leg_alert_trigger_js("FCO", "outbound")
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="guest FCO 1-click trigger", after_ms=300)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-value-sheet-modal #m6-btn-oauth-continue'))",
                "guest value sheet open directly",
                timeout_ms=8000,
            )

            guest_he = browser.eval(
                """
                (() => ({
                  hasFormModal: Boolean(document.querySelector('#m6-oneway-alert-modal')),
                  actionToastCount: document.querySelectorAll('#m6-toast-root .m6-toast.is-action-toast').length,
                  title: (document.querySelector('#m6-value-sheet-modal .m6-modal-header strong')?.innerText || '').trim(),
                }))()
                """
            )
            assert guest_he["hasFormModal"] is False, guest_he
            assert guest_he["actionToastCount"] == 0, guest_he
            assert "חזור מרומא" in guest_he["title"], guest_he
            assert "2 מושבים" in guest_he["title"], guest_he
            assert "עסקים" in guest_he["title"], guest_he
            assert "·" in guest_he["title"], guest_he

            # Toggle locale HE -> EN while value sheet is open: title re-renders purely in English
            _toggle_locale_while_modal_open(browser)
            browser.wait_until(
                "document.documentElement.lang === 'en' && Boolean(document.querySelector('#m6-value-sheet-modal'))",
                "guest value sheet translated to EN while open",
                timeout_ms=8000,
            )
            guest_en_title = browser.eval(
                "(document.querySelector('#m6-value-sheet-modal .m6-modal-header strong')?.innerText || '').trim()"
            )
            assert "Return Bonus Seat Alert from Rome" in guest_en_title, guest_en_title
            assert "2 seats" in guest_en_title and "Business" in guest_en_title, guest_en_title
            assert not _HEBREW_RE.search(guest_en_title), guest_en_title

            # Click Continue with Gmail -> verify pending CREATE_ALERT intent has notify_email=true & preferred_cabins=["BUSINESS"]
            intent = verify_guest_create_alert_pending_intent(
                browser,
                expected_direction="INBOUND_ONLY",
                expected_dest="ROM",
            )
            pending = intent.get("pending_action") or intent
            payload = pending.get("payload") or {}
            assert payload.get("notify_email") is True, payload
            assert payload.get("enable_notifications") is False, payload
            assert payload.get("preferred_cabins") == ["BUSINESS"], payload

            # Simulate OAuth return for a new user with notifications_enabled=False -> openAlertConsentModal opens
            browser.navigate(f"{base_url}/")
            browser.inject_session_cookie(base_url, new_user)
            browser.reload()
            wait_spa_boot(browser, expected_email="s3a.guestresume@gmail.com")
            browser.wait_until(
                "Boolean(document.querySelector('#m6-alert-consent-modal #m6-consent-enable-email'))",
                "post-OAuth email consent modal open",
                timeout_ms=10000,
            )
            browser.real_click("#m6-consent-enable-email", after_ms=450)
            browser.wait_until(
                "!document.querySelector('#m6-alert-consent-modal')",
                "consent modal closed after enabling email",
                timeout_ms=8000,
            )

            resumed_alerts = get_alerts(new_user)
            assert len(resumed_alerts) == 1, resumed_alerts
            assert resumed_alerts[0]["match_direction"] == "INBOUND_ONLY", resumed_alerts
            assert resumed_alerts[0]["preferred_cabins"] == ["BUSINESS"], resumed_alerts
            assert resumed_alerts[0]["notify_email"] is True, resumed_alerts
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="s3a_t4_guest_resume")


# ---------------------------------------------------------------------------
# 5. Group divider actions (desktop & 360px mobile), ARIA & unchanged delete bar / radar
# ---------------------------------------------------------------------------
def test_t4_s3a_group_divider_actions_aria_and_unchanged_delete_bar_and_radar() -> None:
    """Scenarios #8 & #9: trigger ARIA cleanup, [data-group-action] visibility/execution on desktop & 360px mobile, unchanged dashboard inline delete & zero-results radar."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="s3a.group@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)
        # Mixed 2-way (ATH, Friday pre-14:00 inbound) + 1-way (FCO) with Business & Economy seats
        ath_resp = env.sync_flights(
            [
                env.flight_row("ATH", CLEAN_DEP, "OUTBOUND", economy_seats="2+"),
                env.flight_row("ATH", CLEAN_RET, "INBOUND", dep_time="08:30", arr_time="10:35", economy_seats="2+"),
            ],
            destinations=["ATH"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            client=user,
        )
        assert ath_resp.status_code == 200, ath_resp.text
        sync_one_way_leg(
            env,
            "FCO",
            CLEAN_DEP,
            "OUTBOUND",
            flight_number="LY385",
            dep_time="07:15",
            arr_time="10:00",
            economy_seats="2+",
            business_seats="2+",
            client=user,
        )
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="s3a.group@gmail.com")
            _install_alert_fetch_spy(browser)

            # Mixed search in SPECIFIC_DATES with flex=2 and all cabins
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", flex_days="2", min_cards=2
            )

            # Trigger ARIA audit (no aria-haspopup / aria-controls; action aria-label in HE & EN)
            aria_he = browser.eval(
                """
                (() => {
                  const btn = document.querySelector('.proposal-card[data-bonus-directions="outbound"] .route-alert-trigger');
                  if (!btn) return null;
                  return {
                    haspopup: btn.getAttribute('aria-haspopup'),
                    controls: btn.getAttribute('aria-controls'),
                    label: btn.getAttribute('aria-label') || '',
                  };
                })()
                """
            )
            assert aria_he is not None, "Missing .route-alert-trigger"
            assert aria_he["haspopup"] is None and aria_he["controls"] is None, aria_he
            assert "יצירת התראה" in aria_he["label"], aria_he

            # Default all-cabins + flex=2 -> divider shows widen-flex-4 ONLY (no show-all-cabins)
            div_default = browser.eval(
                """
                (() => {
                  const btns = Array.from(document.querySelectorAll('.results-group-divider [data-group-action]'));
                  return btns.map((b) => ({ action: b.getAttribute('data-group-action'), text: (b.innerText || '').trim() }));
                })()
                """
            )
            assert [b["action"] for b in div_default] == ["widen-flex-4"], div_default
            assert "הרחבה ל-±4 ימים" in div_default[0]["text"], div_default

            # Click widen-flex-4 -> sets flex=4, triggers 1 search with flex_days_plus_minus=4, and button disappears
            _reset_spy(browser)
            browser.real_click('.results-group-divider [data-group-action="widen-flex-4"]', after_ms=400)
            browser.wait_until(
                "document.querySelectorAll('.results-group-divider [data-group-action=\"widen-flex-4\"]').length === 0",
                "widen-flex-4 button disappears once flex is 4",
                timeout_ms=8000,
            )
            search_calls = [e for e in _get_spy_log(browser) if e["method"] == "POST" and "/vacations/search" in e["url"]]
            assert len(search_calls) == 1 and search_calls[0]["body"]["flex_days_plus_minus"] == 4, search_calls
            assert browser.eval("document.querySelector('#date-flex-presets [data-flex-preset=\"4\"]')?.classList.contains('active')") is True

            # Reset flex back to 2 and verify Finding #2 regression:
            # Previewing #tab-mode-holiday without searching must NOT cause widen-flex-4 to submit HOLIDAY_DIRECT_INTENT.
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", flex_days="2", min_cards=2
            )
            browser.wait_until(
                "document.querySelectorAll('.results-group-divider [data-group-action=\"widen-flex-4\"]').length === 1",
                "widen-flex-4 visible after resetting flex to 2",
                timeout_ms=8000,
            )
            browser.real_click("#tab-mode-holiday", after_ms=250)
            assert browser.eval("document.querySelector('#tab-mode-holiday')?.classList.contains('active')") is True
            _reset_spy(browser)
            browser.real_click('.results-group-divider [data-group-action="widen-flex-4"]', after_ms=400)
            browser.wait_until(
                "document.querySelectorAll('.results-group-divider [data-group-action=\"widen-flex-4\"]').length === 0",
                "widen-flex-4 restored SPECIFIC_DATES mode, searched with flex=4, and disappeared",
                timeout_ms=8000,
            )
            tab_switch_search = [e for e in _get_spy_log(browser) if e["method"] == "POST" and "/vacations/search" in e["url"]]
            assert len(tab_switch_search) == 1, tab_switch_search
            assert tab_switch_search[0]["body"]["date_selection_mode"] == "SPECIFIC_DATES", tab_switch_search[0]
            assert tab_switch_search[0]["body"]["flex_days_plus_minus"] == 4, tab_switch_search[0]
            assert browser.eval("document.querySelector('#tab-mode-specific')?.classList.contains('active')") is True

            # Reset flex back to 2, filter cabin to BUSINESS, and test BOTH buttons on EN desktop + 360px mobile
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", flex_days="2", min_cards=2
            )
            _open_filters_drawer(browser)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=400)
            browser.wait_until(
                "document.querySelectorAll('.results-group-divider [data-group-action]').length === 2",
                "both group divider actions visible under Business filter + flex=2",
                timeout_ms=10000,
            )

            div_both_he = browser.eval(
                """
                (() => Array.from(document.querySelectorAll('.results-group-divider [data-group-action]')).map((b) => ({
                  action: b.getAttribute('data-group-action'),
                  text: (b.innerText || '').trim(),
                })))()
                """
            )
            assert [b["action"] for b in div_both_he] == ["show-all-cabins", "widen-flex-4"], div_both_he
            assert "הצגת כל המחלקות" in div_both_he[0]["text"] and "הרחבה ל-±4 ימים" in div_both_he[1]["text"], div_both_he

            # Toggle EN -> verify English button labels, zero Hebrew in divider, and English trigger aria-label
            toggle_locale_via_ui(browser)
            en_check = browser.eval(
                """
                (() => {
                  const divText = (document.querySelector('.results-group-divider')?.innerText || '').trim();
                  const btns = Array.from(document.querySelectorAll('.results-group-divider [data-group-action]')).map((b) => ({
                    action: b.getAttribute('data-group-action'),
                    text: (b.innerText || '').trim(),
                  }));
                  const trigLabel = document.querySelector('.proposal-card[data-bonus-directions="outbound"] .route-alert-trigger')?.getAttribute('aria-label') || '';
                  return { divText, btns, trigLabel };
                })()
                """
            )
            assert not _HEBREW_RE.search(en_check["divText"]), en_check
            assert "Show all cabins" in en_check["btns"][0]["text"], en_check
            assert "Widen to ±4 days" in en_check["btns"][1]["text"], en_check
            assert "Create an alert" in en_check["trigLabel"], en_check

            # Mobile 360x800: zero horizontal overflow with BOTH divider actions visible, and widen-flex-4 runs search on mobile too!
            browser.set_viewport(360, 800, mobile=True, dpr=2)
            browser.pump(300)
            browser.eval(
                """
                (() => {
                  const resTab = document.getElementById('btn-mobile-dock-results');
                  if (resTab && resTab.offsetParent !== null) resTab.click();
                  return true;
                })()
                """
            )
            browser.pump(250)
            mob_overflow = browser.eval("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert mob_overflow <= 0, f"Horizontal overflow on 360px mobile with both group actions: {mob_overflow}"

            _reset_spy(browser)
            browser.real_click('.results-group-divider [data-group-action="widen-flex-4"]', after_ms=400)
            browser.wait_until(
                "document.querySelectorAll('.results-group-divider [data-group-action=\"widen-flex-4\"]').length === 0",
                "mobile widen-flex-4 executed search and hid itself",
                timeout_ms=8000,
            )
            mob_search = [e for e in _get_spy_log(browser) if e["method"] == "POST" and "/vacations/search" in e["url"]]
            assert len(mob_search) == 1 and mob_search[0]["body"]["flex_days_plus_minus"] == 4, mob_search

            # Back to desktop + HE: click show-all-cabins -> clears cabin filter and hides button
            browser.set_viewport(1440, 900, mobile=False, dpr=1)
            browser.pump(250)
            toggle_locale_via_ui(browser)
            _reset_spy(browser)
            browser.real_click('.results-group-divider [data-group-action="show-all-cabins"]', after_ms=400)
            browser.wait_until(
                "document.querySelectorAll('.results-group-divider [data-group-action=\"show-all-cabins\"]').length === 0",
                "show-all-cabins cleared filter and hid itself",
                timeout_ms=8000,
            )
            all_cab_search = [e for e in _get_spy_log(browser) if e["method"] == "POST" and "/vacations/search" in e["url"]]
            assert len(all_cab_search) == 1 and "preferred_cabins" not in all_cab_search[0]["body"], all_cab_search

            # Holiday mode -> widen-flex-4 MUST NOT appear
            browser.real_click('.mode-tab-btn[data-mode="HOLIDAY_DIRECT_INTENT"]', after_ms=250)
            browser.eval(
                """
                (() => {
                  const sel = document.getElementById('select-direct-holiday');
                  if (sel && sel.options.length > 0) {
                    const pesach = Array.from(sel.options).find((o) => o.value === 'PESACH') || sel.options[0];
                    sel.value = pesach.value;
                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                  }
                  return true;
                })()
                """
            )
            browser.real_click("#btn-run-search", after_ms=450)
            browser.pump(400)
            assert browser.eval("document.querySelectorAll('.results-group-divider [data-group-action=\"widen-flex-4\"]').length") == 0

            # Unchanged regression anchor #1: zero-results radar card (#m6-btn-activate-radar) still renders on 0-result search
            browser.real_click('.mode-tab-btn[data-mode="SPECIFIC_DATES"]', after_ms=200)
            browser.eval(
                """
                (() => {
                  const d = document.getElementById('input-dep-date');
                  const r = document.getElementById('input-ret-date');
                  const dest = document.getElementById('select-destination');
                  if (d) { d.value = '2027-08-10'; d.dispatchEvent(new Event('change', { bubbles: true })); }
                  if (r) { r.value = '2027-08-17'; r.dispatchEvent(new Event('change', { bubbles: true })); }
                  if (dest) { dest.value = 'NYC'; dest.dispatchEvent(new Event('change', { bubbles: true })); }
                  return true;
                })()
                """
            )
            browser.real_click("#btn-run-search", after_ms=450)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-btn-activate-radar'))",
                "zero-results #m6-btn-activate-radar still rendered unchanged",
                timeout_ms=8000,
            )

            # Unchanged regression anchor #2: Alerts dashboard delete still requires inline confirmation bar (no 1-click delete)
            r_create = user.post(
                "/api/v1/alerts",
                json={
                    "alert_name": "Dashboard delete check",
                    "origin_iata": "TLV",
                    "destination_iatas": ["ROM"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": "2027-05-08",
                    "window_end_date": "2027-05-12",
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "match_direction": "INBOUND_ONLY",
                    "notify_email": False,
                },
            )
            assert r_create.status_code == 201, r_create.text
            open_hunter_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-request-del-alert'))",
                "alerts dashboard delete button visible",
                timeout_ms=8000,
            )
            browser.real_click(".m6-request-del-alert", after_ms=250)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-inline-confirm-bar .m6-confirm-del-alert'))",
                "inline delete confirmation bar visible",
                timeout_ms=6000,
            )
            # Alert MUST still exist before clicking confirm
            assert len(get_alerts(user)) == 1
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="s3a_t5_group_aria_anchors")


# ---------------------------------------------------------------------------
# 6. Regression: Stale notificationsOptIn desync + mid-modal opt-out + 2-cabin PATCH preservation
# ---------------------------------------------------------------------------
def test_t4_s3a_stale_optin_desync_recovery_and_multicabin_edit_preservation() -> None:
    """Regressions for Finding #1 (stale st.notificationsOptIn + mid-modal 409 recovery) & Reviewer Minor #2 (2-cabin edit preservation)."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="s3a.regress@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)
        sync_one_way_leg(
            env,
            "FCO",
            CLEAN_DEP,
            "OUTBOUND",
            flight_number="LY385",
            dep_time="07:15",
            arr_time="10:00",
            economy_seats="2+",
            premium_seats="2+",
            business_seats="2+",
            client=user,
        )
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="s3a.regress@gmail.com")
            _install_alert_fetch_spy(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=1
            )

            # --- Part A: Finding #1 regression (server-side opt-out during open session -> refresh -> 1-click -> Change opt-in) ---
            r_optout = user.put("/api/v1/auth/notifications", json={"notifications_enabled": False})
            assert r_optout.status_code == 200, r_optout.text

            # Refresh alerts via normal UI navigation (open & close Hunter view)
            open_hunter_view(browser)
            browser.real_click("#m6-btn-back-to-search", after_ms=350)
            browser.wait_until(
                "Boolean(document.querySelector('.proposal-card[data-destination-iata=\"FCO\"][data-bonus-directions=\"outbound\"] .route-alert-trigger'))",
                "returned to search results with FCO one-way card visible",
                timeout_ms=10000,
            )

            fco_trigger_js = find_missing_leg_alert_trigger_js("FCO", "outbound")
            _reset_spy(browser)
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO 1-click after server-side opt-out", after_ms=300)
            inapp_toast = wait_for_action_toast(browser)
            assert "עדכון באתר בלבד" in inapp_toast["messageText"], inapp_toast
            assert "נעדכן גם במייל" not in inapp_toast["messageText"], inapp_toast

            created_inapp = get_alerts(user)
            assert len(created_inapp) == 1 and created_inapp[0]["notify_email"] is False, created_inapp
            aid_1 = created_inapp[0]["id"]

            # Open "שינוי", check #m6-ow-notify-email ON -> consent disclosure hint MUST appear
            click_action_toast_button(browser, "change")
            browser.wait_until(
                "Boolean(document.querySelector('#m6-oneway-alert-modal #m6-ow-notify-email'))",
                "edit modal open for stale opt-in recovery",
                timeout_ms=8000,
            )
            set_compact_alert_notify_email(browser, True)
            hint_state = browser.eval(
                """
                (() => ({
                  checked: Boolean(document.querySelector('#m6-ow-notify-email')?.checked),
                  hintText: (document.querySelector('#m6-oneway-alert-modal .m6-form-hint')?.innerText || '').trim(),
                }))()
                """
            )
            assert hint_state["checked"] is True, hint_state
            assert "סימון זה יפעיל התראות מייל עבור חשבונך" in hint_state["hintText"], hint_state

            # Submit "שמירת השינוי" -> PATCH sends notify_email=True & enable_notifications=True, returns 200, closes modal
            _reset_spy(browser)
            submit_compact_alert_modal(browser, wait_close=True)
            patch_calls = [e for e in _get_spy_log(browser) if e["method"] == "PATCH" and f"/api/v1/alerts/{aid_1}" in e["url"]]
            assert len(patch_calls) == 1 and patch_calls[0]["status"] == 200, patch_calls
            assert patch_calls[0]["body"].get("notify_email") is True, patch_calls[0]
            assert patch_calls[0]["body"].get("enable_notifications") is True, patch_calls[0]

            al_resp = user.get("/api/v1/alerts")
            assert al_resp.status_code == 200, al_resp.text
            al_json = al_resp.json()
            assert al_json.get("notifications_enabled") is True, al_json
            assert len(al_json.get("alerts") or []) == 1 and al_json["alerts"][0]["notify_email"] is True, al_json

            # --- Part B: Mid-modal server-side opt-out safeguard (edit modal open while opted-in -> server opt-out -> 409 -> re-render hint -> 2nd click succeeds) ---
            assert user.delete(f"/api/v1/alerts/{aid_1}").status_code == 200
            _reset_spy(browser)
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO 1-click while opted-in for mid-modal test", after_ms=300)
            wait_for_action_toast(browser)
            created_mid = get_alerts(user)
            assert len(created_mid) == 1 and created_mid[0]["notify_email"] is True, created_mid
            aid_mid = created_mid[0]["id"]

            click_action_toast_button(browser, "change")
            browser.wait_until(
                "Boolean(document.querySelector('#m6-oneway-alert-modal #m6-ow-notify-email'))",
                "edit modal open for mid-modal opt-out recovery",
                timeout_ms=8000,
            )
            # Opt out server-side WHILE edit modal is already open
            r_optout2 = user.put("/api/v1/auth/notifications", json={"notifications_enabled": False})
            assert r_optout2.status_code == 200, r_optout2.text

            _reset_spy(browser)
            browser.real_click("#m6-ow-alert-submit", after_ms=400)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-oneway-alert-modal .m6-form-hint') && (document.querySelector('#m6-oneway-alert-modal .m6-form-hint').innerText || '').includes('סימון זה יפעיל התראות מייל'))",
                "mid-modal 409 recovery revealed consent disclosure hint",
                timeout_ms=8000,
            )
            first_patches = [e for e in _get_spy_log(browser) if e["method"] == "PATCH" and f"/api/v1/alerts/{aid_mid}" in e["url"]]
            assert len(first_patches) == 1 and first_patches[0]["status"] == 409, first_patches
            mid_err = browser.eval("(document.querySelector('#m6-oneway-alert-modal .m6-form-error')?.innerText || '').trim()")
            assert "שמירת השינוי" in mid_err, mid_err

            # Second click confirms enabling email -> sends enable_notifications=True and succeeds with 200
            _reset_spy(browser)
            submit_compact_alert_modal(browser, wait_close=True)
            second_patches = [e for e in _get_spy_log(browser) if e["method"] == "PATCH" and f"/api/v1/alerts/{aid_mid}" in e["url"]]
            assert len(second_patches) == 1 and second_patches[0]["status"] == 200, second_patches
            assert second_patches[0]["body"].get("notify_email") is True, second_patches[0]
            assert second_patches[0]["body"].get("enable_notifications") is True, second_patches[0]
            al_resp2 = user.get("/api/v1/alerts").json()
            assert al_resp2.get("notifications_enabled") is True and al_resp2["alerts"][0]["notify_email"] is True, al_resp2
            # Chromium logs the intentional mid-modal 409 response as a resource error; assert no other JS error occurred, then clear before Part C.
            mid_js_errs = browser.js_errors()
            assert all("409" in e and aid_mid in e for e in mid_js_errs), f"Unexpected JS errors in Part B: {mid_js_errs}"
            browser.clear_js_errors()

            # --- Part C: Reviewer Minor #2 polish (2-cabin PREMIUM+BUSINESS filtered search -> 1-click -> Change dates only -> PATCH preserves both cabins) ---
            assert user.delete(f"/api/v1/alerts/{aid_mid}").status_code == 200
            _open_filters_drawer(browser)
            browser.real_click('#cabin-filter-selector [data-cabin="PREMIUM"]', after_ms=350)
            browser.real_click('#cabin-filter-selector [data-cabin="BUSINESS"]', after_ms=400)
            browser.wait_until(
                """
                (() => {
                  const p = document.querySelector('#cabin-filter-selector [data-cabin="PREMIUM"]')?.getAttribute('aria-pressed') === 'true';
                  const b = document.querySelector('#cabin-filter-selector [data-cabin="BUSINESS"]')?.getAttribute('aria-pressed') === 'true';
                  const chip = Boolean(document.querySelector('.results-filter-chip'));
                  const card = Boolean(document.querySelector('.proposal-card[data-destination-iata="FCO"][data-bonus-directions="outbound"] .route-alert-trigger'));
                  return p && b && chip && card;
                })()
                """,
                "PREMIUM + BUSINESS 2-cabin filter applied with FCO card visible",
                timeout_ms=10000,
            )

            _reset_spy(browser)
            clear_m6_toasts(browser)
            browser.real_click_element_js(fco_trigger_js, what="FCO 2-cabin 1-click trigger", after_ms=300)
            wait_for_action_toast(browser)
            two_cab_created = get_alerts(user)
            assert len(two_cab_created) == 1 and two_cab_created[0]["preferred_cabins"] == ["PREMIUM", "BUSINESS"], two_cab_created
            aid_2cab = two_cab_created[0]["id"]

            # Click "שינוי", edit ONLY dates (leave #m6-ow-cabin untouched), submit -> PATCH preserves ["PREMIUM", "BUSINESS"]
            click_action_toast_button(browser, "change")
            browser.wait_until(
                "Boolean(document.querySelector('#m6-oneway-alert-modal #m6-ow-date-start'))",
                "2-cabin edit modal open",
                timeout_ms=8000,
            )
            _reset_spy(browser)
            set_compact_alert_dates(browser, "2027-05-08", "2027-05-12")
            submit_compact_alert_modal(browser, wait_close=True)
            two_cab_patches = [e for e in _get_spy_log(browser) if e["method"] == "PATCH" and f"/api/v1/alerts/{aid_2cab}" in e["url"]]
            assert len(two_cab_patches) == 1 and two_cab_patches[0]["status"] == 200, two_cab_patches
            assert two_cab_patches[0]["body"].get("preferred_cabins") == ["PREMIUM", "BUSINESS"], two_cab_patches[0]

            two_cab_after = get_alerts(user)
            assert len(two_cab_after) == 1 and two_cab_after[0]["id"] == aid_2cab, two_cab_after
            assert two_cab_after[0]["preferred_cabins"] == ["PREMIUM", "BUSINESS"], two_cab_after
            assert two_cab_after[0]["window_start_date"] == "2027-05-08", two_cab_after
            assert two_cab_after[0]["window_end_date"] == "2027-05-12", two_cab_after
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="s3a_t6_regressions")


# ===========================================================================
# Stage 4 (Feature 3B): One-Way Search Mode Browser E2E Scenarios
# ===========================================================================
def test_s4_t1_oneway_tab_wide_date_picker_single_day_and_range_and_rt_restore() -> None:
    """Tab switch -> direction toggle, v3 single wide date field (2-box RT hidden), vacation controls hidden, CTA copy, picker 1-click/2-click/max-31 disabled, 1-click live sync + open-popover search (no 422), and RT date restore."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="ow.picker@gmail.com")
        clear_env_bonus_rows(env)
        sync_one_way_leg(
            env,
            "FCO",
            "2027-04-20",
            "OUTBOUND",
            flight_number="LY385",
            dep_time="07:15",
            arr_time="10:00",
            economy_seats="2+",
            premium_seats=0,
            business_seats=0,
            client=user,
        )
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900)
            wait_spa_boot(browser)
            _install_alert_fetch_spy(browser)

            # Set known RT dates before entering OW mode
            browser.eval(
                """
                (() => {
                  const dep = document.getElementById('input-dep-date');
                  const ret = document.getElementById('input-ret-date');
                  dep.value = '2027-04-12';
                  ret.value = '2027-04-19';
                  dep.dispatchEvent(new Event('change', { bubbles: true }));
                  ret.dispatchEvent(new Event('change', { bubbles: true }));
                })()
                """
            )
            browser.pump(120)

            # Switch to ONE_WAY_SEARCH tab
            browser.real_click("#tab-mode-oneway", after_ms=260)
            ow_ui = browser.eval(
                """
                (() => {
                  const vis = (sel) => {
                    const el = document.querySelector(sel);
                    if (!el || el.hidden) return false;
                    const cs = getComputedStyle(el);
                    return cs.display !== 'none' && cs.visibility !== 'hidden' && el.getBoundingClientRect().height > 0;
                  };
                  return {
                    tabSelected: document.getElementById('tab-mode-oneway')?.getAttribute('aria-selected'),
                    dirVis: vis('#controls-one-way-direction'),
                    wideDateVis: vis('#btn-ow-date-window-trigger'),
                    rtDepVis: vis('#btn-dep-date-trigger'),
                    rtRetVis: vis('#btn-ret-date-trigger'),
                    flexHelperVis: vis('#dates-flex-helper-line'),
                    nightsPillVis: vis('#dates-nights-pill'),
                    ctaText: (document.getElementById('btn-run-search')?.innerText || '').trim(),
                    owLabel: (document.getElementById('ow-date-window-display')?.innerText || '').trim(),
                    depVal: document.getElementById('input-dep-date')?.value,
                    retVal: document.getElementById('input-ret-date')?.value,
                  };
                })()
                """
            )
            assert ow_ui["tabSelected"] == "true", ow_ui
            assert ow_ui["dirVis"] is True, ow_ui
            assert ow_ui["wideDateVis"] is True, ow_ui
            assert ow_ui["rtDepVis"] is False and ow_ui["rtRetVis"] is False, ow_ui
            assert ow_ui["flexHelperVis"] is False and ow_ui["nightsPillVis"] is False, ow_ui
            assert ow_ui["ctaText"] == "✈️ מצא טיסות בונוס", ow_ui
            assert "5 ימים" in ow_ui["owLabel"], ow_ui

            # Open secondary drawer in OW mode -> ONLY cabin filter visible (workdays budget, flex, vacation style all hidden!)
            browser.real_click("#btn-toggle-search-filters", after_ms=220)
            drawer_vis = browser.eval(
                """
                (() => {
                  const vis = (id) => {
                    const el = document.getElementById(id);
                    if (!el || el.hidden) return false;
                    const cs = getComputedStyle(el);
                    return cs.display !== 'none' && el.getBoundingClientRect().height > 0;
                  };
                  return {
                    cabin: vis('cabin-filter-panel'),
                    vacType: vis('vacation-type-filter-panel'),
                    workdays: vis('controls-workday-budget'),
                    dateFlex: vis('controls-date-flex-drawer'),
                    holDur: vis('controls-holiday-duration'),
                  };
                })()
                """
            )
            assert drawer_vis == {
                "cabin": True,
                "vacType": False,
                "workdays": False,
                "dateFlex": False,
                "holDur": False,
            }, drawer_vis
            browser.real_click("#btn-toggle-search-filters", after_ms=180)

            # Open picker via single wide trigger: 1 click + Close ("סגירה") = single day (NOT +7d!)
            browser.real_click("#btn-ow-date-window-trigger", after_ms=250)
            browser.wait_until(
                "Boolean(document.getElementById('date-range-popover') && !document.getElementById('date-range-popover').hidden)",
                "DRP open in OW mode",
                timeout_ms=6000,
            )
            # Click 2027-04-12 (first click), verify day 32 (2027-05-13, +31 days) is disabled while day 31 (2027-05-12, +30 days) is enabled!
            browser.real_click('button[data-drp-iso="2027-04-12"]', after_ms=220)
            cap_check = browser.eval(
                """
                (() => {
                  const d31 = document.querySelector('button[data-drp-iso="2027-05-12"]');
                  const d32 = document.querySelector('button[data-drp-iso="2027-05-13"]');
                  const step = (document.getElementById('drp-step-pill')?.innerText || '').trim();
                  return {
                    d31Exists: Boolean(d31),
                    d31Disabled: d31 ? Boolean(d31.disabled) : null,
                    d32Exists: Boolean(d32),
                    d32Disabled: d32 ? Boolean(d32.disabled) : null,
                    step,
                  };
                })()
                """
            )
            assert cap_check["d31Exists"] and cap_check["d31Disabled"] is False, cap_check
            assert cap_check["d32Exists"] and cap_check["d32Disabled"] is True, cap_check
            assert "31" in cap_check["step"], cap_check

            # Click Close after 1 click -> commits single day 2027-04-12..2027-04-12 (NOT +7d!)
            browser.real_click('[data-drp-close="1"]', after_ms=220)
            after_one_click = browser.eval(
                """
                (() => ({
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  label: (document.getElementById('ow-date-window-display')?.innerText || '').trim(),
                }))()
                """
            )
            assert after_one_click["dep"] == "2027-04-12" and after_one_click["ret"] == "2027-04-12", after_one_click
            assert "יום אחד" in after_one_click["label"], after_one_click

            # Open again, click 2027-04-14 twice (2nd click on same day) -> commits single day 2027-04-14
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            browser.real_click('button[data-drp-iso="2027-04-14"]', after_ms=180)
            browser.real_click('button[data-drp-iso="2027-04-14"]', after_ms=220)
            assert browser.eval("document.getElementById('input-dep-date')?.value === '2027-04-14' && document.getElementById('input-ret-date')?.value === '2027-04-14'")

            # Open again, 2 clicks (2027-04-10 -> 2027-04-14) -> 5-day window
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            browser.real_click('button[data-drp-iso="2027-04-10"]', after_ms=180)
            browser.real_click('button[data-drp-iso="2027-04-14"]', after_ms=220)
            after_range = browser.eval(
                """
                (() => ({
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  label: (document.getElementById('ow-date-window-display')?.innerText || '').trim(),
                }))()
                """
            )
            assert after_range["dep"] == "2027-04-10" and after_range["ret"] == "2027-04-14", after_range
            assert "5 ימים" in after_range["label"], after_range

            # Finding 1 regression (A): from multi-day window 2027-04-10..2027-04-14,
            # 1 click on a day < old ret (2027-04-12) AND then an earlier day (2027-04-11) while popover stays open
            # must immediately sync #input-dep-date, #input-ret-date, and sessionStorage (no stale ret=2027-04-14!).
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            browser.real_click('button[data-drp-iso="2027-04-12"]', after_ms=200)
            mid_lt = browser.eval(
                """
                (() => ({
                  open: Boolean(document.getElementById('date-range-popover') && !document.getElementById('date-range-popover').hidden),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  ss: JSON.parse(sessionStorage.getItem('fvp_oneway_ui_state_v1') || 'null'),
                }))()
                """
            )
            assert mid_lt["open"] is True, mid_lt
            assert mid_lt["dep"] == "2027-04-12" and mid_lt["ret"] == "2027-04-12", mid_lt
            assert mid_lt["ss"] and mid_lt["ss"]["dep"] == "2027-04-12" and mid_lt["ss"]["ret"] == "2027-04-12", mid_lt

            # Click earlier day (iso < dateRangeDraftDep branch) while still in 'ret' step -> also syncs dep=ret=iso
            browser.real_click('button[data-drp-iso="2027-04-11"]', after_ms=200)
            mid_earlier = browser.eval(
                """
                (() => ({
                  open: Boolean(document.getElementById('date-range-popover') && !document.getElementById('date-range-popover').hidden),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  ss: JSON.parse(sessionStorage.getItem('fvp_oneway_ui_state_v1') || 'null'),
                }))()
                """
            )
            assert mid_earlier["open"] is True, mid_earlier
            assert mid_earlier["dep"] == "2027-04-11" and mid_earlier["ret"] == "2027-04-11", mid_earlier
            assert mid_earlier["ss"] and mid_earlier["ss"]["dep"] == "2027-04-11" and mid_earlier["ss"]["ret"] == "2027-04-11", mid_earlier

            # Restore multi-day 2027-04-10..2027-04-14 window via 2nd click (2027-04-14) after 2027-04-10
            browser.real_click('button[data-drp-iso="2027-04-10"]', after_ms=180)
            browser.real_click('button[data-drp-iso="2027-04-14"]', after_ms=220)
            assert browser.eval("document.getElementById('input-dep-date')?.value === '2027-04-10' && document.getElementById('input-ret-date')?.value === '2027-04-14'")

            # Finding 1 regression (B): from multi-day 2027-04-10..2027-04-14, open picker, 1 click on 2027-04-20 (> old ret),
            # verify live DOM & sessionStorage sync while popover is STILL open, then invoke #btn-run-search immediately while open ->
            # popover closes, HTTP 200 single-day OUTBOUND_ONLY search fires (never HTTP 422!), and FCO card renders.
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            browser.real_click('button[data-drp-iso="2027-04-20"]', after_ms=200)
            mid_gt = browser.eval(
                """
                (() => ({
                  open: Boolean(document.getElementById('date-range-popover') && !document.getElementById('date-range-popover').hidden),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  ss: JSON.parse(sessionStorage.getItem('fvp_oneway_ui_state_v1') || 'null'),
                }))()
                """
            )
            assert mid_gt["open"] is True, mid_gt
            assert mid_gt["dep"] == "2027-04-20" and mid_gt["ret"] == "2027-04-20", mid_gt
            assert mid_gt["ss"] and mid_gt["ss"]["dep"] == "2027-04-20" and mid_gt["ss"]["ret"] == "2027-04-20", mid_gt

            _reset_spy(browser)
            browser.eval("document.getElementById('btn-run-search')?.click()")
            browser.wait_until(
                "Boolean(document.getElementById('date-range-popover')?.hidden) && document.querySelectorAll('.proposal-card[data-destination-iata=\"FCO\"]').length === 1",
                "search while picker open closed popover and rendered FCO card",
                timeout_ms=10000,
            )
            ow_search_calls = [
                e for e in _get_spy_log(browser) if e["method"] == "POST" and "/vacations/search" in e["url"]
            ]
            assert len(ow_search_calls) == 1, ow_search_calls
            assert ow_search_calls[0]["status"] == 200, ow_search_calls
            assert ow_search_calls[0]["body"].get("search_direction") == "OUTBOUND_ONLY", ow_search_calls[0]
            assert ow_search_calls[0]["body"].get("specific_departure_date") == "2027-04-20", ow_search_calls[0]
            assert ow_search_calls[0]["body"].get("specific_return_date") == "2027-04-20", ow_search_calls[0]

            # Finding 1 regression (C): after 1 click (2027-04-20), clicking a 2nd day (2027-04-24) still widens cleanly to 5-day range!
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            browser.real_click('button[data-drp-iso="2027-04-20"]', after_ms=180)
            browser.real_click('button[data-drp-iso="2027-04-24"]', after_ms=220)
            widened = browser.eval(
                """
                (() => ({
                  closed: Boolean(document.getElementById('date-range-popover')?.hidden),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  label: (document.getElementById('ow-date-window-display')?.innerText || '').trim(),
                  ss: JSON.parse(sessionStorage.getItem('fvp_oneway_ui_state_v1') || 'null'),
                }))()
                """
            )
            assert widened["closed"] is True, widened
            assert widened["dep"] == "2027-04-20" and widened["ret"] == "2027-04-24", widened
            assert "5 ימים" in widened["label"], widened
            assert widened["ss"] and widened["ss"]["dep"] == "2027-04-20" and widened["ss"]["ret"] == "2027-04-24", widened

            # Toggle EN -> CTA becomes "✈️ Find Bonus Flights"
            toggle_locale_via_ui(browser)
            assert browser.eval("(document.getElementById('btn-run-search')?.innerText || '').trim()") == "✈️ Find Bonus Flights"
            toggle_locale_via_ui(browser)

            # Switch back to RT tab -> restores saved RT dates (2027-04-12..2027-04-19) & RT CTA
            browser.real_click("#tab-mode-specific", after_ms=240)
            rt_restored = browser.eval(
                """
                (() => ({
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  cta: (document.getElementById('btn-run-search')?.innerText || '').trim(),
                }))()
                """
            )
            assert rt_restored == {
                "dep": "2027-04-12",
                "ret": "2027-04-19",
                "cta": "✈️ מצא לי חופשות",
            }, rt_restored

            def _drp_navigate_to_iso(target_iso: str) -> None:
                for _ in range(18):
                    found = browser.eval(
                        f"Boolean(document.querySelector('#date-range-popover button[data-drp-iso=\"{target_iso}\"]'))"
                    )
                    if found:
                        return
                    first_iso = browser.eval(
                        "document.querySelector('#date-range-popover button[data-drp-iso]')?.getAttribute('data-drp-iso') || ''"
                    )
                    nav_dir = "prev" if (first_iso and target_iso < first_iso) else "next"
                    browser.real_click(f'#date-range-popover [data-drp-nav="{nav_dir}"]', after_ms=100)
                raise AssertionError(f"Could not navigate date-range-popover to {target_iso}")

            # Challenge 1 regression (P5.2): Saved 5-day OW (2027-04-10..2027-04-14) -> switch to RT ->
            # 1-click 2027-05-20 (popover open) -> real-click #tab-mode-oneway while open ->
            # saved 5-day OW window MUST be preserved intact in DOM & sessionStorage (NOT collapsed to 1 day!).
            browser.real_click("#tab-mode-oneway", after_ms=220)
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            _drp_navigate_to_iso("2027-04-10")
            browser.real_click('button[data-drp-iso="2027-04-10"]', after_ms=180)
            browser.real_click('button[data-drp-iso="2027-04-14"]', after_ms=220)
            browser.real_click("#tab-mode-specific", after_ms=220)
            browser.real_click("#btn-dep-date-trigger", after_ms=220)
            _drp_navigate_to_iso("2027-05-20")
            browser.real_click('button[data-drp-iso="2027-05-20"]', after_ms=200)
            assert browser.eval(
                "Boolean(document.getElementById('date-range-popover') && !document.getElementById('date-range-popover').hidden)"
            ) is True, "DRP should remain open after RT 1st click"
            browser.real_click("#tab-mode-oneway", after_ms=240)
            p52_state = browser.eval(
                """
                (() => ({
                  closed: Boolean(document.getElementById('date-range-popover')?.hidden),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  label: (document.getElementById('ow-date-window-display')?.innerText || '').trim(),
                  ss: JSON.parse(sessionStorage.getItem('fvp_oneway_ui_state_v1') || 'null'),
                }))()
                """
            )
            assert p52_state["closed"] is True, p52_state
            assert p52_state["dep"] == "2027-04-10" and p52_state["ret"] == "2027-04-14", p52_state
            assert "5 ימים" in p52_state["label"], p52_state
            assert p52_state["ss"] and p52_state["ss"]["dep"] == "2027-04-10" and p52_state["ss"]["ret"] == "2027-04-14", p52_state

            # Reverse direction (OW 1-click 2027-04-20 -> #tab-mode-specific while open -> #tab-mode-oneway):
            # commits single-day OW cleanly before restoring valid RT (2027-05-20..2027-05-27), then restores OW single-day.
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            _drp_navigate_to_iso("2027-04-20")
            browser.real_click('button[data-drp-iso="2027-04-20"]', after_ms=200)
            browser.real_click("#tab-mode-specific", after_ms=240)
            rev_rt = browser.eval(
                """
                (() => ({
                  closed: Boolean(document.getElementById('date-range-popover')?.hidden),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  ss: sessionStorage.getItem('fvp_oneway_ui_state_v1'),
                }))()
                """
            )
            assert rev_rt["closed"] is True, rev_rt
            assert rev_rt["dep"] == "2027-05-20" and rev_rt["ret"] == "2027-05-27", rev_rt
            assert rev_rt["ss"] is None, rev_rt
            browser.real_click("#tab-mode-oneway", after_ms=240)
            rev_ow = browser.eval(
                """
                (() => ({
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  label: (document.getElementById('ow-date-window-display')?.innerText || '').trim(),
                }))()
                """
            )
            assert rev_ow["dep"] == "2027-04-20" and rev_ow["ret"] == "2027-04-20", rev_ow
            assert "יום אחד" in rev_ow["label"], rev_ow

            # Challenge 1 regression (P5.1): Clean fresh boot (sessionStorage cleared + reload) ->
            # RT 1-click 2027-05-20 -> real-click #tab-mode-oneway while open -> OW gets 5-day default (2027-05-18..2027-05-22, "5 ימים") ->
            # real-click #tab-mode-specific restores RT (2027-05-20..2027-05-27) -> #btn-run-search returns HTTP 200 (never 422!).
            browser.eval("sessionStorage.clear()")
            browser.reload()
            wait_spa_boot(browser)
            _install_alert_fetch_spy(browser)
            browser.real_click("#btn-dep-date-trigger", after_ms=220)
            _drp_navigate_to_iso("2027-05-20")
            browser.real_click('button[data-drp-iso="2027-05-20"]', after_ms=200)
            assert browser.eval(
                "Boolean(document.getElementById('date-range-popover') && !document.getElementById('date-range-popover').hidden)"
            ) is True, "DRP should remain open after fresh RT 1st click"
            browser.real_click("#tab-mode-oneway", after_ms=240)
            p51_ow = browser.eval(
                """
                (() => ({
                  closed: Boolean(document.getElementById('date-range-popover')?.hidden),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  label: (document.getElementById('ow-date-window-display')?.innerText || '').trim(),
                  ss: JSON.parse(sessionStorage.getItem('fvp_oneway_ui_state_v1') || 'null'),
                }))()
                """
            )
            assert p51_ow["closed"] is True, p51_ow
            assert p51_ow["dep"] == "2027-05-18" and p51_ow["ret"] == "2027-05-22", p51_ow
            assert "5 ימים" in p51_ow["label"], p51_ow
            assert p51_ow["ss"] and p51_ow["ss"]["dep"] == "2027-05-18" and p51_ow["ss"]["ret"] == "2027-05-22", p51_ow

            browser.real_click("#tab-mode-specific", after_ms=240)
            p51_rt = browser.eval(
                """
                (() => ({
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                }))()
                """
            )
            assert p51_rt == {"dep": "2027-05-20", "ret": "2027-05-27"}, p51_rt

            _reset_spy(browser)
            browser.real_click("#btn-run-search", after_ms=250)
            browser.wait_until(
                "(window.__ow3aLog || []).some((e) => e.method === 'POST' && e.url.includes('/vacations/search') && e.status !== null)",
                "P5.1 RT search response received",
                timeout_ms=10000,
            )
            p51_calls = [
                e for e in _get_spy_log(browser) if e["method"] == "POST" and "/vacations/search" in e["url"]
            ]
            assert len(p51_calls) == 1, p51_calls
            assert p51_calls[0]["status"] == 200, p51_calls
            assert p51_calls[0]["body"].get("specific_departure_date") == "2027-05-20", p51_calls[0]
            assert p51_calls[0]["body"].get("specific_return_date") == "2027-05-27", p51_calls[0]

            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="s4_t1_picker")


def test_s4_t2_oneway_results_v3_order_no_score_en_clean_and_favorites_parity() -> None:
    """Full OW search E2E: v3 seats-first->date order (no points!), zero score header, zero group divider, zero 3-letter EN caps on fronts, and save-to-favorites + reload parity."""
    with M7TestEnv() as env:
        user, _sess = env.make_user_client(email="ow.fav@gmail.com", display_name="OW Fav Tester")
        clear_env_bonus_rows(env)
        # Seed 3 outbound flights designed to verify v3 ranking without points:
        # 1) Apr 12 FCO Business 2+ (high points, full seats, earlier date) -> MUST be #1
        # 2) Apr 15 ATH Economy 2+ (low points, full seats, later date) -> MUST be #2
        # 3) Apr 11 MAD Economy 1 (low points, partial seats, earliest date) -> MUST be #3
        sync_one_way_leg(env, "MAD", "2027-04-11", "OUTBOUND", flight_number="LY395", economy_seats=1, premium_seats=0, business_seats=0, client=user)
        sync_one_way_leg(env, "FCO", "2027-04-12", "OUTBOUND", flight_number="LY385", economy_seats=0, premium_seats=0, business_seats="2+", client=user)
        sync_one_way_leg(env, "ATH", "2027-04-15", "OUTBOUND", flight_number="LY541", economy_seats="2+", premium_seats=0, business_seats=0, client=user)

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900)
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)

            browser.real_click("#tab-mode-oneway", after_ms=250)
            browser.eval(
                """
                (() => {
                  const dep = document.getElementById('input-dep-date');
                  const ret = document.getElementById('input-ret-date');
                  dep.value = '2027-04-11';
                  ret.value = '2027-04-16';
                  dep.dispatchEvent(new Event('input', { bubbles: true }));
                  ret.dispatchEvent(new Event('input', { bubbles: true }));
                })()
                """
            )
            browser.real_click("#btn-run-search", after_ms=500)
            browser.wait_until(
                "document.querySelectorAll('.proposal-card').length === 3",
                "3 OW cards rendered",
                timeout_ms=12000,
            )

            res_he = browser.eval(
                """
                (() => ({
                  dests: Array.from(document.querySelectorAll('.proposal-card')).map((c) => c.getAttribute('data-destination-iata')),
                  headerTitle: (document.querySelector('.results-oneway-header-title')?.innerText || '').trim(),
                  headerSub: (document.querySelector('.results-oneway-header-sub')?.innerText || '').trim(),
                  scoreHeaders: document.querySelectorAll('.stub-score-header').length,
                  dividers: document.querySelectorAll('.results-group-divider').length,
                }))()
                """
            )
            assert res_he["dests"] == ["FCO", "ATH", "MAD"], f"Expected v3 order FCO->ATH->MAD: {res_he}"
            assert "טיסות בונוס בכיוון אחד" in res_he["headerTitle"] and "יציאה מישראל" in res_he["headerTitle"], res_he
            assert res_he["headerSub"] == "מסודר לפי זמינות מושבים ותאריך", res_he
            assert "נקודות" not in res_he["headerSub"], res_he
            assert res_he["scoreHeaders"] == 0 and res_he["dividers"] == 0, res_he

            # Toggle EN -> verify subtitle (no "points") & ZERO 3-letter all-caps IATA tokens on visible card fronts!
            toggle_locale_via_ui(browser)
            en_check = browser.eval(
                """
                (() => {
                  const sub = (document.querySelector('.results-oneway-header-sub')?.innerText || '').trim();
                  const fronts = Array.from(document.querySelectorAll('.proposal-card')).map((c) => {
                    const clone = c.cloneNode(true);
                    clone.querySelectorAll('details, .kpi-tooltip, .card-more-menu').forEach((n) => n.remove());
                    return (clone.textContent || '').replace(/\\s+/g, ' ').trim();
                  });
                  return { sub, fronts };
                })()
                """
            )
            assert en_check["sub"] == "Sorted by seat availability and date", en_check
            assert "points" not in en_check["sub"].lower(), en_check
            for idx, txt in enumerate(en_check["fronts"]):
                bad_caps = [t for t in re.findall(r"\b[A-Z]{3}\b", txt) if t not in ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT")]
                assert bad_caps == [], f"EN OW card {idx} leaked 3-letter caps {bad_caps}: {txt}"

            toggle_locale_via_ui(browser)

            # Save top OW result (FCO Business) to favorites & verify via Favorites view after reload!
            browser.real_click('.proposal-card[data-destination-iata="FCO"] .btn-save-favorite', after_ms=600)
            browser.wait_until(
                "document.querySelector('.proposal-card[data-destination-iata=\"FCO\"] .btn-save-favorite')?.getAttribute('aria-pressed') === 'true'",
                "FCO OW card marked as saved favorite",
                timeout_ms=8000,
            )
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            open_favorites_view(browser)
            browser.wait_until(
                "document.querySelectorAll('.m6-fav-card-wrap .proposal-card').length >= 1",
                "saved OW favorite rendered after reload",
                timeout_ms=10000,
            )
            fav_dest = browser.eval(
                "document.querySelector('.m6-fav-card-wrap .proposal-card')?.getAttribute('data-destination-iata')"
            )
            assert fav_dest == "FCO", f"Expected FCO in favorites after reload, got {fav_dest}"

            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="s4_t2_results_and_fav")


def test_s4_t3_oneway_signout_delete_profile_and_bridge_open_picker() -> None:
    """Live CDP regressions for M7.1 (sign out from single-day OW), M7.2 (delete saved profile from single-day OW), and M7.3 (FVP_BRIDGE.applySearchFromHuntOrMatch while OW date picker is open)."""
    with M7TestEnv() as env:
        user, _sess = env.make_user_client(email="ow.m7reg@gmail.com", display_name="OW M7 Tester")
        clear_env_bonus_rows(env)
        sync_one_way_leg(env, "FCO", "2027-04-20", "OUTBOUND", flight_number="LY385", economy_seats="2+", client=user)
        sync_one_way_leg(env, "ATH", "2027-05-12", "OUTBOUND", flight_number="LY541", economy_seats="2+", client=user)

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900)
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_alert_fetch_spy(browser)

            def _drp_nav(target_iso: str) -> None:
                for _ in range(18):
                    if browser.eval(
                        f"Boolean(document.querySelector('#date-range-popover button[data-drp-iso=\"{target_iso}\"]'))"
                    ):
                        return
                    first_iso = browser.eval(
                        "document.querySelector('#date-range-popover button[data-drp-iso]')?.getAttribute('data-drp-iso') || ''"
                    )
                    nav_dir = "prev" if (first_iso and target_iso < first_iso) else "next"
                    browser.real_click(f'#date-range-popover [data-drp-nav="{nav_dir}"]', after_ms=100)
                raise AssertionError(f"Could not navigate date-range-popover to {target_iso}")

            # M7.3: In OUTBOUND_ONLY, 1-click 2027-04-20 (popover remains open) ->
            # FVP_BRIDGE.applySearchFromHuntOrMatch(5-day OW 2027-05-10..2027-05-14, same dir) ->
            # popover closes and search sends full 5-day window (NOT collapsed to 1 day!).
            browser.real_click("#tab-mode-oneway", after_ms=220)
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            _drp_nav("2027-04-20")
            browser.real_click('button[data-drp-iso="2027-04-20"]', after_ms=200)
            assert browser.eval(
                "Boolean(document.getElementById('date-range-popover') && !document.getElementById('date-range-popover').hidden)"
            ) is True, "OW DRP should stay open after 1-click before bridge call"

            _reset_spy(browser)
            browser.eval(
                """
                window.FVP_BRIDGE.applySearchFromHuntOrMatch({
                  match_direction: 'OUTBOUND_ONLY',
                  departure_date: '2027-05-10',
                  return_date: '2027-05-14',
                })
                """
            )
            browser.wait_until(
                "(window.__ow3aLog || []).some((e) => e.method === 'POST' && e.url.includes('/vacations/search') && e.status !== null)",
                "M7.3 bridge OW search completed",
                timeout_ms=10000,
            )
            m73_state = browser.eval(
                """
                (() => ({
                  closed: Boolean(document.getElementById('date-range-popover')?.hidden),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  label: (document.getElementById('ow-date-window-display')?.innerText || '').trim(),
                  ss: JSON.parse(sessionStorage.getItem('fvp_oneway_ui_state_v1') || 'null'),
                }))()
                """
            )
            assert m73_state["closed"] is True, m73_state
            assert m73_state["dep"] == "2027-05-10" and m73_state["ret"] == "2027-05-14", m73_state
            assert "5 ימים" in m73_state["label"], m73_state
            assert m73_state["ss"] and m73_state["ss"]["dep"] == "2027-05-10" and m73_state["ss"]["ret"] == "2027-05-14", m73_state
            m73_calls = [
                e for e in _get_spy_log(browser) if e["method"] == "POST" and "/vacations/search" in e["url"]
            ]
            assert len(m73_calls) == 1, m73_calls
            assert m73_calls[0]["status"] == 200, m73_calls
            assert m73_calls[0]["body"].get("search_direction") == "OUTBOUND_ONLY", m73_calls[0]
            assert m73_calls[0]["body"].get("specific_departure_date") == "2027-05-10", m73_calls[0]
            assert m73_calls[0]["body"].get("specific_return_date") == "2027-05-14", m73_calls[0]

            # M7.2: Signed-in user selects single-day OW 2027-04-20 -> deletes saved profile ->
            # auto-fired POST /api/v1/vacations/search MUST return HTTP 200 with ret > dep (never HTTP 422!).
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            _drp_nav("2027-04-20")
            browser.real_click('button[data-drp-iso="2027-04-20"]', after_ms=180)
            browser.real_click('button[data-drp-iso="2027-04-20"]', after_ms=220)
            assert browser.eval(
                "document.getElementById('input-dep-date')?.value === '2027-04-20' && document.getElementById('input-ret-date')?.value === '2027-04-20'"
            ), "Expected single-day OW 2027-04-20 before delete-profile"

            browser.real_click("#btn-header-account", after_ms=220)
            browser.real_click("#btn-delete-profile", after_ms=200)
            _reset_spy(browser)
            browser.real_click("#btn-confirm-delete-profile", after_ms=250)
            browser.wait_until(
                "(window.__ow3aLog || []).some((e) => e.method === 'POST' && e.url.includes('/vacations/search') && e.status !== null)"
                " && (document.getElementById('auth-save-feedback')?.textContent || '').includes('נמחקו')",
                "M7.2 delete-profile auto-search completed",
                timeout_ms=12000,
            )
            m72_state = browser.eval(
                """
                (() => ({
                  tab: document.querySelector('.mode-tab-btn.active')?.getAttribute('data-mode'),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  ssLen: sessionStorage.length,
                  lsKeys: Object.keys(localStorage),
                }))()
                """
            )
            assert m72_state["tab"] == "SPECIFIC_DATES", m72_state
            assert m72_state["dep"] and m72_state["ret"] and m72_state["ret"] > m72_state["dep"], m72_state
            assert m72_state["ssLen"] == 0 and set(m72_state["lsKeys"]) <= {
                "fvp_whats_new_seen_v1",
                "fvp_ignore_analytics_v1",
            }, m72_state
            m72_calls = [
                e for e in _get_spy_log(browser) if e["method"] == "POST" and "/vacations/search" in e["url"]
            ]
            assert len(m72_calls) == 1, m72_calls
            assert m72_calls[0]["status"] == 200, m72_calls
            assert m72_calls[0]["body"].get("specific_return_date") > m72_calls[0]["body"].get("specific_departure_date"), m72_calls[0]

            # M7.1: Signed-in user selects single-day OW 2027-04-20 -> clicks #btn-header-signout ->
            # active tab is SPECIFIC_DATES, ret > dep, sessionStorage.length === 0, localStorage.length === 0,
            # and clicking #btn-run-search returns HTTP 200 (never HTTP 422!).
            browser.real_click("#tab-mode-oneway", after_ms=220)
            browser.real_click("#btn-ow-date-window-trigger", after_ms=220)
            _drp_nav("2027-04-20")
            browser.real_click('button[data-drp-iso="2027-04-20"]', after_ms=180)
            browser.real_click('button[data-drp-iso="2027-04-20"]', after_ms=220)
            assert browser.eval(
                "document.getElementById('input-dep-date')?.value === '2027-04-20' && document.getElementById('input-ret-date')?.value === '2027-04-20' && Boolean(sessionStorage.getItem('fvp_oneway_ui_state_v1'))"
            ), "Expected single-day OW 2027-04-20 + sessionStorage before sign-out"

            browser.real_click("#btn-header-signout", after_ms=250)
            browser.wait_until(
                "Boolean(document.getElementById('btn-header-signout')?.hidden) && !document.getElementById('btn-header-auth')?.hidden",
                "M7.1 sign-out completed",
                timeout_ms=10000,
            )
            m71_state = browser.eval(
                """
                (() => ({
                  tab: document.querySelector('.mode-tab-btn.active')?.getAttribute('data-mode'),
                  dep: document.getElementById('input-dep-date')?.value,
                  ret: document.getElementById('input-ret-date')?.value,
                  ssLen: sessionStorage.length,
                  lsKeys: Object.keys(localStorage),
                }))()
                """
            )
            assert m71_state["tab"] == "SPECIFIC_DATES", m71_state
            assert m71_state["dep"] and m71_state["ret"] and m71_state["ret"] > m71_state["dep"], m71_state
            assert m71_state["ssLen"] == 0 and set(m71_state["lsKeys"]) <= {
                "fvp_whats_new_seen_v1",
                "fvp_ignore_analytics_v1",
            }, m71_state

            _reset_spy(browser)
            browser.real_click("#btn-run-search", after_ms=250)
            browser.wait_until(
                "(window.__ow3aLog || []).some((e) => e.method === 'POST' && e.url.includes('/vacations/search') && e.status !== null)",
                "M7.1 post-signout RT search completed",
                timeout_ms=10000,
            )
            m71_calls = [
                e for e in _get_spy_log(browser) if e["method"] == "POST" and "/vacations/search" in e["url"]
            ]
            assert len(m71_calls) == 1, m71_calls
            assert m71_calls[0]["status"] == 200, m71_calls
            assert m71_calls[0]["body"].get("specific_return_date") > m71_calls[0]["body"].get("specific_departure_date"), m71_calls[0]

            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="s4_t3_m7_regressions")



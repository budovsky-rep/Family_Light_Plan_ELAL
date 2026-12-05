"""Tier 5 Adversarial Coverage Hardening Suite (`tests/e2e/m7_upgrade/test_m7_tier5_hardening.py`).

Pure `pytest` functions ONLY (zero `unittest.TestCase` subclasses so `unittest`
discovery in `tests/e2e/run_e2e.py` remains at exact 400 tests).

Permanently locks down all 4 verified Tier-5 real bugs + 6 high-value security,
migration, mobile ergonomic, and API regression invariants:
  1. `test_t5_01_expired_alert_patch_reactivates_evaluates_and_rejects_past_dates`
  2. `test_t5_02_browser_expired_alert_update_dates_reactivates_in_ui`
  3. `test_t5_03_browser_stored_xss_neutralized_in_favorites_and_hunter_confirm_bar`
  4. `test_t5_04_browser_409_duplicate_15_cap_and_422_clean_hebrew_errors`
  5. `test_t5_05_browser_mobile_390x844_touch_targets_ge_44px_hunter_and_favorites`
  6. `test_t5_06_browser_oauth_resume_create_alert_notify_email_consent_opens_hunter_and_toast`
  7. `test_t5_07_browser_holiday_selector_no_dup_year_date_passed_cta_and_anywhere_radar`
  8. `test_t5_08_legacy_18_table_head_db_migration_idempotency_and_row_preservation`
  9. `test_t5_09_open_jaw_inbound_only_partial_and_sold_out_iron_rule_plus_cross_user_idor_csrf`
 10. `test_t5_10_sync_branch3_zero_match_patch_fingerprint_semantics_and_rfc8058_xss_stability`
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from typing import Any

from backend.app.storage_cache.repository import SQLiteRepository
from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_RET,
    PROJECT_ROOT,
    ChromeCDPSession,
    M7TestEnv,
    alert_status,
    unwrap_alert,
    unwrap_favorite,
)

# ---------------------------------------------------------------------------
# Shared Browser Helpers (aligned with Tier 4 real-Chrome conventions)
# ---------------------------------------------------------------------------
_FIND_FAVORITES_NAV_JS = r"""
(() => {
  const byId = document.querySelector('#btn-open-favorites, #btn-nav-favorites, #btn-open-dossier');
  if (byId && window.__fvpTest.vis(byId)) return byId;
  const dockFav = document.querySelector('#btn-mobile-dock-favorites, #btn-mobile-dock-dossier');
  if (dockFav && window.__fvpTest.vis(dockFav)) return dockFav;
  const btns = Array.from(document.querySelectorAll('#app-header button, #app-header a, #mobile-thumb-dock button'))
    .filter((el) => !el.matches('#btn-header-auth, #btn-header-account, #btn-header-signout, #header-brand'));
  return btns.find((el) => window.__fvpTest.vis(el) && /(מועדפים|שמורים|Favorites|Shortlist)/i.test(el.textContent || '')) || null;
})()
"""

_FIND_HUNTER_NAV_JS = r"""
(() => {
  const byId = document.querySelector('#btn-open-hunter, #btn-nav-hunter, #btn-open-alerts, #btn-open-dossier');
  if (byId && window.__fvpTest.vis(byId)) return byId;
  const dockHunt = document.querySelector('#btn-mobile-dock-hunter, #btn-mobile-dock-dossier');
  if (dockHunt && window.__fvpTest.vis(dockHunt)) return dockHunt;
  const btns = Array.from(document.querySelectorAll('#app-header button, #app-header a, #mobile-thumb-dock button'))
    .filter((el) => !el.matches('#btn-header-auth, #btn-header-account, #btn-header-signout, #header-brand'));
  return btns.find((el) => window.__fvpTest.vis(el) && /(צייד|התראות|Hunter|Alerts)/i.test(el.textContent || '')) || null;
})()
"""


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
    browser.pump(300)


def _open_hunter_view(browser: ChromeCDPSession) -> None:
    if browser.vis('#m6-workspace-shell [data-ws-tab="hunter"]'):
        browser.real_click('#m6-workspace-shell [data-ws-tab="hunter"]', after_ms=400)
    else:
        if not browser.eval(f"Boolean(({_FIND_HUNTER_NAV_JS}))") and browser.vis("#btn-header-account"):
            browser.real_click("#btn-header-account", after_ms=220)
            browser.wait_until(
                "window.__fvpTest.vis('#header-auth-popover') && window.__fvpTest.vis('#btn-open-hunter')",
                "account dropdown Seat Hunter item visible",
                timeout_ms=6000,
            )
        browser.real_click_element_js(_FIND_HUNTER_NAV_JS, what="Bonus-Seat Hunter nav button", after_ms=400)
    browser.wait_until(
        "Boolean(document.querySelector('#m6-workspace-shell[data-workspace-tab=\"hunter\"]'))",
        "Hunter workspace visible",
        timeout_ms=10000,
    )
    browser.pump(250)


def _open_favorites_view(browser: ChromeCDPSession) -> None:
    if browser.vis('#m6-workspace-shell [data-ws-tab="favorites"]'):
        browser.real_click('#m6-workspace-shell [data-ws-tab="favorites"]', after_ms=400)
    else:
        if not browser.eval(f"Boolean(({_FIND_FAVORITES_NAV_JS}))") and browser.vis("#btn-header-account"):
            browser.real_click("#btn-header-account", after_ms=220)
            browser.wait_until(
                "window.__fvpTest.vis('#header-auth-popover') && window.__fvpTest.vis('#btn-open-favorites')",
                "account dropdown Favorites item visible",
                timeout_ms=6000,
            )
        browser.real_click_element_js(_FIND_FAVORITES_NAV_JS, what="Favorites nav button", after_ms=400)
    browser.wait_until(
        "Boolean(document.querySelector('#m6-workspace-shell[data-workspace-tab=\"favorites\"]'))",
        "Favorites workspace visible",
        timeout_ms=10000,
    )
    browser.pump(250)


def _make_alert_payload(
    *,
    dests: list[str] | None = None,
    start_date: str = "2027-05-01",
    end_date: str = "2027-05-15",
    min_nights: int = 4,
    max_nights: int = 10,
    required_seats: int = 2,
    notify_email: bool = False,
    alert_name: str = "",
) -> dict[str, Any]:
    return {
        "alert_name": alert_name,
        "origin_iata": "TLV",
        "destination_iatas": dests or ["ROM"],
        "date_selection_mode": "SPECIFIC_DATES",
        "window_start_date": start_date,
        "window_end_date": end_date,
        "min_trip_nights": min_nights,
        "max_trip_nights": max_nights,
        "required_seats": required_seats,
        "preferred_cabins": ["ECONOMY"],
        "match_direction": "BOTH_DIRECTIONS",
        "notify_email": notify_email,
    }


def _backdate_alert_to_expired(db_path: Path, alert_id: str, start: str = "2025-01-01", end: str = "2025-01-10") -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "UPDATE saved_alerts SET window_start_date = ?, window_end_date = ? WHERE id = ?",
            (start, end, alert_id),
        )
        conn.commit()
    finally:
        conn.close()


# ===========================================================================
# T5-01: Bug 1 Backend — EXPIRED Alert PATCH Reactivates, Evaluates, Rejects Past Dates & Enforces 15-Cap
# ===========================================================================
def test_t5_01_expired_alert_patch_reactivates_evaluates_and_rejects_past_dates() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("t5.01.alice@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        # Create active alert, backdate it, confirm GET /api/v1/alerts transitions it to EXPIRED
        c_resp = user.post("/api/v1/alerts", json=_make_alert_payload(dests=["ROM"]))
        assert c_resp.status_code == 201, c_resp.text
        alert_id = unwrap_alert(c_resp.json())["id"]

        _backdate_alert_to_expired(env.db_path, alert_id)
        list_resp = user.get("/api/v1/alerts")
        assert list_resp.status_code == 200, list_resp.text
        al_expired = next(a for a in list_resp.json()["alerts"] if a["id"] == alert_id)
        assert alert_status(al_expired) == "EXPIRED", al_expired

        # 1) Past-date PATCH without explicit status MUST be rejected with 422 invalid_dates
        past_resp = user.patch(
            f"/api/v1/alerts/{alert_id}",
            json={"window_start_date": "2024-01-01", "window_end_date": "2024-01-10"},
        )
        assert past_resp.status_code == 422, f"Expected 422 on past-date PATCH of EXPIRED alert, got {past_resp.status_code}: {past_resp.text}"
        assert past_resp.json().get("error_code") == "invalid_dates", past_resp.json()

        # 2) Future-date PATCH WITHOUT explicit status MUST auto-reactivate & evaluate immediately
        react_resp = user.patch(
            f"/api/v1/alerts/{alert_id}",
            json={"window_start_date": "2027-05-01", "window_end_date": "2027-05-15"},
        )
        assert react_resp.status_code == 200, react_resp.text
        al_react = unwrap_alert(react_resp.json())
        assert alert_status(al_react) == "TRIGGERED", f"Expected TRIGGERED after future-date reactivation, got {al_react}"
        assert int(al_react.get("live_matches_count") or 0) >= 1, al_react
        assert al_react.get("last_checked_at"), al_react

        # 3) EXPIRED alert date-update MUST NOT bypass the 15-active alert quota!
        quota_user, _ = env.make_user_client("t5.01.quota@gmail.com")
        dest_pool = [
            "ROM", "ATH", "LON", "PAR", "MAD", "BCN", "VIE", "PRG",
            "BUD", "AMS", "ZRH", "LIS", "MXP", "BKK", "NYC",
        ]
        # Create 1st alert and expire it first, then create 15 active alerts
        exp_c = quota_user.post(
            "/api/v1/alerts",
            json=_make_alert_payload(dests=["RHO"], start_date="2027-06-01", end_date="2027-06-15"),
        )
        assert exp_c.status_code == 201, exp_c.text
        exp_id = unwrap_alert(exp_c.json())["id"]
        _backdate_alert_to_expired(env.db_path, exp_id)
        assert alert_status(quota_user.get("/api/v1/alerts").json()["alerts"][0]) == "EXPIRED"

        for idx, d_code in enumerate(dest_pool):
            r = quota_user.post(
                "/api/v1/alerts",
                json=_make_alert_payload(
                    dests=[d_code],
                    start_date="2027-07-01",
                    end_date="2027-07-20",
                    min_nights=3,
                    max_nights=10,
                    alert_name=f"Quota #{idx + 1}",
                ),
            )
            assert r.status_code == 201, f"Failed creating active alert #{idx + 1} ({d_code}): {r.status_code} {r.text}"

        # Updating dates on the EXPIRED alert without status must hit 409 alert_limit_reached
        q_patch = quota_user.patch(
            f"/api/v1/alerts/{exp_id}",
            json={"window_start_date": "2027-08-01", "window_end_date": "2027-08-15"},
        )
        assert q_patch.status_code == 409, f"Expected 409 alert_limit_reached, got {q_patch.status_code}: {q_patch.text}"
        assert q_patch.json().get("error_code") == "alert_limit_reached", q_patch.json()


# ===========================================================================
# T5-02: Bug 1 Browser — EXPIRED Alert "✏️ עדכון תאריכים" Reactivates Live in UI (+ BiDi/Nowrap Check)
# ===========================================================================
def test_t5_02_browser_expired_alert_update_dates_reactivates_in_ui() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("t5.02.browser@gmail.com")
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
                    env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats="2+"),
                    env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats="2+"),
                ],
            },
        )
        assert status == 200, body

        c_resp = user.post("/api/v1/alerts", json=_make_alert_payload(dests=["ROM"], alert_name="ציד שפג"))
        assert c_resp.status_code == 201, c_resp.text
        alert_id = unwrap_alert(c_resp.json())["id"]
        _backdate_alert_to_expired(env.db_path, alert_id)

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "t5.02.browser@gmail.com")
            _open_hunter_view(browser)

            browser.wait_until(
                f"Boolean(document.querySelector('.m6-hunt-card[data-alert-id=\"{alert_id}\"][data-alert-status=\"EXPIRED\"]'))",
                "EXPIRED hunt card rendered",
                timeout_ms=10000,
            )

            # Click "✏️ עדכון תאריכים" on the EXPIRED card
            browser.real_click(f'.m6-hunt-card[data-alert-id="{alert_id}"] .m6-edit-alert', after_ms=350)
            browser.wait_until("window.__fvpTest.vis('#m6-hunt-form')", "Edit hunt form visible", timeout_ms=8000)

            # Set future dates covering CLEAN_DEP..CLEAN_RET and submit
            browser.eval(
                """
                (() => {
                  const s = document.querySelector('#m6-hunt-start');
                  const e = document.querySelector('#m6-hunt-end');
                  if (s) { s.value = '2027-05-01'; s.dispatchEvent(new Event('input', {bubbles: true})); s.dispatchEvent(new Event('change', {bubbles: true})); }
                  if (e) { e.value = '2027-05-15'; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); }
                  return true;
                })()
                """
            )
            browser.real_click("#m6-hunt-submit-btn", after_ms=500)

            # Card MUST transition out of EXPIRED into TRIGGERED with Match Inbox & Pause toggle
            browser.wait_until(
                f"Boolean(document.querySelector('.m6-hunt-card[data-alert-id=\"{alert_id}\"][data-alert-status=\"TRIGGERED\"] .m6-match-inbox'))",
                "Reactivated TRIGGERED card with .m6-match-inbox",
                timeout_ms=10000,
            )

            audit = browser.eval(
                f"""
                (() => {{
                  const card = document.querySelector('.m6-hunt-card[data-alert-id="{alert_id}"]');
                  if (!card) return null;
                  const seatPill = card.querySelector('.m6-match-seat-pill');
                  const seatLtr = seatPill ? seatPill.querySelector('span.m6-num[dir="ltr"]') : null;
                  const checkedMeta = card.querySelector('.m6-hunt-checked-meta');
                  const checkedLtr = checkedMeta ? checkedMeta.querySelector('span.m6-num[dir="ltr"]') : null;
                  const legSpans = Array.from(card.querySelectorAll('.m6-match-telemetry span[style*="nowrap"]'));
                  return {{
                    status: card.getAttribute('data-alert-status'),
                    hasMatchInbox: Boolean(card.querySelector('.m6-match-inbox')),
                    matchRows: card.querySelectorAll('.m6-match-row').length,
                    hasPauseToggle: Boolean(card.querySelector('.m6-toggle-alert-status')),
                    seatLtrText: seatLtr ? seatLtr.textContent.trim() : null,
                    hasCheckedLtr: Boolean(checkedLtr && checkedLtr.textContent.trim().length > 0),
                    nowrapLegCount: legSpans.length,
                  }};
                }})()
                """
            )
            assert audit is not None
            assert audit["status"] == "TRIGGERED", audit
            assert audit["hasMatchInbox"] and audit["matchRows"] >= 1, audit
            assert audit["hasPauseToggle"], audit
            # Verify Agent-as-Judge BiDi/nowrap polish rendered cleanly (un-escaped HTML spans!)
            assert audit["seatLtrText"] == "2+", f"Expected LTR 2+ span in seat pill: {audit}"
            assert audit["hasCheckedLtr"], f"Expected LTR span around last_checked_at: {audit}"
            assert audit["nowrapLegCount"] >= 2, f"Expected nowrap spans on outbound+inbound flight legs: {audit}"
            assert browser.js_errors() == [], f"Unexpected JS errors: {browser.js_errors()}"


# ===========================================================================
# T5-03: Browser Stored XSS Defense in Favorites (`user_note`) & Hunter (`.m6-inline-confirm-bar`, `#m6-hunt-name`)
# ===========================================================================
def test_t5_03_browser_stored_xss_neutralized_in_favorites_and_hunter_confirm_bar() -> None:
    xss_payload = '"><img src=x onerror="window.__xss=1"><svg onload="window.__xss=2">\'&<>'
    with M7TestEnv() as env:
        user, _ = env.make_user_client("t5.03.xss@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        # Save 1 bookable FCO favorite & 1 ATH favorite (then wipe ATH to SOLD_OUT)
        fco_search = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET)
        assert fco_search.status_code == 200, fco_search.text
        fco_prop = fco_search.json()["proposals"][0]
        f1 = user.post("/api/v1/favorites", json={"proposal_snapshot": fco_prop, "user_note": xss_payload})
        assert f1.status_code in (200, 201), f1.text

        ath_search = env.search_explicit(user, ["ATH"], CLEAN_DEP, CLEAN_RET)
        assert ath_search.status_code == 200, ath_search.text
        ath_prop = ath_search.json()["proposals"][0]
        f2 = user.post("/api/v1/favorites", json={"proposal_snapshot": ath_prop, "user_note": xss_payload})
        assert f2.status_code in (200, 201), f2.text
        assert env.reconcile_empty(["ATH"], CLEAN_DEP, CLEAN_RET, client=user).status_code == 200

        # Create Hunter alert with XSS payload in alert_name
        a_resp = user.post("/api/v1/alerts", json=_make_alert_payload(dests=["ROM"], alert_name=xss_payload))
        assert a_resp.status_code == 201, a_resp.text
        alert_id = unwrap_alert(a_resp.json())["id"]

        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "t5.03.xss@gmail.com")

            # 1) Inspect Favorites view (bookable + SOLD_OUT cards)
            _open_favorites_view(browser)
            browser.wait_until(
                "document.querySelector('#m6-dedicated-view .proposal-card') && document.querySelector('#m6-dedicated-view .m6-fav-unavail-card')",
                "both bookable and sold-out favorites rendered",
                timeout_ms=10000,
            )
            fav_xss = browser.eval(
                """
                (() => ({
                  xssFlag: typeof window.__xss,
                  injectedImgs: document.querySelectorAll('img[src="x"]').length,
                  injectedSvgs: document.querySelectorAll('svg[onload]').length,
                  noteInputVal: (document.querySelector('#m6-dedicated-view .m6-note-input') || {}).value || '',
                  soldOutNoteText: (document.querySelector('#m6-dedicated-view .m6-fav-unavail-note') || {}).textContent || '',
                }))()
                """
            )
            assert fav_xss["xssFlag"] == "undefined", f"XSS executed in Favorites! {fav_xss}"
            assert fav_xss["injectedImgs"] == 0 and fav_xss["injectedSvgs"] == 0, fav_xss
            assert "<img src=x" in fav_xss["noteInputVal"], fav_xss
            assert "<img src=x" in fav_xss["soldOutNoteText"], fav_xss

            # 2) Inspect Hunter card, inline delete confirm bar, and edit form #m6-hunt-name
            _open_hunter_view(browser)
            browser.wait_until(
                f"Boolean(document.querySelector('.m6-hunt-card[data-alert-id=\"{alert_id}\"]'))",
                "XSS-named hunt card rendered",
                timeout_ms=10000,
            )
            browser.real_click(f'.m6-hunt-card[data-alert-id="{alert_id}"] .m6-request-del-alert', after_ms=300)
            browser.wait_until(
                f"window.__fvpTest.vis('.m6-hunt-card[data-alert-id=\"{alert_id}\"] .m6-inline-confirm-bar')",
                "inline confirm bar visible",
                timeout_ms=8000,
            )
            confirm_audit = browser.eval(
                f"""
                (() => {{
                  const bar = document.querySelector('.m6-hunt-card[data-alert-id="{alert_id}"] .m6-inline-confirm-bar');
                  return {{
                    xssFlag: typeof window.__xss,
                    injectedImgs: document.querySelectorAll('img[src="x"]').length,
                    injectedSvgs: document.querySelectorAll('svg[onload]').length,
                    barText: bar ? bar.textContent : '',
                  }};
                }})()
                """
            )
            assert confirm_audit["xssFlag"] == "undefined", confirm_audit
            assert confirm_audit["injectedImgs"] == 0 and confirm_audit["injectedSvgs"] == 0, confirm_audit
            assert '"><img src=x' in confirm_audit["barText"], confirm_audit

            # Open edit form and verify #m6-hunt-name renders literal escaped value safely
            browser.real_click(f'.m6-hunt-card[data-alert-id="{alert_id}"] .m6-edit-alert', after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#m6-hunt-name')", "#m6-hunt-name visible", timeout_ms=8000)
            edit_audit = browser.eval(
                """
                (() => ({
                  xssFlag: typeof window.__xss,
                  injectedImgs: document.querySelectorAll('img[src="x"]').length,
                  injectedSvgs: document.querySelectorAll('svg[onload]').length,
                  nameVal: (document.querySelector('#m6-hunt-name') || {}).value || '',
                }))()
                """
            )
            assert edit_audit["xssFlag"] == "undefined", edit_audit
            assert edit_audit["injectedImgs"] == 0 and edit_audit["injectedSvgs"] == 0, edit_audit
            assert edit_audit["nameVal"] == xss_payload, edit_audit
            assert browser.js_errors() == [], f"Unexpected JS errors: {browser.js_errors()}"


# ===========================================================================
# T5-04: Browser Clean Hebrew Error Handling for 409 Duplicate, 409 15-Cap (Create & Resume) & 422 Validation
# ===========================================================================
def test_t5_04_browser_409_duplicate_15_cap_and_422_clean_hebrew_errors() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("t5.04.errors@gmail.com")
        env.clear_non_live_bonus_rows()

        # Seed initial alert on ROM 2027-05-01..2027-05-15 (4..10 nights, 2 seats, ECONOMY, BOTH_DIRECTIONS)
        first = user.post(
            "/api/v1/alerts",
            json=_make_alert_payload(dests=["ROM"], start_date="2027-05-01", end_date="2027-05-15", alert_name="ציד מקורי"),
        )
        assert first.status_code == 201, first.text
        first_id = unwrap_alert(first.json())["id"]

        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "t5.04.errors@gmail.com")
            _open_hunter_view(browser)

            # 1) Duplicate alert creation via UI form -> form closes, existing card .is-highlighted, clean Hebrew toast
            browser.real_click("#m6-btn-toggle-new-hunt", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#m6-hunt-form')", "new hunt form visible", timeout_ms=8000)
            browser.real_click('#m6-hunt-form [data-hunt-toggle-dest="ROM"]', after_ms=200)
            browser.real_click('#m6-hunt-form [data-date-mode="SPECIFIC_DATES"]', after_ms=250)
            browser.eval(
                """
                (() => {
                  const s = document.querySelector('#m6-hunt-start');
                  const e = document.querySelector('#m6-hunt-end');
                  if (s) { s.value = '2027-05-01'; s.dispatchEvent(new Event('input', {bubbles: true})); s.dispatchEvent(new Event('change', {bubbles: true})); }
                  if (e) { e.value = '2027-05-15'; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); }
                  return true;
                })()
                """
            )
            browser.real_click("#m6-hunt-submit-btn", after_ms=500)

            browser.wait_until(
                f"Boolean(document.querySelector('.m6-hunt-card[data-alert-id=\"{first_id}\"].is-highlighted'))",
                "duplicate existing card highlighted",
                timeout_ms=8000,
            )
            dup_audit = browser.eval(
                """
                (() => ({
                  formStillOpen: Boolean(document.querySelector('#m6-hunt-form')),
                  toasts: Array.from(document.querySelectorAll('.m6-toast')).map((t) => t.textContent.trim()),
                }))()
                """
            )
            assert dup_audit["formStillOpen"] is False, dup_audit
            dup_toast = " ".join(dup_audit["toasts"])
            assert "זהה" in dup_toast and "409" not in dup_toast and "{" not in dup_toast, dup_audit

            # 2) Validation error (empty destination + past dates) -> clean Hebrew .m6-form-error (no 422 / no JSON)
            browser.real_click("#m6-btn-toggle-new-hunt", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#m6-hunt-form')", "hunt form visible for 422", timeout_ms=8000)
            browser.real_click("#m6-hunt-submit-btn", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('.m6-form-error')", "empty dest form error", timeout_ms=6000)
            empty_err = browser.text(".m6-form-error")
            assert "יעד" in empty_err and "422" not in empty_err and "{" not in empty_err, empty_err

            browser.real_click('#m6-hunt-form [data-hunt-toggle-dest="ATH"]', after_ms=200)
            browser.real_click('#m6-hunt-form [data-date-mode="SPECIFIC_DATES"]', after_ms=250)
            browser.eval(
                """
                (() => {
                  const s = document.querySelector('#m6-hunt-start');
                  const e = document.querySelector('#m6-hunt-end');
                  if (s) { s.value = '2024-01-01'; s.dispatchEvent(new Event('input', {bubbles: true})); s.dispatchEvent(new Event('change', {bubbles: true})); }
                  if (e) { e.value = '2024-01-10'; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); }
                  return true;
                })()
                """
            )
            browser.real_click("#m6-hunt-submit-btn", after_ms=350)
            browser.wait_until("window.__fvpTest.vis('.m6-form-error')", "past date form error", timeout_ms=6000)
            past_err = browser.text(".m6-form-error")
            assert "תאריך" in past_err or "התאריכים" in past_err, past_err
            assert "422" not in past_err and "{" not in past_err, past_err

            # 3) Seed 14 more active alerts (total 15 active) + 1 PAUSED alert via API
            paused_c = user.post(
                "/api/v1/alerts",
                json=_make_alert_payload(dests=["RHO"], start_date="2027-08-01", end_date="2027-08-15", alert_name="ציד מושהה"),
            )
            assert paused_c.status_code == 201, paused_c.text
            paused_id = unwrap_alert(paused_c.json())["id"]
            assert user.patch(f"/api/v1/alerts/{paused_id}", json={"status": "PAUSED"}).status_code == 200

            extra_dests = [
                "ATH", "LON", "PAR", "MAD", "BCN", "VIE", "PRG",
                "BUD", "AMS", "ZRH", "LIS", "MXP", "BKK", "NYC",
            ]
            for d_code in extra_dests:
                r = user.post(
                    "/api/v1/alerts",
                    json=_make_alert_payload(dests=[d_code], start_date="2027-07-01", end_date="2027-07-20"),
                )
                assert r.status_code == 201, f"Failed seeding 15-cap dest {d_code}: {r.status_code} {r.text}"

            # Reload SPA and open Hunter view with 15 active + 1 PAUSED
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "t5.04.errors@gmail.com")
            _open_hunter_view(browser)

            # Verify separated quota telemetry pill renders full-capacity state (15/15) cleanly
            quota_full_audit = browser.eval(
                """
                (() => {
                  const primary = document.querySelector('.m6-sync-pulse-primary');
                  const quota = document.querySelector('#m6-alert-quota-pill');
                  return {
                    primaryText: primary ? primary.textContent.trim() : '',
                    quotaText: quota ? quota.textContent.trim() : '',
                    quotaIsFull: Boolean(quota && quota.classList.contains('is-full')),
                  };
                })()
                """
            )
            assert "מתוך 15" not in quota_full_audit["primaryText"], quota_full_audit
            assert "15/15" in quota_full_audit["quotaText"] and quota_full_audit["quotaIsFull"], quota_full_audit

            # 3a) Attempt 16th creation via UI form -> clean Hebrew toast mentioning 15 (no 409 / no JSON)
            browser.real_click("#m6-btn-toggle-new-hunt", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#m6-hunt-form')", "hunt form visible for 16th", timeout_ms=8000)
            browser.real_click('#m6-hunt-form [data-hunt-toggle-dest="ROM"]', after_ms=200)
            browser.real_click('#m6-hunt-form [data-date-mode="SPECIFIC_DATES"]', after_ms=250)
            browser.eval(
                """
                (() => {
                  const s = document.querySelector('#m6-hunt-start');
                  const e = document.querySelector('#m6-hunt-end');
                  if (s) { s.value = '2027-09-01'; s.dispatchEvent(new Event('input', {bubbles: true})); s.dispatchEvent(new Event('change', {bubbles: true})); }
                  if (e) { e.value = '2027-09-15'; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); }
                  return true;
                })()
                """
            )
            browser.real_click("#m6-hunt-submit-btn", after_ms=500)
            browser.wait_until("document.querySelectorAll('.m6-toast').length > 0", "15-cap create toast", timeout_ms=8000)
            cap_create_toast = " ".join(
                browser.eval("Array.from(document.querySelectorAll('.m6-toast')).map((t) => t.textContent.trim())") or []
            )
            assert "15" in cap_create_toast and "409" not in cap_create_toast and "{" not in cap_create_toast, cap_create_toast

            # Close form and clear existing toasts before testing Resume on PAUSED card
            if browser.vis("#m6-hunt-form-cancel"):
                browser.real_click("#m6-hunt-form-cancel", after_ms=250)
            browser.eval("document.querySelectorAll('.m6-toast').forEach((t) => t.remove()); true")

            # 3b) Click Resume on PAUSED card -> clean Hebrew toast mentioning 15 (no 409 / no JSON)
            browser.real_click(f'.m6-hunt-card[data-alert-id="{paused_id}"] .m6-toggle-alert-status', after_ms=500)
            browser.wait_until("document.querySelectorAll('.m6-toast').length > 0", "15-cap resume toast", timeout_ms=8000)
            cap_resume_toast = " ".join(
                browser.eval("Array.from(document.querySelectorAll('.m6-toast')).map((t) => t.textContent.trim())") or []
            )
            assert "15" in cap_resume_toast and "409" not in cap_resume_toast and "{" not in cap_resume_toast, cap_resume_toast

            # Zero uncaught JS exceptions (filter out expected 409 network resource logs)
            page_errs = list(browser.eval("window.__fvpJsErrors || []") or [])
            assert page_errs == [], f"Unexpected uncaught JS errors: {page_errs}"


# ===========================================================================
# T5-05: Bug 2 Browser — Mobile 390x844 Touch Targets >= 44px & Zero Overflow in Hunter & Favorites
# ===========================================================================
def test_t5_05_browser_mobile_390x844_touch_targets_ge_44px_hunter_and_favorites() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("t5.05.mobile@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        # Seed 1 bookable FCO favorite, 1 SOLD_OUT ATH favorite, and 1 TRIGGERED FCO alert
        fco_prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        ath_prop = env.search_explicit(user, ["ATH"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": fco_prop}).status_code in (200, 201)
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": ath_prop}).status_code in (200, 201)
        assert env.reconcile_empty(["ATH"], CLEAN_DEP, CLEAN_RET, client=user).status_code == 200

        a_resp = user.post("/api/v1/alerts", json=_make_alert_payload(dests=["ROM"], alert_name="ציד מובייל"))
        assert a_resp.status_code == 201, a_resp.text
        alert_id = unwrap_alert(a_resp.json())["id"]

        base_url, _ = env.start_live_server()
        _TOUCH_AUDIT_JS = r"""
        (() => {
          const root = document.querySelector('#m6-dedicated-view');
          if (!root) return { err: 'no #m6-dedicated-view' };
          const sel = 'button, a[href], summary, input:not([type="checkbox"]):not([type="hidden"]), select, label.m6-checkbox-row';
          const els = Array.from(root.querySelectorAll(sel)).filter((el) => window.__fvpTest.vis(el));
          const violations = [];
          for (const el of els) {
            const r = el.getBoundingClientRect();
            if (r.height < 43.5) {
              violations.push({
                desc: window.__fvpTest.describe(el),
                w: Math.round(r.width * 10) / 10,
                h: Math.round(r.height * 10) / 10,
                text: (el.textContent || '').trim().slice(0, 40),
              });
            }
          }
          return {
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth,
            totalChecked: els.length,
            violations,
          };
        })()
        """

        with ChromeCDPSession(width=390, height=844) as browser:
            browser.set_viewport(390, 844, mobile=True, dpr=2)
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "t5.05.mobile@gmail.com")

            # 1) Hunter at 390x844 with form + advanced <details open> + TRIGGERED card + inline confirm bar
            _open_hunter_view(browser)
            browser.wait_until(
                f"Boolean(document.querySelector('.m6-hunt-card[data-alert-id=\"{alert_id}\"][data-alert-status=\"TRIGGERED\"]'))",
                "TRIGGERED card on mobile",
                timeout_ms=10000,
            )
            browser.real_click("#m6-btn-toggle-new-hunt", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#m6-hunt-form')", "mobile hunt form visible", timeout_ms=8000)
            browser.eval("const d = document.querySelector('.m6-advanced-disclosure'); if (d) d.open = true; true")
            browser.real_click(f'.m6-hunt-card[data-alert-id="{alert_id}"] .m6-request-del-alert', after_ms=300)
            browser.pump(200)

            hunter_audit = browser.eval(_TOUCH_AUDIT_JS)
            assert "err" not in hunter_audit, hunter_audit
            assert hunter_audit["scrollWidth"] <= hunter_audit["innerWidth"] + 1, f"Horizontal overflow in Hunter 390px: {hunter_audit}"
            assert hunter_audit["totalChecked"] >= 20, hunter_audit
            assert hunter_audit["violations"] == [], f"Hunter 390px touch-target violations (<44px): {hunter_audit['violations']}"

            # Verify Sync Pulse Primary dot stays inline (flex-wrap: nowrap) at 390x844
            # and verify clear separation between checked-alerts summary and account quota pill
            pulse_audit = browser.eval(
                """
                (() => {
                  const primary = document.querySelector('.m6-sync-pulse-primary');
                  const quota = document.querySelector('#m6-alert-quota-pill');
                  const matches = document.querySelector('#m6-live-matches-pill');
                  return {
                    flexWrap: primary ? getComputedStyle(primary).flexWrap : null,
                    primaryText: primary ? primary.textContent.trim() : '',
                    quotaText: quota ? quota.textContent.trim() : '',
                    quotaIsFull: Boolean(quota && quota.classList.contains('is-full')),
                    quotaIsNear: Boolean(quota && quota.classList.contains('is-near-limit')),
                    matchesText: matches ? matches.textContent.trim() : '',
                    matchesHasActive: Boolean(matches && matches.classList.contains('has-matches')),
                  };
                })()
                """
            )
            assert pulse_audit["flexWrap"] == "nowrap", f"Expected .m6-sync-pulse-primary flex-wrap: nowrap at 390px, got {pulse_audit}"
            assert "מתוך 15" not in pulse_audit["primaryText"], pulse_audit
            assert "1/15" in pulse_audit["quotaText"] and not pulse_audit["quotaIsFull"] and not pulse_audit["quotaIsNear"], pulse_audit
            assert "1" in pulse_audit["matchesText"] and pulse_audit["matchesHasActive"], pulse_audit

            # 2) Favorites at 390x844 (bookable full card + SOLD_OUT card)
            _open_favorites_view(browser)
            browser.wait_until(
                "document.querySelector('#m6-dedicated-view .proposal-card') && document.querySelector('#m6-dedicated-view .m6-fav-unavail-card')",
                "Favorites cards visible on mobile",
                timeout_ms=10000,
            )
            browser.pump(200)

            fav_audit = browser.eval(_TOUCH_AUDIT_JS)
            assert "err" not in fav_audit, fav_audit
            assert fav_audit["scrollWidth"] <= fav_audit["innerWidth"] + 1, f"Horizontal overflow in Favorites 390px: {fav_audit}"
            assert fav_audit["totalChecked"] >= 8, fav_audit
            assert fav_audit["violations"] == [], f"Favorites 390px touch-target violations (<44px): {fav_audit['violations']}"

            # Explicitly confirm visible card action buttons AND overflow-menu items meet >=44x44px inside #m6-dedicated-view
            visible_card_btns = browser.eval(
                """
                (() => {
                  const sels = ['a.btn-elal-book', '.btn-save-favorite', '.btn-card-more'];
                  return sels.map((s) => {
                    const el = document.querySelector('#m6-dedicated-view .proposal-card ' + s);
                    const r = el ? el.getBoundingClientRect() : null;
                    return { sel: s, w: r ? Math.round(r.width * 10) / 10 : 0, h: r ? Math.round(r.height * 10) / 10 : 0 };
                  });
                })()
                """
            )
            for b_info in visible_card_btns:
                assert b_info["w"] >= 43.5 and b_info["h"] >= 43.5, f"Visible card action button <44px: {b_info}"

            browser.real_click("#m6-dedicated-view .proposal-card .btn-card-more", after_ms=250)
            browser.wait_until(
                "window.__fvpTest.vis('#m6-dedicated-view .proposal-card .card-more-menu:not([hidden])')",
                "Card overflow menu open inside Favorites",
                timeout_ms=6000,
            )
            overflow_btns = browser.eval(
                """
                (() => {
                  const sels = ['.btn-share-plan', '.btn-booking-guide'];
                  return sels.map((s) => {
                    const el = document.querySelector('#m6-dedicated-view .proposal-card ' + s);
                    const r = el ? el.getBoundingClientRect() : null;
                    return { sel: s, w: r ? Math.round(r.width * 10) / 10 : 0, h: r ? Math.round(r.height * 10) / 10 : 0 };
                  });
                })()
                """
            )
            for b_info in overflow_btns:
                assert b_info["w"] >= 43.5 and b_info["h"] >= 43.5, f"Card overflow menu button <44px: {b_info}"

            assert browser.js_errors() == [], f"Unexpected JS errors: {browser.js_errors()}"


# ===========================================================================
# T5-06: Bug 3 Browser — OAuth Resume `CREATE_ALERT` (`notify_email: true`) Consent Modal Opens Hunter + Toast
# ===========================================================================
def test_t5_06_browser_oauth_resume_create_alert_notify_email_consent_opens_hunter_and_toast() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("t5.06.oauth@gmail.com", notifications_enabled=False)
        env.clear_non_live_bonus_rows()
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "t5.06.oauth@gmail.com")

            # Stage pending OAuth intent envelope with CREATE_ALERT + notify_email: true
            intent_payload = {
                "version": 2,
                "created_at_ms": 0,  # overwritten with Date.now() in page
                "ttl_ms": 900000,
                "search_state": {},
                "pending_action": {
                    "type": "CREATE_ALERT",
                    "payload": _make_alert_payload(
                        dests=["ROM"],
                        start_date="2027-05-01",
                        end_date="2027-05-15",
                        notify_email=True,
                        alert_name="ציד מ-OAuth",
                    ),
                },
            }
            browser.eval(
                f"""
                (() => {{
                  const envObj = {json.dumps(intent_payload, ensure_ascii=False)};
                  envObj.created_at_ms = Date.now();
                  sessionStorage.setItem('fvp_pending_oauth_intent_v2', JSON.stringify(envObj));
                  return true;
                }})()
                """
            )

            # Navigate to /?resume_intent=1 to trigger resumePendingOAuthIntentIfAny()
            browser.navigate(f"{base_url}/?resume_intent=1")
            browser.wait_until(
                "window.__fvpTest.vis('#m6-consent-inapp-only') && window.__fvpTest.vis('#m6-consent-enable-email')",
                "OAuth alert consent modal buttons visible",
                timeout_ms=12000,
            )

            # Choose In-App Only -> must create alert, open Hunter view, highlight card, and show toast!
            browser.real_click("#m6-consent-inapp-only", after_ms=600)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-workspace-shell[data-workspace-tab=\"hunter\"]')) && document.querySelectorAll('.m6-toast').length > 0",
                "Hunter workspace open AND confirmation toast shown after consent",
                timeout_ms=10000,
            )

            post_state = browser.eval(
                """
                (() => ({
                  hunterOpen: Boolean(document.querySelector('#m6-workspace-shell[data-workspace-tab="hunter"]')),
                  cardCount: document.querySelectorAll('.m6-hunt-card').length,
                  toasts: Array.from(document.querySelectorAll('.m6-toast')).map((t) => ({
                    text: t.textContent.trim(),
                    isError: t.classList.contains('is-error'),
                  })),
                  overlayEmpty: (document.querySelector('#m6-overlay-root')?.innerHTML || '').trim() === '',
                }))()
                """
            )
            assert post_state["hunterOpen"] is True, post_state
            assert post_state["cardCount"] == 1, post_state
            assert post_state["overlayEmpty"] is True, post_state
            assert len(post_state["toasts"]) >= 1 and not post_state["toasts"][0]["isError"], post_state

            alerts = user.get("/api/v1/alerts").json()["alerts"]
            assert len(alerts) == 1 and alerts[0]["notify_email"] is False, alerts
            assert browser.js_errors() == [], f"Unexpected JS errors: {browser.js_errors()}"


# ===========================================================================
# T5-07: Bug 4 Browser — Holiday Selector No Dup Year, DATE_PASSED -> Hunter CTA & ANYWHERE 0-Bonus Radar
# ===========================================================================
def test_t5_07_browser_holiday_selector_no_dup_year_date_passed_cta_and_anywhere_radar() -> None:
    # Part 1 & 2: Holiday selector cleanliness + DATE_PASSED Favorite -> Hunter CTA
    with M7TestEnv() as env:
        user, _ = env.make_user_client("t5.07.holiday@gmail.com")
        env.clear_non_live_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200

        fco_prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        f_resp = user.post("/api/v1/favorites", json={"proposal_snapshot": fco_prop})
        assert f_resp.status_code in (200, 201), f_resp.text
        fav_id = unwrap_favorite(f_resp.json())["id"]

        # Backdate favorite into the past so GET /api/v1/favorites marks it DATE_PASSED
        conn = sqlite3.connect(str(env.db_path))
        try:
            conn.execute(
                "UPDATE saved_proposals SET departure_date = '2025-01-05', return_date = '2025-01-12' WHERE id = ?",
                (fav_id,),
            )
            conn.commit()
        finally:
            conn.close()

        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_spa_boot(browser, "t5.07.holiday@gmail.com")

            # Part 1: Verify #m6-hunt-holiday options have ZERO duplicate year suffix like "(2027)"
            _open_hunter_view(browser)
            browser.wait_until("window.__fvpTest.vis('#m6-hunt-holiday')", "#m6-hunt-holiday visible", timeout_ms=10000)
            holiday_opts = browser.eval(
                """
                (() => Array.from(document.querySelectorAll('#m6-hunt-holiday option')).map((o) => ({
                  value: o.value,
                  year: o.getAttribute('data-year'),
                  text: o.textContent.trim(),
                })))()
                """
            )
            assert len(holiday_opts) >= 1, holiday_opts
            for opt in holiday_opts:
                yr = str(opt["year"] or "")
                if yr:
                    assert opt["text"].count(yr) == 1, f"Duplicate year in #m6-hunt-holiday option: {opt}"
                    assert not opt["text"].endswith(f"({yr})") or opt["text"].count(yr) == 1, opt

            # Part 2: Open Favorites with DATE_PASSED item, click .m6-fav-to-hunter-btn -> opens Hunter in HOLIDAY mode (no past dates!)
            _open_favorites_view(browser)
            browser.wait_until(
                "window.__fvpTest.vis('#m6-dedicated-view .m6-fav-unavail-card.is-date-passed .m6-fav-to-hunter-btn')",
                "DATE_PASSED favorite CTA button visible",
                timeout_ms=10000,
            )
            browser.real_click("#m6-dedicated-view .m6-fav-unavail-card.is-date-passed .m6-fav-to-hunter-btn", after_ms=450)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-workspace-shell[data-workspace-tab=\"hunter\"]')) && window.__fvpTest.vis('#m6-hunt-holiday')",
                "Hunter opened in HOLIDAY_DIRECT_INTENT mode from DATE_PASSED favorite",
                timeout_ms=10000,
            )
            handoff_state = browser.eval(
                """
                (() => ({
                  hasHolidaySelect: window.__fvpTest.vis('#m6-hunt-holiday'),
                  hasStartDateInput: Boolean(document.querySelector('#m6-hunt-start')),
                  selectedIatas: Array.from(document.querySelectorAll('#m6-hunt-selected-chips [data-iata]')).map((e) => e.getAttribute('data-iata')),
                }))()
                """
            )
            assert handoff_state["hasHolidaySelect"] is True, handoff_state
            assert handoff_state["hasStartDateInput"] is False, f"DATE_PASSED CTA must not copy past dates: {handoff_state}"
            assert "ROM" in handoff_state["selectedIatas"], handoff_state
            assert browser.js_errors() == [], f"Unexpected JS errors: {browser.js_errors()}"

    # Part 3: ANYWHERE 0-bonus radar CTA with live_fetch_enabled=True & 0 live flights
    with M7TestEnv(live_fetch_enabled=True) as env_radar:
        base_url_r, _ = env_radar.start_live_server()
        env_radar.clear_all_bonus_rows()
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url_r}/")
            _wait_spa_boot(browser)
            browser.real_click("#btn-run-search", after_ms=250)

            browser.wait_until(
                "window.__fvpTest.vis('#m6-zero-bonus-radar-card')",
                "#m6-zero-bonus-radar-card visible on ANYWHERE 0-bonus screen",
                timeout_ms=12000,
            )
            before_pick = browser.eval(
                """
                (() => {
                  const btn = document.querySelector('#m6-btn-activate-radar');
                  const romChip = document.querySelector('#m6-zero-bonus-radar-card [data-radar-dest="ROM"]');
                  return {
                    btnDisabled: Boolean(btn && btn.disabled),
                    hasRomChip: Boolean(romChip && window.__fvpTest.vis(romChip)),
                  };
                })()
                """
            )
            assert before_pick["btnDisabled"] is True, f"Radar CTA must start disabled for ANYWHERE: {before_pick}"
            assert before_pick["hasRomChip"] is True, before_pick

            browser.real_click('#m6-zero-bonus-radar-card [data-radar-dest="ROM"]', after_ms=250)
            after_pick_disabled = browser.eval("Boolean(document.querySelector('#m6-btn-activate-radar')?.disabled)")
            assert after_pick_disabled is False, "Radar CTA must enable after selecting a Hebrew destination chip"
            assert browser.js_errors() == [], f"Unexpected JS errors: {browser.js_errors()}"


# ===========================================================================
# T5-08: Legacy 18-Table Pre-M1 HEAD DB Migration Idempotency & Row Preservation
# ===========================================================================
def test_t5_08_legacy_18_table_head_db_migration_idempotency_and_row_preservation() -> None:
    schema_text = (PROJECT_ROOT / "backend" / "app" / "db" / "schema.sql").read_text(encoding="utf-8")
    # Core 12 tables up through daily_visitor_salts are unchanged; splice pre-M1 tables 13..18
    cutoff = schema_text.index("-- 10. UsageEvent:")
    core_12_ddl = schema_text[:cutoff]

    legacy_tail_ddl = """
    CREATE TABLE IF NOT EXISTS usage_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type TEXT NOT NULL CHECK (event_type IN (
            'page_visit', 'search_executed', 'open_proposal', 'gmail_signin',
            'outbound_booking_click', 'proposal_saved', 'proposal_shared',
            'proposal_emailed', 'alert_created', 'alert_triggered', 'insights_viewed'
        )),
        event_date TEXT NOT NULL,
        visitor_day_hash TEXT NOT NULL CHECK (length(visitor_day_hash) = 32),
        funnel_session_key TEXT,
        user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
        is_authenticated INTEGER NOT NULL DEFAULT 0 CHECK (is_authenticated IN (0, 1)),
        calendar_mode TEXT,
        date_selection_mode TEXT,
        airline_selection_mode TEXT,
        holiday_code TEXT,
        target_year INTEGER,
        travel_month TEXT,
        destination_iata TEXT,
        destinations_json TEXT,
        seated_passengers_count INTEGER,
        results_count INTEGER,
        bonus_results_count INTEGER,
        is_zero_result INTEGER NOT NULL DEFAULT 0,
        is_zero_bonus_seats INTEGER NOT NULL DEFAULT 0,
        proposal_id TEXT,
        outbound_target TEXT,
        locale TEXT NOT NULL DEFAULT 'he',
        viewport_bucket TEXT,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS saved_proposals (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        proposal_fingerprint TEXT NOT NULL,
        source_proposal_id TEXT,
        origin_iata TEXT NOT NULL DEFAULT 'TLV',
        destination_iata TEXT NOT NULL,
        destination_city_he TEXT NOT NULL,
        destination_city_en TEXT NOT NULL,
        departure_date TEXT NOT NULL,
        return_date TEXT NOT NULL,
        trip_nights INTEGER NOT NULL CHECK (trip_nights >= 1),
        holiday_code TEXT,
        outbound_flight_number TEXT,
        inbound_flight_number TEXT,
        primary_cabin TEXT NOT NULL DEFAULT 'ECONOMY' CHECK (primary_cabin IN ('ECONOMY', 'PREMIUM', 'BUSINESS')),
        bonus_direction_coverage TEXT NOT NULL DEFAULT 'BOTH_DIRECTIONS' CHECK (bonus_direction_coverage IN (
            'BOTH_DIRECTIONS', 'OUTBOUND_ONLY', 'INBOUND_ONLY', 'NONE'
        )),
        seated_passengers_count INTEGER NOT NULL DEFAULT 2 CHECK (seated_passengers_count BETWEEN 1 AND 12),
        min_points_per_ticket INTEGER NOT NULL DEFAULT 0 CHECK (min_points_per_ticket >= 0),
        total_matmid_points INTEGER NOT NULL DEFAULT 0 CHECK (total_matmid_points >= 0),
        workdays_off_required REAL,
        combined_trip_optimization_score REAL NOT NULL DEFAULT 0.0,
        user_note TEXT NOT NULL DEFAULT '' CHECK (length(user_note) <= 300),
        proposal_snapshot_json TEXT NOT NULL,
        live_availability_status TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (live_availability_status IN (
            'AVAILABLE', 'LOW_SEATS', 'SOLD_OUT', 'DATE_PASSED', 'UNKNOWN'
        )),
        live_outbound_seats INTEGER CHECK (live_outbound_seats IS NULL OR live_outbound_seats BETWEEN 0 AND 9),
        live_inbound_seats INTEGER CHECK (live_inbound_seats IS NULL OR live_inbound_seats BETWEEN 0 AND 9),
        last_rechecked_at TEXT,
        is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now')),
        UNIQUE(user_id, proposal_fingerprint)
    );
    CREATE TABLE IF NOT EXISTS proposal_share_links (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        share_token_sha256 TEXT NOT NULL UNIQUE CHECK (length(share_token_sha256) = 64),
        title TEXT NOT NULL DEFAULT '',
        personal_note TEXT NOT NULL DEFAULT '',
        saved_proposal_ids_json TEXT NOT NULL,
        snapshot_payload_json TEXT NOT NULL,
        locale TEXT NOT NULL DEFAULT 'he',
        view_count INTEGER NOT NULL DEFAULT 0,
        last_viewed_at TEXT,
        expires_at TEXT NOT NULL,
        revoked_at TEXT,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS saved_alerts (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        alert_name TEXT NOT NULL DEFAULT '' CHECK (length(alert_name) <= 120),
        origin_iata TEXT NOT NULL DEFAULT 'TLV',
        destination_iatas_json TEXT NOT NULL,
        expanded_airport_iatas_json TEXT NOT NULL,
        date_selection_mode TEXT NOT NULL CHECK (date_selection_mode IN ('SPECIFIC_DATES', 'HOLIDAY_DIRECT_INTENT')),
        holiday_code TEXT,
        target_year INTEGER,
        window_start_date TEXT NOT NULL,
        window_end_date TEXT NOT NULL,
        min_trip_nights INTEGER NOT NULL DEFAULT 4,
        max_trip_nights INTEGER NOT NULL DEFAULT 10,
        required_seats INTEGER NOT NULL DEFAULT 2,
        match_direction TEXT NOT NULL DEFAULT 'BOTH_DIRECTIONS',
        preferred_cabins_json TEXT NOT NULL DEFAULT '["ECONOMY"]',
        allow_split_cabin INTEGER NOT NULL DEFAULT 1,
        include_sundor_flights INTEGER NOT NULL DEFAULT 1,
        avoid_shabbat_and_yom_kippur INTEGER NOT NULL DEFAULT 0,
        max_points_per_ticket INTEGER,
        created_from_zero_bonus INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'PAUSED', 'TRIGGERED', 'EXPIRED')),
        cooldown_hours INTEGER NOT NULL DEFAULT 24,
        last_checked_at TEXT,
        last_matched_fingerprint TEXT,
        last_notified_at TEXT,
        notification_count INTEGER NOT NULL DEFAULT 0,
        unsubscribe_token_sha256 TEXT NOT NULL UNIQUE CHECK (length(unsubscribe_token_sha256) = 64),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX IF NOT EXISTS idx_saved_alerts_user_status ON saved_alerts(user_id, status, updated_at DESC);
    CREATE INDEX IF NOT EXISTS idx_saved_alerts_active_window ON saved_alerts(status, window_start_date, window_end_date)
        WHERE status = 'ACTIVE';
    CREATE TABLE IF NOT EXISTS alert_deliveries (
        id TEXT PRIMARY KEY,
        alert_id TEXT NOT NULL REFERENCES saved_alerts(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        match_fingerprint TEXT NOT NULL,
        matched_flights_json TEXT NOT NULL,
        delivery_status TEXT NOT NULL CHECK (delivery_status IN (
            'SENT', 'SKIPPED_OPT_OUT', 'SKIPPED_COOLDOWN', 'FAILED_SMTP', 'TEST_OUTBOX'
        )),
        retry_count INTEGER NOT NULL DEFAULT 0,
        error_code TEXT,
        sent_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS bonus_inventory_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        snapshot_date TEXT NOT NULL,
        destination_iata TEXT NOT NULL,
        travel_month TEXT NOT NULL,
        holiday_code TEXT NOT NULL DEFAULT '',
        active_flights_count INTEGER NOT NULL DEFAULT 0,
        two_plus_seat_flights_count INTEGER NOT NULL DEFAULT 0,
        economy_seat_flights_count INTEGER NOT NULL DEFAULT 0,
        premium_seat_flights_count INTEGER NOT NULL DEFAULT 0,
        business_seat_flights_count INTEGER NOT NULL DEFAULT 0,
        sold_out_events_count INTEGER NOT NULL DEFAULT 0,
        avg_min_points INTEGER,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        UNIQUE(snapshot_date, destination_iata, travel_month, holiday_code)
    );
    """

    tmpdir = Path(tempfile.mkdtemp(prefix="fvp_t5_mig_"))
    try:
        db_path = tmpdir / "legacy_18.db"
        conn = sqlite3.connect(str(db_path))
        try:
            conn.executescript(core_12_ddl + legacy_tail_ddl)
            pre_tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            assert len(pre_tables) == 18, f"Expected 18 legacy tables, got {len(pre_tables)}: {sorted(pre_tables)}"
            assert "bonus_inventory_snapshots" in pre_tables
            assert "proposal_share_links" in pre_tables

            # Populate legacy rows across users, usage_events, saved_proposals, proposal_share_links, saved_alerts, snapshots
            conn.execute(
                "INSERT INTO users (id, google_sub, email, email_verified, display_name, notification_email) VALUES (?, ?, ?, 1, ?, ?)",
                ("u-leg-1", "sub-leg-1", "legacy.user@gmail.com", "Legacy User", "legacy.user@gmail.com"),
            )
            conn.execute(
                "INSERT INTO usage_events (event_type, event_date, visitor_day_hash, user_id, is_authenticated) VALUES (?, ?, ?, ?, 1)",
                ("page_visit", "2026-11-01", "a" * 32, "u-leg-1"),
            )
            conn.execute(
                """
                INSERT INTO saved_proposals (
                    id, user_id, proposal_fingerprint, destination_iata, destination_city_he, destination_city_en,
                    departure_date, return_date, trip_nights, user_note, proposal_snapshot_json, live_availability_status
                ) VALUES (?, ?, ?, 'FCO', 'רומא', 'Rome', '2027-05-03', '2027-05-10', 7, 'הערה ישנה', '{}', 'AVAILABLE')
                """,
                ("fav-leg-1", "u-leg-1", "fp-leg-1"),
            )
            conn.execute(
                """
                INSERT INTO proposal_share_links (
                    id, user_id, share_token_sha256, saved_proposal_ids_json, snapshot_payload_json, expires_at
                ) VALUES (?, ?, ?, '["fav-leg-1"]', '[]', '2027-12-31T00:00:00Z')
                """,
                ("shr-leg-1", "u-leg-1", "b" * 64),
            )
            conn.execute(
                """
                INSERT INTO saved_alerts (
                    id, user_id, alert_name, destination_iatas_json, expanded_airport_iatas_json,
                    date_selection_mode, window_start_date, window_end_date, unsubscribe_token_sha256
                ) VALUES (?, ?, 'ציד ישן', '["ROM"]', '["FCO"]', 'SPECIFIC_DATES', '2027-05-01', '2027-05-15', ?)
                """,
                ("al-leg-1", "u-leg-1", "c" * 64),
            )
            conn.execute(
                "INSERT INTO bonus_inventory_snapshots (snapshot_date, destination_iata, travel_month) VALUES ('2026-11-01', 'FCO', '2027-05')"
            )
            conn.commit()
        finally:
            conn.close()

        # Instantiate SQLiteRepository TWICE to guarantee idempotency
        repo1 = SQLiteRepository(db_path=db_path)
        repo1.close()
        repo2 = SQLiteRepository(db_path=db_path)
        try:
            with repo2.connection() as conn:
                post_tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                }
                assert len(post_tables) == 18, f"Expected 18 tables after migration, got {len(post_tables)}: {sorted(post_tables)}"
                assert "feedback_submissions" in post_tables
                assert "bonus_inventory_snapshots" not in post_tables
                assert "proposal_share_links" not in post_tables

                sp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(saved_proposals)").fetchall()}
                for col in (
                    "return_origin_iata",
                    "outbound_bonus_id",
                    "inbound_bonus_id",
                    "saved_min_points_per_bonus_ticket",
                    "saved_outbound_seats",
                    "saved_inbound_seats",
                ):
                    assert col in sp_cols, f"Missing migrated saved_proposals column: {col}"

                sa_cols = {r["name"] for r in conn.execute("PRAGMA table_info(saved_alerts)").fetchall()}
                for col in (
                    "notify_email",
                    "last_seen_match_fingerprint",
                    "live_matches_count",
                    "last_matched_at",
                ):
                    assert col in sa_cols, f"Missing migrated saved_alerts column: {col}"

                # Verify migrated saved_proposals CHECK accepts PARTIAL_AVAILABLE & UNAVAILABLE
                conn.execute(
                    "UPDATE saved_proposals SET live_availability_status = 'PARTIAL_AVAILABLE' WHERE id = 'fav-leg-1'"
                )
                conn.execute(
                    "UPDATE saved_proposals SET live_availability_status = 'UNAVAILABLE' WHERE id = 'fav-leg-1'"
                )

                # Verify idx_saved_alerts_active_window covers TRIGGERED
                idx_sql = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_saved_alerts_active_window'"
                ).fetchone()["sql"]
                assert "TRIGGERED" in idx_sql, f"Migrated index missing TRIGGERED: {idx_sql}"

                # Verify pre-existing rows survived intact
                assert conn.execute("SELECT email FROM users WHERE id = 'u-leg-1'").fetchone()["email"] == "legacy.user@gmail.com"
                assert conn.execute("SELECT COUNT(*) AS c FROM usage_events WHERE user_id = 'u-leg-1'").fetchone()["c"] == 1
                assert conn.execute("SELECT user_note FROM saved_proposals WHERE id = 'fav-leg-1'").fetchone()["user_note"] == "הערה ישנה"
                assert conn.execute("SELECT alert_name FROM saved_alerts WHERE id = 'al-leg-1'").fetchone()["alert_name"] == "ציד ישן"
        finally:
            repo2.close()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ===========================================================================
# T5-09: Open-Jaw Inbound-Only Partial + SOLD_OUT Iron Rule + Exhaustive Cross-User IDOR/CSRF/401 Matrix
# ===========================================================================
def test_t5_09_open_jaw_inbound_only_partial_and_sold_out_iron_rule_plus_cross_user_idor_csrf() -> None:
    with M7TestEnv() as env:
        alice, _ = env.make_user_client("t5.09.alice@gmail.com")
        bob, _ = env.make_user_client("t5.09.bob@gmail.com")
        guest = env.make_guest_client()
        env.clear_non_live_bonus_rows()

        # Part 1: Open-Jaw TLV->LHR, LTN->TLV
        sync_oj = env.sync_flights(
            [
                env.flight_row("LHR", CLEAN_DEP, "OUTBOUND", economy_seats=2),
                env.flight_row("LTN", CLEAN_RET, "INBOUND", economy_seats=2),
            ],
            destinations=["LHR", "LTN"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            client=alice,
        )
        assert sync_oj.status_code == 200, sync_oj.text

        s_resp = env.search_explicit(alice, ["LON"], CLEAN_DEP, CLEAN_RET, include_open_jaw=True)
        assert s_resp.status_code == 200, s_resp.text
        oj_prop = next(
            (
                p
                for p in s_resp.json()["proposals"]
                if (p.get("itinerary") or {}).get("destination_iata") == "LHR"
                and (p.get("itinerary") or {}).get("return_origin_iata") == "LTN"
            ),
            None,
        )
        assert oj_prop is not None, f"Open-Jaw LHR/LTN proposal not returned: {s_resp.json()['proposals']}"

        save_r = alice.post("/api/v1/favorites", json={"proposal_snapshot": oj_prop})
        assert save_r.status_code in (200, 201), save_r.text
        fav_id = unwrap_favorite(save_r.json())["id"]

        # Wipe outbound LHR only -> must degrade to PARTIAL_AVAILABLE (INBOUND_ONLY, LHR / LTN preserved)
        assert env.reconcile_empty(["LHR"], CLEAN_DEP, CLEAN_RET, client=alice).status_code == 200
        g_partial = alice.get("/api/v1/favorites")
        assert g_partial.status_code == 200, g_partial.text
        item_p = next(i for i in g_partial.json()["items"] if i["id"] == fav_id)
        assert item_p["live_availability_status"] == "PARTIAL_AVAILABLE", item_p
        assert item_p["is_bookable"] is True, item_p
        itin_p = item_p["live_proposal"]["itinerary"]
        assert itin_p["bonus_direction_coverage"] == "INBOUND_ONLY", itin_p
        assert itin_p["destination_iata"] == "LHR" and itin_p["return_origin_iata"] == "LTN", itin_p

        # Wipe inbound LTN too -> SOLD_OUT + strict Iron Rule (0 seats, NONE coverage, None points & all 4 URLs None)
        assert env.reconcile_empty(["LTN"], CLEAN_DEP, CLEAN_RET, client=alice).status_code == 200
        g_sold = alice.get("/api/v1/favorites")
        assert g_sold.status_code == 200, g_sold.text
        item_s = next(i for i in g_sold.json()["items"] if i["id"] == fav_id)
        assert item_s["live_availability_status"] == "SOLD_OUT", item_s
        assert item_s["is_bookable"] is False, item_s
        itin_s = item_s["live_proposal"]["itinerary"]
        assert itin_s["outbound_bonus_seats"] == 0 and itin_s["inbound_bonus_seats"] == 0, itin_s
        assert itin_s["outbound_bonus_seats_is_two_plus"] is False, itin_s
        assert itin_s["inbound_bonus_seats_is_two_plus"] is False, itin_s
        assert itin_s["bonus_direction_coverage"] == "NONE", itin_s
        assert itin_s["min_points_per_bonus_ticket"] is None, itin_s
        for url_k in (
            "booking_deep_link_url",
            "elal_google_flights_url",
            "elal_google_flights_single_adult_url",
            "rbddataclients_verify_url",
        ):
            assert itin_s.get(url_k) is None, f"Iron Rule violated: {url_k}={itin_s.get(url_k)!r}"

        # Part 2: Exhaustive Unauthenticated (401), Missing CSRF (403), and Cross-User IDOR (404) Matrix
        al_c = alice.post("/api/v1/alerts", json=_make_alert_payload(dests=["ROM"]))
        assert al_c.status_code == 201, al_c.text
        alert_id = unwrap_alert(al_c.json())["id"]

        def _call(cli: Any, method: str, path: str, payload: Any) -> Any:
            fn = getattr(cli, method.lower())
            if payload is None:
                return fn(path)
            return fn(path, json=payload)

        # 2a) Unauthenticated guest -> 401 across ALL M3/M4 routes
        unauth_checks = [
            ("GET", "/api/v1/favorites", None),
            ("POST", "/api/v1/favorites", {"proposal_snapshot": oj_prop}),
            ("PATCH", f"/api/v1/favorites/{fav_id}", {"user_note": "x"}),
            ("DELETE", f"/api/v1/favorites/{fav_id}", None),
            ("GET", "/api/v1/alerts", None),
            ("POST", "/api/v1/alerts", _make_alert_payload(dests=["ATH"])),
            ("POST", "/api/v1/alerts/check", {}),
            ("POST", f"/api/v1/alerts/{alert_id}/check", {}),
            ("POST", f"/api/v1/alerts/{alert_id}/mark-seen", {}),
            ("PATCH", f"/api/v1/alerts/{alert_id}", {"alert_name": "x"}),
            ("DELETE", f"/api/v1/alerts/{alert_id}", None),
        ]
        for method, path, payload in unauth_checks:
            r = _call(guest, method, path, payload)
            assert r.status_code == 401, f"Expected 401 for guest {method} {path}, got {r.status_code}"

        # 2b) Authenticated user WITHOUT X-CSRF-Token -> 403 across ALL mutating M3/M4 routes
        saved_csrf = alice.default_headers.pop("X-CSRF-Token")
        try:
            csrf_checks = [
                ("POST", "/api/v1/favorites", {"proposal_snapshot": oj_prop}),
                ("PATCH", f"/api/v1/favorites/{fav_id}", {"user_note": "no-csrf"}),
                ("DELETE", f"/api/v1/favorites/{fav_id}", None),
                ("POST", "/api/v1/alerts", _make_alert_payload(dests=["ATH"])),
                ("POST", "/api/v1/alerts/check", {}),
                ("POST", f"/api/v1/alerts/{alert_id}/check", {}),
                ("POST", f"/api/v1/alerts/{alert_id}/mark-seen", {}),
                ("PATCH", f"/api/v1/alerts/{alert_id}", {"alert_name": "no-csrf"}),
                ("DELETE", f"/api/v1/alerts/{alert_id}", None),
            ]
            for method, path, payload in csrf_checks:
                r = _call(alice, method, path, payload)
                assert r.status_code == 403, f"Expected 403 missing CSRF for {method} {path}, got {r.status_code}"
        finally:
            alice.default_headers["X-CSRF-Token"] = saved_csrf

        # 2c) Cross-user IDOR (Bob targeting Alice's fav_id & alert_id) -> 404 across ALL item routes
        idor_checks = [
            ("PATCH", f"/api/v1/favorites/{fav_id}", {"user_note": "hijack"}),
            ("DELETE", f"/api/v1/favorites/{fav_id}", None),
            ("PATCH", f"/api/v1/alerts/{alert_id}", {"alert_name": "hijack"}),
            ("DELETE", f"/api/v1/alerts/{alert_id}", None),
            ("POST", f"/api/v1/alerts/{alert_id}/check", {}),
            ("POST", f"/api/v1/alerts/{alert_id}/mark-seen", {}),
        ]
        for method, path, payload in idor_checks:
            r = _call(bob, method, path, payload)
            assert r.status_code == 404, f"Expected 404 IDOR for Bob {method} {path}, got {r.status_code}"


# ===========================================================================
# T5-10: Sync Branch 3 Zero-Match `last_checked_at`, PATCH Fingerprint Semantics, Metro 409 & RFC 8058 XSS/Stability
# ===========================================================================
def test_t5_10_sync_branch3_zero_match_patch_fingerprint_semantics_and_rfc8058_xss_stability() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("t5.10.sync@gmail.com", notifications_enabled=True)
        guest = env.make_guest_client()
        env.clear_non_live_bonus_rows()

        # Part 1: Branch 3 (`sync_award_availability`, no rbd_payload / no reconcile_slices) updates last_checked_at on 0-match alert
        mad_c = user.post("/api/v1/alerts", json=_make_alert_payload(dests=["MAD"], alert_name="ציד מדריד"))
        assert mad_c.status_code == 201, mad_c.text
        mad_id = unwrap_alert(mad_c.json())["id"]

        old_ts = "2026-01-01T00:00:00Z"
        conn = sqlite3.connect(str(env.db_path))
        try:
            conn.execute("UPDATE saved_alerts SET last_checked_at = ? WHERE id = ?", (old_ts, mad_id))
            conn.commit()
        finally:
            conn.close()

        br3 = user.post(
            "/api/v1/elal-bonus/sync",
            json={
                "origin": "TLV",
                "destinations": ["MAD"],
                "start_date": CLEAN_DEP,
                "end_date": CLEAN_RET,
            },
        )
        assert br3.status_code == 200, br3.text
        mad_after = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == mad_id)
        assert (mad_after.get("last_checked_at") or "") > old_ts, f"Branch 3 sync did not update last_checked_at: {mad_after}"

        # Part 2: PATCH rename preserves has_unseen_matches=False; criteria edit resets to True; metro duplicate -> 409
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        rom_c = user.post("/api/v1/alerts", json=_make_alert_payload(dests=["ROM"], alert_name="רומא מקור"))
        assert rom_c.status_code == 201, rom_c.text
        rom_al = unwrap_alert(rom_c.json())
        rom_id = rom_al["id"]
        assert alert_status(rom_al) == "TRIGGERED" and rom_al["has_unseen_matches"] is True

        ms_r = user.post(f"/api/v1/alerts/{rom_id}/mark-seen", json={})
        assert ms_r.status_code == 200, ms_r.text
        assert unwrap_alert(ms_r.json())["has_unseen_matches"] is False

        # Non-criteria PATCH (alert_name only) preserves has_unseen_matches=False
        ren_r = user.patch(f"/api/v1/alerts/{rom_id}", json={"alert_name": "רומא שם חדש"})
        assert ren_r.status_code == 200, ren_r.text
        assert unwrap_alert(ren_r.json())["has_unseen_matches"] is False

        # Criteria PATCH (min_trip_nights 4 -> 5) resets fingerprints & re-evaluates -> has_unseen_matches=True
        crit_r = user.patch(f"/api/v1/alerts/{rom_id}", json={"min_trip_nights": 5})
        assert crit_r.status_code == 200, crit_r.text
        assert unwrap_alert(crit_r.json())["has_unseen_matches"] is True

        # Metro duplicate check on PATCH: ATH -> FCO collides with existing ROM alert (same nights=5..10)
        ath_c = user.post(
            "/api/v1/alerts",
            json=_make_alert_payload(dests=["ATH"], min_nights=5, max_nights=10, alert_name="אתונה"),
        )
        assert ath_c.status_code == 201, ath_c.text
        ath_id = unwrap_alert(ath_c.json())["id"]
        dup_patch = user.patch(f"/api/v1/alerts/{ath_id}", json={"destination_iatas": ["FCO"]})
        assert dup_patch.status_code == 409, f"Expected 409 metro duplicate on PATCH, got {dup_patch.status_code}: {dup_patch.text}"
        assert dup_patch.json().get("error_code") == "duplicate_alert", dup_patch.json()
        assert dup_patch.json().get("existing_alert_id") == rom_id, dup_patch.json()

        # Part 3: RFC 8058 Unsubscribe HTML XSS escaping, token stability across PATCH + /check, oversized token 404
        xss_name = '<img src=x onerror=alert(1)>&"unsub"'
        unsub_c = user.post(
            "/api/v1/alerts",
            json=_make_alert_payload(
                dests=["BCN"],
                start_date=CLEAN_DEP,
                end_date=CLEAN_RET,
                min_nights=4,
                max_nights=10,
                notify_email=True,
                alert_name=xss_name,
            ),
        )
        assert unsub_c.status_code == 201, unsub_c.text
        unsub_id = unwrap_alert(unsub_c.json())["id"]

        # Trigger an email via live BCN sync so we capture the genuine unsubscribe token from outbox
        assert env.sync_roundtrip("BCN", CLEAN_DEP, CLEAN_RET, out_econ=2, in_econ=2, client=user).status_code == 200
        outbox = user.router.share_email_service.get_test_outbox()
        assert len(outbox) >= 1, "Expected alert email in test outbox"
        m = re.search(r"/api/v1/alerts/unsubscribe/([A-Za-z0-9._\-]+)", json.dumps(outbox[-1], ensure_ascii=False))
        assert m, f"Missing unsubscribe token in outbox email: {outbox[-1]}"
        token = m.group(1)

        # GET unsubscribe is read-only and HTML-escapes malicious alert_name
        g_unsub = guest.get(f"/api/v1/alerts/unsubscribe/{token}")
        assert g_unsub.status_code == 200, g_unsub.text
        assert "&lt;img src=x onerror=alert(1)&gt;" in g_unsub.text, g_unsub.text
        assert "<img src=x" not in g_unsub.text, g_unsub.text
        cur_al = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == unsub_id)
        assert alert_status(cur_al) != "PAUSED"

        # Token stays valid after PATCH + /check
        assert user.patch(f"/api/v1/alerts/{unsub_id}", json={"alert_name": xss_name + " v2"}).status_code == 200
        assert user.post(f"/api/v1/alerts/{unsub_id}/check", json={}).status_code == 200
        assert guest.get(f"/api/v1/alerts/unsubscribe/{token}").status_code == 200

        # Oversized (>128 chars) & unknown tokens -> 404
        assert guest.get(f"/api/v1/alerts/unsubscribe/{'a' * 200}").status_code == 404
        assert guest.post(f"/api/v1/alerts/unsubscribe/{'a' * 200}", json={}).status_code == 404
        assert guest.get(f"/api/v1/alerts/unsubscribe/{'z' * 64}").status_code == 404

        # POST unsubscribe pauses the alert cleanly
        p_unsub = guest.post(
            f"/api/v1/alerts/unsubscribe/{token}",
            headers={"Accept": "application/json"},
            form_body={"List-Unsubscribe": "One-Click"},
        )
        assert p_unsub.status_code == 200, p_unsub.text
        paused_al = next(a for a in user.get("/api/v1/alerts").json()["alerts"] if a["id"] == unsub_id)
        assert alert_status(paused_al) == "PAUSED", paused_al

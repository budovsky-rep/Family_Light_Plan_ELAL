"""Tier 5 — Adversarial White-Box Hardening & Regression Suite (`22` pure pytest functions, `0` unittest.TestCase).

Covers:
  - 11 confirmed regression guards (`BUG-T5-01` .. `BUG-T5-11`):
      1. `test_t5_bug01_one_way_requires_verify_uses_chosen_cabin_not_economy`
      2. `test_t5_bug02_cross_cabin_single_direction_live_does_not_leak_cash_and_points`
      3. `test_t5_bug03_view_in_search_same_day_inbound_only_match_returns_200`
      4. `test_t5_bug04_alerts_post_and_patch_reject_trailing_garbage_dates_422`
      5. `test_t5_bug05_share_plan_payload_does_not_halve_one_way_points_when_basis_null`
      6. `test_t5_bug06_rapid_double_click_unsave_favorite_no_404_error_toast`
      7. `test_t5_bug07_single_adult_child_pnr_safety_falls_back_to_higher_two_plus_cabin`
      8. `test_t5_bug08_degraded_open_jaw_inbound_only_favorite_displays_surviving_city_not_outbound_city`
      9. `test_t5_bug09_rapid_double_click_guards_on_fav_remove_alert_delete_and_consent_modal`
     10. `test_t5_bug10_heart_button_on_partial_available_degraded_favorite_deletes_not_duplicates`
     11. `test_t5_bug11_rapid_double_click_guards_on_mark_seen_pause_email_toggle_and_fav_refresh`
  - 11 substantive white-box coverage gaps (`GAP-T5-01` .. `GAP-T5-11`):
     12. `test_t5_ow_out_and_in_outside_trip_nights_both_surface_as_distinct_one_way`
     13. `test_t5_ow_favorite_rehydration_opposite_leg_opens_and_rt_degrades_to_one_way`
     14. `test_t5_ow_xss_and_javascript_url_sanitization_backend_email_and_frontend_dom`
     15. `test_t5_ow_inbound_alert_past_start_future_end_and_no_duplicate_email`
     16. `test_t5_ow_single_adult_with_under12_child_pnr_safety_on_single_seat`
     17. `test_t5_ow_live_locale_toggle_preserves_open_alert_booking_and_share_modals`
     18. `test_t5_ow_modal_keyboard_a11y_and_hunter_form_inbound_only_create_edit`
     19. `test_t5_ow_smart_date_year_leap_boundaries_metro_and_guest_consent_resume`
     20. `test_t5_ow_favorites_alert_trigger_and_sold_out_to_hunter_inbound_prefill`
     21. `test_t5_ow_view_in_search_outbound_and_any_dir_same_day_plus_inbound_split_cabin_and_metro_dup`
     22. `test_t5_ow_degraded_open_jaw_outbound_only_metro_mobile_drawer_and_date_passed_prefill`

All tests run strictly offline (`ELAL_LIVE_FETCH_ENABLED=0`, `ELAL_ALLOW_DIRECT_HTTP_EGRESS=0`) against
isolated temporary SQLite databases with zero touch to `data/vacation_planner.db`.
"""
from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta

from tests.e2e.one_way_bonus.helpers import (
    CLEAN_DEP,
    CLEAN_RET,
    PAST_ONE_WAY_DATE,
    PESACH_OUTBOUND_DATE,
    SUKKOT_INBOUND_DATE,
    SUKKOT_SEARCH_DEP,
    M7TestEnv,
    OneWayCDPSession,
    OneWayDesktopCDPSession,
    alert_matches_dest,
    assert_honest_one_way_proposal,
    assert_share_modal_pdf_download_works,
    card_selector_for,
    clear_env_bonus_rows,
    find_proposals,
    get_alerts,
    get_favorites,
    has_zero_of_100,
    inspect_compact_alert_modal,
    install_share_pdf_and_whatsapp_spies,
    make_one_way_share_payload,
    open_booking_modal,
    open_edit_alert_modal_from_trigger_selector,
    open_favorites_view,
    open_hunter_view,
    open_missing_leg_alert_modal,
    open_share_modal_for_card,
    run_browser_search_and_wait_cards,
    seed_mixed_oneway_and_rt_stream,
    set_compact_alert_dates,
    settle_and_assert_clean_ow,
    shift_iso_date,
    submit_compact_alert_modal,
    sync_bkk_inbound_only,
    sync_fco_outbound_only,
    sync_one_way_leg,
    sync_roundtrip_reference,
    trigger_guest_alert_auth_gate,
    unwrap_alert,
    wait_spa_boot,
)


def _search_specific(
    client,
    *,
    destinations: list[str],
    dep_date: str,
    ret_date: str,
    flex_days: int = 0,
    preferred_cabins: list[str] | None = None,
    min_trip_nights: int = 4,
    max_trip_nights: int = 10,
) -> dict:
    payload = {
        "date_selection_mode": "SPECIFIC_DATES",
        "airline_selection_mode": "EL_AL_ONLY",
        "search_elal_bonus_tickets": True,
        "destination_iatas": destinations,
        "specific_departure_date": dep_date,
        "specific_return_date": ret_date,
        "flex_days_plus_minus": flex_days,
        "min_trip_nights": min_trip_nights,
        "max_trip_nights": max_trip_nights,
    }
    if preferred_cabins is not None:
        payload["preferred_cabins"] = preferred_cabins
    resp = client.post("/api/v1/vacations/search", json=payload)
    assert resp.status_code == 200, f"Search failed: {resp.status_code} {resp.text}"
    return resp.json()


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


# ===========================================================================
# Part 1 — 6 Regression Guards (`BUG-T5-01` .. `BUG-T5-06`)
# ===========================================================================


def test_t5_bug01_one_way_requires_verify_uses_chosen_cabin_not_economy() -> None:
    """BUG-T5-01: One-way requires_two_plus_seat_verification & primary_cabin track the chosen cabin, not economy."""
    family_4_profile = {
        "adults_count": 2,
        "children": [
            {"child_age_years": 9, "framework_type": "ELEMENTARY_1_3"},
            {"child_age_years": 6, "framework_type": "MUNICIPAL_GAN"},
        ],
        "matmid_points_balance": 0,
    }
    # Case A: False-negative guard — 4 pax, PREMIUM 2+ with economy=0 -> requires_verify MUST be True
    with M7TestEnv() as env_a:
        user_a, _ = env_a.make_user_client(email="t5.bug01a@gmail.com", profile=family_4_profile)
        clear_env_bonus_rows(env_a)
        sync_one_way_leg(
            env_a,
            "BKK",
            CLEAN_DEP,
            "OUTBOUND",
            flight_number="LY081",
            economy_seats=0,
            premium_seats="2+",
            business_seats=0,
            client=user_a,
        )
        res_a = _search_specific(
            user_a,
            destinations=["BKK"],
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            preferred_cabins=["PREMIUM"],
        )
        props_a = find_proposals(res_a, dest_iata="BKK", coverage="OUTBOUND_ONLY")
        assert len(props_a) == 1, f"Expected 1 PREMIUM OUTBOUND_ONLY proposal, got {props_a}"
        assert_honest_one_way_proposal(props_a[0], "OUTBOUND", CLEAN_DEP, context="bug01_a")
        it_a = props_a[0]["itinerary"]
        assert it_a["primary_cabin"] == "PREMIUM", it_a
        assert it_a["bonus_tickets_count"] == 4, it_a
        assert it_a["cash_tickets_count"] == 0, it_a
        assert it_a["requires_two_plus_seat_verification"] is True, (
            f"BUG-T5-01 False Negative: 4 pax on PREMIUM 2+ must set requires_two_plus_seat_verification=True: {it_a}"
        )

    # Case B: False-positive & primary_cabin guard — 4 pax, BUSINESS 1 confirmed + unrequested ECONOMY 2+
    with M7TestEnv() as env_b:
        user_b, _ = env_b.make_user_client(email="t5.bug01b@gmail.com", profile=family_4_profile)
        clear_env_bonus_rows(env_b)
        sync_one_way_leg(
            env_b,
            "BKK",
            CLEAN_RET,
            "INBOUND",
            flight_number="LY084",
            economy_seats="2+",
            premium_seats=0,
            business_seats=1,
            client=user_b,
        )
        res_b = _search_specific(
            user_b,
            destinations=["BKK"],
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            preferred_cabins=["BUSINESS"],
        )
        props_b = find_proposals(res_b, dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props_b) == 1, f"Expected 1 BUSINESS INBOUND_ONLY proposal, got {props_b}"
        assert_honest_one_way_proposal(props_b[0], "INBOUND", CLEAN_RET, context="bug01_b")
        it_b = props_b[0]["itinerary"]
        assert it_b["primary_cabin"] == "BUSINESS", (
            f"BUG-T5-01 primary_cabin mismatch when BUSINESS-only requested: {it_b}"
        )
        assert it_b["bonus_tickets_count"] == 1, it_b
        assert it_b["cash_tickets_count"] == 3, it_b
        assert it_b["requires_two_plus_seat_verification"] is False, (
            f"BUG-T5-01 False Positive: 1 confirmed BUSINESS seat must NOT set requires_two_plus_seat_verification=True: {it_b}"
        )


def test_t5_bug02_cross_cabin_single_direction_live_does_not_leak_cash_and_points() -> None:
    """BUG-T5-02: Cross-cabin live rows (OUT=ECONOMY only, IN=BUSINESS 1) must not leak CASH_AND_POINTS under BUSINESS filter."""
    with M7TestEnv() as env:
        low_pts_user, _ = env.make_user_client(
            email="t5.bug02.low@gmail.com",
            profile={"adults_count": 2, "children": [], "matmid_points_balance": 5000},
        )
        funded_user, _ = env.make_user_client(
            email="t5.bug02.funded@gmail.com",
            profile={"adults_count": 2, "children": [], "matmid_points_balance": 120000},
        )
        clear_env_bonus_rows(env)
        resp_sync = env.sync_flights(
            [
                env.flight_row(
                    "BKK",
                    CLEAN_DEP,
                    "OUTBOUND",
                    flight_number="LY081",
                    economy_seats="2+",
                    premium_seats=0,
                    business_seats=0,
                ),
                env.flight_row(
                    "BKK",
                    CLEAN_RET,
                    "INBOUND",
                    flight_number="LY084",
                    economy_seats=0,
                    premium_seats=0,
                    business_seats=1,
                ),
            ],
            destinations=["BKK"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            client=low_pts_user,
        )
        assert resp_sync.status_code == 200, resp_sync.text

        # With only 5,000 pts balance vs BUSINESS award cost: MUST return 0 results (no CASH_AND_POINTS leak!)
        res_low = _search_specific(
            low_pts_user,
            destinations=["BKK"],
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            preferred_cabins=["BUSINESS"],
        )
        assert res_low.get("proposals") == [], (
            f"BUG-T5-02 leaked proposal under insufficient balance: {res_low.get('proposals')}"
        )

        # Unrelated cabin filter (PREMIUM has 0 seats on both rows): MUST return 0 results
        res_prem = _search_specific(
            funded_user,
            destinations=["BKK"],
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            preferred_cabins=["PREMIUM"],
        )
        assert res_prem.get("proposals") == [], f"Expected 0 PREMIUM results, got {res_prem.get('proposals')}"

        # With sufficient balance (120,000 pts): returns 1 honest BUSINESS INBOUND_ONLY card with real points
        res_ok = _search_specific(
            funded_user,
            destinations=["BKK"],
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            preferred_cabins=["BUSINESS"],
        )
        props_ok = find_proposals(res_ok, dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props_ok) == 1, f"Expected 1 funded BUSINESS INBOUND_ONLY card, got {res_ok.get('proposals')}"
        assert_honest_one_way_proposal(props_ok[0], "INBOUND", CLEAN_RET, context="bug02_ok")
        it_ok = props_ok[0]["itinerary"]
        assert it_ok["fulfillment_strategy"] == "ONE_WAY_BONUS_ONE_WAY_CASH"
        assert it_ok["primary_cabin"] == "BUSINESS"
        assert it_ok["bonus_tickets_count"] == 1
        assert int(it_ok["min_points_per_bonus_ticket"] or 0) > 5000


def test_t5_bug03_view_in_search_same_day_inbound_only_match_returns_200() -> None:
    """BUG-T5-03: Clicking 'View in Search' on a same-day (today) INBOUND_ONLY match sends ret > dep and returns HTTP 200."""
    today_utc = datetime.now(UTC).date()
    # If test happens to run on Saturday (Shabbat blocked for LY), align reference date to tomorrow (Sunday)
    target_date = today_utc + timedelta(days=1) if today_utc.weekday() == 5 else today_utc
    target_iso = target_date.isoformat()
    dep_t, arr_t = ("06:15", "12:55") if target_date.weekday() == 4 else ("16:05", "22:55")

    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.bug03@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(
            env,
            flight_date=target_iso,
            flight_number="LY084",
            dep_time=dep_t,
            arr_time=arr_t,
            economy_seats="2+",
            client=user,
        )
        create_resp = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": target_iso,
                "window_end_date": target_iso,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        created = unwrap_alert(create_resp.json())
        assert int(created.get("live_matches_count") or 0) >= 1, created

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.bug03@gmail.com")
            if target_date != today_utc:
                browser.eval(f"window.__FVP_REFERENCE_DATE__ = {json.dumps(target_iso)}; true;")

            # Spy on POST /api/v1/vacations/search
            browser.eval(
                """
                (() => {
                  window.__t5SearchLog = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    const res = await origFetch(url, opts);
                    if (u.includes('/api/v1/vacations/search')) {
                      let reqBody = null;
                      try { reqBody = opts && opts.body ? JSON.parse(opts.body) : null; } catch (_) {}
                      window.__t5SearchLog.push({ status: res.status, reqBody });
                    }
                    return res;
                  };
                  return true;
                })()
                """
            )

            open_hunter_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-match-view-search'))",
                "t5_bug03 .m6-match-view-search button visible",
                timeout_ms=10000,
            )
            browser.real_click(".m6-match-view-search", after_ms=400)
            browser.wait_until(
                "Array.isArray(window.__t5SearchLog) && window.__t5SearchLog.length >= 1",
                "t5_bug03 search request completed",
                timeout_ms=10000,
            )
            browser.wait_until(
                f"Boolean(document.querySelector({json.dumps(card_selector_for('BKK', 'inbound'))}))",
                "t5_bug03 BKK INBOUND_ONLY card rendered after View in Search",
                timeout_ms=10000,
            )

            search_log = browser.eval("window.__t5SearchLog")
            assert search_log and search_log[-1]["status"] == 200, (
                f"BUG-T5-03 expected HTTP 200 on same-day INBOUND_ONLY View in Search, got {search_log}"
            )
            req_body = search_log[-1]["reqBody"] or {}
            dep_sent = str(req_body.get("specific_departure_date") or "")
            ret_sent = str(req_body.get("specific_return_date") or "")
            assert req_body.get("search_direction") == "INBOUND_ONLY", f"Expected Stage 4 ONE_WAY_SEARCH INBOUND_ONLY, got {req_body}"
            assert dep_sent == target_iso and ret_sent == target_iso, (
                f"Expected exact single-day match date {target_iso} without invented return/departure, got dep={dep_sent}, ret={ret_sent}"
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_bug03")


def test_t5_bug04_alerts_post_and_patch_reject_trailing_garbage_dates_422() -> None:
    """BUG-T5-04: POST & PATCH /api/v1/alerts reject trailing garbage on date strings with 422 invalid_dates."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.bug04@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)

        bad_post_cases = [
            {"window_start_date": "2027-05-10GARBAGE", "window_end_date": "2027-05-15", "date_selection_mode": "SPECIFIC_DATES"},
            {"window_start_date": "2027-05-10", "window_end_date": "2027-05-15;DROP TABLE", "date_selection_mode": "SPECIFIC_DATES"},
            {
                "window_start_date": "2027-05-10XYZ",
                "window_end_date": "2027-05-15",
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "holiday_code": "PESACH",
                "target_year": 2027,
            },
        ]
        for bad in bad_post_cases:
            resp = user.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["BKK"],
                    "match_direction": "INBOUND_ONLY",
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "notify_email": False,
                    **bad,
                },
            )
            assert resp.status_code == 422, f"BUG-T5-04 POST accepted malformed date {bad}: {resp.status_code} {resp.text}"
            assert resp.json().get("error_code") == "invalid_dates", resp.json()

        # Valid ISO-8601 datetime strings with 'T' separator MUST still succeed and normalize to YYYY-MM-DD
        ok_post = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-10T00:00:00Z",
                "window_end_date": "2027-05-15T12:30:00+00:00",
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert ok_post.status_code == 201, ok_post.text
        created = unwrap_alert(ok_post.json())
        aid = created["id"]
        assert created["window_start_date"] == "2027-05-10"
        assert created["window_end_date"] == "2027-05-15"

        # PATCH with trailing garbage on end or start date MUST return 422 invalid_dates and leave stored dates untouched
        for bad_patch in (
            {"window_end_date": "2027-05-20GARBAGE"},
            {"window_start_date": "2027-05-11;bad"},
        ):
            p_resp = user.patch(f"/api/v1/alerts/{aid}", json=bad_patch)
            assert p_resp.status_code == 422, f"BUG-T5-04 PATCH accepted {bad_patch}: {p_resp.status_code} {p_resp.text}"
            assert p_resp.json().get("error_code") == "invalid_dates", p_resp.json()

        alerts_after = get_alerts(user)
        assert len(alerts_after) == 1
        assert alerts_after[0]["window_start_date"] == "2027-05-10"
        assert alerts_after[0]["window_end_date"] == "2027-05-15"


def test_t5_bug05_share_plan_payload_does_not_halve_one_way_points_when_basis_null() -> None:
    """BUG-T5-05: Share plan payload matches card points (25,000) and never halves to 12,500 when min_points_basis is null."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.bug05@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats="2+", client=user)
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.bug05@gmail.com")

            # Intercept search response to null out min_points_one_way & min_points_basis on BKK INBOUND_ONLY
            # while setting min_points_per_bonus_ticket=25000, and capture outgoing POST /api/v1/share/email body.
            browser.eval(
                """
                (() => {
                  window.__t5ShareBodies = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    if (u.includes('/api/v1/share/email') && opts && opts.body) {
                      try { window.__t5ShareBodies.push(JSON.parse(opts.body)); } catch (_) {}
                      return origFetch(url, opts);
                    }
                    const res = await origFetch(url, opts);
                    if (u.includes('/api/v1/vacations/search') && res.ok) {
                      const data = await res.json();
                      for (const p of (data.proposals || [])) {
                        const it = p && p.itinerary;
                        if (it && it.destination_iata === 'BKK' && it.bonus_direction_coverage === 'INBOUND_ONLY') {
                          it.min_points_per_bonus_ticket = 25000;
                          it.min_points_one_way = null;
                          it.min_points_basis = null;
                        }
                      }
                      return new Response(JSON.stringify(data), {
                        status: res.status,
                        headers: { 'Content-Type': 'application/json' },
                      });
                    }
                    return res;
                  };
                  return true;
                })()
                """
            )

            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="BKK", min_cards=1
            )
            card_pts = browser.eval(
                f"document.querySelector({json.dumps(card_selector_for('BKK', 'inbound') + ' [data-min-points]')})?.getAttribute('data-min-points') || ''"
            )
            assert card_pts == "", f"Estimated points must not render on card (got data-min-points={card_pts!r})"

            open_share_modal_for_card(browser, card_selector_for("BKK", "inbound"))
            share_modal_txt = browser.eval("document.querySelector('#share-plan-modal')?.innerText || ''")
            assert "12,500" not in share_modal_txt, f"BUG-T5-05 estimated points leaked in share modal: {share_modal_txt!r}"
            assert "25,000" not in share_modal_txt, f"Estimated points must not appear in share modal: {share_modal_txt!r}"

            browser.real_click("#share-email-form button[type='submit']", after_ms=400)
            browser.wait_until(
                "Array.isArray(window.__t5ShareBodies) && window.__t5ShareBodies.length >= 1",
                "t5_bug05 share email request captured",
                timeout_ms=8000,
            )
            share_body = browser.eval("window.__t5ShareBodies[0]")
            pts_text = str(((share_body or {}).get("plan") or {}).get("min_points_text") or "")
            assert pts_text == "", f"Share payload min_points_text must be empty after Stage 0, got: {pts_text!r}"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_bug05")


def test_t5_bug06_rapid_double_click_unsave_favorite_no_404_error_toast() -> None:
    """BUG-T5-06: Rapid double-click on Save or Unsave favorite enforces in-flight lock with zero 404 and zero error toasts."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.bug06@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats="2+", client=user)
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.bug06@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="BKK", min_cards=1
            )

            # Instrument fetch to record every POST/DELETE /api/v1/favorites call & status
            browser.eval(
                """
                (() => {
                  window.__t5FavLog = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    const m = ((opts && opts.method) || 'GET').toUpperCase();
                    if (u.includes('/api/v1/favorites') && (m === 'POST' || m === 'DELETE')) {
                      await new Promise((r) => setTimeout(r, 120));
                    }
                    const res = await origFetch(url, opts);
                    if (u.includes('/api/v1/favorites') && (m === 'POST' || m === 'DELETE')) {
                      window.__t5FavLog.push({ method: m, status: res.status, url: u });
                    }
                    return res;
                  };
                  return true;
                })()
                """
            )

            fav_sel = f"{card_selector_for('BKK', 'inbound')} .btn-save-favorite"

            # 1. Rapid double-click SAVE
            browser.eval(
                f"""
                (() => {{
                  const b = document.querySelector({json.dumps(fav_sel)});
                  b.click();
                  b.click();
                  return true;
                }})()
                """
            )
            browser.wait_until(
                f"(() => {{ const b = document.querySelector({json.dumps(fav_sel)}); return Boolean(b && b.classList.contains('is-saved') && !b.disabled); }})()",
                "t5_bug06 favorite saved and unlocked",
                timeout_ms=8000,
            )
            save_log = browser.eval("window.__t5FavLog.filter((x) => x.method === 'POST')")
            assert len(save_log) == 1 and save_log[0]["status"] in (200, 201), (
                f"Expected exactly 1 POST favorite request on rapid double-click, got {save_log}"
            )

            # 2. Rapid double-click UNSAVE
            browser.eval(
                f"""
                (() => {{
                  const b = document.querySelector({json.dumps(fav_sel)});
                  b.click();
                  b.click();
                  return true;
                }})()
                """
            )
            browser.wait_until(
                f"(() => {{ const b = document.querySelector({json.dumps(fav_sel)}); return Boolean(b && !b.classList.contains('is-saved') && !b.disabled); }})()",
                "t5_bug06 favorite unsaved and unlocked",
                timeout_ms=8000,
            )
            browser.pump(250)

            del_log = browser.eval("window.__t5FavLog.filter((x) => x.method === 'DELETE')")
            err_toasts = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast.is-error')).map((el) => (el.innerText || '').trim())"
            )
            assert len(del_log) == 1 and del_log[0]["status"] == 200, (
                f"BUG-T5-06 expected exactly 1 DELETE (200) on rapid double-click unsave, got {del_log}"
            )
            assert err_toasts == [], f"BUG-T5-06 unexpected error toast on double-click unsave: {err_toasts}"
            assert get_favorites(user) == []
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_bug06")


# ===========================================================================
# Part 2 — 8 Substantive Coverage Gaps (`GAP-T5-01` .. `GAP-T5-08`)
# ===========================================================================


def test_t5_ow_out_and_in_outside_trip_nights_both_surface_as_distinct_one_way() -> None:
    """GAP-T5-01: OUTBOUND & INBOUND on the same destination spaced < min_trip_nights both surface as separate one-way cards."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        clear_env_bonus_rows(env)
        # Pesach 2027: Outbound Sun 2027-04-25 + Inbound Tue 2027-04-27 (only 2 nights < min_trip_nights=4)
        resp_sync = env.sync_flights(
            [
                env.flight_row("FCO", PESACH_OUTBOUND_DATE, "OUTBOUND", flight_number="LY385", economy_seats="2+"),
                env.flight_row("FCO", "2027-04-27", "INBOUND", flight_number="LY384", economy_seats="2+"),
            ],
            destinations=["FCO"],
            start_date="2027-04-24",
            end_date="2027-04-28",
            client=guest,
        )
        assert resp_sync.status_code == 200, resp_sync.text

        resp = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "holiday_code": "PESACH",
                "target_year": 2027,
                "airline_selection_mode": "EL_AL_ONLY",
                "search_elal_bonus_tickets": True,
                "destination_iatas": ["FCO"],
                "min_trip_nights": 4,
                "max_trip_nights": 10,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        fco_both = find_proposals(data, dest_iata="FCO", coverage="BOTH_DIRECTIONS")
        fco_out = find_proposals(data, dest_iata="FCO", coverage="OUTBOUND_ONLY")
        fco_in = find_proposals(data, dest_iata="FCO", coverage="INBOUND_ONLY")

        assert fco_both == [], f"Should NOT synthesize illegal 2-night RT when min_trip_nights=4: {fco_both}"
        assert len(fco_out) == 1, f"Expected 1 OUTBOUND_ONLY card (LY385), got {fco_out}"
        assert len(fco_in) == 1, f"Expected 1 INBOUND_ONLY card (LY384), got {fco_in}"
        assert_honest_one_way_proposal(fco_out[0], "OUTBOUND", PESACH_OUTBOUND_DATE, context="gap01_out")
        assert_honest_one_way_proposal(fco_in[0], "INBOUND", "2027-04-27", context="gap01_in")
        assert fco_out[0]["itinerary"]["departure_date"] == PESACH_OUTBOUND_DATE
        assert fco_in[0]["itinerary"]["return_date"] == "2027-04-27"


def test_t5_ow_favorite_rehydration_opposite_leg_opens_and_rt_degrades_to_one_way() -> None:
    """GAP-T5-02: (A) Saved OUTBOUND_ONLY stays honest when inbound later opens; (B) Saved RT degrades cleanly to INBOUND_ONLY."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.gap02@gmail.com")
        clear_env_bonus_rows(env)

        # Part A: Save OUTBOUND_ONLY FCO -> later open INBOUND on FCO -> favorite stays OUTBOUND_ONLY & AVAILABLE
        sync_fco_outbound_only(env, flight_date=CLEAN_DEP, flight_number="LY385", economy_seats="2+", client=user)
        search_a = _search_specific(user, destinations=["FCO"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        fco_prop = find_proposals(search_a, dest_iata="FCO", coverage="OUTBOUND_ONLY")[0]
        save_a = user.post(
            "/api/v1/favorites",
            json={"proposal_snapshot": fco_prop, "user_note": "one-way fco", "source_proposal_id": fco_prop["id"]},
        )
        assert save_a.status_code in (200, 201), save_a.text
        fav_a_id = (save_a.json().get("favorite") or save_a.json())["id"]

        # Open opposite inbound leg later
        sync_one_way_leg(env, "FCO", CLEAN_RET, "INBOUND", flight_number="LY384", economy_seats="2+", client=user)
        favs_after_a = get_favorites(user)
        fav_a = next(f for f in favs_after_a if f["id"] == fav_a_id)
        assert fav_a["live_availability_status"] == "AVAILABLE", fav_a
        assert fav_a["is_one_way"] is True
        assert fav_a["one_way_direction"] == "OUTBOUND"
        assert (fav_a.get("live_changes") or {}).get("has_changes") is False, fav_a.get("live_changes")
        lp_a = fav_a["live_proposal"]
        assert_honest_one_way_proposal(lp_a, "OUTBOUND", CLEAN_DEP, context="gap02_a")
        assert lp_a["itinerary"]["inbound_legs"] == []

        # Part B: Save BOTH_DIRECTIONS ATH -> later remove OUTBOUND leg -> degrades to PARTIAL_AVAILABLE honest INBOUND_ONLY
        sync_roundtrip_reference(env, dest="ATH", dep_date=CLEAN_DEP, ret_date=CLEAN_RET, client=user)
        search_b = _search_specific(user, destinations=["ATH"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        ath_rt = find_proposals(search_b, dest_iata="ATH", coverage="BOTH_DIRECTIONS")[0]
        save_b = user.post(
            "/api/v1/favorites",
            json={"proposal_snapshot": ath_rt, "user_note": "rt ath", "source_proposal_id": ath_rt["id"]},
        )
        assert save_b.status_code in (200, 201), save_b.text
        fav_b_id = (save_b.json().get("favorite") or save_b.json())["id"]

        # Reconcile ATH with ONLY the inbound leg remaining (outbound sold out)
        resp_degrade = env.sync_flights(
            [env.flight_row("ATH", CLEAN_RET, "INBOUND", economy_seats="2+")],
            destinations=["ATH"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            reconcile_slices=[
                {
                    "destinations": ["ATH"],
                    "start_date": CLEAN_DEP,
                    "end_date": CLEAN_RET,
                    "cabins": ["E", "A", "I"],
                }
            ],
            client=user,
        )
        assert resp_degrade.status_code == 200, resp_degrade.text

        favs_after_b = get_favorites(user)
        fav_b = next(f for f in favs_after_b if f["id"] == fav_b_id)
        assert fav_b["live_availability_status"] == "PARTIAL_AVAILABLE", fav_b
        lp_b = fav_b["live_proposal"]
        assert lp_b["is_one_way"] is True, lp_b
        assert lp_b["itinerary"]["bonus_direction_coverage"] == "INBOUND_ONLY", lp_b["itinerary"]
        assert lp_b["itinerary"]["outbound_legs"] == [], lp_b["itinerary"]
        assert lp_b["itinerary"]["trip_nights"] is None, lp_b["itinerary"]
        assert "LY_CASH" not in json.dumps(lp_b, ensure_ascii=False)


def test_t5_ow_xss_and_javascript_url_sanitization_backend_email_and_frontend_dom() -> None:
    """GAP-T5-03: Malicious HTML/XSS & javascript: URLs in one-way fields are neutralized in backend email HTML and frontend DOM."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.gap03@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats="2+", client=user)

        # Part A: Backend POST /api/v1/share/email HTML escaping & javascript: URL rejection
        search_res = _search_specific(user, destinations=["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        bkk_prop = find_proposals(search_res, dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        share_body = make_one_way_share_payload(
            bkk_prop,
            recipients=["t5.gap03@gmail.com"],
            locale="he",
            personal_note="<b>hi</b><script>window.__emailXss=1</script>",
        )
        share_body["plan"]["destination_name"] = '<script>alert(1)</script>בנגקוק'
        share_body["plan"]["flight_date_holiday_he"] = '<img src=x onerror=alert(2)>סוכות'
        share_body["plan"]["return_flight"] = '<svg onload=alert(3)>LY084'
        share_body["plan"]["booking_url"] = "javascript:alert(4)"

        outbox_before = len(user.router.share_email_service.get_test_outbox())
        email_resp = user.post("/api/v1/share/email", json=share_body)
        assert email_resp.status_code == 200, email_resp.text
        outbox_after = user.router.share_email_service.get_test_outbox()
        assert len(outbox_after) == outbox_before + 1
        html_body = str(outbox_after[-1].get("html_body") or outbox_after[-1].get("html") or "")
        assert html_body, f"Expected non-empty email HTML body: {outbox_after[-1]}"
        for raw_danger in ("<script", "<img", "<svg", 'href="javascript:', "href='javascript:"):
            assert raw_danger not in html_body.lower(), f"Unescaped XSS token {raw_danger!r} in email HTML: {html_body[:600]}"
        assert "&lt;script&gt;" in html_body.lower(), "Expected HTML-escaped payload text in email body"

        # Part B: Frontend Chrome CDP DOM sanitization on card, booking modal & alert modal
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.gap03@gmail.com")

            browser.eval(
                """
                (() => {
                  window.__xssFired = 0;
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    const res = await origFetch(url, opts);
                    if (u.includes('/api/v1/vacations/search') && res.ok) {
                      const data = await res.json();
                      for (const p of (data.proposals || [])) {
                        const it = p && p.itinerary;
                        if (it && it.destination_iata === 'BKK') {
                          it.destination_city_he = '<img src=x onerror="window.__xssFired++">בנגקוק';
                          p.flight_date_holiday_he = '<svg onload="window.__xssFired++">סוכות';
                          if (it.inbound_legs && it.inbound_legs[0]) {
                            it.inbound_legs[0].flight_number = '<script>window.__xssFired++</script>LY084';
                          }
                          it.elal_google_flights_url = 'javascript:window.__xssFired=99';
                          it.booking_deep_link_url = 'javascript:window.__xssFired=88';
                        }
                      }
                      return new Response(JSON.stringify(data), {
                        status: res.status,
                        headers: { 'Content-Type': 'application/json' },
                      });
                    }
                    return res;
                  };
                  return true;
                })()
                """
            )
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="BKK", min_cards=1
            )
            open_booking_modal(browser, card_selector=card_selector_for("BKK", "inbound"))
            browser.pump(150)
            browser.real_key("Escape", after_ms=200)
            open_missing_leg_alert_modal(browser, dest_iata="BKK", bonus_direction="inbound")
            browser.pump(150)

            dom_audit = browser.eval(
                """
                (() => {
                  const scopes = [
                    document.querySelector('#proposals-container'),
                    document.querySelector('#booking-handoff-modal'),
                    document.querySelector('#m6-overlay-root'),
                  ].filter(Boolean);
                  let injectedImgs = 0, injectedScripts = 0, jsLinks = 0;
                  for (const s of scopes) {
                    injectedImgs += s.querySelectorAll('img[onerror], svg[onload]').length;
                    injectedScripts += s.querySelectorAll('script').length;
                    for (const a of s.querySelectorAll('a[href]')) {
                      if (/^\\s*javascript:/i.test(a.getAttribute('href') || '')) jsLinks += 1;
                    }
                  }
                  return { xssFired: window.__xssFired, injectedImgs, injectedScripts, jsLinks };
                })()
                """
            )
            assert dom_audit == {"xssFired": 0, "injectedImgs": 0, "injectedScripts": 0, "jsLinks": 0}, (
                f"XSS vulnerability detected in frontend DOM: {dom_audit}"
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_gap03")


def test_t5_ow_inbound_alert_past_start_future_end_and_no_duplicate_email() -> None:
    """GAP-T5-04: INBOUND_ONLY alert spanning yesterday..future matches only future flight and sends email once (no duplicates)."""
    today_utc = datetime.now(UTC).date()
    yesterday_iso = (today_utc - timedelta(days=1)).isoformat()
    # Pick a clean future non-Fri/Sat weekday 4-6 days ahead
    future_date = today_utc + timedelta(days=4)
    while future_date.weekday() in (4, 5):
        future_date += timedelta(days=1)
    future_iso = future_date.isoformat()

    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.gap04@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)

        # Create INBOUND_ONLY alert with window_start_date < today <= window_end_date
        create_resp = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": yesterday_iso,
                "window_end_date": future_iso,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": True,
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        aid = unwrap_alert(create_resp.json())["id"]

        # Seed BOTH a past flight (yesterday) and a valid future flight (sync also triggers alert check!)
        outbox_before = len(user.router.share_email_service.get_test_outbox())
        sync_resp = env.sync_flights(
            [
                env.flight_row("BKK", yesterday_iso, "INBOUND", flight_number="LY082", dep_time="08:00", arr_time="13:00", economy_seats="2+"),
                env.flight_row("BKK", future_iso, "INBOUND", flight_number="LY084", dep_time="16:05", arr_time="22:55", economy_seats="2+"),
            ],
            destinations=["BKK"],
            start_date=yesterday_iso,
            end_date=future_iso,
            client=user,
        )
        assert sync_resp.status_code == 200, sync_resp.text

        # First explicit check (or post-sync): matches ONLY future_iso (yesterday excluded), total 1 email sent
        chk1 = user.post(f"/api/v1/alerts/{aid}/check")
        assert chk1.status_code == 200, chk1.text
        al1 = unwrap_alert(chk1.json())
        matches1 = al1.get("live_matches") or []
        match_dates = [m.get("return_date") or m.get("flight_date") for m in matches1]
        assert future_iso in match_dates, f"Expected future date {future_iso} matched, got {matches1}"
        assert yesterday_iso not in match_dates, f"Past date {yesterday_iso} must be excluded from matches: {matches1}"
        sent_after_1 = len(user.router.share_email_service.get_test_outbox()) - outbox_before
        assert sent_after_1 == 1, f"Expected exactly 1 alert email after first evaluation, got {sent_after_1}"

        # Second check: idempotent — zero duplicate emails sent
        chk2 = user.post(f"/api/v1/alerts/{aid}/check")
        assert chk2.status_code == 200, chk2.text
        sent_after_2 = len(user.router.share_email_service.get_test_outbox()) - outbox_before
        assert sent_after_2 == 1, f"Duplicate email sent on repeat evaluation: total={sent_after_2}"


def test_t5_ow_single_adult_with_under12_child_pnr_safety_on_single_seat() -> None:
    """GAP-T5-05: 1 adult + 1 under-12 child cannot be split across 1 one-way bonus seat + 1 separate cash PNR."""
    with M7TestEnv() as env:
        single_parent, _ = env.make_user_client(
            email="t5.gap05.parent@gmail.com",
            profile={
                "adults_count": 1,
                "children": [{"child_age_years": 6, "framework_type": "MUNICIPAL_GAN"}],
            },
        )
        two_adults, _ = env.make_user_client(
            email="t5.gap05.adults@gmail.com",
            profile={"adults_count": 2, "children": []},
        )
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=CLEAN_RET, flight_number="LY084", economy_seats=1, client=single_parent)

        # Single adult + 6yo child vs 1 bonus seat -> MUST return 0 proposals (PNR safety!)
        res_unsafe = _search_specific(single_parent, destinations=["BKK"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        assert res_unsafe.get("proposals") == [], (
            f"PNR safety violation: 1 adult + 1 child age 6 split on 1 seat: {res_unsafe.get('proposals')}"
        )

        # Control 1: 2 adults on the SAME 1 seat -> CAN split (1 bonus + 1 cash)
        res_adults = _search_specific(two_adults, destinations=["BKK"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        props_adults = find_proposals(res_adults, dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props_adults) == 1
        assert props_adults[0]["itinerary"]["bonus_tickets_count"] == 1
        assert props_adults[0]["itinerary"]["cash_tickets_count"] == 1

        # Control 2: Upgrade to 2+ seats -> 1 adult + 6yo child CAN both book together
        sync_bkk_inbound_only(env, flight_date=CLEAN_RET, flight_number="LY084", economy_seats="2+", client=single_parent)
        res_safe = _search_specific(single_parent, destinations=["BKK"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        props_safe = find_proposals(res_safe, dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props_safe) == 1
        assert_honest_one_way_proposal(props_safe[0], "INBOUND", CLEAN_RET, context="gap05_safe")
        assert props_safe[0]["itinerary"]["bonus_tickets_count"] == 2
        assert props_safe[0]["itinerary"]["cash_tickets_count"] == 0


def test_t5_ow_live_locale_toggle_preserves_open_alert_booking_and_share_modals() -> None:
    """GAP-T5-06: Live HE<->EN toggle while alert, booking, or share modals are open preserves edits, flips arrows & translates."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.gap06@gmail.com", notifications_enabled=True)
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, client=user)
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.gap06@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )

            # 1. Alert modal: edit seats=4, cabin=BUSINESS, set inverted dates to trigger error -> toggle HE -> EN
            open_missing_leg_alert_modal(browser, dest_iata="BKK", bonus_direction="inbound")
            browser.eval(
                """
                (() => {
                  const s = document.querySelector('#m6-ow-seats');
                  if (s) { s.value = '4'; s.dispatchEvent(new Event('change', { bubbles: true })); }
                  // Re-query #m6-ow-cabin after #m6-ow-seats change re-renders the modal (2+ disclosure)
                  const c = document.querySelector('#m6-ow-cabin');
                  if (c) { c.value = 'BUSINESS'; c.dispatchEvent(new Event('change', { bubbles: true })); }
                  return true;
                })()
                """
            )
            set_compact_alert_dates(browser, "2027-05-09", "2027-05-05")
            submit_compact_alert_modal(browser, wait_close=False)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-oneway-alert-modal .m6-form-error'))",
                "t5_gap06 Hebrew validation error visible",
                timeout_ms=6000,
            )
            he_state = browser.eval(
                """
                (() => {
                  const m = document.querySelector('#m6-oneway-alert-modal');
                  return {
                    text: m.innerText || '',
                    err: (m.querySelector('.m6-form-error')?.innerText || '').trim(),
                  };
                })()
                """
            )
            assert "←" in he_state["text"], f"Expected RTL arrow '←' in Hebrew alert modal: {he_state['text']!r}"
            assert he_state["err"], "Expected non-empty Hebrew validation error"

            # Toggle HE -> EN while alert modal stays open
            _toggle_locale_while_modal_open(browser)
            browser.wait_until(
                "document.documentElement.lang === 'en' && Boolean(document.querySelector('#m6-oneway-alert-modal'))",
                "t5_gap06 alert modal stayed open & translated to EN",
                timeout_ms=8000,
            )
            en_modal = inspect_compact_alert_modal(browser)
            en_vals = browser.eval(
                """
                (() => {
                  const m = document.querySelector('#m6-oneway-alert-modal');
                  const r = m.getBoundingClientRect();
                  return {
                    seats: m.querySelector('#m6-ow-seats')?.value || '',
                    cabin: m.querySelector('#m6-ow-cabin')?.value || '',
                    start: m.querySelector('#m6-ow-date-start')?.value || '',
                    end: m.querySelector('#m6-ow-date-end')?.value || '',
                    err: (m.querySelector('.m6-form-error')?.innerText || '').trim(),
                    text: m.innerText || '',
                    cx: (r.left + r.right) / 2,
                    vw: document.documentElement.clientWidth,
                  };
                })()
                """
            )
            assert en_modal["open"] is True
            assert en_vals["seats"] == "4", f"Seats edit lost across locale toggle: {en_vals}"
            assert en_vals["cabin"] == "BUSINESS", f"Cabin edit lost across locale toggle: {en_vals}"
            assert en_vals["start"] == "2027-05-09" and en_vals["end"] == "2027-05-05", en_vals
            assert "→" in en_vals["text"], f"Expected LTR arrow '→' after HE->EN toggle: {en_vals['text']!r}"
            assert "after" in en_vals["err"].lower() or "start date" in en_vals["err"].lower(), en_vals["err"]
            assert abs(en_vals["cx"] - en_vals["vw"] / 2.0) <= 4.0, f"EN alert modal lost centering: {en_vals}"

            # Close alert modal and restore HE
            browser.real_key("Escape", after_ms=200)
            _toggle_locale_while_modal_open(browser)
            browser.wait_until("document.documentElement.lang === 'he'", "restored HE", timeout_ms=6000)

            # 2. Booking modal live locale toggle HE -> EN
            open_booking_modal(browser, card_selector=card_selector_for("BKK", "inbound"))
            _toggle_locale_while_modal_open(browser)
            browser.wait_until(
                "document.documentElement.lang === 'en' && window.__fvpTest.vis('#booking-handoff-modal')",
                "t5_gap06 booking modal open in EN",
                timeout_ms=8000,
            )
            book_en = browser.eval("document.querySelector('#booking-handoff-modal')?.innerText || ''")
            assert "Bangkok" in book_en and "LY084" in book_en and "טיסה רגילה" not in book_en
            browser.real_key("Escape", after_ms=200)
            _toggle_locale_while_modal_open(browser)
            browser.wait_until("document.documentElement.lang === 'he'", "restored HE after booking", timeout_ms=6000)

            # 3. Share modal live locale toggle HE -> EN
            open_share_modal_for_card(browser, card_selector_for("BKK", "inbound"))
            _toggle_locale_while_modal_open(browser)
            browser.wait_until(
                "document.documentElement.lang === 'en' && window.__fvpTest.vis('#share-plan-modal')",
                "t5_gap06 share modal open in EN",
                timeout_ms=8000,
            )
            share_en = browser.eval("document.querySelector('#share-plan-modal')?.innerText || ''")
            assert "flexible" in share_en.lower() and "טיסה רגילה" not in share_en
            browser.real_key("Escape", after_ms=200)
            settle_and_assert_clean_ow(browser, expected_dir="ltr", expected_lang="en", context="t5_gap06")


def test_t5_ow_modal_keyboard_a11y_and_hunter_form_inbound_only_create_edit() -> None:
    """GAP-T5-07: Alert modal Tab/Shift+Tab focus trap & Escape focus restore + main Alerts form INBOUND_ONLY create & edit."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.gap07@gmail.com", notifications_enabled=True)
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, client=user)
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.gap07@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )

            # Part A: Keyboard focus trap (Tab / Shift+Tab) + Escape focus restoration
            open_missing_leg_alert_modal(browser, dest_iata="BKK", bonus_direction="inbound")
            # Move focus to first focusable -> Shift+Tab -> must wrap to last focusable inside modal
            trap_back = browser.eval(
                """
                (() => {
                  const m = document.querySelector('#m6-oneway-alert-modal');
                  const f = Array.from(m.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'));
                  f[0].focus();
                  const ev = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
                  m.dispatchEvent(ev);
                  return { firstEq: f[0] !== f[f.length - 1], wrappedToLast: document.activeElement === f[f.length - 1] };
                })()
                """
            )
            assert trap_back["firstEq"] and trap_back["wrappedToLast"], f"Shift+Tab focus trap failed: {trap_back}"

            # From last focusable -> Tab -> must wrap back to first focusable inside modal
            trap_fwd = browser.eval(
                """
                (() => {
                  const m = document.querySelector('#m6-oneway-alert-modal');
                  const f = Array.from(m.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'));
                  f[f.length - 1].focus();
                  const ev = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: false, bubbles: true, cancelable: true });
                  m.dispatchEvent(ev);
                  return { wrappedToFirst: document.activeElement === f[0] };
                })()
                """
            )
            assert trap_fwd["wrappedToFirst"], f"Tab focus trap failed: {trap_fwd}"

            # Escape closes modal and restores focus to the BKK alert trigger button
            browser.real_key("Escape", after_ms=250)
            restore_check = browser.eval(
                """
                (() => ({
                  modalClosed: !document.querySelector('#m6-oneway-alert-modal'),
                  activeClasses: document.activeElement ? document.activeElement.className : '',
                  activeInCard: Boolean(document.activeElement && document.activeElement.closest('.proposal-card')),
                }))()
                """
            )
            assert restore_check["modalClosed"] is True, restore_check
            assert restore_check["activeInCard"] is True and "route-alert-trigger" in restore_check["activeClasses"], (
                f"Escape did not restore focus to .route-alert-trigger: {restore_check}"
            )

            # Part A created 1 BKK OUTBOUND_ONLY alert via 1-click; clean it up so Part B starts with 0 alerts
            # (preserving Part B's auto-expanded #m6-hunt-form and len == 1 assertions).
            part_a_alerts = get_alerts(user)
            assert len(part_a_alerts) == 1 and part_a_alerts[0]["match_direction"] == "OUTBOUND_ONLY", part_a_alerts
            for existing_a in part_a_alerts:
                assert user.delete(f"/api/v1/alerts/{existing_a['id']}").status_code == 200
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.gap07@gmail.com")

            # Part B: Main Alerts workspace (/?view=hunter) — create INBOUND_ONLY alert via main form & edit to OUTBOUND_ONLY
            open_hunter_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-hunt-form [data-hunt-dir=\"INBOUND_ONLY\"]'))",
                "t5_gap07 main alerts form visible with INBOUND_ONLY radio",
                timeout_ms=8000,
            )
            # Pick destination ROM/FCO via quick chip (`data-hunt-toggle-dest`), switch to SPECIFIC_DATES, fill dates & INBOUND_ONLY
            browser.eval(
                """
                (() => {
                  const f = document.querySelector('#m6-hunt-form');
                  const destBtn = f.querySelector('[data-hunt-toggle-dest="FCO"], [data-hunt-toggle-dest="ROM"], [data-hunt-toggle-dest="BKK"]');
                  if (destBtn) destBtn.click();
                  return true;
                })()
                """
            )
            browser.pump(200)
            browser.eval(
                """
                (() => {
                  const f = document.querySelector('#m6-hunt-form');
                  const modeBtn = f.querySelector('[data-date-mode="SPECIFIC_DATES"]');
                  if (modeBtn) modeBtn.click();
                  return true;
                })()
                """
            )
            browser.pump(200)
            browser.eval(
                f"""
                (() => {{
                  const f = document.querySelector('#m6-hunt-form');
                  const s = f.querySelector('#m6-hunt-start');
                  const e = f.querySelector('#m6-hunt-end');
                  if (s) {{ s.value = {json.dumps(CLEAN_DEP)}; s.dispatchEvent(new Event('change', {{ bubbles: true }})); }}
                  if (e) {{ e.value = {json.dumps(CLEAN_RET)}; e.dispatchEvent(new Event('change', {{ bubbles: true }})); }}
                  const dirBtn = f.querySelector('[data-hunt-dir="INBOUND_ONLY"]');
                  if (dirBtn) dirBtn.click();
                  return true;
                }})()
                """
            )
            browser.pump(200)
            browser.real_click("#m6-hunt-submit-btn", after_ms=450)
            browser.wait_until(
                "document.querySelectorAll('.m6-hunt-card').length >= 1",
                "t5_gap07 created INBOUND_ONLY alert card rendered",
                timeout_ms=8000,
            )

            created_alerts = get_alerts(user)
            assert len(created_alerts) == 1 and created_alerts[0]["match_direction"] == "INBOUND_ONLY", created_alerts
            card_criteria_txt = browser.eval("document.querySelector('.m6-hunt-card .m6-hunt-criteria')?.innerText || ''")
            assert "חזור" in card_criteria_txt, f"Expected Hebrew 'חזור' on INBOUND_ONLY alert card: {card_criteria_txt!r}"
            assert "לילות" not in card_criteria_txt, (
                f"Directional INBOUND_ONLY alert card must omit nights chip: {card_criteria_txt!r}"
            )

            # Edit the alert from INBOUND_ONLY -> OUTBOUND_ONLY and save
            browser.real_click(".m6-hunt-card .m6-edit-alert", after_ms=300)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-hunt-form [data-hunt-dir=\"OUTBOUND_ONLY\"]'))",
                "t5_gap07 edit form open",
                timeout_ms=6000,
            )
            browser.real_click('#m6-hunt-form [data-hunt-dir="OUTBOUND_ONLY"]', after_ms=200)
            browser.real_click("#m6-hunt-submit-btn", after_ms=450)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-hunt-card .m6-hunt-criteria')?.innerText.includes('הלוך'))",
                "t5_gap07 alert updated to OUTBOUND_ONLY in DOM",
                timeout_ms=8000,
            )
            edited_alerts = get_alerts(user)
            assert len(edited_alerts) == 1 and edited_alerts[0]["match_direction"] == "OUTBOUND_ONLY", edited_alerts
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_gap07")


def test_t5_ow_smart_date_year_leap_boundaries_metro_and_guest_consent_resume() -> None:
    """GAP-T5-08: Smart date matrix (today, today+1, year wraps, 2028 leap year), LTN->LON metro map & guest consent modal resume."""
    with M7TestEnv() as env:
        authed_user, _ = env.make_user_client(email="t5.gap08.authed@gmail.com", notifications_enabled=True)
        no_notif_user, _ = env.make_user_client(email="t5.gap08.nonotif@gmail.com", notifications_enabled=False)
        clear_env_bonus_rows(env)

        # Seed LTN (London Luton) OUTBOUND_ONLY to verify metro code mapping LTN -> LON
        sync_one_way_leg(env, "LTN", CLEAN_DEP, "OUTBOUND", flight_number="LY311", economy_seats="2+", client=authed_user)
        sync_fco_outbound_only(env, flight_date=CLEAN_DEP, flight_number="LY385", economy_seats="2+", client=authed_user)
        base_url, _ = env.start_live_server()

        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            # Part A: Smart date boundary matrix + LTN -> LON metro mapping (authenticated)
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, authed_user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.gap08.authed@gmail.com")

            # Use M6's public one-way modal open via FVP_M6 on real boundary proposals,
            # verifying all 5 date boundary cases against deterministic reference date 2026-12-03.
            ref_today = "2026-12-03"
            browser.eval(f"window.__FVP_REFERENCE_DATE__ = {json.dumps(ref_today)}; true;")
            boundary_cases = [
                # (coverage, flight_date, expected_start, expected_end)
                ("INBOUND_ONLY", ref_today, ref_today, ref_today),
                ("INBOUND_ONLY", shift_iso_date(ref_today, 1), ref_today, ref_today),
                ("INBOUND_ONLY", "2027-01-03", "2026-12-24", "2026-12-31"),
                ("OUTBOUND_ONLY", "2027-12-28", "2027-12-31", "2028-01-07"),
                ("INBOUND_ONLY", "2028-03-02", "2028-02-21", "2028-02-28"),
            ]
            for cov, fl_date, exp_s, exp_e in boundary_cases:
                is_in = cov == "INBOUND_ONLY"
                browser.eval(
                    f"""
                    (() => {{
                      const prop = {{
                        id: 't5-boundary-{cov}-{fl_date}',
                        is_one_way: true,
                        one_way_direction: {json.dumps('INBOUND' if is_in else 'OUTBOUND')},
                        flight_date: {json.dumps(fl_date)},
                        itinerary: {{
                          origin_iata: 'TLV',
                          destination_iata: 'BKK',
                          return_origin_iata: 'BKK',
                          destination_city_he: 'בנגקוק',
                          destination_city_en: 'Bangkok',
                          departure_date: {json.dumps(None if is_in else fl_date)},
                          return_date: {json.dumps(fl_date if is_in else None)},
                          trip_nights: null,
                          primary_cabin: 'ECONOMY',
                          bonus_direction_coverage: {json.dumps(cov)},
                        }},
                      }};
                      window.FVP_M6.openOneWayAlertModal(prop);
                      return true;
                    }})()
                    """
                )
                browser.pump(120)
                vals = browser.eval(
                    """
                    (() => ({
                      start: document.querySelector('#m6-ow-date-start')?.value || '',
                      end: document.querySelector('#m6-ow-date-end')?.value || '',
                    }))()
                    """
                )
                assert vals == {"start": exp_s, "end": exp_e}, (
                    f"Smart date boundary mismatch for ({cov}, D={fl_date}): got {vals}, expected ({exp_s}, {exp_e})"
                )
                browser.real_key("Escape", after_ms=150)

            # Restore real date and verify LTN -> LON metro mapping via live search + compact modal save
            browser.eval("delete window.__FVP_REFERENCE_DATE__; true;")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=2
            )
            ltn_modal = open_missing_leg_alert_modal(browser, dest_iata="LTN", bonus_direction="outbound")
            assert "לונדון" in ltn_modal["text"] or "LON" in ltn_modal["text"], ltn_modal["text"]
            submit_compact_alert_modal(browser, wait_close=True)
            authed_alerts = get_alerts(authed_user)
            assert len(authed_alerts) == 1, authed_alerts
            assert authed_alerts[0]["destination_iatas"] == ["LON"], (
                f"Expected LTN mapped to metro LON, got {authed_alerts[0]['destination_iatas']}"
            )
            assert authed_alerts[0]["match_direction"] == "INBOUND_ONLY"

            # Part B: Guest OAuth resume as new user with notifications_enabled=False -> #m6-alert-consent-modal
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="FCO", min_cards=1
            )
            trigger_guest_alert_auth_gate(browser, dest_iata="FCO", bonus_direction="outbound")
            assert browser.vis("#m6-btn-oauth-continue")
            # Click Continue to persist CREATE_ALERT pending intent in sessionStorage
            browser.eval(
                """
                (() => {
                  const btn = document.querySelector('#m6-btn-oauth-continue');
                  if (btn) btn.click();
                  return true;
                })()
                """
            )
            # Wait host-side while OAuth navigation is in flight (avoids CDP Runtime.evaluate collision on unload)
            time.sleep(0.35)

            # Authenticate as new user with notifications_enabled=False and reload
            browser.navigate(f"{base_url}/")
            browser.inject_session_cookie(base_url, no_notif_user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.gap08.nonotif@gmail.com")
            browser.wait_until(
                "window.__fvpTest.vis('#m6-alert-consent-modal')",
                "t5_gap08 #m6-alert-consent-modal opened for notifications_enabled=False user",
                timeout_ms=10000,
            )
            browser.real_click("#m6-consent-enable-email", after_ms=500)
            browser.wait_until(
                "!document.querySelector('#m6-alert-consent-modal') && window.__fvpTest.vis('#m6-btn-back-to-search')",
                "t5_gap08 consent modal completed and saved alert",
                timeout_ms=10000,
            )
            new_alerts = get_alerts(no_notif_user)
            assert len(new_alerts) == 1, f"Expected 1 INBOUND_ONLY alert saved via consent modal, got {new_alerts}"
            assert new_alerts[0]["match_direction"] == "INBOUND_ONLY"
            assert alert_matches_dest(new_alerts[0], "FCO")
            assert new_alerts[0]["notify_email"] is True
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_gap08")


# ===========================================================================
# Part 3 — Iteration 2 Regression Guards (`BUG-T5-07` .. `BUG-T5-09`) & Gaps (`GAP-T5-09` .. `GAP-T5-10`)
# ===========================================================================


def test_t5_bug07_single_adult_child_pnr_safety_falls_back_to_higher_two_plus_cabin() -> None:
    """BUG-T5-07: Single adult + under-12 child falls back from 1-seat ECONOMY to 2+ PREMIUM on both OUTBOUND_ONLY and INBOUND_ONLY."""
    profile_1a1c = {
        "adults_count": 1,
        "children": [{"child_age_years": 6, "framework_type": "MUNICIPAL_GAN"}],
        "matmid_points_balance": 0,
    }
    profile_1a2c = {
        "adults_count": 1,
        "children": [
            {"child_age_years": 9, "framework_type": "ELEMENTARY_1_3"},
            {"child_age_years": 6, "framework_type": "MUNICIPAL_GAN"},
        ],
        "matmid_points_balance": 0,
    }
    profile_2a = {
        "adults_count": 2,
        "children": [],
        "matmid_points_balance": 0,
    }

    for direction, fl_date, fl_num, coverage in (
        ("OUTBOUND", CLEAN_DEP, "LY385", "OUTBOUND_ONLY"),
        ("INBOUND", CLEAN_RET, "LY384", "INBOUND_ONLY"),
    ):
        with M7TestEnv() as env:
            parent_2, _ = env.make_user_client(email=f"t5.bug07.{direction.lower()}.p2@gmail.com", profile=profile_1a1c)
            parent_3, _ = env.make_user_client(email=f"t5.bug07.{direction.lower()}.p3@gmail.com", profile=profile_1a2c)
            two_adults, _ = env.make_user_client(email=f"t5.bug07.{direction.lower()}.a2@gmail.com", profile=profile_2a)
            clear_env_bonus_rows(env)

            sync_one_way_leg(
                env,
                "FCO",
                fl_date,
                direction,
                flight_number=fl_num,
                economy_seats=1,
                premium_seats="2+",
                business_seats=0,
                client=parent_2,
            )

            # 1 adult + 1 under-12 child with all 3 preferred cabins MUST fall back to PREMIUM 2+ (not starve to 0!)
            res_all = _search_specific(
                parent_2,
                destinations=["FCO"],
                dep_date=CLEAN_DEP,
                ret_date=CLEAN_RET,
                preferred_cabins=["ECONOMY", "PREMIUM", "BUSINESS"],
            )
            props_all = find_proposals(res_all, dest_iata="FCO", coverage=coverage)
            assert len(props_all) == 1, f"BUG-T5-07 ({coverage}): expected 1 PREMIUM fallback proposal, got {res_all.get('proposals')}"
            assert_honest_one_way_proposal(props_all[0], direction, fl_date, context=f"bug07_{direction.lower()}_2pax")
            it_all = props_all[0]["itinerary"]
            assert it_all["fulfillment_strategy"] == "ONE_WAY_BONUS_ONE_WAY_CASH", it_all
            assert it_all["primary_cabin"] == "PREMIUM", it_all
            assert it_all["bonus_tickets_count"] == 2, it_all
            assert it_all["cash_tickets_count"] == 0, it_all
            assert it_all["requires_two_plus_seat_verification"] is False, it_all

            # 1 adult + 2 children (n_seated=3) MUST also fall back to PREMIUM 2+ and preserve BUG-T5-01 requires_verify=True
            res_3 = _search_specific(
                parent_3,
                destinations=["FCO"],
                dep_date=CLEAN_DEP,
                ret_date=CLEAN_RET,
                preferred_cabins=["ECONOMY", "PREMIUM", "BUSINESS"],
            )
            props_3 = find_proposals(res_3, dest_iata="FCO", coverage=coverage)
            assert len(props_3) == 1, f"BUG-T5-07 ({coverage}, 3pax): expected 1 PREMIUM fallback, got {res_3.get('proposals')}"
            it_3 = props_3[0]["itinerary"]
            assert it_3["primary_cabin"] == "PREMIUM", it_3
            assert it_3["bonus_tickets_count"] == 3, it_3
            assert it_3["cash_tickets_count"] == 0, it_3
            assert it_3["requires_two_plus_seat_verification"] is True, it_3

            # Control: 2 adults CAN split on cheaper ECONOMY=1 (1 bonus + 1 cash), preserving cost optimality
            res_a2 = _search_specific(
                two_adults,
                destinations=["FCO"],
                dep_date=CLEAN_DEP,
                ret_date=CLEAN_RET,
                preferred_cabins=["ECONOMY", "PREMIUM", "BUSINESS"],
            )
            props_a2 = find_proposals(res_a2, dest_iata="FCO", coverage=coverage)
            assert len(props_a2) == 1, f"Control ({coverage}, 2 adults) failed: {res_a2.get('proposals')}"
            it_a2 = props_a2[0]["itinerary"]
            assert it_a2["primary_cabin"] == "ECONOMY", it_a2
            assert it_a2["bonus_tickets_count"] == 1, it_a2
            assert it_a2["cash_tickets_count"] == 1, it_a2


def test_t5_bug08_degraded_open_jaw_inbound_only_favorite_displays_surviving_city_not_outbound_city() -> None:
    """BUG-T5-08: Degraded Open-Jaw favorite (TLV->MXP, FCO->TLV -> INBOUND_ONLY) displays Rome (not Milan) across card, booking & share."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.bug08@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)

        # Seed both legs of an Open-Jaw trip (TLV->MXP outbound + FCO->TLV inbound)
        sync_both = env.sync_flights(
            [
                env.flight_row("MXP", CLEAN_DEP, "OUTBOUND", flight_number="LY387", economy_seats="2+"),
                env.flight_row("FCO", CLEAN_RET, "INBOUND", flight_number="LY384", economy_seats="2+"),
            ],
            destinations=["MXP", "FCO"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            client=user,
        )
        assert sync_both.status_code == 200, sync_both.text

        oj_snapshot = {
            "id": "t5-bug08-oj-mxp-fco",
            "itinerary": {
                "origin_iata": "TLV",
                "destination_iata": "MXP",
                "return_origin_iata": "FCO",
                "destination_city_he": "מילאנו",
                "destination_city_en": "Milan",
                "departure_date": CLEAN_DEP,
                "return_date": CLEAN_RET,
                "trip_nights": 6,
                "primary_cabin": "ECONOMY",
                "bonus_direction_coverage": "BOTH_DIRECTIONS",
                "fulfillment_strategy": "FULL_BONUS_SAME_CABIN",
                "outbound_bonus_id": f"LY387_{CLEAN_DEP}",
                "inbound_bonus_id": f"LY384_{CLEAN_RET}",
                "outbound_bonus_seats": 2,
                "inbound_bonus_seats": 2,
                "min_points_per_bonus_ticket": 30000,
                "outbound_legs": [
                    {"flight_number": "LY387", "origin_iata": "TLV", "destination_iata": "MXP", "flight_date": CLEAN_DEP}
                ],
                "inbound_legs": [
                    {"flight_number": "LY384", "origin_iata": "FCO", "destination_iata": "TLV", "flight_date": CLEAN_RET}
                ],
            },
        }
        save_resp = user.post("/api/v1/favorites", json={"proposal_snapshot": oj_snapshot, "user_note": "open-jaw italy"})
        assert save_resp.status_code in (200, 201), save_resp.text

        # Wipe ONLY MXP outbound while keeping FCO inbound so the Open-Jaw favorite degrades to PARTIAL_AVAILABLE INBOUND_ONLY
        reconcile_resp = env.sync_flights(
            [env.flight_row("FCO", CLEAN_RET, "INBOUND", flight_number="LY384", economy_seats="2+")],
            destinations=["MXP", "FCO"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            reconcile_slices=[
                {"destinations": ["MXP"], "start_date": CLEAN_DEP, "end_date": CLEAN_RET, "cabins": ["E", "A", "I"]}
            ],
            client=user,
        )
        assert reconcile_resp.status_code == 200, reconcile_resp.text

        # Verify backend API contract preserved verbatim (destination_iata=='MXP', return_origin_iata=='FCO')
        favs = get_favorites(user)
        assert len(favs) == 1, favs
        assert favs[0]["live_availability_status"] == "PARTIAL_AVAILABLE", favs[0]
        api_it = favs[0]["live_proposal"]["itinerary"]
        assert api_it["bonus_direction_coverage"] == "INBOUND_ONLY", api_it
        assert api_it["destination_iata"] == "MXP", api_it
        assert api_it["return_origin_iata"] == "FCO", api_it

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.bug08@gmail.com")

            # Capture outgoing POST /api/v1/share/email payload
            browser.eval(
                """
                (() => {
                  window.__t5Bug08ShareBodies = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    if (u.includes('/api/v1/share/email') && opts && opts.body) {
                      try { window.__t5Bug08ShareBodies.push(JSON.parse(opts.body)); } catch (_) {}
                    }
                    return origFetch(url, opts);
                  };
                  return true;
                })()
                """
            )

            open_favorites_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-fav-card-wrap .proposal-card[data-oneway=\"true\"]'))",
                "t5_bug08 degraded Open-Jaw card rendered in favorites",
                timeout_ms=10000,
            )

            # 1. Card header + icon + surviving route endpoint (Hebrew RTL)
            card_dom = browser.eval(
                """
                (() => {
                  const card = document.querySelector('.m6-fav-card-wrap .proposal-card');
                  return {
                    title: (card.querySelector('.proposal-dest-title')?.innerText || '').trim(),
                    icon: (card.querySelector('.proposal-dest-icon')?.innerText || '').trim(),
                    cities: Array.from(card.querySelectorAll('.route-city')).map((el) => (el.innerText || '').trim()),
                    destAttr: card.getAttribute('data-destination-iata'),
                    retOrigAttr: card.getAttribute('data-return-origin-iata'),
                    fullText: (card.innerText || '').trim(),
                  };
                })()
                """
            )
            assert card_dom["destAttr"] == "MXP" and card_dom["retOrigAttr"] == "FCO", card_dom
            assert "רומא" in card_dom["title"] and "מילאנו" not in card_dom["title"], f"BUG-T5-08 card title: {card_dom}"
            assert card_dom["icon"] == "🏛️", f"BUG-T5-08 expected Rome icon 🏛️, got: {card_dom}"
            assert any("רומא" in c for c in card_dom["cities"]) and all("מילאנו" not in c for c in card_dom["cities"]), (
                f"BUG-T5-08 route endpoint city: {card_dom}"
            )
            assert "מילאנו" not in card_dom["fullText"], f"BUG-T5-08 leaked Milan onto degraded FCO card: {card_dom['fullText']!r}"

            # 2. Booking handoff modal (Hebrew RTL)
            card_sel = ".m6-fav-card-wrap .proposal-card"
            open_booking_modal(browser, card_selector=card_sel)
            book_txt = browser.eval("document.querySelector('#booking-handoff-modal')?.innerText || ''")
            assert "רומא" in book_txt and "FCO → TLV" in book_txt and "LY384" in book_txt, f"BUG-T5-08 booking modal: {book_txt!r}"
            assert "מילאנו" not in book_txt, f"BUG-T5-08 leaked Milan in booking modal: {book_txt!r}"
            browser.real_key("Escape", after_ms=200)

            # 3. Share modal + outgoing share email payload (Hebrew RTL)
            open_share_modal_for_card(browser, card_sel)
            share_txt = browser.eval("document.querySelector('#share-plan-modal')?.innerText || ''")
            assert "רומא" in share_txt and "FCO → TLV" in share_txt, f"BUG-T5-08 share modal: {share_txt!r}"
            assert "מילאנו" not in share_txt, f"BUG-T5-08 leaked Milan in share modal: {share_txt!r}"

            browser.real_click("#share-email-form button[type='submit']", after_ms=400)
            browser.wait_until(
                "Array.isArray(window.__t5Bug08ShareBodies) && window.__t5Bug08ShareBodies.length >= 1",
                "t5_bug08 share email payload captured",
                timeout_ms=8000,
            )
            sent_plan = (browser.eval("window.__t5Bug08ShareBodies[0]") or {}).get("plan") or {}
            assert sent_plan.get("destination_name") == "רומא", sent_plan
            assert sent_plan.get("destination_iata") == "FCO", sent_plan
            assert sent_plan.get("return_origin_iata") == "FCO", sent_plan
            browser.real_key("Escape", after_ms=200)

            # 4. Live locale toggle HE -> EN on favorites card -> shows Rome, not Milan
            _toggle_locale_while_modal_open(browser)
            browser.wait_until(
                "document.documentElement.lang === 'en' && Boolean(document.querySelector('.m6-fav-card-wrap .proposal-card'))",
                "t5_bug08 favorites card re-rendered in English",
                timeout_ms=8000,
            )
            en_dom = browser.eval(
                """
                (() => {
                  const card = document.querySelector('.m6-fav-card-wrap .proposal-card');
                  return {
                    title: (card.querySelector('.proposal-dest-title')?.innerText || '').trim(),
                    cities: Array.from(card.querySelectorAll('.route-city')).map((el) => (el.innerText || '').trim()),
                  };
                })()
                """
            )
            assert "Rome" in en_dom["title"] and "Milan" not in en_dom["title"], f"BUG-T5-08 EN title: {en_dom}"
            assert any("Rome" in c for c in en_dom["cities"]) and all("Milan" not in c for c in en_dom["cities"]), en_dom
            settle_and_assert_clean_ow(browser, expected_dir="ltr", expected_lang="en", context="t5_bug08")


def test_t5_bug09_rapid_double_click_guards_on_fav_remove_alert_delete_and_consent_modal() -> None:
    """BUG-T5-09: Rapid double-clicks on .m6-del-fav, .m6-confirm-del-alert & #m6-alert-consent-modal send exactly 1 request each."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.bug09@gmail.com", notifications_enabled=True)
        no_notif_user, _ = env.make_user_client(email="t5.bug09.nonotif@gmail.com", notifications_enabled=False)
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats="2+", client=user)
        sync_fco_outbound_only(env, flight_date=CLEAN_DEP, flight_number="LY385", economy_seats="2+", client=user)

        # Save one favorite and one INBOUND_ONLY alert via API for user
        s_res = _search_specific(user, destinations=["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        bkk_prop = find_proposals(s_res, dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        fav_save = user.post(
            "/api/v1/favorites",
            json={"proposal_snapshot": bkk_prop, "user_note": "double-click test", "source_proposal_id": bkk_prop["id"]},
        )
        assert fav_save.status_code in (200, 201), fav_save.text

        al_create = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": SUKKOT_SEARCH_DEP,
                "window_end_date": SUKKOT_INBOUND_DATE,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert al_create.status_code == 201, al_create.text

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            # --- Part A & B: .m6-del-fav and .m6-confirm-del-alert ---
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.bug09@gmail.com")

            browser.eval(
                """
                (() => {
                  window.__t5Bug09Log = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    const m = ((opts && opts.method) || 'GET').toUpperCase();
                    if ((u.includes('/api/v1/favorites') || u.includes('/api/v1/alerts')) && (m === 'DELETE' || m === 'POST')) {
                      await new Promise((r) => setTimeout(r, 140));
                    }
                    const res = await origFetch(url, opts);
                    if ((u.includes('/api/v1/favorites') || u.includes('/api/v1/alerts')) && (m === 'DELETE' || m === 'POST')) {
                      window.__t5Bug09Log.push({ method: m, status: res.status, url: u });
                    }
                    return res;
                  };
                  return true;
                })()
                """
            )

            # Part A: Rapid double-click on .m6-del-fav in /?view=favorites
            open_favorites_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-del-fav'))",
                "t5_bug09 .m6-del-fav visible",
                timeout_ms=8000,
            )
            fav_click_state = browser.eval(
                """
                (() => {
                  const btn = document.querySelector('.m6-del-fav');
                  btn.click();
                  const busyAfterFirst = { disabled: btn.disabled, ariaBusy: btn.getAttribute('aria-busy') };
                  btn.click();
                  return busyAfterFirst;
                })()
                """
            )
            assert fav_click_state == {"disabled": True, "ariaBusy": "true"}, fav_click_state
            browser.wait_until(
                "document.querySelectorAll('.m6-fav-card-wrap').length === 0",
                "t5_bug09 favorite removed from DOM",
                timeout_ms=8000,
            )
            browser.pump(250)
            fav_dels = browser.eval("window.__t5Bug09Log.filter((x) => x.method === 'DELETE' && x.url.includes('/favorites'))")
            err_toasts_a = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast.is-error')).map((el) => (el.innerText || '').trim())"
            )
            assert len(fav_dels) == 1 and fav_dels[0]["status"] == 200, f"BUG-T5-09 .m6-del-fav race: {fav_dels}"
            assert err_toasts_a == [], f"BUG-T5-09 .m6-del-fav error toast: {err_toasts_a}"
            assert get_favorites(user) == []

            # Part B: Rapid double-click on .m6-confirm-del-alert in /?view=hunter
            open_hunter_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-request-del-alert'))",
                "t5_bug09 .m6-request-del-alert visible",
                timeout_ms=8000,
            )
            browser.real_click(".m6-request-del-alert", after_ms=200)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-confirm-del-alert'))",
                "t5_bug09 .m6-confirm-del-alert visible",
                timeout_ms=6000,
            )
            al_click_state = browser.eval(
                """
                (() => {
                  const btn = document.querySelector('.m6-confirm-del-alert');
                  btn.click();
                  const busyAfterFirst = { disabled: btn.disabled, ariaBusy: btn.getAttribute('aria-busy') };
                  btn.click();
                  return busyAfterFirst;
                })()
                """
            )
            assert al_click_state == {"disabled": True, "ariaBusy": "true"}, al_click_state
            browser.wait_until(
                "document.querySelectorAll('.m6-hunt-card').length === 0",
                "t5_bug09 alert removed from DOM",
                timeout_ms=8000,
            )
            browser.pump(250)
            al_dels = browser.eval("window.__t5Bug09Log.filter((x) => x.method === 'DELETE' && x.url.includes('/alerts'))")
            err_toasts_b = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast.is-error')).map((el) => (el.innerText || '').trim())"
            )
            assert len(al_dels) == 1 and al_dels[0]["status"] == 200, f"BUG-T5-09 .m6-confirm-del-alert race: {al_dels}"
            assert err_toasts_b == [], f"BUG-T5-09 .m6-confirm-del-alert error toast: {err_toasts_b}"
            assert get_alerts(user) == []
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_bug09_ab")

            # --- Part C: Rapid double-click on #m6-consent-enable-email & #m6-consent-inapp-only ---
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="FCO", min_cards=1
            )
            trigger_guest_alert_auth_gate(browser, dest_iata="FCO", bonus_direction="outbound")
            browser.eval("document.querySelector('#m6-btn-oauth-continue')?.click(); true;")
            time.sleep(0.35)

            # Authenticate as notifications_enabled=False user -> reload triggers #m6-alert-consent-modal
            browser.navigate(f"{base_url}/")
            browser.inject_session_cookie(base_url, no_notif_user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.bug09.nonotif@gmail.com")
            browser.wait_until(
                "window.__fvpTest.vis('#m6-alert-consent-modal')",
                "t5_bug09 #m6-alert-consent-modal visible",
                timeout_ms=10000,
            )

            browser.eval(
                """
                (() => {
                  window.__t5Bug09ConsentLog = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    const m = ((opts && opts.method) || 'GET').toUpperCase();
                    if (u.includes('/api/v1/alerts') && m === 'POST') {
                      await new Promise((r) => setTimeout(r, 150));
                    }
                    const res = await origFetch(url, opts);
                    if (u.includes('/api/v1/alerts') && m === 'POST') {
                      window.__t5Bug09ConsentLog.push({ method: m, status: res.status });
                    }
                    return res;
                  };
                  return true;
                })()
                """
            )
            consent_click_state = browser.eval(
                """
                (() => {
                  const btnEmail = document.querySelector('#m6-consent-enable-email');
                  const btnInApp = document.querySelector('#m6-consent-inapp-only');
                  btnEmail.click();
                  const stateAfterFirst = {
                    emailDisabled: btnEmail.disabled,
                    inAppDisabled: btnInApp.disabled,
                    emailBusy: btnEmail.getAttribute('aria-busy'),
                    inAppBusy: btnInApp.getAttribute('aria-busy'),
                  };
                  btnEmail.click();
                  btnInApp.click();
                  return stateAfterFirst;
                })()
                """
            )
            assert consent_click_state == {
                "emailDisabled": True,
                "inAppDisabled": True,
                "emailBusy": "true",
                "inAppBusy": "true",
            }, consent_click_state
            browser.wait_until(
                "!document.querySelector('#m6-alert-consent-modal') && window.__fvpTest.vis('#m6-btn-back-to-search')",
                "t5_bug09 consent modal closed cleanly",
                timeout_ms=10000,
            )
            browser.pump(250)

            consent_posts = browser.eval("window.__t5Bug09ConsentLog")
            all_toasts_c = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast')).map((el) => ({text: (el.innerText || '').trim(), isError: el.classList.contains('is-error')}))"
            )
            assert len(consent_posts) == 1 and consent_posts[0]["status"] == 201, (
                f"BUG-T5-09 consent modal sent duplicate POSTs: {consent_posts}"
            )
            assert all(not t["isError"] for t in all_toasts_c), f"BUG-T5-09 unexpected error toast: {all_toasts_c}"
            assert all("כבר פעילה" not in t["text"] for t in all_toasts_c), (
                f"BUG-T5-09 false duplicate-alert toast: {all_toasts_c}"
            )
            saved_consent_alerts = get_alerts(no_notif_user)
            assert len(saved_consent_alerts) == 1 and saved_consent_alerts[0]["match_direction"] == "INBOUND_ONLY", (
                saved_consent_alerts
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_bug09_c")


def test_t5_ow_favorites_alert_trigger_and_sold_out_to_hunter_inbound_prefill() -> None:
    """GAP-T5-09: (A) .route-alert-trigger inside /?view=favorites opens & saves OUTBOUND_ONLY alert; (B) SOLD_OUT INBOUND_ONLY prefills INBOUND_ONLY in Alerts form."""
    mad_ret_date = "2027-07-15"  # Thu (non-Shabbat, non-holiday)
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.gap09@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)

        # Seed available BKK INBOUND_ONLY (Sukkot) and temporary MAD INBOUND_ONLY
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats="2+", client=user)
        sync_one_way_leg(env, "MAD", mad_ret_date, "INBOUND", flight_number="LY396", economy_seats="2+", client=user)

        bkk_res = _search_specific(user, destinations=["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        bkk_prop = find_proposals(bkk_res, dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        r_fav_bkk = user.post("/api/v1/favorites", json={"proposal_snapshot": bkk_prop, "user_note": "avail bkk"})
        assert r_fav_bkk.status_code in (200, 201), r_fav_bkk.text

        mad_res = _search_specific(user, destinations=["MAD"], dep_date="2027-07-11", ret_date=mad_ret_date)
        mad_prop = find_proposals(mad_res, dest_iata="MAD", coverage="INBOUND_ONLY")[0]
        r_fav_mad = user.post("/api/v1/favorites", json={"proposal_snapshot": mad_prop, "user_note": "soon sold out mad"})
        assert r_fav_mad.status_code in (200, 201), r_fav_mad.text

        # Reconcile away MAD while keeping BKK alive so the MAD INBOUND_ONLY favorite transitions to SOLD_OUT
        reconcile_mad = env.sync_flights(
            [env.flight_row("BKK", SUKKOT_INBOUND_DATE, "INBOUND", flight_number="LY084", economy_seats="2+")],
            destinations=["MAD", "BKK"],
            start_date="2027-07-10",
            end_date=SUKKOT_INBOUND_DATE,
            reconcile_slices=[
                {"destinations": ["MAD"], "start_date": "2027-07-10", "end_date": "2027-07-20", "cabins": ["E", "A", "I"]}
            ],
            client=user,
        )
        assert reconcile_mad.status_code == 200, reconcile_mad.text

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.gap09@gmail.com")

            # Part A: Click .route-alert-trigger directly inside /?view=favorites available card -> saves OUTBOUND_ONLY alert
            open_favorites_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-fav-card-wrap .route-alert-trigger'))",
                "t5_gap09 .route-alert-trigger inside favorites card visible",
                timeout_ms=10000,
            )
            open_edit_alert_modal_from_trigger_selector(
                browser,
                ".m6-fav-card-wrap .route-alert-trigger",
                what="t5_gap09 favorites card alert trigger",
            )
            fav_modal_state = browser.eval(
                """
                (() => ({
                  start: document.querySelector('#m6-ow-date-start')?.value || '',
                  end: document.querySelector('#m6-ow-date-end')?.value || '',
                  text: (document.querySelector('#m6-oneway-alert-modal')?.innerText || '').trim(),
                }))()
                """
            )
            assert fav_modal_state["start"] == "2027-10-09" and fav_modal_state["end"] == "2027-10-16", fav_modal_state
            assert "בנגקוק" in fav_modal_state["text"], fav_modal_state["text"]

            submit_compact_alert_modal(browser, wait_close=True)
            alerts_after_a = get_alerts(user)
            assert len(alerts_after_a) == 1, alerts_after_a
            assert alerts_after_a[0]["match_direction"] == "OUTBOUND_ONLY", alerts_after_a[0]
            assert alert_matches_dest(alerts_after_a[0], "BKK"), alerts_after_a[0]

            # Part B: Click .m6-fav-to-hunter-btn on SOLD_OUT MAD INBOUND_ONLY favorite -> prefills INBOUND_ONLY & ±3d
            open_favorites_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-fav-to-hunter-btn'))",
                "t5_gap09 .m6-fav-to-hunter-btn visible on SOLD_OUT card",
                timeout_ms=8000,
            )
            browser.real_click(".m6-fav-to-hunter-btn", after_ms=350)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-hunt-form #m6-hunt-start'))",
                "t5_gap09 hunter form prefilled from SOLD_OUT favorite",
                timeout_ms=8000,
            )
            prefill_dom = browser.eval(
                """
                (() => {
                  const f = document.querySelector('#m6-hunt-form');
                  const activeDir = f.querySelector('[data-hunt-dir][aria-checked="true"], [data-hunt-dir].is-checked')?.getAttribute('data-hunt-dir') || '';
                  return {
                    start: f.querySelector('#m6-hunt-start')?.value || '',
                    end: f.querySelector('#m6-hunt-end')?.value || '',
                    activeDir,
                    formText: (f.innerText || '').trim(),
                  };
                })()
                """
            )
            assert prefill_dom["start"] == "2027-07-12", prefill_dom
            assert prefill_dom["end"] == "2027-07-18", prefill_dom
            assert prefill_dom["activeDir"] == "INBOUND_ONLY", prefill_dom
            assert "מדריד" in prefill_dom["formText"] or "MAD" in prefill_dom["formText"], prefill_dom["formText"]

            browser.real_click("#m6-hunt-submit-btn", after_ms=450)
            browser.wait_until(
                "document.querySelectorAll('.m6-hunt-card').length >= 2",
                "t5_gap09 prefilled MAD INBOUND_ONLY alert created",
                timeout_ms=8000,
            )
            alerts_after_b = get_alerts(user)
            mad_alerts = [a for a in alerts_after_b if alert_matches_dest(a, "MAD")]
            assert len(mad_alerts) == 1, alerts_after_b
            assert mad_alerts[0]["match_direction"] == "INBOUND_ONLY", mad_alerts[0]
            assert mad_alerts[0]["window_start_date"] == "2027-07-12" and mad_alerts[0]["window_end_date"] == "2027-07-18"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_gap09")


def test_t5_ow_view_in_search_outbound_and_any_dir_same_day_plus_inbound_split_cabin_and_metro_dup() -> None:
    """GAP-T5-10: (A) INBOUND_ONLY split-cabin (req=3) & LON vs [LHR,LTN] 409 dup; (B) Same-day View in Search for OUTBOUND_ONLY & ANY_DIRECTION."""
    today_utc = datetime.now(UTC).date()
    target_date = today_utc + timedelta(days=1) if today_utc.weekday() == 5 else today_utc
    target_iso = target_date.isoformat()
    dep_t, arr_t = ("06:15", "10:15") if target_date.weekday() == 4 else ("16:05", "20:05")

    with M7TestEnv() as env:
        user_api, _ = env.make_user_client(email="t5.gap10.api@gmail.com", notifications_enabled=True)
        user_ui, _ = env.make_user_client(email="t5.gap10.ui@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)

        # --- Part A: Backend INBOUND_ONLY split-cabin (required_seats=3, 1+1+1 across ECON/PREM/BIZ) + LON vs [LHR, LTN] 409 dup ---
        sync_one_way_leg(
            env,
            "BKK",
            SUKKOT_INBOUND_DATE,
            "INBOUND",
            flight_number="LY084",
            economy_seats=1,
            premium_seats=1,
            business_seats=1,
            client=user_api,
        )
        r_split = user_api.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": SUKKOT_INBOUND_DATE,
                "window_end_date": SUKKOT_INBOUND_DATE,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 3,
                "preferred_cabins": ["ECONOMY", "PREMIUM", "BUSINESS"],
                "notify_email": False,
            },
        )
        assert r_split.status_code == 201, r_split.text
        split_al = unwrap_alert(r_split.json())
        split_matches = split_al.get("live_matches") or []
        assert len(split_matches) >= 1, f"Expected INBOUND_ONLY split-cabin match for req=3: {split_al}"
        m0 = split_matches[0]
        assert m0.get("match_strategy") == "SPLIT_CABIN_BONUS", m0
        assert m0.get("cabin") == "ECONOMY+PREMIUM+BUSINESS", m0
        assert m0.get("requires_two_plus_verification") is True, m0
        assert "google.com/travel/flights" in str(m0.get("google_flights_url") or ""), m0

        # Metro duplicate guard: INBOUND_ONLY ["LON"] (3-5n) vs ["LHR", "LTN"] (7-10n) -> 409 duplicate_alert
        r_lon = user_api.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["LON"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": CLEAN_DEP,
                "window_end_date": CLEAN_RET,
                "min_trip_nights": 3,
                "max_trip_nights": 5,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert r_lon.status_code == 201, r_lon.text
        r_lon_dup = user_api.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["LHR", "LTN"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": CLEAN_DEP,
                "window_end_date": CLEAN_RET,
                "min_trip_nights": 7,
                "max_trip_nights": 10,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert r_lon_dup.status_code == 409, f"Expected 409 duplicate_alert for LON vs [LHR, LTN]: {r_lon_dup.status_code} {r_lon_dup.text}"
        assert r_lon_dup.json().get("error_code") == "duplicate_alert", r_lon_dup.json()

        # --- Part B: Frontend View in Search same-day symmetry for OUTBOUND_ONLY (FCO) and ANY_DIRECTION unpaired inbound (ATH) ---
        sync_one_way_leg(
            env,
            "FCO",
            target_iso,
            "OUTBOUND",
            flight_number="LY385",
            dep_time=dep_t,
            arr_time=arr_t,
            economy_seats="2+",
            client=user_ui,
        )
        sync_one_way_leg(
            env,
            "ATH",
            target_iso,
            "INBOUND",
            flight_number="LY542",
            dep_time=dep_t,
            arr_time=arr_t,
            economy_seats="2+",
            client=user_ui,
        )
        r_fco_out = user_ui.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": target_iso,
                "window_end_date": target_iso,
                "match_direction": "OUTBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert r_fco_out.status_code == 201, r_fco_out.text
        fco_aid = unwrap_alert(r_fco_out.json())["id"]

        r_ath_any = user_ui.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["ATH"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": target_iso,
                "window_end_date": target_iso,
                "match_direction": "ANY_DIRECTION",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert r_ath_any.status_code == 201, r_ath_any.text
        ath_aid = unwrap_alert(r_ath_any.json())["id"]

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user_ui)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.gap10.ui@gmail.com")
            if target_date != today_utc:
                browser.eval(f"window.__FVP_REFERENCE_DATE__ = {json.dumps(target_iso)}; true;")

            browser.eval(
                """
                (() => {
                  window.__t5Gap10SearchLog = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    const res = await origFetch(url, opts);
                    if (u.includes('/api/v1/vacations/search')) {
                      let reqBody = null;
                      try { reqBody = opts && opts.body ? JSON.parse(opts.body) : null; } catch (_) {}
                      window.__t5Gap10SearchLog.push({ status: res.status, reqBody });
                    }
                    return res;
                  };
                  return true;
                })()
                """
            )

            # 1. OUTBOUND_ONLY same-day View in Search (FCO)
            open_hunter_view(browser)
            fco_btn_sel = f'.m6-match-view-search[data-alert-id="{fco_aid}"]'
            browser.wait_until(
                f"Boolean(document.querySelector({json.dumps(fco_btn_sel)}))",
                "t5_gap10 FCO OUTBOUND_ONLY View in Search button visible",
                timeout_ms=10000,
            )
            browser.real_click(fco_btn_sel, after_ms=400)
            browser.wait_until(
                "window.__t5Gap10SearchLog.length >= 1",
                "t5_gap10 FCO search request finished",
                timeout_ms=10000,
            )
            browser.wait_until(
                f"Boolean(document.querySelector({json.dumps(card_selector_for('FCO', 'outbound'))}))",
                "t5_gap10 FCO OUTBOUND_ONLY card rendered",
                timeout_ms=10000,
            )
            log_1 = browser.eval("window.__t5Gap10SearchLog[0]")
            assert log_1["status"] == 200, log_1
            assert log_1["reqBody"].get("search_direction") == "OUTBOUND_ONLY", log_1
            assert str(log_1["reqBody"]["specific_departure_date"]) == target_iso, log_1
            assert str(log_1["reqBody"]["specific_return_date"]) == target_iso, log_1

            # 2. ANY_DIRECTION same-day unpaired inbound View in Search (ATH)
            open_hunter_view(browser)
            ath_btn_sel = f'.m6-match-view-search[data-alert-id="{ath_aid}"]'
            browser.wait_until(
                f"Boolean(document.querySelector({json.dumps(ath_btn_sel)}))",
                "t5_gap10 ATH ANY_DIRECTION View in Search button visible",
                timeout_ms=10000,
            )
            browser.real_click(ath_btn_sel, after_ms=400)
            browser.wait_until(
                "window.__t5Gap10SearchLog.length >= 2",
                "t5_gap10 ATH search request finished",
                timeout_ms=10000,
            )
            browser.wait_until(
                f"Boolean(document.querySelector({json.dumps(card_selector_for('ATH', 'inbound'))}))",
                "t5_gap10 ATH INBOUND_ONLY card rendered",
                timeout_ms=10000,
            )
            log_2 = browser.eval("window.__t5Gap10SearchLog[1]")
            assert log_2["status"] == 200, log_2
            assert log_2["reqBody"].get("search_direction") == "INBOUND_ONLY", log_2
            assert str(log_2["reqBody"]["specific_departure_date"]) == target_iso, log_2
            assert str(log_2["reqBody"]["specific_return_date"]) == target_iso, log_2
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_gap10")


# ===========================================================================
# Part 4 — Iteration 3 Regression Guards (`BUG-T5-10` .. `BUG-T5-11`) & Gap (`GAP-T5-11`)
# ===========================================================================


def test_t5_bug10_heart_button_on_partial_available_degraded_favorite_deletes_not_duplicates() -> None:
    """BUG-T5-10: Clicking heart (.btn-save-favorite) on PARTIAL_AVAILABLE degraded RT & Open-Jaw favorites sends DELETE (never POST)."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.bug10@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)

        # Seed FCO round-trip + MXP outbound so both a standard RT favorite and an Open-Jaw MXP->FCO favorite can be saved
        sync_init = env.sync_flights(
            [
                env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", flight_number="LY385", economy_seats="2+"),
                env.flight_row("FCO", CLEAN_RET, "INBOUND", flight_number="LY384", economy_seats="2+"),
                env.flight_row("MXP", CLEAN_DEP, "OUTBOUND", flight_number="LY387", economy_seats="2+"),
            ],
            destinations=["FCO", "MXP"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            client=user,
        )
        assert sync_init.status_code == 200, sync_init.text

        # Save Favorite 1: standard round-trip TLV <-> FCO
        fco_search = _search_specific(user, destinations=["FCO"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        fco_rt = find_proposals(fco_search, dest_iata="FCO", coverage="BOTH_DIRECTIONS")[0]
        r_save_rt = user.post(
            "/api/v1/favorites",
            json={"proposal_snapshot": fco_rt, "user_note": "rt fco", "source_proposal_id": fco_rt["id"]},
        )
        assert r_save_rt.status_code in (200, 201), r_save_rt.text
        rt_fav_id = (r_save_rt.json().get("favorite") or r_save_rt.json())["id"]

        # Save Favorite 2: Open-Jaw TLV->MXP, FCO->TLV
        oj_snapshot = {
            "id": "t5-bug10-oj-mxp-fco",
            "itinerary": {
                "origin_iata": "TLV",
                "destination_iata": "MXP",
                "return_origin_iata": "FCO",
                "destination_city_he": "מילאנו",
                "destination_city_en": "Milan",
                "departure_date": CLEAN_DEP,
                "return_date": CLEAN_RET,
                "trip_nights": 7,
                "primary_cabin": "ECONOMY",
                "bonus_direction_coverage": "BOTH_DIRECTIONS",
                "fulfillment_strategy": "FULL_BONUS_SAME_CABIN",
                "outbound_bonus_id": f"LY387_{CLEAN_DEP}",
                "inbound_bonus_id": f"LY384_{CLEAN_RET}",
                "outbound_bonus_seats": 2,
                "inbound_bonus_seats": 2,
                "min_points_per_bonus_ticket": 30000,
                "outbound_legs": [
                    {"flight_number": "LY387", "origin_iata": "TLV", "destination_iata": "MXP", "flight_date": CLEAN_DEP}
                ],
                "inbound_legs": [
                    {"flight_number": "LY384", "origin_iata": "FCO", "destination_iata": "TLV", "flight_date": CLEAN_RET}
                ],
            },
        }
        r_save_oj = user.post("/api/v1/favorites", json={"proposal_snapshot": oj_snapshot, "user_note": "oj mxp-fco"})
        assert r_save_oj.status_code in (200, 201), r_save_oj.text
        oj_fav_id = (r_save_oj.json().get("favorite") or r_save_oj.json())["id"]

        # Reconcile away ONLY outbound legs (FCO out & MXP out) while keeping FCO inbound -> BOTH degrade to PARTIAL_AVAILABLE
        reconcile = env.sync_flights(
            [env.flight_row("FCO", CLEAN_RET, "INBOUND", flight_number="LY384", economy_seats="2+")],
            destinations=["FCO", "MXP"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            reconcile_slices=[
                {"destinations": ["FCO", "MXP"], "start_date": CLEAN_DEP, "end_date": CLEAN_RET, "cabins": ["E", "A", "I"]}
            ],
            client=user,
        )
        assert reconcile.status_code == 200, reconcile.text

        initial_favs = get_favorites(user)
        assert len(initial_favs) == 2, initial_favs
        for f in initial_favs:
            assert f["live_availability_status"] == "PARTIAL_AVAILABLE", f
            assert f["live_proposal"]["is_one_way"] is True, f

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.bug10@gmail.com")

            browser.eval(
                """
                (() => {
                  window.__t5Bug10Log = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    const m = ((opts && opts.method) || 'GET').toUpperCase();
                    const res = await origFetch(url, opts);
                    if (u.includes('/api/v1/favorites')) {
                      window.__t5Bug10Log.push({ method: m, url: u, status: res.status });
                    }
                    return res;
                  };
                  return true;
                })()
                """
            )

            open_favorites_view(browser)
            browser.wait_until(
                "document.querySelectorAll('.m6-fav-card-wrap .btn-save-favorite').length === 2",
                "t5_bug10 both PARTIAL_AVAILABLE favorite cards rendered",
                timeout_ms=10000,
            )

            # Calling syncProposalFavoriteButtons via onProposalsRendered must keep both hearts saved
            sync_state = browser.eval(
                """
                (() => {
                  if (window.FVP_M6 && typeof window.FVP_M6.onProposalsRendered === 'function') {
                    window.FVP_M6.onProposalsRendered();
                  }
                  return Array.from(document.querySelectorAll('.m6-fav-card-wrap .btn-save-favorite')).map((b) => ({
                    isSaved: b.classList.contains('is-saved'),
                    ariaPressed: b.getAttribute('aria-pressed'),
                    icon: (b.querySelector('.btn-save-favorite-icon')?.innerText || '').trim(),
                    label: (b.querySelector('.btn-save-favorite-label')?.innerText || '').trim(),
                  }));
                })()
                """
            )
            assert len(sync_state) == 2 and all(
                s["isSaved"] and s["ariaPressed"] == "true" and s["icon"] == "♥" and s["label"] == "שמור"
                for s in sync_state
            ), f"BUG-T5-10 syncProposalFavoriteButtons flipped degraded favorite heart: {sync_state}"

            # 1. Click heart on degraded RT favorite (TLV <-> FCO -> INBOUND_ONLY) -> MUST DELETE, NOT POST
            browser.eval("(() => { window.__t5Bug10Log = []; const r = document.getElementById('m6-toast-root'); if (r) r.innerHTML = ''; return true; })()")
            rt_heart_sel = f'.m6-fav-card-wrap[data-fav-id="{rt_fav_id}"] .btn-save-favorite'
            browser.real_click(rt_heart_sel, after_ms=350)
            browser.wait_until(
                f"!document.querySelector('.m6-fav-card-wrap[data-fav-id=\"{rt_fav_id}\"]')",
                "t5_bug10 degraded RT favorite deleted from DOM",
                timeout_ms=10000,
            )
            browser.pump(200)

            rt_calls = browser.eval("window.__t5Bug10Log")
            rt_posts = [c for c in rt_calls if c["method"] == "POST"]
            rt_dels = [c for c in rt_calls if c["method"] == "DELETE"]
            assert rt_posts == [], f"BUG-T5-10 regression: clicking heart sent POST instead of DELETE: {rt_calls}"
            assert len(rt_dels) == 1 and rt_fav_id in rt_dels[0]["url"] and rt_dels[0]["status"] == 200, rt_calls
            rt_toasts = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast')).map((el) => ({text: (el.innerText || '').trim(), isError: el.classList.contains('is-error')}))"
            )
            assert len(rt_toasts) == 1 and not rt_toasts[0]["isError"], rt_toasts
            assert "הוסרה מהמועדפים" in rt_toasts[0]["text"] and "רומא" in rt_toasts[0]["text"], rt_toasts
            assert "נשמרה" not in rt_toasts[0]["text"], rt_toasts
            assert [f["id"] for f in get_favorites(user)] == [oj_fav_id]

            # 2. Click heart on degraded Open-Jaw favorite (MXP->FCO -> INBOUND_ONLY) -> MUST DELETE & toast surviving city Rome (not Milan)
            browser.eval("(() => { window.__t5Bug10Log = []; const r = document.getElementById('m6-toast-root'); if (r) r.innerHTML = ''; return true; })()")
            oj_heart_sel = f'.m6-fav-card-wrap[data-fav-id="{oj_fav_id}"] .btn-save-favorite'
            browser.real_click(oj_heart_sel, after_ms=350)
            browser.wait_until(
                "document.querySelectorAll('.m6-fav-card-wrap').length === 0",
                "t5_bug10 degraded Open-Jaw favorite deleted from DOM",
                timeout_ms=10000,
            )
            browser.pump(200)

            oj_calls = browser.eval("window.__t5Bug10Log")
            oj_posts = [c for c in oj_calls if c["method"] == "POST"]
            oj_dels = [c for c in oj_calls if c["method"] == "DELETE"]
            assert oj_posts == [], f"BUG-T5-10 regression on Open-Jaw: clicking heart sent POST: {oj_calls}"
            assert len(oj_dels) == 1 and oj_fav_id in oj_dels[0]["url"] and oj_dels[0]["status"] == 200, oj_calls
            oj_toasts = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast')).map((el) => ({text: (el.innerText || '').trim(), isError: el.classList.contains('is-error')}))"
            )
            assert len(oj_toasts) == 1 and not oj_toasts[0]["isError"], oj_toasts
            assert "הוסרה מהמועדפים" in oj_toasts[0]["text"] and "רומא" in oj_toasts[0]["text"], oj_toasts
            assert "מילאנו" not in oj_toasts[0]["text"], f"Degraded Open-Jaw remove toast leaked outbound city Milan: {oj_toasts}"
            assert get_favorites(user) == []
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_bug10")


def test_t5_bug11_rapid_double_click_guards_on_mark_seen_pause_email_toggle_and_fav_refresh() -> None:
    """BUG-T5-11: Rapid double-clicks on .m6-mark-seen-alert, .m6-toggle-alert-status, #m6-toggle-email-channel & #m6-btn-refresh-favorites send 1 request + 1 toast each (plus controls)."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.bug11@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats="2+", client=user)
        sync_fco_outbound_only(env, flight_date=CLEAN_DEP, flight_number="LY385", economy_seats="2+", client=user)

        # Save a favorite and create a triggered INBOUND_ONLY alert (with unseen match) so all 4 buttons are active
        s_res = _search_specific(user, destinations=["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        bkk_prop = find_proposals(s_res, dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        r_fav = user.post(
            "/api/v1/favorites",
            json={"proposal_snapshot": bkk_prop, "user_note": "bug11", "source_proposal_id": bkk_prop["id"]},
        )
        assert r_fav.status_code in (200, 201), r_fav.text

        r_al = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": SUKKOT_SEARCH_DEP,
                "window_end_date": SUKKOT_INBOUND_DATE,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert r_al.status_code == 201, r_al.text
        created_al = unwrap_alert(r_al.json())
        assert created_al["status"] == "TRIGGERED" and created_al.get("has_unseen_matches") is True, created_al

        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.bug11@gmail.com")

            # Instrument fetch with artificial 140ms latency on target endpoints to expose any double-click race
            browser.eval(
                """
                (() => {
                  window.__t5Bug11Log = [];
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async (url, opts) => {
                    const u = typeof url === 'string' ? url : (url && url.url) || '';
                    const m = ((opts && opts.method) || 'GET').toUpperCase();
                    const watched =
                      u.includes('/mark-seen') ||
                      (u.includes('/api/v1/alerts') && (m === 'PATCH' || m === 'POST')) ||
                      (u.includes('/api/v1/auth/notifications') && m === 'PUT') ||
                      (u.includes('/api/v1/favorites') && m === 'GET') ||
                      (u.includes('/api/v1/share/email') && m === 'POST');
                    if (watched) {
                      await new Promise((r) => setTimeout(r, 140));
                    }
                    const res = await origFetch(url, opts);
                    if (watched) {
                      window.__t5Bug11Log.push({ method: m, url: u, status: res.status });
                    }
                    return res;
                  };
                  return true;
                })()
                """
            )

            open_hunter_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('.m6-mark-seen-alert')) && Boolean(document.querySelector('.m6-toggle-alert-status')) && Boolean(document.querySelector('#m6-toggle-email-channel'))",
                "t5_bug11 all 3 hunter action buttons visible",
                timeout_ms=10000,
            )

            # 1. Rapid double-click .m6-mark-seen-alert -> exactly 1 POST /mark-seen + 1 toast
            browser.eval("(() => { window.__t5Bug11Log = []; const r = document.getElementById('m6-toast-root'); if (r) r.innerHTML = ''; return true; })()")
            seen_state = browser.eval(
                """
                (() => {
                  const btn = document.querySelector('.m6-mark-seen-alert');
                  btn.click();
                  const busy = { disabled: btn.disabled, ariaBusy: btn.getAttribute('aria-busy') };
                  btn.click();
                  return busy;
                })()
                """
            )
            assert seen_state == {"disabled": True, "ariaBusy": "true"}, seen_state
            browser.wait_until("!document.querySelector('.m6-mark-seen-alert')", "t5_bug11 mark-seen done", timeout_ms=8000)
            browser.pump(250)
            seen_calls = browser.eval("window.__t5Bug11Log.filter((x) => x.url.includes('/mark-seen'))")
            seen_toasts = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast')).map((el) => ({text: (el.innerText || '').trim(), isError: el.classList.contains('is-error')}))"
            )
            assert len(seen_calls) == 1 and seen_calls[0]["status"] == 200, f"BUG-T5-11 mark-seen race: {seen_calls}"
            assert len(seen_toasts) == 1 and not seen_toasts[0]["isError"], seen_toasts

            # 2. Rapid double-click .m6-toggle-alert-status -> exactly 1 PATCH /api/v1/alerts/{id} + 1 toast
            browser.eval("(() => { window.__t5Bug11Log = []; const r = document.getElementById('m6-toast-root'); if (r) r.innerHTML = ''; return true; })()")
            pause_state = browser.eval(
                """
                (() => {
                  const btn = document.querySelector('.m6-toggle-alert-status');
                  btn.click();
                  const busy = { disabled: btn.disabled, ariaBusy: btn.getAttribute('aria-busy') };
                  btn.click();
                  return busy;
                })()
                """
            )
            assert pause_state == {"disabled": True, "ariaBusy": "true"}, pause_state
            browser.wait_until(
                "Boolean(document.querySelector('.m6-hunt-card[data-alert-status=\"PAUSED\"]')) && !document.querySelector('.m6-toggle-alert-status')?.disabled",
                "t5_bug11 alert paused and toggle re-enabled",
                timeout_ms=8000,
            )
            browser.pump(250)
            pause_calls = browser.eval("window.__t5Bug11Log.filter((x) => x.method === 'PATCH' && x.url.includes('/api/v1/alerts/'))")
            pause_toasts = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast')).map((el) => ({text: (el.innerText || '').trim(), isError: el.classList.contains('is-error')}))"
            )
            assert len(pause_calls) == 1 and pause_calls[0]["status"] == 200, f"BUG-T5-11 toggle-alert-status race: {pause_calls}"
            assert len(pause_toasts) == 1 and not pause_toasts[0]["isError"], pause_toasts
            assert get_alerts(user)[0]["status"] == "PAUSED"

            # 3. Rapid double-click #m6-toggle-email-channel -> exactly 1 PUT /api/v1/auth/notifications + 1 toast
            browser.eval("(() => { window.__t5Bug11Log = []; const r = document.getElementById('m6-toast-root'); if (r) r.innerHTML = ''; return true; })()")
            email_state = browser.eval(
                """
                (() => {
                  const btn = document.querySelector('#m6-toggle-email-channel');
                  btn.click();
                  const busy = { disabled: btn.disabled, ariaBusy: btn.getAttribute('aria-busy') };
                  btn.click();
                  return busy;
                })()
                """
            )
            assert email_state == {"disabled": True, "ariaBusy": "true"}, email_state
            browser.wait_until(
                "Boolean(document.querySelector('#m6-toggle-email-channel')) && !document.querySelector('#m6-toggle-email-channel').disabled && document.querySelector('#m6-toggle-email-channel').innerText.includes('הפעלת מייל')",
                "t5_bug11 email toggle completed and re-enabled",
                timeout_ms=8000,
            )
            browser.pump(250)
            email_calls = browser.eval("window.__t5Bug11Log.filter((x) => x.method === 'PUT' && x.url.includes('/api/v1/auth/notifications'))")
            email_toasts = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast')).map((el) => ({text: (el.innerText || '').trim(), isError: el.classList.contains('is-error')}))"
            )
            assert len(email_calls) == 1 and email_calls[0]["status"] == 200, f"BUG-T5-11 toggle-email-channel race: {email_calls}"
            assert len(email_toasts) == 1 and not email_toasts[0]["isError"], email_toasts

            # Control A: #m6-hunt-submit-btn rapid double-click -> exactly 1 POST /api/v1/alerts (201)
            browser.real_click("#m6-btn-toggle-new-hunt", after_ms=200)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-hunt-form #m6-hunt-submit-btn'))",
                "t5_bug11 new hunt form open",
                timeout_ms=6000,
            )
            browser.eval(
                f"""
                (() => {{
                  const f = document.querySelector('#m6-hunt-form');
                  f.querySelector('[data-hunt-toggle-dest="ROM"]')?.click();
                  f.querySelector('[data-date-mode="SPECIFIC_DATES"]')?.click();
                  return true;
                }})()
                """
            )
            browser.pump(180)
            browser.eval(
                f"""
                (() => {{
                  const f = document.querySelector('#m6-hunt-form');
                  const s = f.querySelector('#m6-hunt-start');
                  const e = f.querySelector('#m6-hunt-end');
                  if (s) {{ s.value = {json.dumps(CLEAN_DEP)}; s.dispatchEvent(new Event('change', {{ bubbles: true }})); }}
                  if (e) {{ e.value = {json.dumps(CLEAN_RET)}; e.dispatchEvent(new Event('change', {{ bubbles: true }})); }}
                  f.querySelector('[data-hunt-dir="INBOUND_ONLY"]')?.click();
                  return true;
                }})()
                """
            )
            browser.pump(180)
            browser.eval("window.__t5Bug11Log = []; true;")
            browser.eval(
                """
                (() => {
                  const btn = document.querySelector('#m6-hunt-submit-btn');
                  btn.click();
                  btn.click();
                  return true;
                })()
                """
            )
            browser.wait_until("document.querySelectorAll('.m6-hunt-card').length >= 2", "t5_bug11 control hunt created", timeout_ms=8000)
            browser.pump(250)
            hunt_posts = browser.eval("window.__t5Bug11Log.filter((x) => x.method === 'POST' && x.url.endsWith('/api/v1/alerts'))")
            assert len(hunt_posts) == 1 and hunt_posts[0]["status"] == 201, f"Control #m6-hunt-submit-btn race: {hunt_posts}"

            # 4. Rapid double-click #m6-btn-refresh-favorites -> exactly 1 GET /api/v1/favorites + 1 toast
            open_favorites_view(browser)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-btn-refresh-favorites')) && !document.querySelector('#m6-btn-refresh-favorites').disabled && Boolean(document.querySelector('.m6-fav-card-wrap'))",
                "t5_bug11 favorites view ready",
                timeout_ms=10000,
            )
            browser.pump(250)
            browser.eval("(() => { window.__t5Bug11Log = []; const r = document.getElementById('m6-toast-root'); if (r) r.innerHTML = ''; return true; })()")
            refresh_state = browser.eval(
                """
                (() => {
                  const btn = document.querySelector('#m6-btn-refresh-favorites');
                  btn.click();
                  const cur = document.querySelector('#m6-btn-refresh-favorites');
                  const busy = {
                    origDisabled: btn.disabled,
                    origAriaBusy: btn.getAttribute('aria-busy'),
                    domDisabled: Boolean(cur && cur.disabled),
                    domAriaBusy: cur ? cur.getAttribute('aria-busy') : null,
                  };
                  btn.click();
                  if (cur && cur !== btn) cur.click();
                  return busy;
                })()
                """
            )
            assert refresh_state == {
                "origDisabled": True,
                "origAriaBusy": "true",
                "domDisabled": True,
                "domAriaBusy": "true",
            }, refresh_state
            browser.wait_until(
                "Boolean(document.querySelector('#m6-btn-refresh-favorites')) && !document.querySelector('#m6-btn-refresh-favorites').disabled",
                "t5_bug11 refresh favorites completed",
                timeout_ms=8000,
            )
            browser.pump(250)
            refresh_gets = browser.eval("window.__t5Bug11Log.filter((x) => x.method === 'GET' && x.url.includes('/api/v1/favorites'))")
            refresh_toasts = browser.eval(
                "Array.from(document.querySelectorAll('#m6-toast-root .m6-toast')).map((el) => ({text: (el.innerText || '').trim(), isError: el.classList.contains('is-error')}))"
            )
            assert len(refresh_gets) == 1 and refresh_gets[0]["status"] == 200, f"BUG-T5-11 refresh-favorites race: {refresh_gets}"
            assert len(refresh_toasts) == 1 and not refresh_toasts[0]["isError"], refresh_toasts

            # Control B: #btn-share-send-email rapid double-click -> exactly 1 POST /api/v1/share/email (200)
            open_share_modal_for_card(browser, ".m6-fav-card-wrap .proposal-card")
            browser.eval("window.__t5Bug11Log = []; true;")
            browser.eval(
                """
                (() => {
                  const btn = document.querySelector('#btn-share-send-email');
                  btn.click();
                  btn.click();
                  return true;
                })()
                """
            )
            browser.wait_until(
                "window.__t5Bug11Log.some((x) => x.url.includes('/api/v1/share/email'))",
                "t5_bug11 control share email sent",
                timeout_ms=8000,
            )
            browser.pump(250)
            share_posts = browser.eval("window.__t5Bug11Log.filter((x) => x.method === 'POST' && x.url.includes('/api/v1/share/email'))")
            assert len(share_posts) == 1 and share_posts[0]["status"] == 200, f"Control #btn-share-send-email race: {share_posts}"
            browser.real_key("Escape", after_ms=200)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_bug11")


def test_t5_ow_degraded_open_jaw_outbound_only_metro_mobile_drawer_and_date_passed_prefill() -> None:
    """GAP-T5-11: Degraded Open-Jaw OUTBOUND_ONLY (MXP->FCO), Metro Open-Jaw INBOUND_ONLY (CDG->LTN + PDF + alert), mobile 390px drawer & DATE_PASSED INBOUND_ONLY prefill."""
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="t5.gap11@gmail.com", notifications_enabled=True)
        clear_env_bonus_rows(env)

        # Seed MXP/FCO and CDG/LTN legs to save both Open-Jaw favorites cleanly
        sync_all = env.sync_flights(
            [
                env.flight_row("MXP", CLEAN_DEP, "OUTBOUND", flight_number="LY387", economy_seats="2+"),
                env.flight_row("FCO", CLEAN_RET, "INBOUND", flight_number="LY384", economy_seats="2+"),
                env.flight_row("CDG", CLEAN_DEP, "OUTBOUND", flight_number="LY323", economy_seats="2+"),
                env.flight_row("LTN", CLEAN_RET, "INBOUND", flight_number="LY312", economy_seats="2+"),
            ],
            destinations=["MXP", "FCO", "CDG", "LTN"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            client=user,
        )
        assert sync_all.status_code == 200, sync_all.text

        # Favorite 1: Open-Jaw TLV->MXP, FCO->TLV (will degrade to OUTBOUND_ONLY -> keeps Milan, alert targets ROM INBOUND_ONLY)
        oj_out_snap = {
            "id": "t5-gap11-oj-mxp-fco",
            "itinerary": {
                "origin_iata": "TLV",
                "destination_iata": "MXP",
                "return_origin_iata": "FCO",
                "destination_city_he": "מילאנו",
                "destination_city_en": "Milan",
                "departure_date": CLEAN_DEP,
                "return_date": CLEAN_RET,
                "trip_nights": 7,
                "primary_cabin": "ECONOMY",
                "bonus_direction_coverage": "BOTH_DIRECTIONS",
                "fulfillment_strategy": "FULL_BONUS_SAME_CABIN",
                "outbound_bonus_id": f"LY387_{CLEAN_DEP}",
                "inbound_bonus_id": f"LY384_{CLEAN_RET}",
                "outbound_bonus_seats": 2,
                "inbound_bonus_seats": 2,
                "min_points_per_bonus_ticket": 30000,
                "outbound_legs": [
                    {"flight_number": "LY387", "origin_iata": "TLV", "destination_iata": "MXP", "flight_date": CLEAN_DEP}
                ],
                "inbound_legs": [
                    {"flight_number": "LY384", "origin_iata": "FCO", "destination_iata": "TLV", "flight_date": CLEAN_RET}
                ],
            },
        }
        r1 = user.post("/api/v1/favorites", json={"proposal_snapshot": oj_out_snap, "user_note": "oj outbound"})
        assert r1.status_code in (200, 201), r1.text
        fav_oj_out_id = (r1.json().get("favorite") or r1.json())["id"]

        # Favorite 2: Metro Open-Jaw TLV->CDG, LTN->TLV (will degrade to INBOUND_ONLY -> displays London / 🎡, LTN PDF, alert targets PAR OUTBOUND_ONLY)
        oj_metro_snap = {
            "id": "t5-gap11-oj-cdg-ltn",
            "itinerary": {
                "origin_iata": "TLV",
                "destination_iata": "CDG",
                "return_origin_iata": "LTN",
                "destination_city_he": "פריז",
                "destination_city_en": "Paris",
                "departure_date": CLEAN_DEP,
                "return_date": CLEAN_RET,
                "trip_nights": 7,
                "primary_cabin": "ECONOMY",
                "bonus_direction_coverage": "BOTH_DIRECTIONS",
                "fulfillment_strategy": "FULL_BONUS_SAME_CABIN",
                "outbound_bonus_id": f"LY323_{CLEAN_DEP}",
                "inbound_bonus_id": f"LY312_{CLEAN_RET}",
                "outbound_bonus_seats": 2,
                "inbound_bonus_seats": 2,
                "min_points_per_bonus_ticket": 30000,
                "outbound_legs": [
                    {"flight_number": "LY323", "origin_iata": "TLV", "destination_iata": "CDG", "flight_date": CLEAN_DEP}
                ],
                "inbound_legs": [
                    {"flight_number": "LY312", "origin_iata": "LTN", "destination_iata": "TLV", "flight_date": CLEAN_RET}
                ],
            },
        }
        r2 = user.post("/api/v1/favorites", json={"proposal_snapshot": oj_metro_snap, "user_note": "oj metro"})
        assert r2.status_code in (200, 201), r2.text
        fav_oj_metro_id = (r2.json().get("favorite") or r2.json())["id"]

        # Favorite 3: Past-date INBOUND_ONLY BKK (DATE_PASSED -> .m6-fav-to-hunter-btn opens HOLIDAY_DIRECT_INTENT with no past date)
        past_bkk_snap = {
            "id": "t5-gap11-past-bkk-in",
            "is_one_way": True,
            "one_way_direction": "INBOUND",
            "flight_date": PAST_ONE_WAY_DATE,
            "itinerary": {
                "origin_iata": "TLV",
                "destination_iata": "BKK",
                "return_origin_iata": "BKK",
                "destination_city_he": "בנגקוק",
                "destination_city_en": "Bangkok",
                "departure_date": None,
                "return_date": PAST_ONE_WAY_DATE,
                "trip_nights": None,
                "is_one_way": True,
                "one_way_direction": "INBOUND",
                "flight_date": PAST_ONE_WAY_DATE,
                "primary_cabin": "ECONOMY",
                "bonus_direction_coverage": "INBOUND_ONLY",
                "fulfillment_strategy": "ONE_WAY_BONUS_ONE_WAY_CASH",
                "inbound_bonus_id": f"LY084_{PAST_ONE_WAY_DATE}",
                "inbound_bonus_seats": 2,
                "min_points_per_bonus_ticket": 45000,
                "min_points_one_way": 45000,
                "min_points_basis": "ONE_WAY",
                "outbound_legs": [],
                "inbound_legs": [
                    {"flight_number": "LY084", "origin_iata": "BKK", "destination_iata": "TLV", "flight_date": PAST_ONE_WAY_DATE}
                ],
            },
        }
        r3 = user.post("/api/v1/favorites", json={"proposal_snapshot": past_bkk_snap, "user_note": "past bkk"})
        assert r3.status_code in (200, 201), r3.text
        fav_past_id = (r3.json().get("favorite") or r3.json())["id"]

        # Reconcile away FCO inbound & CDG outbound while preserving MXP outbound & LTN inbound
        rec = env.sync_flights(
            [
                env.flight_row("MXP", CLEAN_DEP, "OUTBOUND", flight_number="LY387", economy_seats="2+"),
                env.flight_row("LTN", CLEAN_RET, "INBOUND", flight_number="LY312", economy_seats="2+"),
            ],
            destinations=["MXP", "FCO", "CDG", "LTN"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            reconcile_slices=[
                {"destinations": ["FCO", "CDG"], "start_date": CLEAN_DEP, "end_date": CLEAN_RET, "cabins": ["E", "A", "I"]}
            ],
            client=user,
        )
        assert rec.status_code == 200, rec.text

        favs_by_id = {f["id"]: f for f in get_favorites(user)}
        assert favs_by_id[fav_oj_out_id]["live_availability_status"] == "PARTIAL_AVAILABLE"
        assert favs_by_id[fav_oj_out_id]["live_proposal"]["itinerary"]["bonus_direction_coverage"] == "OUTBOUND_ONLY"
        assert favs_by_id[fav_oj_metro_id]["live_availability_status"] == "PARTIAL_AVAILABLE"
        assert favs_by_id[fav_oj_metro_id]["live_proposal"]["itinerary"]["bonus_direction_coverage"] == "INBOUND_ONLY"
        assert favs_by_id[fav_past_id]["live_availability_status"] == "DATE_PASSED"

        base_url, _ = env.start_live_server()

        # --- Desktop 1440x900: Parts A (OUTBOUND_ONLY Open-Jaw), B (Metro CDG->LTN + PDF + alerts), D (DATE_PASSED prefill) ---
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="t5.gap11@gmail.com")
            install_share_pdf_and_whatsapp_spies(browser)

            open_favorites_view(browser)
            browser.wait_until(
                f"Boolean(document.querySelector('.m6-fav-card-wrap[data-fav-id=\"{fav_oj_out_id}\"] .proposal-card')) && "
                f"Boolean(document.querySelector('.m6-fav-card-wrap[data-fav-id=\"{fav_oj_metro_id}\"] .proposal-card')) && "
                f"Boolean(document.querySelector('.m6-fav-unavail-card[data-fav-unavail-id=\"{fav_past_id}\"]'))",
                "t5_gap11 all 3 favorites rendered",
                timeout_ms=10000,
            )

            # Part A: Open-Jaw OUTBOUND_ONLY (MXP->FCO) keeps Milan across card, booking, share & targets ROM INBOUND_ONLY alert
            out_card_sel = f'.m6-fav-card-wrap[data-fav-id="{fav_oj_out_id}"] .proposal-card'
            out_dom = browser.eval(
                f"""
                (() => {{
                  const card = document.querySelector({json.dumps(out_card_sel)});
                  return {{
                    title: (card.querySelector('.proposal-dest-title')?.innerText || '').trim(),
                    cities: Array.from(card.querySelectorAll('.route-city, .route-empty-city')).map((el) => (el.innerText || '').trim()),
                    oneWayDir: card.getAttribute('data-oneway-direction'),
                    fullText: (card.innerText || '').trim(),
                  }};
                }})()
                """
            )
            assert out_dom["oneWayDir"] == "OUTBOUND", out_dom
            assert "מילאנו" in out_dom["title"] and "רומא" not in out_dom["title"], out_dom
            assert any("מילאנו" in c for c in out_dom["cities"]) and "LY387" in out_dom["fullText"], out_dom
            assert "טיסה רגילה" not in out_dom["fullText"], out_dom

            open_booking_modal(browser, card_selector=out_card_sel)
            out_book_txt = browser.eval("document.querySelector('#booking-handoff-modal')?.innerText || ''")
            assert "מילאנו" in out_book_txt and "TLV → MXP" in out_book_txt and "LY387" in out_book_txt, out_book_txt
            assert "רומא" not in out_book_txt and "טיסה רגילה" not in out_book_txt, out_book_txt
            browser.real_key("Escape", after_ms=200)

            open_share_modal_for_card(browser, out_card_sel)
            out_share_txt = browser.eval("document.querySelector('#share-plan-modal')?.innerText || ''")
            assert "מילאנו" in out_share_txt and "TLV → MXP" in out_share_txt and "רומא" not in out_share_txt, out_share_txt
            browser.real_key("Escape", after_ms=200)

            open_edit_alert_modal_from_trigger_selector(
                browser,
                f"{out_card_sel} .route-alert-trigger",
                what="t5_gap11 out OJ alert trigger",
            )
            out_modal_txt = browser.eval("document.querySelector('#m6-oneway-alert-modal')?.innerText || ''")
            assert "רומא" in out_modal_txt, f"Expected missing inbound leg alert modal for Rome (ROM): {out_modal_txt!r}"
            submit_compact_alert_modal(browser, wait_close=True)

            # Part B: Metro Open-Jaw INBOUND_ONLY (CDG->LTN) shows London / 🎡, LTN PDF filename, and targets PAR OUTBOUND_ONLY alert
            metro_card_sel = f'.m6-fav-card-wrap[data-fav-id="{fav_oj_metro_id}"] .proposal-card'
            metro_dom = browser.eval(
                f"""
                (() => {{
                  const card = document.querySelector({json.dumps(metro_card_sel)});
                  return {{
                    title: (card.querySelector('.proposal-dest-title')?.innerText || '').trim(),
                    icon: (card.querySelector('.proposal-dest-icon')?.innerText || '').trim(),
                    cities: Array.from(card.querySelectorAll('.route-city, .route-empty-city')).map((el) => (el.innerText || '').trim()),
                    oneWayDir: card.getAttribute('data-oneway-direction'),
                    fullText: (card.innerText || '').trim(),
                  }};
                }})()
                """
            )
            assert metro_dom["oneWayDir"] == "INBOUND", metro_dom
            assert "לונדון" in metro_dom["title"] and "פריז" not in metro_dom["title"], metro_dom
            assert metro_dom["icon"] == "🎡", metro_dom
            assert any("לונדון" in c for c in metro_dom["cities"]) and "LY312" in metro_dom["fullText"], metro_dom
            assert "פריז" not in metro_dom["fullText"], metro_dom

            open_booking_modal(browser, card_selector=metro_card_sel)
            metro_book_txt = browser.eval("document.querySelector('#booking-handoff-modal')?.innerText || ''")
            assert "לונדון" in metro_book_txt and "LTN → TLV" in metro_book_txt and "LY312" in metro_book_txt, metro_book_txt
            assert "פריז" not in metro_book_txt, metro_book_txt
            browser.real_key("Escape", after_ms=200)

            open_share_modal_for_card(browser, metro_card_sel)
            metro_share_txt = browser.eval("document.querySelector('#share-plan-modal')?.innerText || ''")
            assert "לונדון" in metro_share_txt and "LTN → TLV" in metro_share_txt and "פריז" not in metro_share_txt, metro_share_txt
            pdf_res = assert_share_modal_pdf_download_works(browser, context="t5_gap11_metro_pdf")
            dl_names = [str(d.get("download") or "") for d in (pdf_res.get("downloads") or [])]
            assert any("LTN" in name and name.lower().endswith(".pdf") for name in dl_names), (
                f"Expected LTN PDF filename for degraded CDG->LTN inbound card, got {dl_names}"
            )
            assert all("CDG" not in name for name in dl_names), f"PDF filename leaked CDG: {dl_names}"
            browser.real_key("Escape", after_ms=200)

            open_edit_alert_modal_from_trigger_selector(
                browser,
                f"{metro_card_sel} .route-alert-trigger",
                what="t5_gap11 metro OJ alert trigger",
            )
            metro_modal_txt = browser.eval("document.querySelector('#m6-oneway-alert-modal')?.innerText || ''")
            assert "פריז" in metro_modal_txt, f"Expected missing outbound leg alert modal for Paris (PAR): {metro_modal_txt!r}"
            submit_compact_alert_modal(browser, wait_close=True)

            saved_alerts = get_alerts(user)
            assert len(saved_alerts) == 2, saved_alerts
            rom_al = [a for a in saved_alerts if a["destination_iatas"] == ["ROM"] and a["match_direction"] == "INBOUND_ONLY"]
            par_al = [a for a in saved_alerts if a["destination_iatas"] == ["PAR"] and a["match_direction"] == "OUTBOUND_ONLY"]
            assert len(rom_al) == 1 and len(par_al) == 1, saved_alerts

            # Part D: DATE_PASSED INBOUND_ONLY favorite -> .m6-fav-to-hunter-btn opens HOLIDAY_DIRECT_INTENT for BKK with no past date
            open_favorites_view(browser)
            past_card_sel = f'.m6-fav-unavail-card[data-fav-unavail-id="{fav_past_id}"]'
            browser.wait_until(f"Boolean(document.querySelector({json.dumps(past_card_sel)}))", "t5_gap11 DATE_PASSED card visible", timeout_ms=8000)
            past_txt = browser.eval(f"document.querySelector({json.dumps(past_card_sel)})?.innerText || ''")
            assert "BKK → TLV" in past_txt and PAST_ONE_WAY_DATE in past_txt and "אורך חופשה גמיש" in past_txt, past_txt

            browser.real_click(f"{past_card_sel} .m6-fav-to-hunter-btn", after_ms=350)
            browser.wait_until(
                "Boolean(document.querySelector('#m6-hunt-form #m6-hunt-holiday'))",
                "t5_gap11 hunter form opened in HOLIDAY_DIRECT_INTENT from DATE_PASSED favorite",
                timeout_ms=8000,
            )
            hunter_prefill = browser.eval(
                """
                (() => {
                  const f = document.querySelector('#m6-hunt-form');
                  return {
                    hasHolidaySelect: Boolean(f.querySelector('#m6-hunt-holiday')),
                    hasSpecificStart: Boolean(f.querySelector('#m6-hunt-start')),
                    selectedDests: Array.from(f.querySelectorAll('[data-hunt-remove-dest]')).map((el) => el.getAttribute('data-hunt-remove-dest')),
                    formText: (f.innerText || '').trim(),
                  };
                })()
                """
            )
            assert hunter_prefill["hasHolidaySelect"] is True and hunter_prefill["hasSpecificStart"] is False, hunter_prefill
            assert hunter_prefill["selectedDests"] == ["BKK"], hunter_prefill
            assert PAST_ONE_WAY_DATE not in hunter_prefill["formText"], hunter_prefill
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t5_gap11_desktop")

        # --- Part C: Mobile 390x844 details drawer on degraded Metro Open-Jaw (CDG->LTN INBOUND_ONLY) ---
        with OneWayCDPSession(width=390, height=844) as mobile_browser:
            mobile_browser.reset_for_test(base_url, width=390, height=844, mobile=True, dpr=2)
            mobile_browser.inject_session_cookie(base_url, user)
            mobile_browser.reload()
            wait_spa_boot(mobile_browser, expected_email="t5.gap11@gmail.com")

            open_favorites_view(mobile_browser)
            metro_card_sel = f'.m6-fav-card-wrap[data-fav-id="{fav_oj_metro_id}"] .proposal-card'
            toggle_sel = f"{metro_card_sel} .bf-details-toggle[data-details-toggle='true']"
            mobile_browser.wait_until(
                f"window.__fvpTest.vis({json.dumps(toggle_sel)})",
                "t5_gap11 mobile 390px details toggle visible",
                timeout_ms=10000,
            )
            mobile_browser.real_click(toggle_sel, after_ms=250)
            drawer_state = mobile_browser.eval(
                f"""
                (() => {{
                  const card = document.querySelector({json.dumps(metro_card_sel)});
                  const drawer = document.querySelector({json.dumps(f'{metro_card_sel} .bf-details-drawer')});
                  return {{
                    exists: Boolean(drawer),
                    hidden: drawer ? drawer.hidden : true,
                    cardTitle: (card?.querySelector('.proposal-dest-title')?.innerText || '').trim(),
                    text: drawer ? (drawer.innerText || '').trim() : '',
                    overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
                  }};
                }})()
                """
            )
            assert drawer_state["exists"] and drawer_state["hidden"] is False, drawer_state
            assert drawer_state["overflow"] is False, f"Mobile 390px overflow after opening details drawer: {drawer_state}"
            assert "לונדון" in drawer_state["cardTitle"] and "פריז" not in drawer_state["cardTitle"], drawer_state
            assert "LY312" in drawer_state["text"] and "אין טיסת בונוס בכיוון זה" in drawer_state["text"], drawer_state
            assert "פריז" not in drawer_state["text"] and "טיסה רגילה" not in drawer_state["text"], drawer_state
            assert not has_zero_of_100(drawer_state["text"]), drawer_state
            settle_and_assert_clean_ow(mobile_browser, expected_dir="rtl", expected_lang="he", context="t5_gap11_mobile")


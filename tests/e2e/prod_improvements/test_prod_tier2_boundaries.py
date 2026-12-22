"""Tier 2 E2E Tests: Boundary Values, Edge Cases & Negative Checks (F1–F6).

33 pure pytest opaque-box tests (>= 5 per feature area F1–F6, 0 unittest.TestCase
classes) verifying exact threshold boundaries, clipping invariants, negative/error
handling, fallback paths, and zero admin leakage.
"""

from __future__ import annotations

import json
import urllib.parse

from tests.e2e.prod_improvements.helpers import (
    CLEAN_DEP,
    CLEAN_RET,
    DEC_DEP,
    DEC_RET,
    JAN_DEP,
    JAN_RET,
    ChromeCDPSession,
    EnvGuard,
    M7TestEnv,
    assert_booking_modal_geometry,
    assert_calendar_geometry,
    assert_desktop_left_aligned,
    assert_freshness_contract,
    assert_no_admin_leakage,
    assert_no_usd_fields_in_alt_strategy,
    cdp_enable_touch,
    cdp_move_mouse,
    cdp_settle_and_assert_clean,
    click_card_more_item,
    find_proposal_by_dest,
    has_zero_of_100,
    http_get_text,
    open_booking_modal,
    open_favorites_view,
    open_hunter_view,
    open_search_filters_drawer,
    proposal_dedup_key,
    proposal_requires_verify,
    proposal_strategy,
    run_specific_search_in_browser,
    seed_uncatalogued_roundtrip,
    set_bonus_inventory_timestamps,
    sync_dest_roundtrip,
    toggle_calendar_via_ui,
    toggle_locale_via_ui,
    wait_spa_boot,
)


# ===========================================================================
# F1: Deduplication & `alternative_strategies` Boundaries (6 API tests)
# ===========================================================================
def test_t2_f1_single_seat_without_hybrid_falls_back_to_cash_and_points() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ=1,
                in_econ=1,
                out_prem=0,
                in_prem=0,
                out_biz=0,
                in_biz=0,
                client=guest,
            ).status_code
            == 200
        )

        resp = env.search_explicit(
            guest,
            ["FCO"],
            CLEAN_DEP,
            CLEAN_RET,
            extra={
                "adults_count": 2,
                "children": [],
                "allow_hybrid_bonus_cash": False,
            },
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        assert len(proposals) == 1, f"Expected single CASH_AND_POINTS card, got {len(proposals)}"
        assert proposal_strategy(proposals[0]) == "CASH_AND_POINTS"
        assert proposals[0].get("alternative_strategies") == []


def test_t2_f1_alternative_strategies_capped_at_two_with_multi_club_split_hybrid() -> None:
    with M7TestEnv() as env:
        # Save multi-club wallets via PUT /api/v1/profile and DO NOT pass matmid_points_balance in search body
        user, _ = env.make_user_client(
            "multiclub.cap@gmail.com",
            profile={
                "adults_count": 2,
                "matmid_points_balance": 200000,
                "has_flycard": True,
                "children": [{"child_age_years": 9}, {"child_age_years": 7}],
                "passenger_loyalty_wallets": [
                    {
                        "passenger_id": "ADULT_1",
                        "passenger_name": "Parent 1",
                        "program_code": "ELAL_MATMID",
                        "available_points": 120000,
                        "can_pool_with_family": False,
                    },
                    {
                        "passenger_id": "ADULT_2",
                        "passenger_name": "Parent 2",
                        "program_code": "AMEX_MR_ISRAEL",
                        "available_points": 120000,
                        "can_pool_with_family": False,
                    },
                ],
            },
        )
        env.clear_all_bonus_rows()
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ="2+",
                in_econ="2+",
                out_prem="2+",
                in_prem="2+",
                client=user,
            ).status_code
            == 200
        )

        resp = env.search_explicit(
            user,
            ["FCO"],
            CLEAN_DEP,
            CLEAN_RET,
            extra={
                "preferred_cabins": ["ECONOMY", "PREMIUM"],
                "allow_hybrid_bonus_cash": True,
            },
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        keys = [proposal_dedup_key(p) for p in proposals]
        assert len(keys) == len(set(keys)), f"Duplicate keys in multi-club search: {keys}"
        assert len(proposals) == 1, f"Expected 1 deduplicated card, got {len(proposals)}"

        winner = proposals[0]
        alts = winner.get("alternative_strategies")
        assert isinstance(alts, list), f"alternative_strategies must be a list: {winner}"
        assert 1 <= len(alts) <= 2, f"alternative_strategies must be capped at <= 2 items, got {len(alts)}: {alts}"
        alt_names = [a.get("fulfillment_strategy") for a in alts]
        assert len(alt_names) == len(set(alt_names)), f"Duplicate strategies inside alternative_strategies: {alt_names}"
        assert "CASH_AND_POINTS" not in alt_names
        assert proposal_strategy(winner) not in alt_names


def test_t2_f1_alternative_strategies_never_expose_usd_cash_or_price_fields() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        for dest in ("FCO", "ATH"):
            assert (
                env.sync_roundtrip(
                    dest,
                    CLEAN_DEP,
                    CLEAN_RET,
                    out_econ="2+",
                    in_econ="2+",
                    out_prem="2+",
                    in_prem="2+",
                    client=guest,
                ).status_code
                == 200
            )

        resp = env.search_explicit(
            guest,
            ["FCO", "ATH"],
            CLEAN_DEP,
            CLEAN_RET,
            extra={
                "adults_count": 2,
                "children": [{"child_age_years": 8}, {"child_age_years": 6}],
                "preferred_cabins": ["ECONOMY", "PREMIUM"],
                "allow_hybrid_bonus_cash": True,
                "matmid_points_balance": 200000,
            },
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        total_alts = 0
        for p in proposals:
            for alt in p.get("alternative_strategies") or []:
                total_alts += 1
                assert_no_usd_fields_in_alt_strategy(alt, f"t2_f1_usd_{p['itinerary']['destination_iata']}")
        assert total_alts >= 2, f"Expected at least 2 alternative_strategies across FCO+ATH to audit, got {total_alts}"


def test_t2_f1_open_jaw_three_nights_fco_mxp_blocked_while_lon_allowed() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        short_dep = "2027-05-03"
        short_ret = "2027-05-06"  # 3 nights (< 6 night threshold for FCO/MXP, allowed for LON LHR/LTN)
        for dest in ("FCO", "MXP", "LHR", "LTN"):
            assert env.sync_roundtrip(dest, short_dep, short_ret, out_econ="2+", in_econ="2+", client=guest).status_code == 200

        r_it = env.search_explicit(guest, ["FCO", "MXP"], short_dep, short_ret, include_open_jaw=True)
        assert r_it.status_code == 200, r_it.text
        it_pairs = {(proposal_dedup_key(p)[0], proposal_dedup_key(p)[1]) for p in r_it.json().get("proposals", [])}
        assert ("FCO", "MXP") not in it_pairs and ("MXP", "FCO") not in it_pairs, (
            f"3-night FCO/MXP Open-Jaw should be blocked (<6 nights), got {it_pairs}"
        )

        r_lon = env.search_explicit(guest, ["LON"], short_dep, short_ret, include_open_jaw=True)
        assert r_lon.status_code == 200, r_lon.text
        lon_props = r_lon.json().get("proposals", [])
        lon_keys = [proposal_dedup_key(p) for p in lon_props]
        assert len(lon_keys) == len(set(lon_keys)), f"Duplicate keys in LON Open-Jaw: {lon_keys}"
        lon_pairs = {(k[0], k[1]) for k in lon_keys}
        assert {("LHR", "LHR"), ("LTN", "LTN"), ("LHR", "LTN"), ("LTN", "LHR")}.issubset(lon_pairs), (
            f"3-night LON (LHR/LTN) Open-Jaw must preserve all 4 route pairs, got {lon_pairs}"
        )


def test_t2_f1_single_adult_one_seat_verified_full_bonus_filters_cash_and_points() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ=1, in_econ=1, client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["FCO"],
            CLEAN_DEP,
            CLEAN_RET,
            extra={"adults_count": 1, "children": []},
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        assert len(proposals) == 1, f"Expected 1 deduplicated card for solo adult, got {len(proposals)}"
        winner = proposals[0]
        assert proposal_strategy(winner) == "FULL_BONUS_SAME_CABIN"
        assert proposal_requires_verify(winner) is False
        assert winner.get("alternative_strategies") == []


def test_t2_f1_flex_days_one_preserves_distinct_six_tuple_date_windows() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        flights = [
            env.flight_row("FCO", "2027-05-03", "OUTBOUND", economy_seats="2+"),
            env.flight_row("FCO", "2027-05-10", "INBOUND", economy_seats="2+"),
            env.flight_row("FCO", "2027-05-04", "OUTBOUND", economy_seats="2+"),
            env.flight_row("FCO", "2027-05-11", "INBOUND", economy_seats="2+"),
        ]
        assert (
            env.sync_flights(
                flights,
                destinations=["FCO"],
                start_date="2027-05-01",
                end_date="2027-05-15",
                client=guest,
            ).status_code
            == 200
        )

        resp = env.search_explicit(guest, ["FCO"], "2027-05-03", "2027-05-10", flex_days=1)
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        keys = [proposal_dedup_key(p) for p in proposals]
        assert len(keys) == len(set(keys)), f"Duplicate 6-tuple keys in flex_days=1: {keys}"
        date_pairs = {(k[2], k[3]) for k in keys}
        assert ("2027-05-03", "2027-05-10") in date_pairs and ("2027-05-04", "2027-05-11") in date_pairs, (
            f"Expected distinct flex date windows preserved, got {date_pairs}"
        )


# ===========================================================================
# F2: Freshness Threshold Boundaries & 27-Key Admin Isolation (6 API tests)
# ===========================================================================
def test_t2_f2_freshness_boundary_35_9_hours_is_fresh() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=35.9, expires_in_hours=168.0)

        data = env.search_explicit(guest, ["FCO"], CLEAN_DEP, CLEAN_RET).json()
        assert_freshness_contract(data, expect_stale=False, context="boundary 35.9h")


def test_t2_f2_freshness_boundary_36_1_hours_is_stale() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=36.1, expires_in_hours=168.0)

        data = env.search_explicit(guest, ["FCO"], CLEAN_DEP, CLEAN_RET).json()
        assert_freshness_contract(data, expect_stale=True, context="boundary 36.1h")


def test_t2_f2_freshness_48_hours_is_stale_across_all_five_endpoints() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("stale48.user@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201
        set_bonus_inventory_timestamps(env.db_path, age_hours=48.0, expires_in_hours=168.0)

        endpoints = [
            ("search", env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()),
            ("session", user.get("/api/v1/auth/session").json()),
            (
                "availability",
                user.get(
                    "/api/v1/elal-bonus/availability",
                    params={"destination": "FCO", "start_date": CLEAN_DEP, "end_date": CLEAN_RET},
                ).json(),
            ),
            ("health", user.get("/api/v1/health").json()),
            ("favorites", user.get("/api/v1/favorites").json()),
        ]
        for ep_name, payload in endpoints:
            assert_freshness_contract(payload, expect_stale=True, context=f"48h {ep_name}")
            assert_no_admin_leakage(payload, f"48h {ep_name}")


def test_t2_f2_empty_db_reports_stale_true_and_null_last_synced_at() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()

        # In production live-inventory mode (no synthetic mock auto-seeding), an empty DB
        # must report `is_inventory_stale=True` and `inventory_last_synced_at=None` everywhere.
        with EnvGuard({"ELAL_LIVE_FETCH_ENABLED": "1"}):
            for name, payload in (
                ("session", guest.get("/api/v1/auth/session").json()),
                ("health", guest.get("/api/v1/health").json()),
                (
                    "availability",
                    guest.get(
                        "/api/v1/elal-bonus/availability",
                        params={"destination": "FCO", "start_date": CLEAN_DEP, "end_date": CLEAN_RET},
                    ).json(),
                ),
                ("search", env.search_explicit(guest, ["FCO"], CLEAN_DEP, CLEAN_RET).json()),
            ):
                assert_freshness_contract(
                    payload,
                    expect_stale=True,
                    expect_synced_at_non_empty=False,
                    context=f"empty DB {name}",
                )


def test_t2_f2_expired_rows_with_recent_fetched_at_report_stale_true() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        # Recent fetched_at (1h ago) BUT expired (expires_at = 1h in the past) => no active rows => stale=True
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.0, expires_in_hours=-1.0)

        data = guest.get("/api/v1/health").json()
        assert data.get("is_inventory_stale") is True, f"Expired rows must report is_inventory_stale=True: {data}"
        assert "inventory_last_synced_at" in data


def test_t2_f2_env_threshold_override_48h_and_27_key_admin_isolation() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        user, _ = env.make_user_client("env48.user@gmail.com")
        admin, _ = env.make_admin_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200

        with EnvGuard({"INVENTORY_STALE_THRESHOLD_HOURS": "48"}):
            set_bonus_inventory_timestamps(env.db_path, age_hours=40.0, expires_in_hours=168.0)
            fresh_40 = env.search_explicit(guest, ["FCO"], CLEAN_DEP, CLEAN_RET).json()
            assert_freshness_contract(fresh_40, expect_stale=False, context="env 48h threshold at 40h")

            set_bonus_inventory_timestamps(env.db_path, age_hours=48.5, expires_in_hours=168.0)
            stale_485 = env.search_explicit(guest, ["FCO"], CLEAN_DEP, CLEAN_RET).json()
            assert_freshness_contract(stale_485, expect_stale=True, context="env 48h threshold at 48.5h")

            # Recursive 27-key check across all 5 endpoints for guest and regular user
            for label, payload in (
                ("guest search", stale_485),
                ("guest session", guest.get("/api/v1/auth/session").json()),
                ("user session", user.get("/api/v1/auth/session").json()),
                (
                    "guest availability",
                    guest.get(
                        "/api/v1/elal-bonus/availability",
                        params={"destination": "FCO", "start_date": CLEAN_DEP, "end_date": CLEAN_RET},
                    ).json(),
                ),
                ("guest health", guest.get("/api/v1/health").json()),
                ("user favorites", user.get("/api/v1/favorites").json()),
            ):
                assert_no_admin_leakage(payload, label)

            # Admin still sees full admin_bonus_sync
            admin_sess = admin.get("/api/v1/auth/session").json()
            assert isinstance(admin_sess.get("admin_bonus_sync"), dict), admin_sess
            assert admin_sess.get("is_inventory_stale") is True


# ===========================================================================
# F3: Booking CTA & Modal Boundaries & Fallbacks (5 browser tests)
# ===========================================================================
def test_t2_f3_booking_modal_360x800_zero_clipping_in_he_and_en() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=360, height=800) as browser:
            browser.set_viewport(360, 800, mobile=True, dpr=2)
            cdp_enable_touch(browser, True)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            # Hebrew RTL at 360x800
            open_booking_modal(browser)
            assert_booking_modal_geometry(browser, vw=360, vh=800, is_mobile=True, context="360x800 he")
            browser.real_click("#btn-close-booking-handoff", after_ms=250)

            # Switch to English LTR at 360x800
            toggle_locale_via_ui(browser, after_ms=300)
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="360x800 en pre-modal")
            open_booking_modal(browser)
            assert_booking_modal_geometry(browser, vw=360, vh=800, is_mobile=True, context="360x800 en")
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="360x800 en modal")


def test_t2_f3_booking_modal_omits_elal_home_link_and_zero_blocked_params() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            open_booking_modal(browser)

            assert browser.eval("document.querySelector('#booking-handoff-modal a#btn-handoff-elal-home')") is None
            assert browser.eval("document.querySelector('#booking-handoff-modal #btn-handoff-copy-flights')") is None
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f3_elal_omitted")


def test_t2_f3_zero_old_elal_booking_label_or_parameterized_booking_elal_links_in_dom() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value=None)
            open_booking_modal(browser)

            audit = browser.eval(
                r"""
                (() => {
                  const fullText = document.body.innerText || '';
                  const badAnchors = Array.from(document.querySelectorAll('a[href]'))
                    .map((a) => a.getAttribute('href') || '')
                    .filter((h) => /booking\.elal\.com/i.test(h));
                  return {
                    hasOldLabel: fullText.includes('להזמנת טיסת אל על'),
                    badAnchors,
                  };
                })()
                """
            )
            assert audit["hasOldLabel"] is False, "Found old 'להזמנת טיסת אל על' label in rendered DOM"
            assert audit["badAnchors"] == [], f"Found blocked booking.elal.com links in DOM: {audit['badAnchors']}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f3_no_old_links")


def test_t2_f3_booking_modal_step1_google_flights_note_in_en_and_he() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            open_booking_modal(browser)
            he_step1 = browser.text("#booking-handoff-steps .handoff-step:first-child")
            assert "Google Flights" in he_step1
            assert "מבוגר 1" not in browser.text("#booking-handoff-modal")
            browser.real_click("#btn-close-booking-handoff", after_ms=200)

            toggle_locale_via_ui(browser, after_ms=250)
            open_booking_modal(browser)
            en_step1 = browser.text("#booking-handoff-steps .handoff-step:first-child")
            assert "Google Flights" in en_step1
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="t2_f3_step1_en")


def test_t2_f3_booking_modal_all_four_close_paths() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            # Path 1: Close button (#btn-close-booking-handoff)
            open_booking_modal(browser)
            browser.real_click("#btn-close-booking-handoff", after_ms=250)
            assert not browser.vis("#booking-handoff-modal"), "Close button failed to close modal"

            # Path 2: Backdrop click at (24, 24)
            open_booking_modal(browser)
            browser.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 24, "y": 24})
            browser.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": 24, "y": 24, "button": "left", "clickCount": 1})
            browser.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": 24, "y": 24, "button": "left", "clickCount": 1})
            browser.pump(250)
            assert not browser.vis("#booking-handoff-modal"), "Backdrop click failed to close modal"

            # Path 3: Escape key
            open_booking_modal(browser)
            browser.real_key("Escape", after_ms=250)
            assert not browser.vis("#booking-handoff-modal"), "Escape key failed to close modal"

            # Path 4: CTA link click with bubble-spy preventing external navigation
            open_booking_modal(browser)
            browser.eval(
                """
                (() => {
                  window.__fvpCtaSpy = (ev) => {
                    if (ev.target && ev.target.closest('a[data-handoff-cta]')) {
                      ev.preventDefault();
                    }
                  };
                  document.addEventListener('click', window.__fvpCtaSpy);
                  return true;
                })()
                """
            )
            browser.real_click("#booking-handoff-modal a[data-handoff-cta]", after_ms=250)
            browser.eval("document.removeEventListener('click', window.__fvpCtaSpy); true")
            assert not browser.vis("#booking-handoff-modal"), "CTA click failed to close modal"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f3_four_close_paths")


# ===========================================================================
# F4: CTOS & Climate Semantics Boundaries + Mobile Tooltip (6 tests)
# ===========================================================================
def test_t2_f4_ctos_clamped_to_0_100_under_heavy_weather_penalty() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert sync_dest_roundtrip(env, "DXB", JAN_DEP, JAN_RET, out_econ=1, in_econ=1, client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["DXB"],
            JAN_DEP,
            JAN_RET,
            extra={
                "adults_count": 2,
                "allow_hybrid_bonus_cash": False,
                "preferred_vacation_types": ["SNOW_AND_SKI"],
                "weather_filter_mode": "SOFT_PRIORITIZE",
            },
        )
        assert resp.status_code == 200, resp.text
        prop = find_proposal_by_dest(resp.json()["proposals"], "DXB")
        ctos = float(prop["combined_trip_optimization_score"])
        assert 0.0 <= ctos <= 100.0, f"CTOS out of [0, 100] bounds: {ctos}"
        bd = prop.get("ctos_breakdown") or {}
        assert bd.get("mode") == "STYLE_FILTERED", bd
        assert float(bd.get("weather_penalty", 0.0)) > 0.0, f"Expected positive sub-threshold penalty for DXB SKI: {bd}"
        assert 0.0 <= float(bd["total_score"]) <= 100.0


def test_t2_f4_zzz_under_snow_and_ski_no_climate_data_zero_penalty_no_fake_fco() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        seed_uncatalogued_roundtrip(env.db_path, dest="ZZZ", dep_date=JAN_DEP, ret_date=JAN_RET)

        resp = env.search_explicit(
            guest,
            ["ZZZ"],
            JAN_DEP,
            JAN_RET,
            extra={
                "preferred_vacation_types": ["SNOW_AND_SKI"],
                "weather_filter_mode": "SOFT_PRIORITIZE",
            },
        )
        assert resp.status_code == 200, resp.text
        prop = find_proposal_by_dest(resp.json()["proposals"], "ZZZ")
        assert prop.get("climate_data_available") is False
        assert prop.get("climate_display_status") == "MISSING_DATA"
        bd = prop.get("ctos_breakdown") or {}
        assert bd.get("mode") == "NO_CLIMATE_DATA", f"Uncatalogued ZZZ under filter must fall back to NO_CLIMATE_DATA: {bd}"
        assert float(bd.get("weather_penalty", -1.0)) == 0.0, f"MISSING_DATA must not incur fake weather_penalty: {bd}"
        assert float(bd.get("weather_weight", -1.0)) == 0.0, bd
        wm = prop.get("weather_metrics") or {}
        if isinstance(wm, dict) and wm:
            assert wm.get("destination_iata", "ZZZ") != "FCO", f"Fake FCO fallback detected: {wm}"


def test_t2_f4_zrh_in_may_under_snow_and_ski_is_off_season_style_mismatch() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("ZRH", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["ZRH"],
            CLEAN_DEP,
            CLEAN_RET,
            extra={
                "preferred_vacation_types": ["SNOW_AND_SKI"],
                "weather_filter_mode": "SOFT_PRIORITIZE",
            },
        )
        assert resp.status_code == 200, resp.text
        prop = find_proposal_by_dest(resp.json()["proposals"], "ZRH")
        assert prop.get("climate_display_status") == "STYLE_MISMATCH", prop
        lbl_he = str(prop.get("climate_status_label_he") or "")
        assert any(w in lbl_he for w in ("עונה", "סקי")), f"Expected off-season ski label in Hebrew, got {lbl_he!r}"
        assert not has_zero_of_100(lbl_he)


def test_t2_f4_vie_in_may_under_winter_festive_is_off_season_style_mismatch() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("VIE", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["VIE"],
            CLEAN_DEP,
            CLEAN_RET,
            extra={
                "preferred_vacation_types": ["WINTER_FESTIVE"],
                "weather_filter_mode": "SOFT_PRIORITIZE",
            },
        )
        assert resp.status_code == 200, resp.text
        prop = find_proposal_by_dest(resp.json()["proposals"], "VIE")
        assert prop.get("climate_display_status") == "STYLE_MISMATCH", prop
        lbl_he = str(prop.get("climate_status_label_he") or "")
        assert any(w in lbl_he for w in ("עונה", "שווק", "חורף")), f"Expected off-season festive label, got {lbl_he!r}"
        assert prop.get("climate_status_label_en")


def test_t2_f4_multi_style_snow_and_festive_on_dxb_december_labels_vs_none_contract() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert sync_dest_roundtrip(env, "DXB", DEC_DEP, DEC_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        assert sync_dest_roundtrip(env, "VIE", DEC_DEP, DEC_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        seed_uncatalogued_roundtrip(env.db_path, dest="ZZZ", dep_date=DEC_DEP, ret_date=DEC_RET)

        # Multi-style on DXB in Dec => STYLE_MISMATCH with non-empty he & en labels
        r_multi = env.search_explicit(
            guest,
            ["DXB"],
            DEC_DEP,
            DEC_RET,
            extra={
                "preferred_vacation_types": ["SNOW_AND_SKI", "WINTER_FESTIVE"],
                "weather_filter_mode": "SOFT_PRIORITIZE",
            },
        )
        assert r_multi.status_code == 200, r_multi.text
        p_dxb = find_proposal_by_dest(r_multi.json()["proposals"], "DXB")
        assert p_dxb.get("climate_display_status") == "STYLE_MISMATCH", p_dxb
        assert isinstance(p_dxb.get("climate_status_label_he"), str) and p_dxb["climate_status_label_he"].strip()
        assert isinstance(p_dxb.get("climate_status_label_en"), str) and p_dxb["climate_status_label_en"].strip()

        # SCORE (VIE under WINTER_FESTIVE in Dec) and MISSING_DATA (ZZZ) must have None labels
        r_check = env.search_explicit(
            guest,
            ["VIE", "ZZZ"],
            DEC_DEP,
            DEC_RET,
            extra={
                "preferred_vacation_types": ["WINTER_FESTIVE"],
                "weather_filter_mode": "SOFT_PRIORITIZE",
            },
        )
        assert r_check.status_code == 200, r_check.text
        p_vie = find_proposal_by_dest(r_check.json()["proposals"], "VIE")
        p_zzz = find_proposal_by_dest(r_check.json()["proposals"], "ZZZ")
        assert p_vie.get("climate_display_status") == "SCORE"
        assert p_vie.get("climate_status_label_he") is None and p_vie.get("climate_status_label_en") is None
        assert p_zzz.get("climate_display_status") == "MISSING_DATA"
        assert p_zzz.get("climate_status_label_he") is None and p_zzz.get("climate_status_label_en") is None


def _scroll_page_for_tooltip_dismiss(browser: ChromeCDPSession, step_px: int = 60) -> float:
    """Scroll the page by >16px in whichever vertical direction has room, returning actual |deltaY|."""
    moved = browser.eval(
        f"""
        (() => {{
          const prevY = window.scrollY;
          const maxY = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
          const delta = (maxY - prevY) >= {int(step_px)} ? {int(step_px)} : -{int(step_px)};
          window.scrollBy(0, delta);
          return Math.abs(window.scrollY - prevY);
        }})()
        """
    )
    browser.pump(150)
    return float(moved or 0.0)


def _read_tooltip_host_state(browser: ChromeCDPSession, host_sel: str) -> dict:
    return browser.eval(
        f"""
        (() => {{
          const host = document.querySelector({json.dumps(host_sel)});
          const tip = host ? host.querySelector(':scope > .kpi-tooltip') : null;
          const trig = host ? host.querySelector('[data-tooltip-trigger="true"]') : null;
          const ariaEl = host && host.classList.contains('stub-ctos-badge')
            ? host
            : (host ? host.querySelector('button.kpi-info-trigger[aria-expanded]') : null);
          const tr = tip ? tip.getBoundingClientRect() : null;
          return {{
            hasHost: Boolean(host),
            hasTip: Boolean(tip),
            hasTrigger: Boolean(trig),
            isOpen: Boolean(host && host.classList.contains('is-tooltip-open')),
            tipDisplay: tip ? getComputedStyle(tip).display : null,
            ariaExpanded: ariaEl ? ariaEl.getAttribute('aria-expanded') : null,
            triggerBg: trig ? getComputedStyle(trig).backgroundColor : null,
            triggerDisplay: trig ? getComputedStyle(trig).display : null,
            rect: tr ? {{ x: tr.x, right: tr.right, y: tr.y, bottom: tr.bottom, width: tr.width, height: tr.height }} : null,
            scrollW: document.documentElement.scrollWidth,
            clientW: document.documentElement.clientWidth,
            innerW: window.innerWidth,
          }};
        }})()
        """
    )


def test_t2_f4_mobile_390x844_ctos_badge_touch_tap_clamping_and_dismiss() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=390, height=844) as browser:
            browser.set_viewport(390, 844, mobile=True)
            cdp_enable_touch(browser, True)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            card_sel = "#proposals-container .proposal-card"
            badge_sel = f"{card_sel} .stub-ctos-badge"
            badge_trig_sel = f"{badge_sel} [data-tooltip-trigger='true']"
            badge_tip_sel = f"{badge_sel} > .kpi-tooltip"
            browser.wait_until(f"window.__fvpTest.vis({json.dumps(badge_sel)})", "mobile .stub-ctos-badge", timeout_ms=8000)
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.hasAttribute('title')") is False

            # Verify across mobile viewports (390x844 RTL & 360x800 LTR) that:
            # 1) tapping tile bodies outside ⓘ NEVER opens .kpi-tooltip
            # 2) tapping [data-tooltip-trigger="true"] opens within viewport, syncs aria-expanded,
            #    highlights the active trigger, and closes cleanly via 2nd tap, Escape, outside tap, and scroll.
            for vw, vh, expected_dir, expected_lang in (
                (390, 844, "rtl", "he"),
                (360, 800, "ltr", "en"),
            ):
                browser.set_viewport(vw, vh, mobile=True)
                cdp_enable_touch(browser, True)
                if browser.eval("document.documentElement.dir") != expected_dir:
                    toggle_locale_via_ui(browser, after_ms=250)
                    browser.wait_until(
                        f"document.documentElement.dir === {json.dumps(expected_dir)}",
                        f"dir switched to {expected_dir}",
                        timeout_ms=8000,
                    )
                browser.pump(180)

                tile_specs = [
                    (badge_sel, f"{badge_sel} .stub-ctos-score-val"),
                    (f"{card_sel} .stub-weather-card", f"{card_sel} .stub-weather-card .stub-weather-temp"),
                ]
                kpi_keys = browser.eval(
                    f"Array.from(document.querySelectorAll({json.dumps(card_sel + ' .kpi-cell[data-kpi]')})).map((el) => el.getAttribute('data-kpi'))"
                )
                assert len(kpi_keys) >= 1, f"Expected at least one .kpi-cell on card at {vw}x{vh}"
                for kpi_key in kpi_keys:
                    k_host = f'{card_sel} .kpi-cell[data-kpi="{kpi_key}"]'
                    tile_specs.append((k_host, f"{k_host} .kpi-cell-val"))

                for host_sel, body_sel in tile_specs:
                    trig_sel = f"{host_sel} [data-tooltip-trigger='true']"
                    tip_sel = f"{host_sel} > .kpi-tooltip"
                    browser.eval(
                        f"document.querySelector({json.dumps(host_sel)})?.scrollIntoView({{block: 'center', inline: 'nearest'}}); true"
                    )
                    browser.pump(100)

                    before = _read_tooltip_host_state(browser, host_sel)
                    assert before["hasHost"] and before["hasTip"] and before["hasTrigger"], (vw, host_sel, before)
                    assert before["ariaExpanded"] == "false", (vw, host_sel, before)

                    # Negative check: tapping the tile body outside ⓘ must NOT open .kpi-tooltip
                    browser.real_click(body_sel, after_ms=180)
                    after_body = _read_tooltip_host_state(browser, host_sel)
                    assert not after_body["isOpen"], f"Body tap unexpectedly set .is-tooltip-open on {host_sel} ({vw}x{vh})"
                    assert after_body["tipDisplay"] != "flex", f"Body tap unexpectedly showed tooltip on {host_sel} ({vw}x{vh})"
                    assert not browser.vis(tip_sel), f"Body tap unexpectedly made tooltip visible on {host_sel} ({vw}x{vh})"
                    assert after_body["ariaExpanded"] == "false", (vw, host_sel, after_body)

                    # Positive check: tapping ⓘ trigger opens tooltip cleanly within viewport & highlights trigger
                    browser.real_click(trig_sel, after_ms=220)
                    opened = _read_tooltip_host_state(browser, host_sel)
                    assert opened["isOpen"], f"Trigger tap did not set .is-tooltip-open on {host_sel} ({vw}x{vh})"
                    assert opened["tipDisplay"] == "flex" and browser.vis(tip_sel), (vw, host_sel, opened)
                    assert opened["ariaExpanded"] == "true", f"aria-expanded not synced to true on {host_sel} ({vw}x{vh})"
                    assert opened["triggerBg"] != before["triggerBg"], (
                        f"Active trigger highlight did not change background on {host_sel}: {before['triggerBg']} vs {opened['triggerBg']}"
                    )
                    tr = opened["rect"]
                    assert tr is not None and tr["x"] >= -1.0 and tr["right"] <= vw + 1.0, (
                        f"Mobile .kpi-tooltip overflowed {vw}px viewport for {host_sel}: {tr}"
                    )
                    assert opened["scrollW"] <= opened["clientW"], (
                        f"Horizontal overflow while tooltip open for {host_sel} at {vw}x{vh}: {opened}"
                    )

                    # Close path (a): second tap on ⓘ
                    browser.real_click(trig_sel, after_ms=180)
                    closed_2nd = _read_tooltip_host_state(browser, host_sel)
                    assert not closed_2nd["isOpen"] and closed_2nd["tipDisplay"] != "flex" and not browser.vis(tip_sel)
                    assert closed_2nd["ariaExpanded"] == "false", (vw, host_sel, closed_2nd)

                # Close paths (b) Escape, (c) outside tap, and (d) page scroll (> 16px) on .stub-ctos-badge
                browser.eval(
                    f"document.querySelector({json.dumps(badge_sel)})?.scrollIntoView({{block: 'center', inline: 'nearest'}}); true"
                )
                browser.pump(100)

                # (b) Escape
                browser.real_click(badge_trig_sel, after_ms=200)
                assert browser.vis(badge_tip_sel)
                cdp_move_mouse(browser, 10, 10, after_ms=80)
                browser.real_key("Escape", after_ms=200)
                st_esc = _read_tooltip_host_state(browser, badge_sel)
                assert not st_esc["isOpen"] and st_esc["ariaExpanded"] == "false" and not browser.vis(badge_tip_sel), (
                    f"Escape must visually dismiss mobile .kpi-tooltip ({vw}x{vh}): {st_esc}"
                )

                # (c) Outside tap
                browser.real_click(badge_trig_sel, after_ms=200)
                assert browser.vis(badge_tip_sel)
                browser.real_click("#zone-results-title", after_ms=200)
                st_out = _read_tooltip_host_state(browser, badge_sel)
                assert not st_out["isOpen"] and st_out["ariaExpanded"] == "false" and not browser.vis(badge_tip_sel), (
                    f"Outside tap must visually dismiss mobile .kpi-tooltip ({vw}x{vh}): {st_out}"
                )

                # (d) Page scroll (> 16px)
                browser.eval(
                    f"document.querySelector({json.dumps(badge_sel)})?.scrollIntoView({{block: 'center', inline: 'nearest'}}); true"
                )
                browser.pump(100)
                browser.real_click(badge_trig_sel, after_ms=200)
                assert browser.vis(badge_tip_sel)
                moved_px = _scroll_page_for_tooltip_dismiss(browser, step_px=60)
                assert moved_px > 16.0, f"Expected page scroll > 16px, got {moved_px}"
                st_scr = _read_tooltip_host_state(browser, badge_sel)
                assert not st_scr["isOpen"] and st_scr["ariaExpanded"] == "false" and not browser.vis(badge_tip_sel), (
                    f"Page scroll (>16px) must dismiss mobile .kpi-tooltip ({vw}x{vh}): {st_scr}"
                )

                cdp_settle_and_assert_clean(
                    browser,
                    expected_dir=expected_dir,
                    expected_lang=expected_lang,
                    context=f"t2_f4_mobile_tooltip_{vw}x{vh}_{expected_dir}",
                )


def test_t2_f4_mobile_bonus_points_chip_matmid_and_desktop_trigger_visibility() -> None:
    """Verify `.points-chip-matmid` clicks on mobile are never stolen by `ⓘ` and never open
    the bonus-points tooltip, while desktop hides the 4 non-CTOS `ⓘ` triggers and keeps hover/click.
    """
    with M7TestEnv() as env:
        user, _ = env.make_user_client(
            "matmid.tooltip.t2@gmail.com",
            profile={
                "has_flycard": False,
                "adults_count": 2,
                "children": [{"child_name": "נועם", "child_age_years": 9}],
            },
        )
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=390, height=844) as browser:
            browser.set_viewport(390, 844, mobile=True)
            cdp_enable_touch(browser, True)
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "matmid.tooltip.t2@gmail.com")
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            pts_sel = '#proposals-container .proposal-card .kpi-cell[data-kpi="bonus-points"]'
            pts_val_sel = f"{pts_sel} .kpi-cell-val"
            pts_chip_sel = f'{pts_sel} button.points-chip-matmid[data-open-profile-flycard="true"]'
            pts_trig_sel = f"{pts_sel} [data-tooltip-trigger='true']"
            pts_tip_sel = f"{pts_sel} > .kpi-tooltip"

            browser.wait_until(f"window.__fvpTest.vis({json.dumps(pts_chip_sel)})", "mobile .points-chip-matmid", timeout_ms=8000)
            browser.eval(
                f"document.querySelector({json.dumps(pts_sel)})?.scrollIntoView({{block: 'center', inline: 'nearest'}}); true"
            )
            browser.pump(120)

            # 1) Tile body tap on bonus-points must NOT open tooltip
            browser.real_click(pts_val_sel, after_ms=180)
            st_body = _read_tooltip_host_state(browser, pts_sel)
            assert not st_body["isOpen"] and st_body["tipDisplay"] != "flex" and not browser.vis(pts_tip_sel)

            # 2) Tapping .points-chip-matmid must open #zone-profile (not stolen by ⓘ) and NOT open bonus-points tooltip
            browser.real_click(pts_chip_sel, after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#zone-profile')",
                "Clicking .points-chip-matmid on mobile opened profile sheet",
                timeout_ms=8000,
            )
            st_during = _read_tooltip_host_state(browser, pts_sel)
            assert not st_during["isOpen"] and st_during["tipDisplay"] != "flex", (
                f"Clicking .points-chip-matmid inadvertently opened bonus-points tooltip: {st_during}"
            )
            browser.real_click("#btn-close-profile-sheet", after_ms=220)
            browser.wait_until("!window.__fvpTest.vis('#zone-profile')", "Profile sheet closed", timeout_ms=8000)
            st_after = _read_tooltip_host_state(browser, pts_sel)
            assert not st_after["isOpen"] and st_after["tipDisplay"] != "flex" and not browser.vis(pts_tip_sel)

            # 3) Tapping ⓘ on bonus-points opens tooltip cleanly (without opening #zone-profile) and closes on scroll
            browser.eval(
                f"document.querySelector({json.dumps(pts_sel)})?.scrollIntoView({{block: 'center', inline: 'nearest'}}); true"
            )
            browser.pump(100)
            browser.real_click(pts_trig_sel, after_ms=220)
            assert not browser.vis("#zone-profile"), "Tapping ⓘ must not trigger .points-chip-matmid profile sheet"
            st_open = _read_tooltip_host_state(browser, pts_sel)
            assert st_open["isOpen"] and st_open["tipDisplay"] == "flex" and browser.vis(pts_tip_sel)
            assert st_open["ariaExpanded"] == "true"
            assert st_open["rect"] and st_open["rect"]["x"] >= -1.0 and st_open["rect"]["right"] <= 391.0

            moved_px = _scroll_page_for_tooltip_dismiss(browser, step_px=60)
            assert moved_px > 16.0
            st_scr = _read_tooltip_host_state(browser, pts_sel)
            assert not st_scr["isOpen"] and st_scr["ariaExpanded"] == "false" and not browser.vis(pts_tip_sel)
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f4_mobile_points_chip_iso")

            # 4) Desktop 1440x900: non-CTOS ⓘ triggers are hidden while CTOS ⓘ stays visible and tile click opens tooltip
            browser.set_viewport(1440, 900, mobile=False)
            cdp_enable_touch(browser, False)
            browser.pump(220)
            desk_triggers = browser.eval(
                """
                (() => {
                  const card = document.querySelector('#proposals-container .proposal-card');
                  const ctos = card ? card.querySelector('.stub-ctos-info-hint') : null;
                  const others = card ? Array.from(card.querySelectorAll('.kpi-info-trigger:not(.stub-ctos-info-hint)')) : [];
                  return {
                    ctosDisplay: ctos ? getComputedStyle(ctos).display : null,
                    otherCount: others.length,
                    otherDisplays: others.map((el) => getComputedStyle(el).display),
                  };
                })()
                """
            )
            assert desk_triggers["ctosDisplay"] != "none", desk_triggers
            assert desk_triggers["otherCount"] >= 4, desk_triggers
            assert all(d == "none" for d in desk_triggers["otherDisplays"]), (
                f"Non-CTOS ⓘ triggers must stay hidden on desktop: {desk_triggers}"
            )
            browser.real_click(pts_sel, after_ms=220)
            assert browser.vis(pts_tip_sel), "Desktop click on bonus-points tile body must still open .kpi-tooltip"
            cdp_move_mouse(browser, 10, 10, after_ms=80)
            browser.real_key("Escape", after_ms=180)
            assert not browser.vis(pts_tip_sel)
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f4_desktop_trigger_vis")


# ===========================================================================
# F5: Left-Aligned Menus & Back-to-Search Navigation Boundaries (5 tests)
# ===========================================================================
def test_t2_f5_calendar_desktop_1440x900_left_aligned_columns_and_close_paths() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(
            "cal.moe.t2@gmail.com",
            profile={"adults_count": 2, "children": [{"child_name": "נועם", "child_age_years": 9}]},
        )
        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.set_viewport(1440, 900, mobile=False, dpr=2)
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "cal.moe.t2@gmail.com")
            browser.eval("window.scrollTo(0, 260); true")
            browser.pump(150)

            toggle_calendar_via_ui(browser, after_ms=350)
            assert_calendar_geometry(
                browser,
                vw=1440,
                vh=900,
                expected_dir="rtl",
                expect_left_aligned=True,
                expect_dual_columns=True,
                context="t2_f5_cal_desktop",
            )
            # Close via second toggle in desktop menu
            toggle_calendar_via_ui(browser, after_ms=250)
            assert not browser.vis("#zone-calendar"), "Second click on #btn-toggle-calendar failed to close calendar"

            # Re-open and close via Escape
            toggle_calendar_via_ui(browser, after_ms=300)
            assert browser.vis("#zone-calendar")
            browser.real_key("Escape", after_ms=250)
            assert not browser.vis("#zone-calendar"), "Escape failed to close calendar"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f5_cal_desktop")


def test_t2_f5_calendar_mobile_390x844_and_360x800_zero_overflow() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=390, height=844) as browser:
            for vw, vh in ((390, 844), (360, 800)):
                browser.set_viewport(vw, vh, mobile=True, dpr=2)
                cdp_enable_touch(browser, True)
                browser.navigate(f"{base_url}/")
                wait_spa_boot(browser)
                toggle_calendar_via_ui(browser, after_ms=350)
                browser.wait_until("window.__fvpTest.vis('#zone-calendar')", f"calendar open at {vw}x{vh}", timeout_ms=8000)

                cal = browser.eval(
                    """
                    (() => {
                      const cz = document.querySelector('#zone-calendar');
                      const cr = cz.getBoundingClientRect();
                      return {
                        left: cr.left,
                        right: cr.right,
                        top: cr.top,
                        bottom: cr.bottom,
                        scrollW: cz.scrollWidth,
                        clientW: cz.clientWidth,
                      };
                    })()
                    """
                )
                assert cal["left"] >= -1.0 and cal["right"] <= vw + 1.0, f"Mobile calendar overflow at {vw}x{vh}: {cal}"
                assert cal["scrollW"] <= cal["clientW"] + 1, f"Calendar internal overflow at {vw}x{vh}: {cal}"
                assert 56.0 <= cal["top"] <= 80.0, f"Mobile calendar top out of [56,80]: {cal}"
                cdp_settle_and_assert_clean(browser, expected_dir="rtl", context=f"t2_f5_cal_{vw}x{vh}")
                browser.real_key("Escape", after_ms=200)
                assert not browser.vis("#zone-calendar")


def test_t2_f5_guest_m6_modal_desktop_left_aligned_vs_mobile_centered() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert sync_dest_roundtrip(env, "FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()
        save_btn_sel = "#proposals-container .proposal-card .btn-save-favorite"

        with ChromeCDPSession(width=1440, height=900) as browser:
            # Desktop 1440x900: clicking .btn-save-favorite as guest triggers openContextualValueSheet -> #m6-overlay-root .m6-modal left-aligned
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            browser.wait_until(f"window.__fvpTest.vis({json.dumps(save_btn_sel)})", "desktop .btn-save-favorite", timeout_ms=8000)
            browser.real_click(save_btn_sel, after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#m6-overlay-root .m6-modal')",
                "guest .m6-modal visible on desktop",
                timeout_ms=8000,
            )
            desk_rect = browser.rect("#m6-overlay-root .m6-modal")
            assert_desktop_left_aligned(desk_rect, 1440, max_left_px=40.0, context="desktop #m6-overlay-root .m6-modal")
            browser.real_key("Escape", after_ms=250)
            assert not browser.vis("#m6-overlay-root .m6-modal"), "Escape must dismiss guest .m6-modal on desktop"

            # Mobile 390x844: clicking .btn-save-favorite as guest opens .m6-modal centered within viewport with zero clipping
            browser.set_viewport(390, 844, mobile=True)
            cdp_enable_touch(browser, True)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            browser.wait_until(f"window.__fvpTest.vis({json.dumps(save_btn_sel)})", "mobile .btn-save-favorite", timeout_ms=8000)
            browser.real_click(save_btn_sel, after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#m6-overlay-root .m6-modal')",
                "guest .m6-modal visible on mobile",
                timeout_ms=8000,
            )
            mob_rect = browser.rect("#m6-overlay-root .m6-modal")
            assert mob_rect is not None and mob_rect["x"] >= 0 and mob_rect["right"] <= 390, (
                f"Mobile .m6-modal clipped outside [0, 390]: {mob_rect}"
            )
            left_gap = float(mob_rect["x"])
            right_gap = 390.0 - float(mob_rect["right"])
            assert abs(left_gap - right_gap) <= 12.0, (
                f"Expected mobile .m6-modal horizontally centered, got left_gap={left_gap:.1f} vs right_gap={right_gap:.1f}"
            )
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f5_m6_modal_mobile")


def test_t2_f5_sticky_workspace_topbar_keeps_back_to_search_visible_after_scroll() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("sticky.fav@gmail.com")
        env.clear_all_bonus_rows()
        for dest in ("FCO", "ATH", "ZRH", "VIE"):
            assert env.sync_roundtrip(dest, CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        props = env.search_explicit(user, ["FCO", "ATH", "ZRH", "VIE"], CLEAN_DEP, CLEAN_RET).json()["proposals"]
        for p in props[:4]:
            assert user.post("/api/v1/favorites", json={"proposal_snapshot": p}).status_code == 201
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "sticky.fav@gmail.com")

            open_favorites_view(browser)
            browser.wait_until(
                "document.querySelectorAll('#m6-dedicated-view .proposal-card').length >= 3",
                "multiple favorite cards rendered for scroll test",
                timeout_ms=10000,
            )
            browser.eval("window.scrollTo(0, 600); true")
            browser.pump(250)

            sticky = browser.eval(
                """
                (() => {
                  const bar = document.querySelector('.m6-workspace-topbar');
                  const btn = document.querySelector('#m6-btn-back-to-search');
                  if (!bar || !btn) return null;
                  const br = btn.getBoundingClientRect();
                  return {
                    position: getComputedStyle(bar).position,
                    visible: window.__fvpTest.vis(btn),
                    top: br.top,
                    bottom: br.bottom,
                    inViewport: br.top >= 0 && br.bottom <= window.innerHeight,
                  };
                })()
                """
            )
            assert sticky is not None, "Missing .m6-workspace-topbar or #m6-btn-back-to-search"
            assert sticky["position"] in ("sticky", "fixed"), f"Expected sticky/fixed topbar, got {sticky}"
            assert sticky["visible"] and sticky["inViewport"], f"#m6-btn-back-to-search scrolled out of view: {sticky}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f5_sticky_topbar")


def test_t2_f5_top_header_omits_duplicate_back_to_search_and_brand_returns_home() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("hdrback.user@gmail.com")
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "hdrback.user@gmail.com")

            assert browser.eval("document.querySelector('#btn-header-back-to-search')") is None
            assert browser.eval("document.body.classList.contains('m6-dedicated-active')") is False

            open_favorites_view(browser)
            assert browser.eval("document.body.classList.contains('m6-dedicated-active')") is True
            assert browser.vis("#m6-btn-back-to-search")
            assert browser.eval("document.querySelector('#btn-header-back-to-search')") is None

            open_hunter_view(browser)
            assert browser.eval("document.body.classList.contains('m6-dedicated-active')") is True
            assert browser.vis("#m6-btn-back-to-search")

            # Also verify clicking #header-brand closes an open account dropdown and returns cleanly home
            browser.real_click("#btn-header-account", after_ms=200)
            assert browser.vis("#header-auth-popover")
            browser.real_click("#header-brand .brand-emblem", after_ms=300)
            browser.wait_until("!document.body.classList.contains('m6-dedicated-active')", "exited dedicated view via brand logo", timeout_ms=8000)
            assert not browser.vis("#header-auth-popover"), "Clicking brand must also close open auth popover"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f5_brand_home")


# ===========================================================================
# F6: Responsive RTL/LTR, BiDi, Share Omission, Alert Role, SW (5 tests)
# ===========================================================================
def test_t2_f6_all_four_viewports_he_rtl_and_en_ltr_zero_overflow_zero_errors() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            for expected_dir, expected_lang in (("rtl", "he"), ("ltr", "en")):
                if expected_lang == "en":
                    browser.set_viewport(1440, 900, mobile=False)
                    browser.pump(150)
                    toggle_locale_via_ui(browser, after_ms=300)
                for vw, vh, is_mob in (
                    (1440, 900, False),
                    (768, 1024, False),
                    (390, 844, True),
                    (360, 800, True),
                ):
                    browser.set_viewport(vw, vh, mobile=is_mob)
                    browser.pump(220)
                    cdp_settle_and_assert_clean(
                        browser,
                        expected_dir=expected_dir,
                        expected_lang=expected_lang,
                        context=f"t2_f6_{expected_lang}_{vw}x{vh}",
                    )


def test_t2_f6_ctos_badge_numeric_span_ltr_inside_rtl_hebrew_tooltip() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            badge_sel = "#proposals-container .proposal-card .stub-ctos-badge"
            browser.real_click(badge_sel, after_ms=250)
            bidi = browser.eval(
                f"""
                (() => {{
                  const b = document.querySelector({json.dumps(badge_sel)});
                  const numSpan = b && b.querySelector('.stub-ctos-score-val');
                  const tip = b && b.querySelector('.kpi-tooltip');
                  return {{
                    numDir: numSpan ? numSpan.getAttribute('dir') : null,
                    tipDirAttr: tip ? tip.getAttribute('dir') : null,
                    tipComputedDir: tip ? getComputedStyle(tip).direction : null,
                  }};
                }})()
                """
            )
            assert bidi["numDir"] == "ltr", f"Expected .stub-ctos-score-val[dir='ltr'], got {bidi}"
            assert bidi["tipComputedDir"] == "rtl", f"Hebrew .kpi-tooltip must render RTL, got {bidi}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f6_bidi_tooltip")


def test_t2_f6_share_modal_omits_0_100_for_style_mismatch_and_missing_data() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert sync_dest_roundtrip(env, "DXB", JAN_DEP, JAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        seed_uncatalogued_roundtrip(env.db_path, dest="ZZZ", dep_date=JAN_DEP, ret_date=JAN_RET)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)

            # Activate SNOW_AND_SKI filter and run search covering both DXB (STYLE_MISMATCH) and ZZZ (MISSING_DATA)
            open_search_filters_drawer(browser)
            browser.real_click('[data-vacation-type="SNOW_AND_SKI"]', after_ms=300)
            browser.eval(
                f"""
                window.FVP_BRIDGE.applySearchFromHuntOrMatch({{
                  destination_iatas: ['DXB', 'ZZZ'],
                  departure_date: {json.dumps(JAN_DEP)},
                  return_date: {json.dumps(JAN_RET)},
                  flex_days: 0
                }});
                true
                """
            )
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 2",
                "DXB and ZZZ cards rendered under SNOW_AND_SKI",
                timeout_ms=12000,
            )
            browser.pump(350)

            card_count = int(browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length"))
            assert card_count >= 2
            for idx in range(card_count):
                click_card_more_item(
                    browser,
                    ".btn-share-plan",
                    card_selector="#proposals-container .proposal-card",
                    card_index=idx,
                    after_ms=350,
                )
                browser.wait_until("window.__fvpTest.vis('#share-plan-modal')", "#share-plan-modal visible", timeout_ms=8000)
                modal_text = browser.text("#share-plan-modal")
                assert not has_zero_of_100(modal_text), f"Share modal leaked bogus '0/100' on card {idx}: {modal_text!r}"
                browser.real_click("#btn-close-share-plan", after_ms=250)
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f6_share_no_0_100")


def test_t2_f6_freshness_banner_role_alert_only_when_stale() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.0)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            browser.wait_until("window.__fvpTest.vis('#inventory-freshness-banner')", "fresh banner", timeout_ms=8000)
            assert browser.eval("document.querySelector('#inventory-freshness-banner')?.getAttribute('role')") != "alert"

            set_bonus_inventory_timestamps(env.db_path, age_hours=60.0)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            browser.wait_until(
                "document.querySelector('#inventory-freshness-banner')?.getAttribute('data-inventory-stale') === 'true'",
                "stale banner",
                timeout_ms=8000,
            )
            assert browser.eval("document.querySelector('#inventory-freshness-banner')?.getAttribute('role')") == "alert"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t2_f6_banner_role")


def test_t2_f6_sw_js_no_longer_uses_legacy_v4_cache_name() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        status, body = http_get_text(base_url, "/sw.js")
        assert status == 200
        assert "'family-vacation-planner-v4'" not in body, "Legacy v4 cache name must be removed from /sw.js"
        assert "family-vacation-planner-v40" in body

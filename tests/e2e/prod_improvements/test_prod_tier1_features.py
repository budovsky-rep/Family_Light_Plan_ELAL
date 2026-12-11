"""Tier 1 E2E Tests: Isolated Feature Coverage (Happy Path, F1–F6).

33 pure pytest opaque-box tests (>= 5 per feature area F1–F6, 0 unittest.TestCase
classes) derived directly from `ORIGINAL_REQUEST.md` and `PROJECT.md § Interface Contracts`.
"""

from __future__ import annotations

import json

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
    assert_calendar_geometry,
    assert_desktop_zone_nav_left_aligned,
    assert_freshness_contract,
    assert_no_admin_leakage,
    assert_no_usd_fields_in_alt_strategy,
    cdp_enable_clipboard,
    cdp_hover_selector,
    cdp_move_mouse,
    cdp_press_space,
    cdp_settle_and_assert_clean,
    find_proposal_by_dest,
    has_zero_of_100,
    http_get_text,
    open_booking_modal,
    open_favorites_view,
    open_hunter_view,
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
# F1: Deduplication by 6-tuple & `alternative_strategies` (6 API tests)
# ===========================================================================
def test_t1_f1_verified_full_bonus_deduped_single_card_filters_cash_and_points() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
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
                client=guest,
            ).status_code
            == 200
        )

        resp = env.search_explicit(guest, ["FCO"], CLEAN_DEP, CLEAN_RET)
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        assert len(proposals) >= 1, "Expected FCO proposal"

        keys = [proposal_dedup_key(p) for p in proposals]
        assert len(keys) == len(set(keys)), f"Duplicate 6-tuple keys returned: {keys}"
        assert len(proposals) == 1, f"Expected exactly 1 deduplicated FCO card, got {len(proposals)}"

        winner = proposals[0]
        assert proposal_strategy(winner) == "FULL_BONUS_SAME_CABIN"
        assert proposal_requires_verify(winner) is False
        assert "alternative_strategies" in winner, "Missing alternative_strategies field on proposal"
        assert winner["alternative_strategies"] == [], (
            f"Verified 2-pax FULL_BONUS should have empty alternative_strategies, got {winner['alternative_strategies']}"
        )
        assert all(proposal_strategy(p) != "CASH_AND_POINTS" for p in proposals)


def test_t1_f1_unverified_4pax_attaches_split_cabin_alternative_without_usd() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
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
                "children": [{"child_age_years": 8}, {"child_age_years": 6}],
                "preferred_cabins": ["ECONOMY", "PREMIUM"],
                "allow_hybrid_bonus_cash": True,
                "matmid_points_balance": 200000,
            },
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        keys = [proposal_dedup_key(p) for p in proposals]
        assert len(keys) == len(set(keys)), f"Duplicate 6-tuple keys returned: {keys}"
        assert len(proposals) == 1, f"Expected 1 deduplicated FCO card for 4 pax, got {len(proposals)}"

        winner = proposals[0]
        assert proposal_strategy(winner) == "FULL_BONUS_SAME_CABIN"
        assert proposal_requires_verify(winner) is True

        alts = winner.get("alternative_strategies")
        assert isinstance(alts, list) and 1 <= len(alts) <= 2, f"Expected 1-2 meaningful alternatives, got {alts}"
        alt_names = [a.get("fulfillment_strategy") for a in alts]
        assert "CASH_AND_POINTS" not in alt_names, f"CASH_AND_POINTS must be filtered from alternatives: {alts}"
        assert "SPLIT_CABIN_BONUS" in alt_names, f"Expected SPLIT_CABIN_BONUS alternative, got {alts}"

        split_alt = next(a for a in alts if a["fulfillment_strategy"] == "SPLIT_CABIN_BONUS")
        for req_key in (
            "fulfillment_strategy",
            "label_he",
            "label_en",
            "reason_he",
            "reason_en",
            "bonus_tickets_count",
            "cash_tickets_count",
            "primary_cabin",
            "min_points_per_bonus_ticket",
            "min_points_basis",
            "requires_two_plus_seat_verification",
        ):
            assert req_key in split_alt, f"Missing contract key {req_key!r} in alternative_strategy: {split_alt}"
        assert split_alt["requires_two_plus_seat_verification"] is False
        assert int(split_alt["bonus_tickets_count"]) == 4
        assert int(split_alt["cash_tickets_count"]) == 0
        assert split_alt["label_he"] and split_alt["label_en"]
        assert split_alt["reason_he"] and split_alt["reason_en"]
        for alt in alts:
            assert_no_usd_fields_in_alt_strategy(alt, "t1_f1_4pax_split")


def test_t1_f1_unverified_4pax_economy_only_attaches_hybrid_alternative() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ="2+",
                in_econ="2+",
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
                "children": [{"child_age_years": 9}, {"child_age_years": 7}],
                "preferred_cabins": ["ECONOMY"],
                "allow_hybrid_bonus_cash": True,
                "matmid_points_balance": 200000,
            },
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        assert len(proposals) == 1, f"Expected 1 deduplicated FCO card, got {len(proposals)}"

        winner = proposals[0]
        assert proposal_strategy(winner) == "FULL_BONUS_SAME_CABIN"
        assert proposal_requires_verify(winner) is True

        alts = winner.get("alternative_strategies") or []
        alt_names = [a.get("fulfillment_strategy") for a in alts]
        assert "HYBRID_BONUS_PLUS_CASH" in alt_names, f"Expected HYBRID_BONUS_PLUS_CASH alternative, got {alts}"
        assert "CASH_AND_POINTS" not in alt_names
        hybrid_alt = next(a for a in alts if a["fulfillment_strategy"] == "HYBRID_BONUS_PLUS_CASH")
        assert hybrid_alt["requires_two_plus_seat_verification"] is False
        assert int(hybrid_alt["bonus_tickets_count"]) >= 2
        assert_no_usd_fields_in_alt_strategy(hybrid_alt, "t1_f1_hybrid_alt")


def test_t1_f1_cash_and_points_wins_when_points_below_threshold() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="prod.t1.f1.balance@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=user).status_code == 200

        # Official FCO Summer roundtrip requires 48,000 points; 10,000 filters out all classic bonus strategies for signed-in user
        resp = env.search_explicit(
            user,
            ["FCO"],
            CLEAN_DEP,
            CLEAN_RET,
            extra={"matmid_points_balance": 10000},
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        assert len(proposals) == 1, f"Expected single CASH_AND_POINTS survivor, got {len(proposals)}"
        winner = proposals[0]
        assert proposal_strategy(winner) == "CASH_AND_POINTS"
        assert winner.get("alternative_strategies") == []


def test_t1_f1_open_jaw_preserves_distinct_six_tuple_keys() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        assert env.sync_roundtrip("MXP", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["FCO", "MXP"],
            CLEAN_DEP,
            CLEAN_RET,
            include_open_jaw=True,
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        keys = [proposal_dedup_key(p) for p in proposals]
        assert len(keys) == len(set(keys)), f"Duplicate 6-tuple keys in Open-Jaw search: {keys}"

        route_pairs = {(k[0], k[1]) for k in keys}
        expected_pairs = {("FCO", "FCO"), ("MXP", "MXP"), ("FCO", "MXP"), ("MXP", "FCO")}
        assert expected_pairs.issubset(route_pairs), f"Expected all 4 Open-Jaw route pairs, got {route_pairs}"
        assert len(proposals) == 4, f"Expected exactly 4 deduplicated cards (2 RT + 2 OJ), got {len(proposals)}"


def test_t1_f1_all_airlines_preserves_distinct_flight_numbers_same_dates() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["FCO"],
            CLEAN_DEP,
            CLEAN_RET,
            airline_mode="ALL_AIRLINES",
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        keys = [proposal_dedup_key(p) for p in proposals]
        assert len(keys) == len(set(keys)), f"Duplicate 6-tuple keys in ALL_AIRLINES: {keys}"
        assert len(proposals) >= 2, (
            f"Expected multiple distinct flight-number cards for FCO in ALL_AIRLINES, got {len(proposals)}"
        )
        flight_sigs = {(k[4], k[5]) for k in keys}
        assert len(flight_sigs) >= 2, f"Expected distinct flight number tuples, got {flight_sigs}"


# ===========================================================================
# F2: Public Freshness & Staleness Exposure (5 API + 1 Browser = 6 tests)
# ===========================================================================
def test_t1_f2_search_endpoint_returns_freshness_without_admin_leakage() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=2.0)

        resp = env.search_explicit(guest, ["FCO"], CLEAN_DEP, CLEAN_RET)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert_freshness_contract(data, expect_stale=False, context="POST /api/v1/vacations/search (2h)")
        assert_no_admin_leakage(data, "POST /api/v1/vacations/search")


def test_t1_f2_auth_session_returns_freshness_without_admin_leakage_for_guest_and_user() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        user, _ = env.make_user_client("fresh.user@gmail.com")
        admin, _ = env.make_admin_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=3.0)

        g_data = guest.get("/api/v1/auth/session").json()
        assert_freshness_contract(g_data, expect_stale=False, context="GET /api/v1/auth/session (guest)")
        assert_no_admin_leakage(g_data, "GET /api/v1/auth/session (guest)")

        u_data = user.get("/api/v1/auth/session").json()
        assert_freshness_contract(u_data, expect_stale=False, context="GET /api/v1/auth/session (user)")
        assert_no_admin_leakage(u_data, "GET /api/v1/auth/session (user)")

        a_data = admin.get("/api/v1/auth/session").json()
        assert_freshness_contract(a_data, expect_stale=False, context="GET /api/v1/auth/session (admin)")
        assert isinstance(a_data.get("admin_bonus_sync"), dict), "Admin must retain admin_bonus_sync diagnostics"


def test_t1_f2_availability_endpoint_returns_freshness_without_admin_leakage() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=4.0)

        resp = guest.get(
            "/api/v1/elal-bonus/availability",
            params={"destination": "FCO", "start_date": CLEAN_DEP, "end_date": CLEAN_RET},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert_freshness_contract(data, expect_stale=False, context="GET /api/v1/elal-bonus/availability")
        assert_no_admin_leakage(data, "GET /api/v1/elal-bonus/availability")


def test_t1_f2_health_endpoint_returns_freshness_without_admin_leakage() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.5)

        resp = guest.get("/api/v1/health")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert_freshness_contract(data, expect_stale=False, context="GET /api/v1/health")
        assert_no_admin_leakage(data, "GET /api/v1/health")


def test_t1_f2_favorites_endpoint_returns_freshness_without_admin_leakage() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("fresh.fav@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=2.5)

        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201

        resp = user.get("/api/v1/favorites")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert_freshness_contract(data, expect_stale=False, context="GET /api/v1/favorites")
        assert_no_admin_leakage(data, "GET /api/v1/favorites")


def test_t1_f2_browser_freshness_banner_fresh_and_stale_alert_states() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        set_bonus_inventory_timestamps(env.db_path, age_hours=2.0)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            browser.wait_until(
                "window.__fvpTest.vis('#inventory-freshness-banner')",
                "visible #inventory-freshness-banner in fresh state",
                timeout_ms=8000,
            )
            fresh_info = browser.eval(
                """
                (() => {
                  const b = document.querySelector('#inventory-freshness-banner');
                  const props = document.querySelector('#proposals-container');
                  const br = b.getBoundingClientRect();
                  const pr = props.getBoundingClientRect();
                  return {
                    staleAttr: b.getAttribute('data-inventory-stale'),
                    syncedAt: b.getAttribute('data-inventory-synced-at'),
                    hasStaleClass: b.classList.contains('is-stale'),
                    role: b.getAttribute('role'),
                    text: (b.textContent || '').trim(),
                    insideZoneResults: Boolean(b.closest('#zone-results')),
                    aboveProposals: br.bottom <= pr.top + 8,
                  };
                })()
                """
            )
            assert fresh_info["staleAttr"] == "false", fresh_info
            assert fresh_info["syncedAt"], f"Missing data-inventory-synced-at: {fresh_info}"
            assert fresh_info["hasStaleClass"] is False, fresh_info
            assert fresh_info["role"] != "alert", f"Fresh banner must not have role='alert': {fresh_info}"
            assert fresh_info["insideZoneResults"] is True, f"Banner must reside inside #zone-results: {fresh_info}"
            assert fresh_info["aboveProposals"], f"Banner must appear above #proposals-container: {fresh_info}"
            assert "עודכן" in fresh_info["text"], (
                f"Freshness banner must display Hebrew last-updated copy ('עודכן'): {fresh_info}"
            )

            # Age DB to 52h (> 36h threshold) and re-run search
            set_bonus_inventory_timestamps(env.db_path, age_hours=52.0, expires_in_hours=168.0)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            browser.wait_until(
                "document.querySelector('#inventory-freshness-banner')?.getAttribute('data-inventory-stale') === 'true'",
                "stale freshness banner state",
                timeout_ms=8000,
            )
            stale_info = browser.eval(
                """
                (() => {
                  const b = document.querySelector('#inventory-freshness-banner');
                  return {
                    staleAttr: b.getAttribute('data-inventory-stale'),
                    syncedAt: b.getAttribute('data-inventory-synced-at'),
                    hasStaleClass: b.classList.contains('is-stale'),
                    role: b.getAttribute('role'),
                    text: (b.textContent || '').trim(),
                    insideZoneResults: Boolean(b.closest('#zone-results')),
                  };
                })()
                """
            )
            assert stale_info["staleAttr"] == "true", stale_info
            assert stale_info["hasStaleClass"] is True, stale_info
            assert stale_info["role"] == "alert", f"Stale banner must set role='alert': {stale_info}"
            assert stale_info["insideZoneResults"] is True, f"Stale banner must reside inside #zone-results: {stale_info}"
            assert stale_info["syncedAt"], stale_info
            assert any(cue in stale_info["text"] for cue in ("ישנים", "ישן", "התיישנו", "⚠️")), (
                f"Stale banner must display meaningful Hebrew staleness warning copy: {stale_info}"
            )
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f2_browser_freshness")


# ===========================================================================
# F3: Honest Booking CTA & Handoff Modal Copy + ELAL Home (5 browser tests)
# ===========================================================================
def test_t1_f3_honest_booking_cta_label_replaces_old_elal_label() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            cta_texts = browser.eval(
                "Array.from(document.querySelectorAll('#proposals-container a.btn-elal-book')).map((a) => (a.textContent || '').trim())"
            )
            assert len(cta_texts) >= 1, "Expected at least 1 a.btn-elal-book in results"
            for txt in cta_texts:
                assert "להזמנת טיסת אל על" not in txt, f"Misleading old EL AL CTA label still rendered: {txt!r}"
                assert "Google Flights" not in txt, f"CTA label must NOT mention Google Flights: {txt!r}"
                assert "המשך להזמנה" in txt, f"Expected clean booking CTA label, got: {txt!r}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f3_honest_cta")


def test_t1_f3_booking_cta_anchor_attributes_and_ctrl_meta_click_unblocked() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            attrs = browser.eval(
                """
                (() => {
                  const a = document.querySelector('#proposals-container a.btn-elal-book[data-elal-book-link="true"]');
                  if (!a) return null;
                  return {
                    tagName: a.tagName,
                    href: a.getAttribute('href') || '',
                    target: a.getAttribute('target') || '',
                    rel: a.getAttribute('rel') || '',
                  };
                })()
                """
            )
            assert attrs is not None, "Missing a.btn-elal-book[data-elal-book-link='true']"
            assert attrs["tagName"] == "A"
            assert attrs["href"].startswith("https://www.google.com/travel/flights"), attrs
            assert attrs["target"] == "_blank", attrs
            assert "noopener" in attrs["rel"] and "noreferrer" in attrs["rel"], attrs

            # Verify Ctrl-click and Meta-click are NOT prevented and do NOT open the handoff modal
            for mod_name, mod_key in (("ctrlKey", "ctrlKey"), ("metaKey", "metaKey")):
                res = browser.eval(
                    f"""
                    (() => {{
                      const a = document.querySelector('#proposals-container a.btn-elal-book[data-elal-book-link="true"]');
                      let defaultPreventedBeforeSpy = null;
                      const spy = (ev) => {{
                        defaultPreventedBeforeSpy = ev.defaultPrevented;
                        ev.preventDefault(); // prevent real tab navigation during test
                      }};
                      document.addEventListener('click', spy);
                      const ev = new MouseEvent('click', {{bubbles: true, cancelable: true, button: 0, {mod_key}: true}});
                      a.dispatchEvent(ev);
                      document.removeEventListener('click', spy);
                      const modalOpen = Boolean(document.querySelector('#booking-handoff-modal.is-open'));
                      return {{defaultPreventedBeforeSpy, modalOpen}};
                    }})()
                    """
                )
                assert res["defaultPreventedBeforeSpy"] is False, f"{mod_name}-click was unexpectedly blocked: {res}"
                assert res["modalOpen"] is False, f"{mod_name}-click must not open handoff modal: {res}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f3_cta_attrs")


def test_t1_f3_booking_modal_step1_mentions_google_flights_and_uses_one_passenger_copy() -> None:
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
            modal_state = browser.eval(
                """
                (() => {
                  const m = document.querySelector('#booking-handoff-modal');
                  const step1 = m?.querySelector('#booking-handoff-steps .handoff-step:first-child')?.textContent || '';
                  const singleBtn = (m?.querySelector('#btn-handoff-book-single')?.textContent || '').trim();
                  const fullBtn = (m?.querySelector('#btn-handoff-book-full')?.textContent || '').trim();
                  const ctaTexts = Array.from(m?.querySelectorAll('a[data-handoff-cta]') || []).map((a) => (a.textContent || '').trim());
                  return {
                    step1,
                    singleBtn,
                    fullBtn,
                    ctaTexts,
                    bodyText: m?.innerText || '',
                  };
                })()
                """
            )
            assert "Google Flights" in modal_state["step1"], f"Step 1 must clarify transition via Google Flights: {modal_state}"
            assert "נוסע 1" in modal_state["singleBtn"] and "מבוגר 1" not in modal_state["bodyText"], modal_state
            assert all("Google Flights" not in t for t in modal_state["ctaTexts"]), modal_state
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f3_modal_step1")


def test_t1_f3_booking_modal_omits_copy_and_elal_home_buttons() -> None:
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

            omitted = browser.eval(
                """
                ({
                  copyCount: document.querySelectorAll('#btn-handoff-copy-flights').length,
                  elalHomeCount: document.querySelectorAll('#btn-handoff-elal-home').length,
                })
                """
            )
            assert omitted["copyCount"] == 0, f"#btn-handoff-copy-flights must be removed: {omitted}"
            assert omitted["elalHomeCount"] == 0, f"#btn-handoff-elal-home must be removed: {omitted}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f3_modal_omitted")


def test_t1_f3_alternative_strategies_rendered_conditionally_in_card_dom() -> None:
    with M7TestEnv() as env:
        # User A: 4-pax unverified FULL_BONUS with SPLIT_CABIN_BONUS alternative
        user4, _ = env.make_user_client(
            "alt4.user@gmail.com",
            profile={
                "adults_count": 2,
                "matmid_points_balance": 200000,
                "children": [{"child_age_years": 8}, {"child_age_years": 6}],
            },
        )
        # User B: 2-pax verified FULL_BONUS with alternative_strategies == []
        user2, _ = env.make_user_client(
            "alt2.user@gmail.com",
            profile={"adults_count": 2, "matmid_points_balance": 200000, "children": []},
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
                client=user4,
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            # 1) 4-pax user keeps single deduped card WITHOUT cluttering .proposal-alt-strategies chips
            browser.inject_session_cookie(base_url, user4)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "alt4.user@gmail.com")
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            alt_4 = browser.eval(
                """
                (() => {
                  const cards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  const blocks = Array.from(document.querySelectorAll('#proposals-container .proposal-alt-strategies'));
                  const chips = Array.from(document.querySelectorAll('#proposals-container .alt-strategy-chip'));
                  return {
                    cardCount: cards.length,
                    blockCount: blocks.length,
                    chipCount: chips.length,
                  };
                })()
                """
            )
            assert alt_4["cardCount"] == 1, f"Expected 1 deduplicated FCO card for 4 pax, got {alt_4}"
            assert alt_4["blockCount"] == 0 and alt_4["chipCount"] == 0, (
                f"Expected .proposal-alt-strategies / .alt-strategy-chip to be omitted from card DOM: {alt_4}"
            )

            # 2) 2-pax verified user also has NO .proposal-alt-strategies block in DOM
            browser.clear_cookies()
            browser.inject_session_cookie(base_url, user2)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "alt2.user@gmail.com")
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            alt_2 = browser.eval(
                """
                ({
                  cardCount: document.querySelectorAll('#proposals-container .proposal-card').length,
                  blockCount: document.querySelectorAll('#proposals-container .proposal-alt-strategies').length,
                  chipCount: document.querySelectorAll('#proposals-container .alt-strategy-chip').length,
                })
                """
            )
            assert alt_2["cardCount"] == 1, alt_2
            assert alt_2["blockCount"] == 0 and alt_2["chipCount"] == 0, (
                f"Verified 2-pax card must NOT render .proposal-alt-strategies: {alt_2}"
            )
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f3_alt_strategies_dom")


# ===========================================================================
# F4: CTOS Formula + Breakdown + Climate Semantics + Tooltip (6 tests)
# ===========================================================================
def test_t1_f4_any_mode_ctos_differentiates_destinations_by_wss_in_january() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        for dest in ("DXB", "FCO", "WAW"):
            assert sync_dest_roundtrip(env, dest, JAN_DEP, JAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["DXB", "FCO", "WAW"],
            JAN_DEP,
            JAN_RET,
            extra={"preferred_vacation_types": []},
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        p_dxb = find_proposal_by_dest(proposals, "DXB")
        p_fco = find_proposal_by_dest(proposals, "FCO")
        p_waw = find_proposal_by_dest(proposals, "WAW")

        c_dxb = float(p_dxb["combined_trip_optimization_score"])
        c_fco = float(p_fco["combined_trip_optimization_score"])
        c_waw = float(p_waw["combined_trip_optimization_score"])
        assert c_dxb > c_fco > c_waw, (
            f"Expected CTOS(DXB) > CTOS(FCO) > CTOS(WAW) in Jan ANY mode, got DXB={c_dxb}, FCO={c_fco}, WAW={c_waw}"
        )
        assert (c_dxb - c_waw) >= 5.0, (
            f"Expected meaningful CTOS spread (>=5 pts) between DXB and WAW in January, got {c_dxb - c_waw:.2f}"
        )


def test_t1_f4_any_mode_exact_ctos_formula_breakdown_and_explanation_he() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert sync_dest_roundtrip(env, "DXB", JAN_DEP, JAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        assert sync_dest_roundtrip(env, "WAW", JAN_DEP, JAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["DXB", "WAW"],
            JAN_DEP,
            JAN_RET,
            extra={"preferred_vacation_types": ["ANY"]},
        )
        assert resp.status_code == 200, resp.text
        for dest in ("DXB", "WAW"):
            prop = find_proposal_by_dest(resp.json()["proposals"], dest)
            bd = prop.get("ctos_breakdown")
            assert isinstance(bd, dict), f"Missing ctos_breakdown on {dest}: {prop.keys()}"
            assert bd.get("mode") == "ANY_WITH_CLIMATE", f"Wrong breakdown mode for {dest}: {bd}"
            assert abs(float(bd["calendar_weight"]) - 0.45) < 1e-6, bd
            assert abs(float(bd["flight_weight"]) - 0.40) < 1e-6, bd
            assert abs(float(bd["weather_weight"]) - 0.15) < 1e-6, bd
            assert float(bd.get("weather_penalty", 0.0)) == 0.0, bd

            has_val = float(bd["calendar_score"])
            fbvs_val = float(bd["flight_score"])
            wss_val = float(bd["weather_score"])
            expected_ctos = round(max(0.0, min(100.0, 0.45 * has_val + 0.40 * fbvs_val + 0.15 * wss_val)), 1)
            actual_ctos = float(prop["combined_trip_optimization_score"])
            assert abs(actual_ctos - expected_ctos) <= 0.11, (
                f"{dest}: CTOS {actual_ctos} != formula {expected_ctos} (bd={bd})"
            )
            assert abs(float(bd["total_score"]) - actual_ctos) <= 0.11, bd
            assert bd.get("formula_he") and bd.get("formula_en"), bd
            assert bd.get("calendar_label_he") and bd.get("calendar_label_en"), bd

            expl_he = str(prop.get("explanation_summary_he") or "")
            assert any(tok in expl_he for tok in ("אקלים", "מזג אוויר", "15%")), (
                f"explanation_summary_he in ANY mode must mention climate component: {expl_he!r}"
            )


def test_t1_f4_snow_and_ski_style_mismatch_dxb_vs_zrh_score() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert sync_dest_roundtrip(env, "DXB", JAN_DEP, JAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        assert sync_dest_roundtrip(env, "ZRH", JAN_DEP, JAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["DXB", "ZRH"],
            JAN_DEP,
            JAN_RET,
            extra={
                "preferred_vacation_types": ["SNOW_AND_SKI"],
                "weather_filter_mode": "SOFT_PRIORITIZE",
            },
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        p_dxb = find_proposal_by_dest(proposals, "DXB")
        p_zrh = find_proposal_by_dest(proposals, "ZRH")

        assert p_dxb.get("climate_data_available") is True
        assert p_dxb.get("climate_display_status") == "STYLE_MISMATCH", p_dxb
        lbl_he = str(p_dxb.get("climate_status_label_he") or "")
        lbl_en = str(p_dxb.get("climate_status_label_en") or "")
        assert "סקי" in lbl_he, f"Expected ski mismatch label in Hebrew, got {lbl_he!r}"
        assert not has_zero_of_100(lbl_he) and not has_zero_of_100(lbl_en)
        assert len(lbl_en) >= 3, f"Expected non-empty English mismatch label, got {lbl_en!r}"

        assert p_zrh.get("climate_data_available") is True
        assert p_zrh.get("climate_display_status") == "SCORE", p_zrh
        assert p_zrh.get("climate_status_label_he") is None
        assert float(p_zrh.get("weather_suitability_score") or 0) >= 70.0


def test_t1_f4_winter_festive_style_mismatch_dxb_vs_vie_score() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert sync_dest_roundtrip(env, "DXB", DEC_DEP, DEC_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        assert sync_dest_roundtrip(env, "VIE", DEC_DEP, DEC_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200

        resp = env.search_explicit(
            guest,
            ["DXB", "VIE"],
            DEC_DEP,
            DEC_RET,
            extra={
                "preferred_vacation_types": ["WINTER_FESTIVE"],
                "weather_filter_mode": "SOFT_PRIORITIZE",
            },
        )
        assert resp.status_code == 200, resp.text
        proposals = resp.json().get("proposals", [])
        p_dxb = find_proposal_by_dest(proposals, "DXB")
        p_vie = find_proposal_by_dest(proposals, "VIE")

        assert p_dxb.get("climate_data_available") is True
        assert p_dxb.get("climate_display_status") == "STYLE_MISMATCH", p_dxb
        lbl_he = str(p_dxb.get("climate_status_label_he") or "")
        assert any(w in lbl_he for w in ("שווקי", "חורף", "לא בעונה", "לא מתאים")), (
            f"Expected festive mismatch Hebrew label, got {lbl_he!r}"
        )
        assert p_dxb.get("climate_status_label_en")

        assert p_vie.get("climate_data_available") is True
        assert p_vie.get("climate_display_status") == "SCORE", p_vie
        assert float(p_vie.get("weather_suitability_score") or 0) >= 75.0


def test_t1_f4_uncatalogued_zzz_missing_data_and_no_climate_fallback() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        seed_uncatalogued_roundtrip(env.db_path, dest="ZZZ", dep_date=CLEAN_DEP, ret_date=CLEAN_RET)

        resp = env.search_explicit(guest, ["ZZZ"], CLEAN_DEP, CLEAN_RET)
        assert resp.status_code == 200, resp.text
        prop = find_proposal_by_dest(resp.json()["proposals"], "ZZZ")

        assert prop.get("climate_data_available") is False, f"ZZZ must report climate_data_available=False: {prop}"
        assert prop.get("climate_display_status") == "MISSING_DATA", prop
        assert prop.get("climate_status_label_he") is None
        assert prop.get("climate_status_label_en") is None
        wm = prop.get("weather_metrics") or {}
        if isinstance(wm, dict) and wm:
            assert wm.get("climate_data_available") is False
            assert wm.get("destination_iata", "ZZZ") != "FCO", f"ZZZ must never fall back to fake FCO weather: {wm}"

        bd = prop.get("ctos_breakdown") or {}
        assert bd.get("mode") == "NO_CLIMATE_DATA", f"Expected NO_CLIMATE_DATA mode for ZZZ, got {bd}"
        assert abs(float(bd["calendar_weight"]) - 0.55) < 1e-6, bd
        assert abs(float(bd["flight_weight"]) - 0.45) < 1e-6, bd
        assert float(bd.get("weather_weight", 0.0)) == 0.0, bd
        expected_ctos = round(0.55 * float(bd["calendar_score"]) + 0.45 * float(bd["flight_score"]), 1)
        assert abs(float(prop["combined_trip_optimization_score"]) - expected_ctos) <= 0.11


def test_t1_f4_desktop_ctos_badge_interactive_kpi_tooltip_no_title() -> None:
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
            tip_sel = f"{badge_sel} .kpi-tooltip"
            browser.wait_until(f"window.__fvpTest.vis({json.dumps(badge_sel)})", "visible .stub-ctos-badge", timeout_ms=8000)

            meta = browser.eval(
                f"""
                (() => {{
                  const b = document.querySelector({json.dumps(badge_sel)});
                  const t = b && b.querySelector('.kpi-tooltip');
                  return {{
                    hasTitleAttr: b.hasAttribute('title'),
                    role: b.getAttribute('role'),
                    tabIndex: b.getAttribute('tabindex'),
                    ariaExpanded: b.getAttribute('aria-expanded'),
                    rating10: b.getAttribute('data-rating-10'),
                    ratingWord: (b.querySelector('.stub-ctos-word')?.textContent || '').trim(),
                    hasTooltip: Boolean(t),
                    tooltipRole: t ? t.getAttribute('role') : null,
                  }};
                }})()
                """
            )
            assert meta["hasTitleAttr"] is False, f".stub-ctos-badge must NOT have static title attribute: {meta}"
            assert meta["role"] == "button", meta
            assert meta["tabIndex"] == "0", meta
            assert meta["rating10"] is not None and 1.0 <= float(meta["rating10"]) <= 10.0, (
                f"Expected 1-10 data-rating-10 inside .stub-ctos-badge: {meta}"
            )
            assert meta["ratingWord"] in ("מעולה", "טוב מאוד", "טוב", "בסיסי"), (
                f"Expected rating tier word inside .stub-ctos-badge: {meta}"
            )
            assert meta["hasTooltip"] is True and meta["tooltipRole"] == "tooltip", meta

            # 1) Hover opens tooltip and stays within viewport
            cdp_hover_selector(browser, badge_sel, after_ms=250)
            assert browser.vis(tip_sel), "Hover on .stub-ctos-badge did not show .kpi-tooltip"
            tip_rect = browser.rect(tip_sel)
            assert tip_rect and tip_rect["x"] >= 0 and tip_rect["right"] <= 1440, f"Tooltip out of bounds: {tip_rect}"
            tip_text = browser.text(tip_sel)
            has_climate_cue = any(k in tip_text for k in ("אקלים", "15%", "WSS"))
            has_calendar_or_flight_cue = any(k in tip_text for k in ("בונוס", "מושב", "40%", "חופש", "45%"))
            assert has_climate_cue and has_calendar_or_flight_cue, (
                f"Tooltip must detail BOTH climate and calendar/flight CTOS components: {tip_text!r}"
            )
            cdp_move_mouse(browser, 10, 10, after_ms=200)

            # 2) Keyboard focus + Enter / Space + Escape
            browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.focus(); true")
            browser.pump(120)
            browser.real_key("Enter", after_ms=200)
            assert browser.vis(tip_sel), "Enter on focused .stub-ctos-badge must open .kpi-tooltip"
            cdp_move_mouse(browser, 10, 10, after_ms=100)
            browser.real_key("Escape", after_ms=200)
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"
            assert not browser.vis(tip_sel), "Escape after Enter must visually dismiss .kpi-tooltip"

            browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.focus(); true")
            cdp_press_space(browser, after_ms=200)
            assert browser.vis(tip_sel), "Space on focused .stub-ctos-badge must open .kpi-tooltip"
            cdp_move_mouse(browser, 10, 10, after_ms=100)
            browser.real_key("Escape", after_ms=200)
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"
            assert not browser.vis(tip_sel), "Escape after Space must visually dismiss .kpi-tooltip"

            # 3) Click opens & outside click closes
            browser.real_click(badge_sel, after_ms=220)
            assert browser.vis(tip_sel), "Click on .stub-ctos-badge must open .kpi-tooltip"
            browser.real_click("#zone-results-title", after_ms=220)
            assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"
            assert not browser.vis(tip_sel), "Outside click must visually dismiss .kpi-tooltip"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f4_desktop_tooltip")


# ===========================================================================
# F5: Left-Aligned Menus & Clear Back-to-Search Navigation (5 browser tests)
# ===========================================================================
def test_t1_f5_desktop_zone_nav_left_aligned_in_rtl() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)

            assert_desktop_zone_nav_left_aligned(browser, 1440, context="t1_f5 .desktop-zone-nav")
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f5_nav_left")


def test_t1_f5_desktop_calendar_popup_left_aligned_in_rtl() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(
            "cal.moe.t1@gmail.com",
            profile={"adults_count": 2, "children": [{"child_name": "נועם", "child_age_years": 9}]},
        )
        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "cal.moe.t1@gmail.com")

            toggle_calendar_via_ui(browser, after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#zone-calendar')",
                "#zone-calendar open",
                timeout_ms=8000,
            )
            assert_calendar_geometry(
                browser,
                vw=1440,
                vh=900,
                expected_dir="rtl",
                expect_left_aligned=True,
                expect_dual_columns=True,
                context="t1_f5_calendar_left",
            )
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f5_calendar_left")


def test_t1_f5_favorites_workspace_m6_back_to_search_button_returns_home() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("nav.fav@gmail.com")
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=user).status_code == 200
        prop = env.search_explicit(user, ["FCO"], CLEAN_DEP, CLEAN_RET).json()["proposals"][0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "nav.fav@gmail.com")

            open_favorites_view(browser)
            browser.wait_until(
                "window.__fvpTest.vis('#m6-btn-back-to-search')",
                "visible #m6-btn-back-to-search in Favorites",
                timeout_ms=8000,
            )
            assert browser.eval("document.body.classList.contains('m6-dedicated-active')") is True
            browser.real_click("#m6-btn-back-to-search", after_ms=350)
            browser.wait_until(
                "!document.body.classList.contains('m6-dedicated-active') && window.__fvpTest.vis('#dashboard-shell')",
                "returned to search dashboard from Favorites",
                timeout_ms=8000,
            )
            assert "view=favorites" not in str(browser.eval("window.location.href"))
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f5_fav_back")


def test_t1_f5_hunter_workspace_back_to_search_and_no_header_duplicate() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("nav.hunter@gmail.com")
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "nav.hunter@gmail.com")

            open_hunter_view(browser)
            assert not browser.vis("#btn-header-back-to-search"), "#btn-header-back-to-search must not exist in top header"
            browser.wait_until(
                "window.__fvpTest.vis('#m6-btn-back-to-search')",
                "visible #m6-btn-back-to-search in Hunter view",
                timeout_ms=8000,
            )
            browser.real_click("#m6-btn-back-to-search", after_ms=350)
            browser.wait_until(
                "!document.body.classList.contains('m6-dedicated-active') && window.__fvpTest.vis('#dashboard-shell')",
                "returned to search dashboard via #m6-btn-back-to-search",
                timeout_ms=8000,
            )
            assert "view=hunter" not in str(browser.eval("window.location.href"))
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f5_hunter_back")


def test_t1_f5_header_brand_click_from_dedicated_view_returns_to_search() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("nav.brand@gmail.com")
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser, "nav.brand@gmail.com")

            open_favorites_view(browser)
            assert browser.eval("document.body.classList.contains('m6-dedicated-active')") is True
            browser.real_click("#header-brand .brand-emblem", after_ms=350)
            browser.wait_until(
                "!document.body.classList.contains('m6-dedicated-active') && window.__fvpTest.vis('#dashboard-shell')",
                "returned to search dashboard by clicking #header-brand .brand-emblem",
                timeout_ms=8000,
            )
            assert "view=favorites" not in str(browser.eval("window.location.href"))
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f5_brand_back")


# ===========================================================================
# F6: Responsive RTL / Frontend-Design Integrity & Screenshots (5 tests)
# ===========================================================================
def test_t1_f6_service_worker_cache_bumped_to_v5() -> None:
    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        status, body = http_get_text(base_url, "/sw.js")
        assert status == 200, f"GET /sw.js returned {status}"
        assert "family-vacation-planner-v36" in body, f"Expected CACHE_NAME 'family-vacation-planner-v36' in /sw.js:\n{body[:400]}"


def test_t1_f6_rtl_hebrew_default_and_locale_toggle_to_ltr_english() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="t1_f6_default_he")

            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            toggle_locale_via_ui(browser, after_ms=350)
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="t1_f6_toggled_en")

            en_cta = browser.text("#proposals-container a.btn-elal-book")
            assert "Continue to Booking" in en_cta and "Google Flights" not in en_cta, (
                f"Expected clean English booking CTA without Google Flights, got {en_cta!r}"
            )


def test_t1_f6_responsive_viewports_zero_overflow_and_zero_js_errors() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            for vw, vh, is_mob, label in (
                (1440, 900, False, "desktop_1440"),
                (768, 1024, False, "tablet_768"),
                (390, 844, True, "mobile_390"),
            ):
                browser.set_viewport(vw, vh, mobile=is_mob)
                browser.pump(250)
                cdp_settle_and_assert_clean(browser, expected_dir="rtl", context=f"t1_f6_{label}")


def test_t1_f6_frontend_design_tokens_and_honest_copy_in_rendered_dom() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            audit = browser.eval(
                """
                (() => {
                  const bodyCs = getComputedStyle(document.body);
                  const headerCs = getComputedStyle(document.querySelector('#app-header'));
                  const card = document.querySelector('#proposals-container .proposal-card');
                  const footer = document.querySelector('#footer-elal-disclaimer');
                  const resultsText = (document.querySelector('#proposals-container')?.textContent || '');
                  return {
                    fontFamily: bodyCs.fontFamily || '',
                    headerBg: headerCs.backgroundColor || '',
                    hasCard: Boolean(card),
                    footerDisclaimerVis: Boolean(footer && window.__fvpTest.vis(footer)),
                    hasOldCtaCopy: resultsText.includes('להזמנת טיסת אל על'),
                    hasFreshnessBanner: Boolean(document.querySelector('#inventory-freshness-banner')),
                  };
                })()
                """
            )
            assert audit["hasCard"] is True
            assert any(f in audit["fontFamily"] for f in ("Heebo", "Rubik", "Inter", "Plus Jakarta Sans")), (
                f"Expected bespoke typography tokens in body fontFamily: {audit['fontFamily']!r}"
            )
            assert audit["footerDisclaimerVis"] is True, "Non-affiliation disclaimer must remain visible"
            assert audit["hasOldCtaCopy"] is False, "Old misleading EL AL CTA label leaked into rendered DOM"
            assert audit["hasFreshnessBanner"] is True, "Missing #inventory-freshness-banner in rendered DOM"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f6_design_tokens")


def test_t1_f6_screenshot_capture_writes_valid_png_via_env_dir() -> None:
    with M7TestEnv() as env:
        shot_dir = env.db_path.parent / "t1_f6_shots"
        shot_dir.mkdir(parents=True, exist_ok=True)
        with EnvGuard({"FVP_E2E_SCREENSHOT_DIR": str(shot_dir)}):
            base_url, _ = env.start_live_server()
            with ChromeCDPSession(width=1440, height=900) as browser:
                browser.navigate(f"{base_url}/")
                wait_spa_boot(browser)
                cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="t1_f6_shot")
                out_path = browser.capture_screenshot("t1_f6_smoke_capture")
                assert out_path is not None and out_path.exists(), "capture_screenshot did not write file"
                assert out_path.name == "t1_f6_smoke_capture.png", f"Unexpected filename: {out_path.name}"
                raw = out_path.read_bytes()
                assert raw.startswith(b"\x89PNG\r\n\x1a\n"), "Captured file is not a valid PNG"
                assert len(raw) > 10_000, f"Captured PNG unexpectedly tiny ({len(raw)} bytes)"

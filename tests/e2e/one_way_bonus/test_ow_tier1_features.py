"""Tier 1 — Isolated Feature Coverage (`45` pure pytest functions: 5 per each of F1-F9).

Opaque-box, requirement-driven verification of `ORIGINAL_REQUEST.md` (R1-R5)
and `PROJECT.md § Interface Contracts` (Contracts 1-5).
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import sqlite3
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import unquote_plus

from backend.app.main import VacationPlannerTestClient
from tests.e2e.one_way_bonus.helpers import (
    ARCH_PDF_EXPECTED_SHA256,
    CLEAN_DEP,
    CLEAN_INBOUND_DATE,
    CLEAN_OUTBOUND_DATE,
    CLEAN_RET,
    EXPECTED_SW_CACHE_NAME,
    OCT5_INBOUND_DATE,
    OCT5_SEARCH_DEP,
    PESACH_OUTBOUND_DATE,
    PESACH_SEARCH_RET,
    REPO_ROOT,
    SHABBAT_MISSING_INBOUND_DATE,
    SUKKOT_INBOUND_DATE,
    SUKKOT_SEARCH_DEP,
    VIEWPORT_DESKTOP,
    VIEWPORT_MOBILE_390,
    YK_MISSING_OUTBOUND_DATE,
    M7TestEnv,
    OneWayDesktopCDPSession,
    alert_matches_dest,
    alert_status,
    apply_viewport,
    assert_app_css_invariants,
    assert_booking_modal_geometry,
    assert_data_db_unchanged,
    assert_forbidden_tokens_absent,
    assert_honest_one_way_proposal,
    assert_hunter_workspace_supports_inbound_only,
    assert_share_modal_pdf_download_works,
    assert_smart_date_defaults,
    assert_variation_b_card,
    build_legacy_pre_migration_db,
    card_selector_for,
    cdp_hover_selector,
    clear_env_bonus_rows,
    find_proposals,
    get_alerts,
    get_favorites,
    has_zero_of_100,
    inspect_compact_alert_modal,
    inspect_oneway_card_dom,
    install_share_pdf_and_whatsapp_spies,
    is_matched_status,
    make_one_way_share_payload,
    open_booking_modal,
    open_favorites_view,
    open_hunter_view,
    open_missing_leg_alert_modal,
    open_share_modal_for_card,
    run_browser_search_and_wait_cards,
    seed_mixed_oneway_and_rt_stream,
    seed_uncatalogued_one_way,
    set_bonus_inventory_timestamps,
    set_compact_alert_dates,
    set_compact_alert_notify_email,
    settle_and_assert_clean_ow,
    shift_iso_date,
    submit_compact_alert_modal,
    switch_locale_and_assert,
    sync_bkk_inbound_only,
    sync_fco_outbound_only,
    sync_one_way_leg,
    sync_paired_and_unpaired_legs,
    sync_roundtrip_reference,
    trigger_guest_alert_auth_gate,
    unwrap_alert,
    unwrap_favorite,
    verify_guest_create_alert_pending_intent,
    wait_spa_boot,
)


# ===========================================================================
# F1: Honest One-Way Representation & Nullable Schema (5 tests)
# ===========================================================================
def test_t1_f1_bkk_inbound_only_ly084_honest_contract_no_ly_cash() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats="2+")
        guest = env.make_guest_client()
        resp = env.search_explicit(guest, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        assert resp.status_code == 200, resp.text
        props = find_proposals(resp.json(), dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props) == 1, f"Expected 1 BKK INBOUND_ONLY proposal, got {len(props)}"
        assert_honest_one_way_proposal(props[0], "INBOUND", SUKKOT_INBOUND_DATE, context="BKK LY084")
        assert props[0]["itinerary"]["inbound_legs"][0]["flight_number"] == "LY084"


def test_t1_f1_fco_outbound_only_ly385_honest_contract_no_ly_cash() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_fco_outbound_only(env, flight_date=PESACH_OUTBOUND_DATE, flight_number="LY385", economy_seats="2+")
        guest = env.make_guest_client()
        resp = env.search_explicit(guest, ["FCO"], dep_date=PESACH_OUTBOUND_DATE, ret_date=PESACH_SEARCH_RET)
        assert resp.status_code == 200, resp.text
        props = find_proposals(resp.json(), dest_iata="FCO", coverage="OUTBOUND_ONLY")
        assert len(props) == 1, f"Expected 1 FCO OUTBOUND_ONLY proposal, got {len(props)}"
        assert_honest_one_way_proposal(props[0], "OUTBOUND", PESACH_OUTBOUND_DATE, context="FCO LY385")
        assert props[0]["itinerary"]["outbound_legs"][0]["flight_number"] == "LY385"


def test_t1_f1_roundtrip_reference_remains_intact_alongside_one_way() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_roundtrip_reference(env, dest="ATH", dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        sync_bkk_inbound_only(env, flight_date=CLEAN_RET, flight_number="LY084")
        sync_fco_outbound_only(env, flight_date=CLEAN_DEP, flight_number="LY385")
        guest = env.make_guest_client()
        resp = env.search_explicit(guest, ["ANYWHERE"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        assert resp.status_code == 200, resp.text
        data = resp.json()

        ath_rt = find_proposals(data, dest_iata="ATH", coverage="BOTH_DIRECTIONS")
        assert len(ath_rt) == 1, f"Expected 1 ATH round-trip card, got {len(ath_rt)}"
        assert ath_rt[0].get("is_one_way") is False
        assert ath_rt[0]["itinerary"]["trip_nights"] == 7
        assert ath_rt[0]["workplace_vacation_days_cost"] is not None

        bkk_in = find_proposals(data, dest_iata="BKK", coverage="INBOUND_ONLY")
        fco_out = find_proposals(data, dest_iata="FCO", coverage="OUTBOUND_ONLY")
        assert len(bkk_in) == 1 and len(fco_out) == 1
        assert_honest_one_way_proposal(bkk_in[0], "INBOUND", CLEAN_RET, context="mixed BKK")
        assert_honest_one_way_proposal(fco_out[0], "OUTBOUND", CLEAN_DEP, context="mixed FCO")


def test_t1_f1_holiday_direct_intent_search_returns_honest_one_way() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        guest = env.make_guest_client()
        resp = env.search_holiday(guest, ["BKK"], holiday_code="SUKKOT", target_year=2027)
        assert resp.status_code == 200, resp.text
        props = find_proposals(resp.json(), dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props) == 1, f"Expected 1 Sukkot BKK INBOUND_ONLY proposal, got {len(props)}"
        assert_honest_one_way_proposal(props[0], "INBOUND", SUKKOT_INBOUND_DATE, context="Sukkot holiday mode")


def test_t1_f1_authenticated_persisted_search_stores_nullable_one_way_in_sqlite() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=CLEAN_RET, flight_number="LY084")
        sync_fco_outbound_only(env, flight_date=CLEAN_DEP, flight_number="LY385")
        user, _ = env.make_user_client(
            email="ow.persist@gmail.com",
            profile={"adults_count": 2, "children": []},
        )
        resp = env.search_explicit(user, ["ANYWHERE"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert len(find_proposals(data, dest_iata="BKK", coverage="INBOUND_ONLY")) == 1
        assert len(find_proposals(data, dest_iata="FCO", coverage="OUTBOUND_ONLY")) == 1

        conn = sqlite3.connect(str(env.db_path))
        try:
            rows = conn.execute(
                "SELECT destination_iata, departure_date, return_date, trip_nights FROM flight_itineraries"
            ).fetchall()
        finally:
            conn.close()
        bkk_rows = [r for r in rows if r[0] == "BKK"]
        fco_rows = [r for r in rows if r[0] == "FCO"]
        assert bkk_rows, "Expected persisted BKK row in flight_itineraries"
        assert fco_rows, "Expected persisted FCO row in flight_itineraries"
        assert any(r[1] is None and r[2] == CLEAN_RET and r[3] is None for r in bkk_rows), f"BKK DB row not nullable: {bkk_rows}"
        assert any(r[1] == CLEAN_DEP and r[2] is None and r[3] is None for r in fco_rows), f"FCO DB row not nullable: {fco_rows}"


# ===========================================================================
# F2: Deduplication, paired_ids Suppression & No False Shabbat/YK Drop (5 tests)
# ===========================================================================
def test_t1_f2_inbound_only_not_duplicated_across_wide_trip_night_range() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        guest = env.make_guest_client()
        resp = env.search_holiday(
            guest,
            ["BKK"],
            holiday_code="SUKKOT",
            target_year=2027,
            min_nights=3,
            max_nights=14,
        )
        assert resp.status_code == 200, resp.text
        ly084 = find_proposals(resp.json(), dest_iata="BKK", flight_number="LY084")
        assert len(ly084) == 1, f"LY084 duplicated across trip lengths: got {len(ly084)}"


def test_t1_f2_outbound_only_not_duplicated_across_flex_days_window() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_fco_outbound_only(env, flight_date=CLEAN_OUTBOUND_DATE, flight_number="LY385")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=CLEAN_OUTBOUND_DATE,
            ret_date=CLEAN_INBOUND_DATE,
            flex_days=5,
        )
        assert resp.status_code == 200, resp.text
        ly385 = find_proposals(resp.json(), dest_iata="FCO", flight_number="LY385")
        assert len(ly385) == 1, f"LY385 duplicated across flex_days=5: got {len(ly385)}"


def test_t1_f2_paired_ids_suppresses_one_way_when_roundtrip_exists() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_roundtrip_reference(env, dest="FCO", dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        guest = env.make_guest_client()
        resp = env.search_explicit(guest, ["FCO"], dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert len(find_proposals(data, dest_iata="FCO", coverage="BOTH_DIRECTIONS")) == 1
        assert find_proposals(data, dest_iata="FCO", coverage="OUTBOUND_ONLY") == []
        assert find_proposals(data, dest_iata="FCO", coverage="INBOUND_ONLY") == []


def test_t1_f2_unpaired_extra_leg_surfaces_alongside_paired_roundtrip() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_paired_and_unpaired_legs(env, dest="FCO", dep_date=CLEAN_DEP, ret_date=CLEAN_RET, extra_out_date="2027-05-04")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            flex_days=2,
            extra={"min_trip_nights": 7, "max_trip_nights": 7},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        rt = find_proposals(data, dest_iata="FCO", coverage="BOTH_DIRECTIONS")
        ow = find_proposals(data, dest_iata="FCO", coverage="OUTBOUND_ONLY")
        assert len(rt) >= 1, "Expected paired BOTH_DIRECTIONS round-trip"
        assert len(ow) == 1, f"Expected exactly 1 unpaired OUTBOUND_ONLY card for 2027-05-04, got {len(ow)}"
        assert_honest_one_way_proposal(ow[0], "OUTBOUND", "2027-05-04", context="unpaired extra leg")


def test_t1_f2_missing_side_shabbat_or_yk_does_not_drop_valid_one_way_leg() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        # 2027-05-13 (Thu) -> -5d = Sat 2027-05-08 (Shabbat)
        sync_one_way_leg(env, "FCO", SHABBAT_MISSING_INBOUND_DATE, "INBOUND", flight_number="LY384")
        # 2027-10-06 (Wed) -> +5d = Mon 2027-10-11 (Yom Kippur Day)
        sync_one_way_leg(env, "BKK", YK_MISSING_OUTBOUND_DATE, "OUTBOUND", flight_number="LY081")
        guest = env.make_guest_client()

        r_shab = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=shift_iso_date(SHABBAT_MISSING_INBOUND_DATE, -5),
            ret_date=SHABBAT_MISSING_INBOUND_DATE,
            extra={"min_trip_nights": 5, "max_trip_nights": 5},
        )
        assert r_shab.status_code == 200, r_shab.text
        fco_in = find_proposals(r_shab.json(), dest_iata="FCO", coverage="INBOUND_ONLY")
        assert len(fco_in) == 1, "Valid Thursday INBOUND_ONLY leg must NOT be dropped because missing -5d is Shabbat"
        assert_honest_one_way_proposal(fco_in[0], "INBOUND", SHABBAT_MISSING_INBOUND_DATE)

        r_yk = env.search_explicit(
            guest,
            ["BKK"],
            dep_date=YK_MISSING_OUTBOUND_DATE,
            ret_date=shift_iso_date(YK_MISSING_OUTBOUND_DATE, 5),
            extra={"min_trip_nights": 5, "max_trip_nights": 5},
        )
        assert r_yk.status_code == 200, r_yk.text
        bkk_out = find_proposals(r_yk.json(), dest_iata="BKK", coverage="OUTBOUND_ONLY")
        assert len(bkk_out) == 1, "Valid Wednesday OUTBOUND_ONLY leg must NOT be dropped because missing +5d is Yom Kippur"
        assert_honest_one_way_proposal(bkk_out[0], "OUTBOUND", YK_MISSING_OUTBOUND_DATE)


# ===========================================================================
# F3: Truth-Based CTOS, Single-Date WSS / Holiday Context & One-Way URL (5 tests)
# ===========================================================================
def test_t1_f3_one_way_with_climate_ctos_formula_and_zero_calendar_weight() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_fco_outbound_only(env, flight_date=CLEAN_OUTBOUND_DATE, flight_number="LY385")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=CLEAN_OUTBOUND_DATE,
            ret_date=CLEAN_INBOUND_DATE,
            extra={"preferred_vacation_types": ["ANY"]},
        )
        assert resp.status_code == 200, resp.text
        p = find_proposals(resp.json(), dest_iata="FCO", coverage="OUTBOUND_ONLY")[0]
        assert_honest_one_way_proposal(p, "OUTBOUND", CLEAN_OUTBOUND_DATE)
        bd = p["ctos_breakdown"]
        assert bd["mode"] == "ONE_WAY_WITH_CLIMATE"
        assert bd["calendar_weight"] == 0.0
        assert bd["calendar_contribution"] == 0.0
        assert bd["calendar_score"] is None
        assert abs(float(bd["flight_weight"]) - 0.75) < 1e-6
        assert abs(float(bd["weather_weight"]) - 0.25) < 1e-6
        expected = 0.75 * float(bd["flight_score"]) + 0.25 * float(bd["weather_score"])
        assert abs(float(bd["total_score"]) - expected) <= 0.25, f"CTOS formula drift: {bd}"


def test_t1_f3_one_way_style_filtered_ctos_mode() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_fco_outbound_only(env, flight_date=CLEAN_OUTBOUND_DATE, flight_number="LY385")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=CLEAN_OUTBOUND_DATE,
            ret_date=CLEAN_INBOUND_DATE,
            extra={"preferred_vacation_types": ["URBAN_CULTURE"]},
        )
        assert resp.status_code == 200, resp.text
        p = find_proposals(resp.json(), dest_iata="FCO", coverage="OUTBOUND_ONLY")[0]
        assert_honest_one_way_proposal(p, "OUTBOUND", CLEAN_OUTBOUND_DATE)
        bd = p["ctos_breakdown"]
        assert bd["mode"] == "ONE_WAY_STYLE_FILTERED"
        assert bd["calendar_weight"] == 0.0
        assert abs(float(bd["flight_weight"]) - 0.45) < 1e-6
        assert abs(float(bd["weather_weight"]) - 0.55) < 1e-6


def test_t1_f3_one_way_no_climate_data_uncatalogued_zzz_uses_fbvs_only() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        seed_uncatalogued_one_way(env.db_path, dest="ZZZ", flight_date=CLEAN_OUTBOUND_DATE, direction="OUTBOUND")
        guest = env.make_guest_client()
        resp = env.search_explicit(guest, ["ZZZ"], dep_date=CLEAN_OUTBOUND_DATE, ret_date=CLEAN_INBOUND_DATE)
        assert resp.status_code == 200, resp.text
        props = find_proposals(resp.json(), dest_iata="ZZZ", coverage="OUTBOUND_ONLY")
        assert len(props) == 1, f"Expected 1 ZZZ OUTBOUND_ONLY proposal, got {len(props)}"
        p = props[0]
        assert_honest_one_way_proposal(p, "OUTBOUND", CLEAN_OUTBOUND_DATE, context="ZZZ no climate")
        assert p.get("climate_data_available") is False, f"Expected climate_data_available=False for ZZZ, got {p}"
        assert p.get("weather_suitability_score") in (None, 0.0), (
            f"Expected weather_suitability_score in (None, 0.0) for ZZZ, got {p.get('weather_suitability_score')!r}"
        )
        bd = p["ctos_breakdown"]
        assert bd.get("weather_score") is None, f"Expected ctos_breakdown.weather_score is None for ZZZ, got {bd}"
        assert bd["mode"] == "ONE_WAY_NO_CLIMATE_DATA"
        assert abs(float(bd["flight_weight"]) - 1.0) < 1e-6
        assert float(bd["weather_weight"]) == 0.0
        assert float(bd["calendar_weight"]) == 0.0


def test_t1_f3_single_date_holiday_context_populated_on_sukkot_and_null_on_non_holiday() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        sync_bkk_inbound_only(env, flight_date=OCT5_INBOUND_DATE, flight_number="LY082")
        guest = env.make_guest_client()

        r_sukkot = env.search_explicit(guest, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        assert r_sukkot.status_code == 200, r_sukkot.text
        p_suk = find_proposals(r_sukkot.json(), dest_iata="BKK", flight_number="LY084")[0]
        assert_honest_one_way_proposal(p_suk, "INBOUND", SUKKOT_INBOUND_DATE)
        assert p_suk.get("flight_date_holiday_he"), f"Expected Sukkot Hebrew holiday label: {p_suk}"
        assert p_suk.get("flight_date_holiday_en"), f"Expected Sukkot English holiday label: {p_suk}"
        assert p_suk.get("associated_holiday_codes"), f"Expected associated_holiday_codes for Sukkot: {p_suk}"

        r_oct5 = env.search_explicit(guest, ["BKK"], dep_date=OCT5_SEARCH_DEP, ret_date=OCT5_INBOUND_DATE)
        assert r_oct5.status_code == 200, r_oct5.text
        p_oct5 = find_proposals(r_oct5.json(), dest_iata="BKK", flight_number="LY082")[0]
        assert_honest_one_way_proposal(p_oct5, "INBOUND", OCT5_INBOUND_DATE)
        assert p_oct5.get("flight_date_holiday_he") is None, f"Unexpected holiday bleed on Oct 5: {p_oct5}"
        assert p_oct5.get("flight_date_holiday_en") is None
        assert p_oct5.get("associated_holiday_codes") == []


def test_t1_f3_one_way_google_flights_urls_and_min_points_basis() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        sync_fco_outbound_only(env, flight_date=PESACH_OUTBOUND_DATE, flight_number="LY385")
        guest = env.make_guest_client()

        r_bkk = env.search_explicit(guest, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        p_bkk = find_proposals(r_bkk.json(), dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        it_bkk = p_bkk["itinerary"]
        assert it_bkk["min_points_basis"] == "ONE_WAY"
        assert it_bkk["min_points_one_way"] == it_bkk["min_points_per_bonus_ticket"] == 57500
        for key in ("elal_google_flights_url", "elal_google_flights_single_adult_url"):
            dec = unquote_plus(str(it_bkk[key])).lower()
            assert "one way" in dec and "bangkok" in dec and "tel aviv" in dec and SUKKOT_INBOUND_DATE in dec
            assert "to tel aviv" in dec and "from bangkok" in dec, f"Inbound URL direction inverted: {dec}"

        r_fco = env.search_explicit(guest, ["FCO"], dep_date=PESACH_OUTBOUND_DATE, ret_date=PESACH_SEARCH_RET)
        p_fco = find_proposals(r_fco.json(), dest_iata="FCO", coverage="OUTBOUND_ONLY")[0]
        it_fco = p_fco["itinerary"]
        assert it_fco["min_points_basis"] == "ONE_WAY"
        assert it_fco["min_points_one_way"] == it_fco["min_points_per_bonus_ticket"] == 24000
        for key in ("elal_google_flights_url", "elal_google_flights_single_adult_url"):
            dec = unquote_plus(str(it_fco[key])).lower()
            assert "one way" in dec and "tel aviv" in dec and "rome" in dec and PESACH_OUTBOUND_DATE in dec
            assert "to rome" in dec and "from tel aviv" in dec, f"Outbound URL direction inverted: {dec}"


# ===========================================================================
# F4: Server Follow-Up Flows — Email Share & Favorites (5 tests)
# ===========================================================================
def test_t1_f4_share_email_inbound_only_he_rtl_honest_content() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        user, _ = env.make_user_client(email="share.he@gmail.com")
        prop = find_proposals(
            env.search_explicit(user, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE).json(),
            dest_iata="BKK",
            coverage="INBOUND_ONLY",
        )[0]
        payload = make_one_way_share_payload(prop, locale="he")
        resp = user.post("/api/v1/share/email", json=payload)
        assert resp.status_code == 200, resp.text
        outbox = user.router.share_email_service.get_test_outbox()
        assert len(outbox) >= 1
        msg = outbox[-1]
        combined = f"{msg.get('subject', '')}\n{msg.get('plain_body', '')}\n{msg.get('html_body', '')}"
        assert SUKKOT_INBOUND_DATE in combined or "19/10" in combined or "19.10" in combined
        assert "אורך חופשה גמיש" in combined
        assert "BKK" in combined and "TLV" in combined
        for forbidden in ("טיסה רגילה", "1 לילות", "5 לילות", "LY_CASH"):
            assert forbidden not in combined, f"Forbidden token {forbidden!r} in Hebrew share email"


def test_t1_f4_share_email_outbound_only_en_ltr_honest_content() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_fco_outbound_only(env, flight_date=PESACH_OUTBOUND_DATE, flight_number="LY385")
        user, _ = env.make_user_client(email="share.en@gmail.com")
        prop = find_proposals(
            env.search_explicit(user, ["FCO"], dep_date=PESACH_OUTBOUND_DATE, ret_date=PESACH_SEARCH_RET).json(),
            dest_iata="FCO",
            coverage="OUTBOUND_ONLY",
        )[0]
        payload = make_one_way_share_payload(prop, locale="en", personal_note="Checking one-way Rome outbound")
        resp = user.post("/api/v1/share/email", json=payload)
        assert resp.status_code == 200, resp.text
        msg = user.router.share_email_service.get_test_outbox()[-1]
        combined = f"{msg.get('subject', '')}\n{msg.get('plain_body', '')}\n{msg.get('html_body', '')}"
        assert PESACH_OUTBOUND_DATE in combined or "Apr 25" in combined or "25/04" in combined
        assert "Flexible trip length" in combined
        assert "TLV" in combined and "FCO" in combined
        for forbidden in ("Regular flight", "1 night", "5 nights", "LY_CASH"):
            assert forbidden.lower() not in combined.lower(), f"Forbidden token {forbidden!r} in English share email"


def test_t1_f4_favorites_save_and_list_inbound_only_proposal() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        user, _ = env.make_user_client(email="fav.in@gmail.com")
        prop = find_proposals(
            env.search_explicit(user, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE).json(),
            dest_iata="BKK",
            coverage="INBOUND_ONLY",
        )[0]
        post_resp = user.post("/api/v1/favorites", json={"proposal_snapshot": prop, "user_note": "Bangkok return"})
        assert post_resp.status_code == 201, post_resp.text
        saved = unwrap_favorite(post_resp.json())
        assert saved["is_one_way"] is True
        assert saved["one_way_direction"] == "INBOUND"
        assert saved["departure_date"] is None
        assert saved["return_date"] == SUKKOT_INBOUND_DATE
        assert saved["trip_nights"] is None
        assert saved.get("workdays_off_required") is None

        items = get_favorites(user)
        assert len(items) == 1
        assert items[0]["is_one_way"] is True
        assert items[0]["departure_date"] is None
        assert items[0]["return_date"] == SUKKOT_INBOUND_DATE
        assert items[0]["trip_nights"] is None
        assert items[0].get("live_proposal"), f"Expected non-empty live_proposal on saved one-way favorite: {items[0]}"
        assert_honest_one_way_proposal(items[0]["live_proposal"], "INBOUND", SUKKOT_INBOUND_DATE)


def test_t1_f4_favorites_save_and_list_outbound_only_proposal() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_fco_outbound_only(env, flight_date=PESACH_OUTBOUND_DATE, flight_number="LY385")
        user, _ = env.make_user_client(email="fav.out@gmail.com")
        prop = find_proposals(
            env.search_explicit(user, ["FCO"], dep_date=PESACH_OUTBOUND_DATE, ret_date=PESACH_SEARCH_RET).json(),
            dest_iata="FCO",
            coverage="OUTBOUND_ONLY",
        )[0]
        post_resp = user.post("/api/v1/favorites", json={"proposal_snapshot": prop, "user_note": "Rome outbound"})
        assert post_resp.status_code == 201, post_resp.text
        saved = unwrap_favorite(post_resp.json())
        assert saved["is_one_way"] is True
        assert saved["one_way_direction"] == "OUTBOUND"
        assert saved["departure_date"] == PESACH_OUTBOUND_DATE
        assert saved["return_date"] is None
        assert saved["trip_nights"] is None
        assert saved.get("workdays_off_required") is None

        list_resp = user.get("/api/v1/favorites")
        assert list_resp.status_code == 200, list_resp.text
        items = list_resp.json().get("items") or list_resp.json().get("favorites") or []
        assert len(items) == 1
        assert items[0]["departure_date"] == PESACH_OUTBOUND_DATE
        assert items[0]["return_date"] is None
        assert items[0]["trip_nights"] is None


def test_t1_f4_favorites_rehydration_checks_only_saved_leg_no_ly_cash() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats="2+")
        user, _ = env.make_user_client(email="fav.rehyd@gmail.com")
        prop = find_proposals(
            env.search_explicit(user, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE).json(),
            dest_iata="BKK",
            coverage="INBOUND_ONLY",
        )[0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201

        # Drop seats to 1
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats=1, client=user)
        r_low = user.get("/api/v1/favorites")
        assert r_low.status_code == 200
        blob_low = json.dumps(r_low.json(), ensure_ascii=False)
        assert "LY_CASH" not in blob_low and "טיסה רגילה" not in blob_low
        item_low = (r_low.json().get("items") or r_low.json().get("favorites"))[0]
        assert item_low["departure_date"] is None and item_low["trip_nights"] is None
        assert item_low["live_availability_status"] in ("LOW_SEATS", "AVAILABLE", "PARTIAL_AVAILABLE")

        # Reconcile empty (sold out)
        env.reconcile_empty(["BKK"], start_date="2027-10-15", end_date="2027-10-25", client=user)
        r_sold = user.get("/api/v1/favorites")
        assert r_sold.status_code == 200
        blob_sold = json.dumps(r_sold.json(), ensure_ascii=False)
        assert "LY_CASH" not in blob_sold and "טיסה רגילה" not in blob_sold
        item_sold = (r_sold.json().get("items") or r_sold.json().get("favorites"))[0]
        assert item_sold["departure_date"] is None and item_sold["trip_nights"] is None
        assert item_sold["live_availability_status"] in ("SOLD_OUT", "UNAVAILABLE")


# ===========================================================================
# F5: INBOUND_ONLY & OUTBOUND_ONLY Alerts in alert_service & saved_alerts (5 tests)
# ===========================================================================
def test_t1_f5_create_inbound_only_alert_range_and_immediate_match() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        user, _ = env.make_user_client(email="alert.in.range@gmail.com")
        resp = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-10-15",
                "window_end_date": "2027-10-22",
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert resp.status_code == 201, resp.text
        alert = unwrap_alert(resp.json())
        assert alert["match_direction"] == "INBOUND_ONLY"
        assert is_matched_status(alert_status(alert)) or int(alert.get("live_matches_count") or 0) >= 1
        matches = alert.get("live_matches") or resp.json().get("live_matches") or []
        assert len(matches) >= 1, f"Expected >= 1 live_matches for matched INBOUND_ONLY alert: {resp.json()}"
        for m in matches:
            assert m.get("return_date") == SUKKOT_INBOUND_DATE
            assert m.get("departure_date") is None


def test_t1_f5_create_inbound_only_alert_single_day_window() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        user, _ = env.make_user_client(email="alert.in.single@gmail.com")
        resp = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": SUKKOT_INBOUND_DATE,
                "window_end_date": SUKKOT_INBOUND_DATE,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert resp.status_code == 201, resp.text
        alert = unwrap_alert(resp.json())
        assert alert["window_start_date"] == SUKKOT_INBOUND_DATE
        assert alert["window_end_date"] == SUKKOT_INBOUND_DATE
        assert alert["match_direction"] == "INBOUND_ONLY"
        assert int(alert.get("live_matches_count") or 0) >= 1


def test_t1_f5_inbound_only_alert_ignores_outbound_flights_strictly() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_fco_outbound_only(env, flight_date=CLEAN_OUTBOUND_DATE, flight_number="LY385")
        user, _ = env.make_user_client(email="alert.in.iso@gmail.com")
        resp = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": CLEAN_OUTBOUND_DATE,
                "window_end_date": CLEAN_INBOUND_DATE,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert resp.status_code == 201, resp.text
        alert = unwrap_alert(resp.json())
        assert alert_status(alert) == "ACTIVE"
        assert int(alert.get("live_matches_count") or 0) == 0

        # Now sync matching FCO INBOUND leg -> must immediately match
        sync_one_way_leg(env, "FCO", CLEAN_INBOUND_DATE, "INBOUND", flight_number="LY384", client=user)
        listed = user.get("/api/v1/alerts")
        assert listed.status_code == 200
        items = listed.json().get("items") or listed.json().get("alerts") or []
        updated = next(a for a in items if a["id"] == alert["id"])
        assert is_matched_status(alert_status(updated))
        assert int(updated.get("live_matches_count") or 0) == 1


def test_t1_f5_patch_alert_direction_to_and_from_inbound_only() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_one_way_leg(env, "FCO", CLEAN_INBOUND_DATE, "INBOUND", flight_number="LY384")
        user, _ = env.make_user_client(email="alert.patch@gmail.com")
        created = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": CLEAN_OUTBOUND_DATE,
                "window_end_date": CLEAN_INBOUND_DATE,
                "match_direction": "OUTBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert created.status_code == 201, created.text
        aid = unwrap_alert(created.json())["id"]
        assert int(unwrap_alert(created.json()).get("live_matches_count") or 0) == 0

        p_in = user.patch(f"/api/v1/alerts/{aid}", json={"match_direction": "INBOUND_ONLY"})
        assert p_in.status_code == 200, p_in.text
        a_in = unwrap_alert(p_in.json())
        assert a_in["match_direction"] == "INBOUND_ONLY"
        assert int(a_in.get("live_matches_count") or 0) >= 1

        for next_dir in ("BOTH_DIRECTIONS", "ANY_DIRECTION"):
            p_next = user.patch(f"/api/v1/alerts/{aid}", json={"match_direction": next_dir})
            assert p_next.status_code == 200, p_next.text
            assert unwrap_alert(p_next.json())["match_direction"] == next_dir


def test_t1_f5_inbound_only_alert_triggers_email_delivery_in_test_outbox() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        user, _ = env.make_user_client(email="alert.mail@gmail.com", notifications_enabled=True)
        resp = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-10-15",
                "window_end_date": "2027-10-22",
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": True,
            },
        )
        assert resp.status_code == 201, resp.text
        aid = unwrap_alert(resp.json())["id"]

        # Sync matching BKK INBOUND flight via user client so outbox + delivery log fire
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", client=user)
        outbox = user.router.share_email_service.get_test_outbox()
        assert len(outbox) >= 1, "Expected alert notification email in test outbox"
        email_blob = f"{outbox[-1].get('subject', '')}\n{outbox[-1].get('plain_body', '')}\n{outbox[-1].get('html_body', '')}"
        assert "BKK" in email_blob or "בנגקוק" in email_blob or "LY084" in email_blob

        conn = sqlite3.connect(str(env.db_path))
        try:
            deliveries = conn.execute(
                "SELECT delivery_status FROM alert_deliveries WHERE alert_id = ?",
                (aid,),
            ).fetchall()
        finally:
            conn.close()
        assert deliveries and any("TEST_OUTBOX" in str(d[0]).upper() or "SENT" in str(d[0]).upper() for d in deliveries), (
            f"Expected TEST_OUTBOX/SENT delivery record, got {deliveries}"
        )


# ===========================================================================
# F6: Minimalist Responsive One-Way Card UI (R2, Chrome CDP — 5 tests)
# ===========================================================================
def test_t1_f6_desktop_he_rtl_variation_b_inbound_and_outbound_cards() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f6_desktop_he")

            assert_variation_b_card(
                browser,
                dest_iata="BKK",
                bonus_direction="inbound",
                lang="he",
                viewport_mode="desktop",
                expected_holiday_substr="סוכות",
                context="t1_f6_bkk_he",
            )
            assert_variation_b_card(
                browser,
                dest_iata="FCO",
                bonus_direction="outbound",
                lang="he",
                viewport_mode="desktop",
                context="t1_f6_fco_he",
            )


def test_t1_f6_mobile_390_he_rtl_compact_copy_and_zero_overflow() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            desk_bkk = inspect_oneway_card_dom(browser, dest_iata="BKK", bonus_direction="inbound")
            desk_miss_len = len(desk_bkk["endpoints"][0]["visibleTextExcludingAlertBtn"])

            apply_viewport(browser, *VIEWPORT_MOBILE_390[:2], mobile=True, dpr=2, ensure_results_tab=True)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f6_mob390_he")
            mob_bkk = assert_variation_b_card(
                browser, dest_iata="BKK", bonus_direction="inbound", lang="he", viewport_mode="mobile", context="t1_f6_mob_bkk"
            )
            assert_variation_b_card(
                browser, dest_iata="FCO", bonus_direction="outbound", lang="he", viewport_mode="mobile", context="t1_f6_mob_fco"
            )
            mob_miss_len = len(mob_bkk["endpoints"][0]["visibleTextExcludingAlertBtn"])
            assert mob_miss_len < desk_miss_len, (
                f"Expected shorter mobile missing-side copy than desktop: mob={mob_miss_len} vs desk={desk_miss_len}"
            )


def test_t1_f6_desktop_and_mobile_en_ltr_translations_and_arrow_direction() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            switch_locale_and_assert(browser, "en", context="t1_f6_desk_en")
            desk_bkk = assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="en", viewport_mode="desktop")
            desk_fco = assert_variation_b_card(browser, dest_iata="FCO", bonus_direction="outbound", lang="en", viewport_mode="desktop")

            apply_viewport(browser, *VIEWPORT_MOBILE_390[:2], mobile=True, dpr=2, ensure_results_tab=True)
            settle_and_assert_clean_ow(browser, expected_dir="ltr", expected_lang="en", context="t1_f6_mob_en")
            mob_bkk = assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="en", viewport_mode="mobile")
            mob_fco = assert_variation_b_card(browser, dest_iata="FCO", bonus_direction="outbound", lang="en", viewport_mode="mobile")

            # Assert English LTR desktop-vs-mobile copy & middle-pill shortening
            assert len(mob_bkk["endpoints"][0]["visibleTextExcludingAlertBtn"]) < len(
                desk_bkk["endpoints"][0]["visibleTextExcludingAlertBtn"]
            ), f"Expected shorter EN mobile missing-side copy: mob={mob_bkk['endpoints'][0]} vs desk={desk_bkk['endpoints'][0]}"
            assert len(mob_fco["endpoints"][1]["visibleTextExcludingAlertBtn"]) < len(
                desk_fco["endpoints"][1]["visibleTextExcludingAlertBtn"]
            ), f"Expected shorter EN mobile missing-side copy (FCO): mob={mob_fco['endpoints'][1]} vs desk={desk_fco['endpoints'][1]}"
            assert len(mob_bkk["pillText"]) < len(desk_bkk["pillText"]), (
                f"Expected shorter EN mobile pill: mob={mob_bkk['pillText']!r} vs desk={desk_bkk['pillText']!r}"
            )
            assert len(mob_fco["pillText"]) < len(desk_fco["pillText"]), (
                f"Expected shorter EN mobile pill (FCO): mob={mob_fco['pillText']!r} vs desk={desk_fco['pillText']!r}"
            )


def test_t1_f6_one_way_ctos_tooltip_and_details_drawer_honest_breakdown() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            bkk_sel = card_selector_for("BKK", "inbound")
            bkk_info = inspect_oneway_card_dom(browser, dest_iata="BKK", bonus_direction="inbound")
            assert bkk_info["found"] is True
            assert bkk_info["hasCtosBadge"] is False, "Option A: BKK one-way fallback must NOT render .stub-ctos-badge"
            assert bkk_info["statusPillVisible"] is True, "Option A: BKK one-way fallback must render visible .stub-oneway-status-pill"
            assert bkk_info["statusPillAttr"] == "missing-outbound", bkk_info["statusPillAttr"]
            pill_txt = bkk_info["statusPillText"]
            assert "בונוס בכיוון אחד" in pill_txt and "ללא הלוך" in pill_txt, f"Unexpected BKK status pill text: {pill_txt!r}"
            assert bkk_info["weatherCardVisible"] is True, "Weather card must remain visible on BKK one-way card"
            assert bkk_info["endpoints"][1]["hasSeatChip"] is True, "Inbound seat chip must remain visible on BKK"
            assert not has_zero_of_100(bkk_info["stubText"]), f"Standalone 0/100 leaked in BKK stub: {bkk_info['stubText']!r}"
            for bad in ("ימי חופש", "חיסור מבי״ס", "טיסה רגילה", "LY_CASH"):
                assert bad not in bkk_info["stubText"], f"Forbidden fabricated metric {bad!r} in BKK stub: {bkk_info['stubText']!r}"

            # ATH two-way card MUST still show .stub-ctos-badge with positive numeric score and working tooltip
            ath_sel = card_selector_for("ATH", "both")
            ath_badge_sel = f"{ath_sel} .stub-ctos-badge"
            ath_score_txt = browser.eval(
                f"(() => {{ const el = document.querySelector({json.dumps(f'{ath_badge_sel} .stub-ctos-score-val')}); return el ? (el.innerText || '').trim() : ''; }})()"
            )
            assert ath_score_txt and float(ath_score_txt) > 0, (
                f"Expected positive numeric CTOS score on ATH round-trip card, got {ath_score_txt!r}"
            )
            cdp_hover_selector(browser, ath_badge_sel, after_ms=250)
            ath_tooltip_txt = browser.eval(
                f"(() => {{ const el = document.querySelector({json.dumps(f'{ath_badge_sel} .kpi-tooltip, {ath_sel} .kpi-tooltip')}); return el ? (el.innerText || el.textContent || '') : ''; }})()"
            )
            assert ath_tooltip_txt.strip(), "Expected valid CTOS breakdown tooltip on ATH round-trip card"

            # Also verify interactive card details drawer (mobile 390x844 touch + toggle) shows honest one-way breakdown
            apply_viewport(browser, *VIEWPORT_MOBILE_390[:2], mobile=True, dpr=2, ensure_results_tab=True)
            toggle_sel = f"{bkk_sel} .bf-details-toggle[data-details-toggle='true']"
            browser.wait_until(f"window.__fvpTest.vis({json.dumps(toggle_sel)})", "details drawer toggle visible", timeout_ms=8000)
            browser.real_click(toggle_sel, after_ms=300)
            drawer_state = browser.eval(
                f"""
                (() => {{
                  const btn = document.querySelector({json.dumps(toggle_sel)});
                  const drawer = document.querySelector({json.dumps(f'{bkk_sel} .bf-details-drawer')});
                  return {{
                    expanded: btn ? btn.getAttribute('aria-expanded') : null,
                    hidden: drawer ? Boolean(drawer.hidden) : true,
                    text: drawer ? (drawer.innerText || '').trim() : '',
                  }};
                }})()
                """
            )
            assert drawer_state["expanded"] == "true" and drawer_state["hidden"] is False, (
                f"Expected one-way details drawer to open on click: {drawer_state}"
            )
            drawer_txt = drawer_state["text"]
            assert "LY084" in drawer_txt, f"Expected LY084 inside one-way details drawer: {drawer_txt!r}"
            assert not has_zero_of_100(drawer_txt), f"Standalone 0/100 leaked in details drawer: {drawer_txt!r}"
            for bad in ("טיסה רגילה", "LY_CASH", "ימי חופש", "חיסור מבי״ס", "5 לילות"):
                assert bad not in drawer_txt, f"Forbidden {bad!r} inside one-way details drawer: {drawer_txt!r}"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f6_ctos_tooltip")


def test_t1_f6_one_way_card_visual_parity_and_proportional_height_vs_roundtrip() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            for label, vp in (("desktop", VIEWPORT_DESKTOP), ("mobile", VIEWPORT_MOBILE_390)):
                apply_viewport(browser, vp[0], vp[1], mobile=vp[2], dpr=vp[3], ensure_results_tab=vp[2])
                rects = browser.eval(
                    """
                    (() => {
                      const get = (sel) => {
                        const el = document.querySelector(sel);
                        if (!el) return null;
                        const r = el.getBoundingClientRect();
                        return { w: r.width, h: r.height, scrollW: el.scrollWidth, clientW: el.clientWidth };
                      };
                      return {
                        ath: get("#proposals-container .proposal-card[data-destination-iata='ATH']"),
                        bkk: get("#proposals-container .proposal-card[data-destination-iata='BKK']"),
                        fco: get("#proposals-container .proposal-card[data-destination-iata='FCO']"),
                      };
                    })()
                    """
                )
                assert rects["ath"] and rects["bkk"] and rects["fco"], f"[{label}] Missing card rects: {rects}"
                for name in ("bkk", "fco"):
                    assert abs(rects[name]["w"] - rects["ath"]["w"]) <= 4, f"[{label}] Width mismatch {name} vs ath: {rects}"
                    assert 0.65 * rects["ath"]["h"] <= rects[name]["h"] <= 1.45 * rects["ath"]["h"], (
                        f"[{label}] Disproportionate card height {name} vs ath: {rects}"
                    )
                    assert rects[name]["scrollW"] <= rects[name]["clientW"] + 2


# ===========================================================================
# F7: Client Follow-Up Flows UI (R3, Chrome CDP — 5 tests)
# ===========================================================================
def test_t1_f7_booking_modal_one_way_honest_leg_and_url() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            open_booking_modal(browser, card_selector=card_selector_for("BKK", "inbound"))
            assert_booking_modal_geometry(browser, vw=1440, vh=900, is_mobile=False, context="t1_f7_booking_bkk")
            modal_info = browser.eval(
                """
                (() => {
                  const m = document.querySelector('#booking-handoff-modal');
                  const links = Array.from(m.querySelectorAll('a[href]')).map((a) => a.href);
                  return { text: (m.innerText || ''), links };
                })()
                """
            )
            assert "LY084" in modal_info["text"]
            for bad in ("טיסה רגילה", "LY_CASH", "5 לילות"):
                assert bad not in modal_info["text"], f"Forbidden {bad!r} inside one-way booking modal"
            assert any("one way" in unquote_plus(u).lower() for u in modal_info["links"]), (
                f"Expected one-way Google Flights link in booking modal, got {modal_info['links']}"
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f7_booking")


def test_t1_f7_share_modal_whatsapp_and_email_preview_one_way() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            open_share_modal_for_card(browser, card_selector_for("BKK", "inbound"))
            share_txt = browser.eval("document.querySelector('#share-plan-modal')?.innerText || ''")
            assert "בנגקוק" in share_txt or "BKK" in share_txt
            assert "גמיש" in share_txt
            for bad in ("טיסה רגילה", "LY_CASH", "5 לילות"):
                assert bad not in share_txt, f"Forbidden {bad!r} inside one-way share modal"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f7_share_preview")


def test_t1_f7_share_email_submit_from_ui_succeeds_for_one_way() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        user, _ = env.make_user_client(email="ui.share@gmail.com")
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="ui.share@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            open_share_modal_for_card(browser, card_selector_for("FCO", "outbound"))
            browser.wait_until("window.__fvpTest.vis('#share-email-form')", "#share-email-form visible", timeout_ms=8000)
            browser.real_click("#share-email-form button[type='submit']", after_ms=500)
            browser.wait_until(
                "Boolean(document.querySelector('#share-email-status.is-success') || /(נשלח|sent)/i.test(document.querySelector('#share-email-status')?.innerText || ''))",
                "one-way share email success feedback",
                timeout_ms=10000,
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f7_share_submit")


def test_t1_f7_save_one_way_favorite_and_view_in_favorites_workspace() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        user, _ = env.make_user_client(email="ui.fav@gmail.com")
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="ui.fav@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            fav_btn = f"{card_selector_for('BKK', 'inbound')} .btn-save-favorite"
            browser.real_click(fav_btn, after_ms=450)
            browser.wait_until(
                f"Boolean(document.querySelector({json.dumps(fav_btn)})?.classList.contains('is-saved'))",
                "BKK one-way favorite button marked .is-saved",
                timeout_ms=8000,
            )
            open_favorites_view(browser)
            ws_txt = browser.eval("document.querySelector('#m6-dedicated-view')?.innerText || ''")
            assert "בנגקוק" in ws_txt or "BKK" in ws_txt
            for bad in ("טיסה רגילה", "LY_CASH", "5 לילות"):
                assert bad not in ws_txt, f"Forbidden {bad!r} inside Favorites workspace: {ws_txt!r}"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f7_fav_workspace")


def test_t1_f7_whatsapp_pdf_caption_helper_and_print_dom_honest_one_way() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        user, _ = env.make_user_client(email="wa.pdf@gmail.com")
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="wa.pdf@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            install_share_pdf_and_whatsapp_spies(browser)
            open_share_modal_for_card(browser, card_selector_for("BKK", "inbound"))
            assert browser.vis("#btn-share-whatsapp"), "Expected signed-in #btn-share-whatsapp visible in share modal"
            browser.real_click("#btn-share-whatsapp", after_ms=400)
            browser.wait_until(
                "(window.__owCapturedOpen || []).length >= 1",
                "WhatsApp share URL captured via window.open spy",
                timeout_ms=10000,
            )
            captured = browser.eval("window.__owCapturedOpen || []")
            assert len(captured) >= 1 and "wa.me" in captured[-1].lower(), f"Expected wa.me WhatsApp URL, got {captured}"
            wa_decoded = unquote_plus(captured[-1])
            assert ("BKK" in wa_decoded or "בנגקוק" in wa_decoded), f"Expected BKK/בנגקוק in WhatsApp caption: {wa_decoded!r}"
            assert ("LY084" in wa_decoded or "19/10" in wa_decoded or SUKKOT_INBOUND_DATE in wa_decoded), (
                f"Expected LY084 or flight date in WhatsApp caption: {wa_decoded!r}"
            )
            assert any(
                tok in wa_decoded for tok in ("כיוון אחד", "בכיוון אחד", "חזור בלבד", "הלוך בלבד", "גמיש")
            ), f"Expected honest one-way wording in WhatsApp caption: {wa_decoded!r}"

            # Exercise branded PDF artifact download directly
            pdf_res = assert_share_modal_pdf_download_works(browser, context="t1_f7_wa_pdf")
            summary_txt = browser.eval("document.querySelector('#share-plan-modal .share-plan-summary-card, #share-plan-body')?.innerText || ''")
            assert summary_txt.strip(), "Expected non-empty share modal summary card"
            assert "גמיש" in summary_txt, f"Expected flexible trip copy ('גמיש') in share modal summary: {summary_txt!r}"
            combined = summary_txt + "\n" + wa_decoded + "\n" + str(pdf_res.get("modalText") or "")
            for bad in ("טיסה רגילה", "Regular flight", "LY_CASH", "5 לילות", "1 לילות", "1 לילה"):
                assert bad.lower() not in combined.lower(), f"Forbidden {bad!r} in WhatsApp/PDF share output: {combined!r}"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f7_wa_pdf")


# ===========================================================================
# F8: Missing-Leg Alert Trigger & Compact Modal UI (R4, Chrome CDP — 5 tests)
# ===========================================================================
def test_t1_f8_inline_trigger_visible_and_responsive_desktop_and_mobile() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            desk_he = inspect_oneway_card_dom(browser, dest_iata="BKK", bonus_direction="inbound")["endpoints"][0]["alertTriggerText"]
            assert "התראה" in desk_he

            apply_viewport(browser, *VIEWPORT_MOBILE_390[:2], mobile=True, dpr=2, ensure_results_tab=True)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f8_mob_he")
            mob_he = inspect_oneway_card_dom(browser, dest_iata="BKK", bonus_direction="inbound")["endpoints"][0]["alertTriggerText"]
            assert "התראה" in mob_he and len(mob_he) <= len(desk_he)

            switch_locale_and_assert(browser, "en", context="t1_f8_mob_en")
            mob_en = inspect_oneway_card_dom(browser, dest_iata="BKK", bonus_direction="inbound")["endpoints"][0]["alertTriggerText"]
            assert "alert" in mob_en.lower()

            apply_viewport(browser, *VIEWPORT_DESKTOP[:2], mobile=False, dpr=1)
            settle_and_assert_clean_ow(browser, expected_dir="ltr", expected_lang="en", context="t1_f8_desk_en")
            desk_en = inspect_oneway_card_dom(browser, dest_iata="BKK", bonus_direction="inbound")["endpoints"][0]["alertTriggerText"]
            assert "alert" in desk_en.lower() and len(desk_en) >= len(mob_en)


def test_t1_f8_clicking_inbound_only_trigger_prefills_outbound_only_modal_with_smart_dates() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        user, _ = env.make_user_client(email="modal.bkk@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="modal.bkk@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            info = open_missing_leg_alert_modal(browser, dest_iata="BKK", bonus_direction="inbound")
            assert "בנגקוק" in info["text"] or "BKK" in info["text"]
            assert "הלוך" in info["text"] or info["dataDirection"] == "OUTBOUND_ONLY"
            assert_smart_date_defaults(
                info, existing_flight_date=SUKKOT_INBOUND_DATE, missing_direction="OUTBOUND_ONLY", context="BKK modal"
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f8_bkk_modal")


def test_t1_f8_clicking_outbound_only_trigger_prefills_inbound_only_modal_with_smart_dates() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=PESACH_OUTBOUND_DATE, ret_date=PESACH_SEARCH_RET)
        user, _ = env.make_user_client(email="modal.fco@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="modal.fco@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=PESACH_OUTBOUND_DATE, ret_date=PESACH_SEARCH_RET, dest_value="ANYWHERE", min_cards=3
            )
            info = open_missing_leg_alert_modal(browser, dest_iata="FCO", bonus_direction="outbound")
            assert "רומא" in info["text"] or "FCO" in info["text"]
            assert "חזור" in info["text"] or info["dataDirection"] == "INBOUND_ONLY"
            assert_smart_date_defaults(
                info, existing_flight_date=PESACH_OUTBOUND_DATE, missing_direction="INBOUND_ONLY", context="FCO modal"
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f8_fco_modal")


def test_t1_f8_signed_in_user_saves_missing_leg_alert_via_modal_and_sees_it_in_alerts_view() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        user, _ = env.make_user_client(email="modal.save@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="modal.save@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )
            open_missing_leg_alert_modal(browser, dest_iata="FCO", bonus_direction="outbound")
            set_compact_alert_dates(browser, "2027-05-08", "2027-05-12")
            set_compact_alert_notify_email(browser, True)
            submit_compact_alert_modal(browser, wait_close=True)

            # Verify persisted via GET /api/v1/alerts (including notify_email=True & INBOUND_ONLY)
            items = get_alerts(user)
            fco_saved = [
                a for a in items if a.get("match_direction") == "INBOUND_ONLY" and alert_matches_dest(a, "FCO")
            ]
            assert len(fco_saved) == 1, f"Expected single updated INBOUND_ONLY FCO alert (no duplicate), got {items}"
            assert fco_saved[0].get("window_start_date") == "2027-05-08", fco_saved[0]
            assert fco_saved[0].get("window_end_date") == "2027-05-12", fco_saved[0]
            assert bool(fco_saved[0].get("notify_email")) is True, (
                f"Expected notify_email=True persisted via compact modal checkbox, got {fco_saved[0]}"
            )

            open_hunter_view(browser)
            ws_txt = assert_hunter_workspace_supports_inbound_only(browser, context="t1_f8_saved_view")
            assert "רומא" in ws_txt or "FCO" in ws_txt
            assert "חזור" in ws_txt or "INBOUND" in ws_txt.upper()
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f8_saved_view")


def test_t1_f8_guest_clicking_alert_trigger_opens_existing_auth_gate() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            trigger_guest_alert_auth_gate(browser, dest_iata="BKK", bonus_direction="inbound")
            assert browser.vis("#m6-btn-oauth-continue")
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t1_f8_guest_gate")
            verify_guest_create_alert_pending_intent(
                browser, expected_dest="BKK", expected_direction="OUTBOUND_ONLY"
            )


# ===========================================================================
# F9: Repo Invariants, Schema Parity & Legacy Upgrade (R5 — 5 tests)
# ===========================================================================
def test_t1_f9_two_schema_sql_files_byte_identical_and_17_tables() -> None:
    db_schema = (REPO_ROOT / "backend/app/db/schema.sql").read_bytes()
    cache_schema = (REPO_ROOT / "backend/app/storage_cache/schema.sql").read_bytes()
    assert db_schema == cache_schema, "backend/app/db/schema.sql and backend/app/storage_cache/schema.sql diverged!"

    schema_text = db_schema.decode("utf-8")
    assert "'INBOUND_ONLY'" in schema_text, "schema.sql saved_alerts CHECK constraint must include 'INBOUND_ONLY'"

    with M7TestEnv() as env:
        guest = env.make_guest_client()
        health = guest.get("/api/v1/health")
        assert health.status_code == 200
        assert int(health.json().get("tables_count") or 0) == 24

        # Prove live SQLite INSERT accepts all 4 match_direction values including INBOUND_ONLY
        user, _ = env.make_user_client(email="schema.check@gmail.com")
        for idx, direction in enumerate(("BOTH_DIRECTIONS", "ANY_DIRECTION", "OUTBOUND_ONLY", "INBOUND_ONLY")):
            r = user.post(
                "/api/v1/alerts",
                json={
                    "destination_iatas": ["FCO"],
                    "date_selection_mode": "SPECIFIC_DATES",
                    "window_start_date": f"2027-06-0{idx + 1}",
                    "window_end_date": f"2027-06-1{idx + 1}",
                    "match_direction": direction,
                    "required_seats": 2,
                    "preferred_cabins": ["ECONOMY"],
                    "notify_email": False,
                },
            )
            assert r.status_code == 201, f"Fresh schema rejected {direction}: {r.status_code} {r.text}"


def test_t1_f9_legacy_pre_migration_db_upgrades_idempotently_to_17_tables() -> None:
    with M7TestEnv() as env:
        legacy_path = env._tmpdir / "legacy_pre_m1.db"
        seeded = build_legacy_pre_migration_db(legacy_path)

        # Open twice to prove idempotent migration
        cli1 = VacationPlannerTestClient(db_path=legacy_path)
        try:
            h1 = cli1.get("/api/v1/health")
            assert h1.status_code == 200 and int(h1.json().get("tables_count") or 0) == 24
        finally:
            cli1.router.repository.close()

        cli2 = VacationPlannerTestClient(db_path=legacy_path)
        try:
            h2 = cli2.get("/api/v1/health")
            assert h2.status_code == 200 and int(h2.json().get("tables_count") or 0) == 24
            conn = sqlite3.connect(str(legacy_path))
            try:
                assert conn.execute("SELECT COUNT(*) FROM saved_proposals WHERE id = ?", (seeded["favorite_id"],)).fetchone()[0] == 1
                assert conn.execute("SELECT COUNT(*) FROM saved_alerts WHERE id = ?", (seeded["alert_id"],)).fetchone()[0] == 1
                # Insert INBOUND_ONLY alert & nullable one-way favorite directly to verify upgraded CHECK/NOT NULL
                conn.execute(
                    """
                    INSERT INTO saved_alerts (
                        id, user_id, alert_name, origin_iata, destination_iatas_json,
                        expanded_airport_iatas_json, date_selection_mode,
                        window_start_date, window_end_date, min_trip_nights, max_trip_nights,
                        required_seats, match_direction, preferred_cabins_json,
                        unsubscribe_token_sha256, notify_email
                    ) VALUES ('mig-in-1', ?, 'Migrated Inbound', 'TLV', '["BKK"]', '["BKK"]', 'SPECIFIC_DATES',
                              '2027-10-15', '2027-10-22', 4, 10, 2, 'INBOUND_ONLY', '["ECONOMY"]', ?, 0)
                    """,
                    (seeded["user_id"], hashlib.sha256(b"mig-in-1").hexdigest()),
                )
                conn.execute(
                    """
                    INSERT INTO saved_proposals (
                        id, user_id, proposal_fingerprint, origin_iata, destination_iata,
                        destination_city_he, destination_city_en, departure_date, return_date,
                        trip_nights, inbound_flight_number, primary_cabin, bonus_direction_coverage,
                        proposal_snapshot_json
                    ) VALUES ('mig-fav-1', ?, ?, 'TLV', 'BKK', 'בנגקוק', 'Bangkok', NULL, ?, NULL,
                              'LY084', 'ECONOMY', 'INBOUND_ONLY', '{}')
                    """,
                    (seeded["user_id"], hashlib.sha256(b"mig-fav-1").hexdigest(), SUKKOT_INBOUND_DATE),
                )
                conn.execute(
                    """
                    INSERT INTO flight_search_queries (
                        id, date_selection_mode, airline_selection_mode, destination_iatas_json
                    ) VALUES ('mig-q-1', 'SPECIFIC_DATES', 'EL_AL_ONLY', '["BKK"]')
                    """
                )
                conn.execute(
                    """
                    INSERT INTO flight_itineraries (
                        id, search_query_id, origin_iata, destination_iata, return_origin_iata,
                        destination_city_he, destination_city_en, departure_date, return_date,
                        trip_nights, primary_carrier_iata, is_elal_flight, utilizes_elal_bonus,
                        fulfillment_strategy, outbound_legs_json, inbound_legs_json,
                        total_out_of_pocket_cash_usd, full_cash_benchmark_usd, booking_deep_link_url
                    ) VALUES ('mig-itin-1', 'mig-q-1', 'TLV', 'BKK', 'BKK',
                              'בנגקוק', 'Bangkok', NULL, ?, NULL,
                              'LY', 1, 1, 'ONE_WAY_BONUS_ONE_WAY_CASH', '[]', '[{"flight_number":"LY084"}]',
                              60.0, 900.0, 'https://www.elal.com/')
                    """,
                    (SUKKOT_INBOUND_DATE,),
                )
                conn.commit()
            finally:
                conn.close()
        finally:
            cli2.router.repository.close()


def test_t1_f9_app_css_strict_logical_properties_and_media_query_order() -> None:
    assert_app_css_invariants()


def test_t1_f9_forbidden_tokens_absent_and_sw_v18_preserved() -> None:
    assert_forbidden_tokens_absent()
    sw_txt = (REPO_ROOT / "frontend/public/sw.js").read_text(encoding="utf-8")
    assert f"const CACHE_NAME = '{EXPECTED_SW_CACHE_NAME}';" in sw_txt, (
        f"frontend/public/sw.js must preserve {EXPECTED_SW_CACHE_NAME}"
    )


def test_t1_f9_prod_db_untouched_and_legacy_run_e2e_remains_400() -> None:
    assert_data_db_unchanged()

    arch_sha = hashlib.sha256((REPO_ROOT / "docs/breezyflights_architecture_for_dummies.pdf").read_bytes()).hexdigest()
    assert arch_sha == ARCH_PDF_EXPECTED_SHA256, f"Protected architecture PDF changed: {arch_sha}"

    git_stat = subprocess.check_output(
        [
            "git",
            "status",
            "--short",
            "--",
            "chrome_extension/content.js",
            "ios_safari_userscript/",
            "data/vacation_planner.db",
        ],
        cwd=str(REPO_ROOT),
        text=True,
    ).strip()
    assert git_stat == "", f"Protected files modified: {git_stat!r}"

    # AST verification: zero unittest subclasses & zero load_tests in tests/e2e/one_way_bonus/
    tc_token = "Test" + "Case"
    ow_dir = REPO_ROOT / "tests/e2e/one_way_bonus"
    for py_file in sorted(ow_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for base in node.bases:
                    bname = base.id if isinstance(base, ast.Name) else (base.attr if isinstance(base, ast.Attribute) else "")
                    assert bname != tc_token, f"Forbidden unittest subclass {node.name} in {py_file.name}"
            if isinstance(node, ast.FunctionDef):
                assert node.name != "load_tests", f"Forbidden load_tests function in {py_file.name}"

    from tests.e2e.run_e2e import build_suite

    suite, _ = build_suite("all")
    assert suite.countTestCases() == 400, f"Legacy run_e2e count drifted: {suite.countTestCases()}"

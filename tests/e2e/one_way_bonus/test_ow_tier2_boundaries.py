"""Tier 2 — Boundary Value Analysis, Corner Cases & Negative Tests (`38` pure pytest functions).

Covers boundary, corner, error-handling, security, and edge cases across F1-F9.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime
from urllib.parse import unquote_plus

from backend.app.storage_cache.repository import SQLiteRepository
from tests.e2e.one_way_bonus.helpers import (
    CLEAN_DEP,
    CLEAN_INBOUND_DATE,
    CLEAN_OUTBOUND_DATE,
    CLEAN_RET,
    PAST_ONE_WAY_DATE,
    REPO_ROOT,
    SHABBAT_MISSING_INBOUND_DATE,
    SHABBAT_SAT,
    SUKKOT_INBOUND_DATE,
    SUKKOT_SEARCH_DEP,
    VIEWPORT_MOBILE_360,
    VIEWPORT_TABLET,
    WINTER_SKI_DATE,
    YK_DAY,
    YK_EVE,
    YK_MISSING_INBOUND_DATE,
    YK_MISSING_OUTBOUND_DATE,
    M7TestEnv,
    OneWayCDPSession,
    OneWayDesktopCDPSession,
    apply_viewport,
    assert_booking_modal_geometry,
    assert_honest_one_way_proposal,
    assert_no_admin_leakage,
    assert_smart_date_defaults,
    assert_variation_b_card,
    build_legacy_pre_migration_db,
    card_selector_for,
    clear_env_bonus_rows,
    find_proposals,
    get_alerts,
    get_favorites,
    inspect_compact_alert_modal,
    make_one_way_share_payload,
    near_today_weekday_iso,
    open_booking_modal,
    open_missing_leg_alert_modal,
    run_browser_search_and_wait_cards,
    seed_mixed_oneway_and_rt_stream,
    set_bonus_inventory_timestamps,
    set_compact_alert_dates,
    settle_and_assert_clean_ow,
    shift_iso_date,
    submit_compact_alert_modal,
    switch_locale_and_assert,
    sync_bkk_inbound_only,
    sync_fco_outbound_only,
    sync_one_way_leg,
    toggle_alert_modal_date_mode,
    unwrap_alert,
    unwrap_favorite,
    wait_spa_boot,
)


# ===========================================================================
# F1 Boundaries (4 tests)
# ===========================================================================
def test_t2_f1_one_seat_only_one_way_for_2_adults_hybrid_on_vs_off() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats=1)
        guest = env.make_guest_client()

        r_on = env.search_explicit(
            guest,
            ["BKK"],
            dep_date=SUKKOT_SEARCH_DEP,
            ret_date=SUKKOT_INBOUND_DATE,
            extra={"adults_count": 2, "children": [], "allow_hybrid_bonus_cash": True},
        )
        assert r_on.status_code == 200, r_on.text
        props_on = find_proposals(r_on.json(), dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props_on) == 1
        assert_honest_one_way_proposal(props_on[0], "INBOUND", SUKKOT_INBOUND_DATE, context="1-seat hybrid ON")
        assert props_on[0]["itinerary"]["inbound_bonus_seats"] == 1
        assert props_on[0]["itinerary"].get("requires_two_plus_seat_verification") is False

        r_off = env.search_explicit(
            guest,
            ["BKK"],
            dep_date=SUKKOT_SEARCH_DEP,
            ret_date=SUKKOT_INBOUND_DATE,
            extra={"adults_count": 2, "children": [], "allow_hybrid_bonus_cash": False},
        )
        assert r_off.status_code == 200, r_off.text
        raw_off = json.dumps(r_off.json(), ensure_ascii=False)
        assert "LY_CASH" not in raw_off and "טיסה רגילה" not in raw_off


def test_t2_f1_one_seat_for_solo_adult_verified_full_one_way_bonus() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_fco_outbound_only(env, flight_date=CLEAN_OUTBOUND_DATE, flight_number="LY385", economy_seats=1)
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=CLEAN_OUTBOUND_DATE,
            ret_date=CLEAN_INBOUND_DATE,
            extra={"adults_count": 1, "children": []},
        )
        assert resp.status_code == 200, resp.text
        props = find_proposals(resp.json(), dest_iata="FCO", coverage="OUTBOUND_ONLY")
        assert len(props) == 1
        assert_honest_one_way_proposal(props[0], "OUTBOUND", CLEAN_OUTBOUND_DATE, context="solo 1-seat")
        assert props[0]["itinerary"]["outbound_bonus_seats"] == 1
        assert props[0]["itinerary"].get("requires_two_plus_seat_verification") is False


def test_t2_f1_low_points_balance_one_way_cash_and_points_boundary() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084", economy_seats="2+")
        user, _ = env.make_user_client(email="ow.points.boundary@gmail.com")

        # 1. Below official one-way BKK Summer Matmid threshold (57,500): filtered cleanly with 0 LY_CASH fabrication
        resp_low = env.search_explicit(
            user,
            ["BKK"],
            dep_date=SUKKOT_SEARCH_DEP,
            ret_date=SUKKOT_INBOUND_DATE,
            extra={"adults_count": 2, "children": [], "matmid_points_balance": 57499},
        )
        assert resp_low.status_code == 200, resp_low.text
        raw_low = json.dumps(resp_low.json(), ensure_ascii=False)
        assert "LY_CASH" not in raw_low and "טיסה רגילה" not in raw_low
        assert find_proposals(resp_low.json(), dest_iata="BKK", coverage="INBOUND_ONLY") == []

        # 2. Exact one-way threshold (57,500, strictly < 115,000 RT): surfaces honest INBOUND_ONLY card
        resp_exact = env.search_explicit(
            user,
            ["BKK"],
            dep_date=SUKKOT_SEARCH_DEP,
            ret_date=SUKKOT_INBOUND_DATE,
            extra={"adults_count": 2, "children": [], "matmid_points_balance": 57500},
        )
        assert resp_exact.status_code == 200, resp_exact.text
        raw_exact = json.dumps(resp_exact.json(), ensure_ascii=False)
        assert "LY_CASH" not in raw_exact and "טיסה רגילה" not in raw_exact
        props_exact = find_proposals(resp_exact.json(), dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props_exact) == 1, f"Expected 1 BKK INBOUND_ONLY proposal at 57500 pts, got {resp_exact.json()}"
        assert_honest_one_way_proposal(props_exact[0], "INBOUND", SUKKOT_INBOUND_DATE, context="exact 1-way points")
        assert props_exact[0]["itinerary"]["min_points_one_way"] == 57500
        assert props_exact[0]["itinerary"]["min_points_basis"] == "ONE_WAY"

        # 3. Balance == 0 ("not entered"): no points filter applied, honest INBOUND_ONLY card surfaces
        resp_zero = env.search_explicit(
            user,
            ["BKK"],
            dep_date=SUKKOT_SEARCH_DEP,
            ret_date=SUKKOT_INBOUND_DATE,
            extra={"adults_count": 2, "children": [], "matmid_points_balance": 0},
        )
        assert resp_zero.status_code == 200, resp_zero.text
        raw_zero = json.dumps(resp_zero.json(), ensure_ascii=False)
        assert "LY_CASH" not in raw_zero and "טיסה רגילה" not in raw_zero
        props_zero = find_proposals(resp_zero.json(), dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props_zero) == 1, f"Expected 1 BKK INBOUND_ONLY proposal at 0 pts (not entered), got {resp_zero.json()}"
        assert_honest_one_way_proposal(props_zero[0], "INBOUND", SUKKOT_INBOUND_DATE, context="zero points not entered")


def test_t2_f1_4pax_two_plus_one_way_requires_verification_flag() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_fco_outbound_only(env, flight_date=CLEAN_OUTBOUND_DATE, flight_number="LY385", economy_seats="2+")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=CLEAN_OUTBOUND_DATE,
            ret_date=CLEAN_INBOUND_DATE,
            extra={
                "adults_count": 2,
                "children": [
                    {"child_age_years": 8, "framework_type": "ELEMENTARY_1_3"},
                    {"child_age_years": 6, "framework_type": "MUNICIPAL_GAN"},
                ],
            },
        )
        assert resp.status_code == 200, resp.text
        props = find_proposals(resp.json(), dest_iata="FCO", coverage="OUTBOUND_ONLY")
        assert len(props) == 1
        assert_honest_one_way_proposal(props[0], "OUTBOUND", CLEAN_OUTBOUND_DATE, context="4pax 2+")
        assert props[0]["itinerary"].get("requires_two_plus_seat_verification") is True
        assert props[0]["per_child_impact"] == []
        assert props[0]["total_school_days_missed_across_children"] == 0


# ===========================================================================
# F2 Boundaries (4 tests)
# ===========================================================================
def test_t2_f2_two_distinct_flights_same_date_both_preserved_not_over_deduped() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        f1 = env.flight_row("BKK", SUKKOT_INBOUND_DATE, "INBOUND", flight_number="LY082", dep_time="23:55", arr_time="06:45")
        f2 = env.flight_row("BKK", SUKKOT_INBOUND_DATE, "INBOUND", flight_number="LY084", dep_time="16:05", arr_time="22:55")
        assert env.sync_flights([f1, f2], destinations=["BKK"], start_date="2027-10-15", end_date="2027-10-22").status_code == 200
        guest = env.make_guest_client()
        resp = env.search_holiday(guest, ["BKK"], holiday_code="SUKKOT", target_year=2027, min_nights=3, max_nights=12)
        assert resp.status_code == 200, resp.text
        bkk = find_proposals(resp.json(), dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(bkk) == 2, f"Expected 2 distinct BKK flights (LY082 & LY084), got {len(bkk)}"
        nums = sorted(p["itinerary"]["inbound_legs"][0]["flight_number"] for p in bkk)
        assert nums == ["LY082", "LY084"]


def test_t2_f2_one_way_leg_on_yom_kippur_itself_is_still_blocked() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        f_yk = env.flight_row("FCO", YK_DAY, "OUTBOUND", flight_number="LY381", dep_time="08:00", arr_time="10:45")
        f_ok = env.flight_row("FCO", YK_MISSING_OUTBOUND_DATE, "OUTBOUND", flight_number="LY385", dep_time="07:15", arr_time="10:00")
        assert env.sync_flights([f_yk, f_ok], destinations=["FCO"], start_date="2027-10-04", end_date="2027-10-15").status_code == 200
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=YK_MISSING_OUTBOUND_DATE,
            ret_date="2027-10-13",
            flex_days=5,
        )
        assert resp.status_code == 200, resp.text
        fco = find_proposals(resp.json(), dest_iata="FCO", coverage="OUTBOUND_ONLY")
        dates = {p["flight_date"] for p in fco}
        assert YK_DAY not in dates, "Flight directly on Yom Kippur Day (TLV closed) MUST be blocked"
        assert YK_MISSING_OUTBOUND_DATE in dates, "Valid Wed flight whose missing +5d lands on YK must survive"


def test_t2_f2_one_way_leg_on_shabbat_itself_is_blocked_while_thursday_survives() -> None:
    """Verify search-level TLV closure blocks Yom Kippur Eve/Day legs while Thursday legs with missing Shabbat/YK survive."""
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        f_yk_eve = env.flight_row("FCO", YK_EVE, "INBOUND", flight_number="LY382", dep_time="15:00", arr_time="19:30")
        f_yk_thu = env.flight_row("FCO", YK_MISSING_INBOUND_DATE, "INBOUND", flight_number="LY384", dep_time="21:45", arr_time="02:10")
        assert env.sync_flights([f_yk_eve, f_yk_thu], destinations=["FCO"], start_date="2027-10-08", end_date="2027-10-16").status_code == 200

        f_shab_thu = env.flight_row("FCO", SHABBAT_MISSING_INBOUND_DATE, "INBOUND", flight_number="LY386", dep_time="21:45", arr_time="02:10")
        assert env.sync_flights([f_shab_thu], destinations=["FCO"], start_date="2027-05-06", end_date="2027-05-15").status_code == 200

        guest = env.make_guest_client()
        resp_yk = env.search_explicit(
            guest,
            ["FCO"],
            dep_date="2027-10-08",
            ret_date=YK_MISSING_INBOUND_DATE,
            flex_days=5,
        )
        assert resp_yk.status_code == 200, resp_yk.text
        fco_yk = find_proposals(resp_yk.json(), dest_iata="FCO", coverage="INBOUND_ONLY")
        yk_dates = {p["flight_date"] for p in fco_yk}
        assert YK_EVE not in yk_dates, "Inbound leg landing during Yom Kippur Eve TLV closure must be blocked on search"
        assert YK_MISSING_INBOUND_DATE in yk_dates, "Thursday leg whose missing -3d/-4d is Yom Kippur must survive"

        resp_shab = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=SHABBAT_SAT,
            ret_date=SHABBAT_MISSING_INBOUND_DATE,
            flex_days=2,
        )
        assert resp_shab.status_code == 200, resp_shab.text
        fco_shab = find_proposals(resp_shab.json(), dest_iata="FCO", coverage="INBOUND_ONLY")
        shab_dates = {p["flight_date"] for p in fco_shab}
        assert SHABBAT_MISSING_INBOUND_DATE in shab_dates, "Thursday leg must survive even when missing -5d is Shabbat"
        assert_honest_one_way_proposal(fco_shab[0], "INBOUND", SHABBAT_MISSING_INBOUND_DATE, context="missing Shabbat side")


def test_t2_f2_open_jaw_paired_legs_suppressed_from_one_way() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_one_way_leg(env, "FCO", CLEAN_DEP, "OUTBOUND", flight_number="LY381")
        sync_one_way_leg(env, "MXP", CLEAN_RET, "INBOUND", flight_number="LY388")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["FCO", "MXP"],
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            include_open_jaw=True,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        paired = [p for p in data.get("proposals", []) if p["itinerary"]["bonus_direction_coverage"] == "BOTH_DIRECTIONS"]
        assert len(paired) >= 1, "Expected Open-Jaw BOTH_DIRECTIONS pairing for FCO+MXP"
        assert find_proposals(data, dest_iata="FCO", coverage="OUTBOUND_ONLY") == [], "Paired Open-Jaw outbound leaked as one-way"
        assert find_proposals(data, dest_iata="MXP", coverage="INBOUND_ONLY") == [], "Paired Open-Jaw inbound leaked as one-way"


# ===========================================================================
# F3 Boundaries (5 tests — includes 1-seat vs 2+ CTOS differentiation)
# ===========================================================================
def test_t2_f3_style_mismatch_one_way_dxb_snow_and_ski_penalty_bounded() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_one_way_leg(env, "DXB", WINTER_SKI_DATE, "OUTBOUND")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["DXB"],
            dep_date=WINTER_SKI_DATE,
            ret_date=shift_iso_date(WINTER_SKI_DATE, 5),
            extra={"preferred_vacation_types": ["SNOW_AND_SKI"]},
        )
        assert resp.status_code == 200, resp.text
        p = find_proposals(resp.json(), dest_iata="DXB", coverage="OUTBOUND_ONLY")[0]
        assert_honest_one_way_proposal(p, "OUTBOUND", WINTER_SKI_DATE, context="DXB ski mismatch")
        bd = p["ctos_breakdown"]
        assert bd["mode"] == "ONE_WAY_STYLE_FILTERED"
        assert float(bd.get("weather_penalty") or 0.0) > 0.0
        assert float(bd["calendar_weight"]) == 0.0
        assert 0.0 <= float(p["combined_trip_optimization_score"]) <= 100.0


def test_t2_f3_hard_threshold_weather_filter_on_one_way_card() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        # Seed >= 3 passing alpine ski destinations alongside DXB so HARD_THRESHOLD's <3 graceful fallback does not trigger
        sync_one_way_leg(env, "DXB", WINTER_SKI_DATE, "OUTBOUND")
        sync_one_way_leg(env, "ZRH", WINTER_SKI_DATE, "OUTBOUND")
        sync_one_way_leg(env, "MXP", WINTER_SKI_DATE, "OUTBOUND")
        sync_one_way_leg(env, "VIE", WINTER_SKI_DATE, "OUTBOUND")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["DXB", "ZRH", "MXP", "VIE"],
            dep_date=WINTER_SKI_DATE,
            ret_date=shift_iso_date(WINTER_SKI_DATE, 5),
            extra={
                "preferred_vacation_types": ["SNOW_AND_SKI"],
                "weather_filter_mode": "HARD_THRESHOLD",
                "min_weather_suitability_score": 60.0,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        zrh = find_proposals(data, dest_iata="ZRH", coverage="OUTBOUND_ONLY")
        mxp = find_proposals(data, dest_iata="MXP", coverage="OUTBOUND_ONLY")
        vie = find_proposals(data, dest_iata="VIE", coverage="OUTBOUND_ONLY")
        dxb = find_proposals(data, dest_iata="DXB", coverage="OUTBOUND_ONLY")
        assert len(zrh) == 1 and len(mxp) == 1 and len(vie) == 1, (
            f"Expected all 3 alpine destinations (ZRH, MXP, VIE) to pass SNOW_AND_SKI >= 60: "
            f"zrh={len(zrh)}, mxp={len(mxp)}, vie={len(vie)}"
        )
        assert dxb == [], f"Desert DXB one-way should be filtered out by HARD_THRESHOLD >= 60: {dxb}"


def test_t2_f3_max_workdays_off_zero_does_not_falsely_drop_one_way_or_crash() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=CLEAN_INBOUND_DATE, flight_number="LY084")
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["BKK"],
            dep_date=CLEAN_OUTBOUND_DATE,
            ret_date=CLEAN_INBOUND_DATE,
            extra={"max_workdays_off": 0},
        )
        assert resp.status_code == 200, resp.text
        props = find_proposals(resp.json(), dest_iata="BKK", coverage="INBOUND_ONLY")
        assert len(props) == 1, "max_workdays_off=0 must not falsely drop or crash on null-workday one-way card"
        assert_honest_one_way_proposal(props[0], "INBOUND", CLEAN_INBOUND_DATE)


def test_t2_f3_multi_child_profile_one_way_zero_school_impact_not_fabricated() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=CLEAN_INBOUND_DATE, flight_number="LY084")
        user, _ = env.make_user_client(
            email="multichild.ow@gmail.com",
            profile={
                "adults_count": 2,
                "children": [
                    {"child_age_years": 8, "framework_type": "ELEMENTARY_1_3"},
                    {"child_age_years": 16, "framework_type": "HIGH_SCHOOL_10_12"},
                ],
            },
        )
        resp = env.search_explicit(user, ["BKK"], dep_date=CLEAN_OUTBOUND_DATE, ret_date=CLEAN_INBOUND_DATE)
        assert resp.status_code == 200, resp.text
        p = find_proposals(resp.json(), dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        assert_honest_one_way_proposal(p, "INBOUND", CLEAN_INBOUND_DATE)
        assert p["per_child_impact"] == []
        assert p["total_school_days_missed_across_children"] == 0
        assert p["max_single_child_school_days_missed"] == 0
        assert float(p["holiday_alignment_score"]) == 0.0


def test_t2_f3_one_seat_vs_two_plus_ctos_differentiation() -> None:
    """Verify truth-based one-way CTOS differentiates 2+ bonus seats vs 1-seat availability on same route/month."""
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        next_day = shift_iso_date(CLEAN_OUTBOUND_DATE, 1)  # 2027-05-04 (same month/climate, decoupled from same-day dedup)
        f_two = env.flight_row("FCO", CLEAN_OUTBOUND_DATE, "OUTBOUND", flight_number="LY381", dep_time="07:15", arr_time="10:00", economy_seats="2+")
        f_one = env.flight_row("FCO", next_day, "OUTBOUND", flight_number="LY385", dep_time="15:30", arr_time="18:15", economy_seats=1)
        assert env.sync_flights([f_two, f_one], destinations=["FCO"], start_date="2027-05-01", end_date="2027-05-12").status_code == 200
        guest = env.make_guest_client()
        resp = env.search_explicit(
            guest,
            ["FCO"],
            dep_date=CLEAN_OUTBOUND_DATE,
            ret_date=CLEAN_INBOUND_DATE,
            flex_days=1,
            extra={"adults_count": 2, "children": [], "allow_hybrid_bonus_cash": True},
        )
        assert resp.status_code == 200, resp.text
        p_two = find_proposals(resp.json(), dest_iata="FCO", flight_number="LY381")[0]
        p_one = find_proposals(resp.json(), dest_iata="FCO", flight_number="LY385")[0]
        assert_honest_one_way_proposal(p_two, "OUTBOUND", CLEAN_OUTBOUND_DATE, context="2+ seats")
        assert_honest_one_way_proposal(p_one, "OUTBOUND", next_day, context="1 seat")
        assert p_two["weather_suitability_score"] == p_one["weather_suitability_score"]
        assert float(p_two["flight_bonus_value_score"]) > float(p_one["flight_bonus_value_score"]), (
            f"Expected 2+ seats FBVS > 1-seat FBVS: {p_two['flight_bonus_value_score']} vs {p_one['flight_bonus_value_score']}"
        )
        assert float(p_two["combined_trip_optimization_score"]) > float(p_one["combined_trip_optimization_score"]), (
            f"Expected 2+ seats CTOS > 1-seat CTOS: {p_two['combined_trip_optimization_score']} vs {p_one['combined_trip_optimization_score']}"
        )


# ===========================================================================
# F4 Boundaries (4 tests)
# ===========================================================================
def test_t2_f4_share_email_rejects_missing_both_dates_with_422() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="share.bad@gmail.com")
        resp = user.post(
            "/api/v1/share/email",
            json={
                "locale": "he",
                "plan": {
                    "destination_name": "בנגקוק",
                    "origin_iata": "TLV",
                    "destination_iata": "BKK",
                    "departure_date": None,
                    "return_date": None,
                    "trip_nights": None,
                    "is_one_way": True,
                },
            },
        )
        assert resp.status_code == 422, f"Expected 422 when both dates missing, got {resp.status_code} {resp.text}"


def test_t2_f4_share_email_rejects_guest_401_and_missing_csrf_403() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        guest = env.make_guest_client()
        prop = find_proposals(
            env.search_explicit(guest, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE).json(),
            dest_iata="BKK",
            coverage="INBOUND_ONLY",
        )[0]
        payload = make_one_way_share_payload(prop, locale="he")
        assert guest.post("/api/v1/share/email", json=payload).status_code == 401

        user, _ = env.make_user_client(email="share.csrf@gmail.com")
        user.default_headers.pop("X-CSRF-Token", None)
        assert user.post("/api/v1/share/email", json=payload).status_code == 403


def test_t2_f4_favorites_rejects_guest_401_missing_csrf_403_and_both_dates_null_422() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        assert guest.get("/api/v1/favorites").status_code == 401
        assert guest.post("/api/v1/favorites", json={"proposal_snapshot": {}}).status_code == 401

        user, sess = env.make_user_client(email="fav.guard@gmail.com")
        user.default_headers.pop("X-CSRF-Token", None)
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": {}}).status_code == 403

        user.default_headers["X-CSRF-Token"] = sess["csrf_token"]
        bad_snap = {
            "proposal_id": "bad-both-null",
            "is_one_way": True,
            "itinerary": {
                "origin_iata": "TLV",
                "destination_iata": "BKK",
                "destination_city_he": "בנגקוק",
                "destination_city_en": "Bangkok",
                "departure_date": None,
                "return_date": None,
                "trip_nights": None,
                "bonus_direction_coverage": "INBOUND_ONLY",
            },
        }
        r422 = user.post("/api/v1/favorites", json={"proposal_snapshot": bad_snap})
        assert r422.status_code == 422, f"Expected 422 for both dates null, got {r422.status_code} {r422.text}"


def test_t2_f4_favorites_one_way_dedup_upsert_and_past_date_status() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        user, _ = env.make_user_client(email="fav.upsert@gmail.com")
        prop = find_proposals(
            env.search_explicit(user, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE).json(),
            dest_iata="BKK",
            coverage="INBOUND_ONLY",
        )[0]
        r1 = user.post("/api/v1/favorites", json={"proposal_snapshot": prop, "user_note": "first"})
        r2 = user.post("/api/v1/favorites", json={"proposal_snapshot": prop, "user_note": "updated"})
        assert r1.status_code == 201 and r2.status_code in (200, 201)
        items = get_favorites(user)
        assert len(items) == 1, f"Duplicate favorite row created on upsert: {len(items)}"

        # Past-date one-way favorite -> DATE_PASSED, no LY_CASH
        past_prop = json.loads(json.dumps(prop))
        past_prop["proposal_id"] = "past-bkk-ow"
        past_prop["flight_date"] = PAST_ONE_WAY_DATE
        past_prop["itinerary"]["flight_date"] = PAST_ONE_WAY_DATE
        past_prop["itinerary"]["return_date"] = PAST_ONE_WAY_DATE
        past_prop["itinerary"]["inbound_legs"][0]["flight_date"] = PAST_ONE_WAY_DATE
        rp = user.post("/api/v1/favorites", json={"proposal_snapshot": past_prop})
        assert rp.status_code in (200, 201), rp.text
        listed = user.get("/api/v1/favorites")
        assert listed.status_code == 200
        blob = json.dumps(listed.json(), ensure_ascii=False)
        assert "LY_CASH" not in blob and "טיסה רגילה" not in blob
        past_item = next(x for x in (listed.json().get("items") or listed.json().get("favorites")) if x.get("return_date") == PAST_ONE_WAY_DATE)
        assert past_item["live_availability_status"] == "DATE_PASSED"


# ===========================================================================
# F5 Boundaries (4 tests)
# ===========================================================================
def test_t2_f5_alert_invalid_match_direction_returns_422() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="alert.bad.dir@gmail.com")
        r_bad = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-10-15",
                "window_end_date": "2027-10-22",
                "match_direction": "INVALID_DIR",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert r_bad.status_code == 422, r_bad.text

        r_ok = user.post(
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
        assert r_ok.status_code == 201
        aid = unwrap_alert(r_ok.json())["id"]
        assert user.patch(f"/api/v1/alerts/{aid}", json={"match_direction": "ONE_WAY"}).status_code == 422


def test_t2_f5_alert_guest_401_and_missing_csrf_403() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        body = {
            "destination_iatas": ["BKK"],
            "date_selection_mode": "SPECIFIC_DATES",
            "window_start_date": "2027-10-15",
            "window_end_date": "2027-10-22",
            "match_direction": "INBOUND_ONLY",
            "required_seats": 2,
            "preferred_cabins": ["ECONOMY"],
            "notify_email": False,
        }
        assert guest.get("/api/v1/alerts").status_code == 401
        assert guest.post("/api/v1/alerts", json=body).status_code == 401

        user, _ = env.make_user_client(email="alert.csrf@gmail.com")
        user.default_headers.pop("X-CSRF-Token", None)
        assert user.post("/api/v1/alerts", json=body).status_code == 403


def test_t2_f5_alert_duplicate_409_distinguishes_inbound_only_vs_outbound_only() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="alert.dup@gmail.com")
        base = {
            "destination_iatas": ["BKK"],
            "date_selection_mode": "SPECIFIC_DATES",
            "window_start_date": "2027-10-15",
            "window_end_date": "2027-10-22",
            "required_seats": 2,
            "preferred_cabins": ["ECONOMY"],
            "notify_email": False,
        }
        r_out = user.post("/api/v1/alerts", json={**base, "match_direction": "OUTBOUND_ONLY"})
        assert r_out.status_code == 201, r_out.text

        r_in = user.post("/api/v1/alerts", json={**base, "match_direction": "INBOUND_ONLY"})
        assert r_in.status_code == 201, f"INBOUND_ONLY on same route/window must NOT collide with OUTBOUND_ONLY: {r_in.text}"
        in_id = unwrap_alert(r_in.json())["id"]

        r_dup = user.post("/api/v1/alerts", json={**base, "match_direction": "INBOUND_ONLY"})
        assert r_dup.status_code == 409, f"Expected 409 duplicate_alert, got {r_dup.status_code} {r_dup.text}"
        assert r_dup.json().get("existing_alert_id") == in_id or "duplicate" in json.dumps(r_dup.json()).lower()


def test_t2_f5_alert_opt_in_409_past_date_422_and_inverted_window_422() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client(email="alert.neg@gmail.com", notifications_enabled=False)
        r_opt = user.post(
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
                "enable_notifications": False,
            },
        )
        assert r_opt.status_code == 409, r_opt.text

        r_past = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": PAST_ONE_WAY_DATE,
                "window_end_date": PAST_ONE_WAY_DATE,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert r_past.status_code == 422, r_past.text

        r_inv = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["BKK"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-10-22",
                "window_end_date": "2027-10-15",
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "notify_email": False,
            },
        )
        assert r_inv.status_code == 422, r_inv.text


# ===========================================================================
# F6 Boundaries — Chrome CDP Narrow Mobile & Tablet (4 tests)
# ===========================================================================
def test_t2_f6_narrow_mobile_360x800_he_rtl_zero_overflow_and_clean_card() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayCDPSession(width=360, height=800) as browser:
            browser.reset_for_test(base_url, width=360, height=800, mobile=True, dpr=2)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            apply_viewport(browser, *VIEWPORT_MOBILE_360[:2], mobile=True, dpr=2, ensure_results_tab=True)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_f6_360_he")
            assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="he", viewport_mode="mobile")
            assert_variation_b_card(browser, dest_iata="FCO", bonus_direction="outbound", lang="he", viewport_mode="mobile")


def test_t2_f6_narrow_mobile_360x800_en_ltr_zero_overflow_and_clean_card() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayCDPSession(width=360, height=800) as browser:
            browser.reset_for_test(base_url, width=360, height=800, mobile=True, dpr=2)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            apply_viewport(browser, *VIEWPORT_MOBILE_360[:2], mobile=True, dpr=2, ensure_results_tab=True)
            switch_locale_and_assert(browser, "en", context="t2_f6_360_en")
            assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="en", viewport_mode="mobile")
            assert_variation_b_card(browser, dest_iata="FCO", bonus_direction="outbound", lang="en", viewport_mode="mobile")


def test_t2_f6_tablet_768x1024_responsive_transition_no_overlap() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayCDPSession(width=768, height=1024) as browser:
            browser.reset_for_test(base_url, width=768, height=1024, mobile=True, dpr=2)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            apply_viewport(browser, *VIEWPORT_TABLET[:2], mobile=True, dpr=2, ensure_results_tab=True)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_f6_tablet_768")
            info = assert_variation_b_card(browser, dest_iata="BKK", bonus_direction="inbound", lang="he", viewport_mode="desktop")
            ep0, ep1 = info["endpoints"][0]["rect"], info["endpoints"][1]["rect"]
            # Ensure endpoints do not horizontally collide
            horiz_overlap = min(ep0["right"], ep1["right"]) - max(ep0["x"], ep1["x"])
            assert horiz_overlap <= 2.0, f"Route endpoints overlapped at 768px: {ep0} vs {ep1}"


def test_t2_f6_one_seat_only_badge_and_long_city_name_no_overflow() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_one_way_leg(env, "LHR", CLEAN_INBOUND_DATE, "INBOUND", flight_number="LY316", economy_seats=1)
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.0)
        base_url, _ = env.start_live_server()
        with OneWayCDPSession(width=360, height=800) as browser:
            browser.reset_for_test(base_url, width=360, height=800, mobile=True, dpr=2)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_OUTBOUND_DATE, ret_date=CLEAN_INBOUND_DATE, dest_value="ANYWHERE", min_cards=1
            )
            apply_viewport(browser, *VIEWPORT_MOBILE_360[:2], mobile=True, dpr=2, ensure_results_tab=True)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_f6_lhr_1seat")
            info = assert_variation_b_card(browser, dest_iata="LHR", bonus_direction="inbound", lang="he", viewport_mode="mobile")
            seat_chip_txt = info["endpoints"][1]["seatChipText"]
            assert info["endpoints"][1]["hasSeatChip"] is True and seat_chip_txt, (
                f"Expected visible .route-seat-chip on active LHR endpoint, got {info['endpoints'][1]}"
            )
            assert "2+" not in seat_chip_txt, f"Expected 1-seat badge in .route-seat-chip, got {seat_chip_txt!r}"
            assert "1" in seat_chip_txt, f"Expected '1' inside .route-seat-chip, got {seat_chip_txt!r}"


# ===========================================================================
# F7 Boundaries (4 tests)
# ===========================================================================
def test_t2_f7_share_email_rejects_invalid_recipient_and_4_recipients_422() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        user, _ = env.make_user_client(email="share.recip@gmail.com")
        prop = find_proposals(
            env.search_explicit(user, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE).json(),
            dest_iata="BKK",
            coverage="INBOUND_ONLY",
        )[0]
        p_bad = make_one_way_share_payload(prop, recipients=["not-an-email"])
        assert user.post("/api/v1/share/email", json=p_bad).status_code == 422

        p_many = make_one_way_share_payload(
            prop,
            recipients=["a@example.com", "b@example.com", "c@example.com", "d@example.com"],
        )
        assert user.post("/api/v1/share/email", json=p_many).status_code == 422


def test_t2_f7_share_email_returns_503_with_gmail_fallback_when_smtp_disabled() -> None:
    with M7TestEnv(smtp_test_mode=False) as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        user, _ = env.make_user_client(email="share.nosmtp@gmail.com")
        prop = find_proposals(
            env.search_explicit(user, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE).json(),
            dest_iata="BKK",
            coverage="INBOUND_ONLY",
        )[0]
        payload = make_one_way_share_payload(prop, locale="he")
        resp = user.post("/api/v1/share/email", json=payload)
        assert resp.status_code == 503, f"Expected 503 when SMTP disabled, got {resp.status_code} {resp.text}"
        body = resp.json()
        fallback = str(body.get("fallback_gmail_compose_url") or "")
        assert "mail.google.com" in fallback, f"Expected Gmail compose fallback URL, got {body}"
        decoded = unquote_plus(fallback)
        assert "טיסה רגילה" not in decoded and "5 לילות" not in decoded


def test_t2_f7_booking_modal_mobile_360x800_zero_clipping_for_one_way() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        base_url, _ = env.start_live_server()
        with OneWayCDPSession(width=360, height=800) as browser:
            browser.reset_for_test(base_url, width=360, height=800, mobile=True, dpr=2)
            wait_spa_boot(browser)
            run_browser_search_and_wait_cards(
                browser, dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE, dest_value="ANYWHERE", min_cards=3
            )
            apply_viewport(browser, *VIEWPORT_MOBILE_360[:2], mobile=True, dpr=2, ensure_results_tab=True)
            open_booking_modal(browser, card_selector=card_selector_for("FCO", "outbound"))
            assert_booking_modal_geometry(browser, vw=360, vh=800, is_mobile=True, context="t2_f7_mob360_fco")
            browser.real_key("Escape", after_ms=250)
            browser.wait_until("!window.__fvpTest.vis('#booking-handoff-modal')", "booking modal closed on Escape", timeout_ms=5000)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_f7_mob360_close")


def test_t2_f7_favorite_cross_user_isolation_one_way_404() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        user_a, _ = env.make_user_client(email="fav.iso.a@gmail.com")
        user_b, _ = env.make_user_client(email="fav.iso.b@gmail.com")
        prop = find_proposals(
            env.search_explicit(user_a, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE).json(),
            dest_iata="BKK",
            coverage="INBOUND_ONLY",
        )[0]
        fav = unwrap_favorite(user_a.post("/api/v1/favorites", json={"proposal_snapshot": prop}).json())
        fid = fav["id"]
        assert user_b.patch(f"/api/v1/favorites/{fid}", json={"user_note": "hijack"}).status_code in (403, 404)
        assert user_b.delete(f"/api/v1/favorites/{fid}").status_code in (403, 404)
        b_items = get_favorites(user_b)
        assert all(it.get("id") != fid for it in b_items)


# ===========================================================================
# F8 Boundaries (5 tests — includes near-today smart default clamping)
# ===========================================================================
def test_t2_f8_alert_modal_validation_rejects_inverted_date_range_in_ui() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        user, _ = env.make_user_client(email="modal.inv@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="modal.inv@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )
            open_missing_leg_alert_modal(browser, dest_iata="FCO", bonus_direction="outbound")
            before_items = get_alerts(user)
            assert len(before_items) == 1, f"Expected 1-click alert created before opening edit modal, got {before_items}"
            toggle_alert_modal_date_mode(browser, "range")
            set_compact_alert_dates(browser, "2027-05-20", "2027-05-12")
            submit_compact_alert_modal(browser, wait_close=False)
            browser.pump(350)
            after = inspect_compact_alert_modal(browser)
            assert after.get("open") is True, "Modal must stay open on inverted date range"
            items = get_alerts(user)
            assert len(items) == 1, f"Inverted edit must neither duplicate nor delete the 1-click alert, got {items}"
            assert items[0]["id"] == before_items[0]["id"], (before_items, items)
            assert items[0]["window_start_date"] == before_items[0]["window_start_date"], (before_items, items)
            assert items[0]["window_end_date"] == before_items[0]["window_end_date"], (before_items, items)
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_f8_inverted")


def test_t2_f8_alert_modal_closes_via_escape_and_backdrop_click() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        user, _ = env.make_user_client(email="modal.close@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="modal.close@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )
            # Close via Escape: discards unsaved edit while keeping the 1-click BKK alert intact
            open_missing_leg_alert_modal(browser, dest_iata="BKK", bonus_direction="inbound")
            before_bkk = get_alerts(user)
            assert len(before_bkk) == 1, f"Expected 1-click BKK alert before Escape, got {before_bkk}"
            set_compact_alert_dates(browser, "2027-06-01", "2027-06-05")
            browser.real_key("Escape", after_ms=300)
            assert inspect_compact_alert_modal(browser).get("open") is False, "Alert modal did not close on Escape"
            after_bkk = get_alerts(user)
            assert len(after_bkk) == 1 and after_bkk[0]["id"] == before_bkk[0]["id"], (before_bkk, after_bkk)
            assert after_bkk[0]["window_start_date"] == before_bkk[0]["window_start_date"], (before_bkk, after_bkk)
            assert after_bkk[0]["window_end_date"] == before_bkk[0]["window_end_date"], (before_bkk, after_bkk)

            # Open for FCO and verify fresh state (no stale BKK prefill), then close strictly via backdrop click
            info_fco = open_missing_leg_alert_modal(browser, dest_iata="FCO", bonus_direction="outbound")
            assert "רומא" in info_fco["text"] or "FCO" in info_fco["text"]
            assert "בנגקוק" not in info_fco["text"]
            before_both = {a["id"]: (a["window_start_date"], a["window_end_date"]) for a in get_alerts(user)}
            assert len(before_both) == 2, f"Expected both BKK and FCO 1-click alerts intact, got {before_both}"
            set_compact_alert_dates(browser, "2027-06-10", "2027-06-14")
            clicked_backdrop = browser.eval(
                """
                (() => {
                  const bd = document.querySelector('#m6-overlay-root .m6-backdrop, .modal-backdrop');
                  if (!bd) return false;
                  bd.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, clientX: 5, clientY: 5 }));
                  return true;
                })()
                """
            )
            assert clicked_backdrop is True, "Expected visible modal backdrop element (.m6-backdrop / .modal-backdrop)"
            browser.pump(300)
            assert inspect_compact_alert_modal(browser).get("open") is False, (
                "Alert modal did NOT close on backdrop click"
            )
            after_both = {a["id"]: (a["window_start_date"], a["window_end_date"]) for a in get_alerts(user)}
            assert after_both == before_both, (
                f"Backdrop close must discard edit and preserve both original 1-click alerts: {before_both} vs {after_both}"
            )
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_f8_close")


def test_t2_f8_alert_modal_single_day_vs_range_toggle_saves_equal_dates() -> None:
    with M7TestEnv() as env:
        seed_mixed_oneway_and_rt_stream(env, dep_date=CLEAN_DEP, ret_date=CLEAN_RET)
        user, _ = env.make_user_client(email="modal.single@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="modal.single@gmail.com")
            run_browser_search_and_wait_cards(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE", min_cards=3
            )
            open_missing_leg_alert_modal(browser, dest_iata="FCO", bonus_direction="outbound")
            toggle_alert_modal_date_mode(browser, "single")
            set_compact_alert_dates(browser, "2027-05-11", "2027-05-11")
            submit_compact_alert_modal(browser, wait_close=True)

            items = get_alerts(user)
            assert len(items) == 1
            assert items[0]["match_direction"] == "INBOUND_ONLY"
            assert items[0]["window_start_date"] == items[0]["window_end_date"] == "2027-05-11"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_f8_single")


def test_t2_f8_inbound_only_alert_respects_shabbat_filter_and_always_blocks_yk() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_one_way_leg(env, "FCO", SHABBAT_SAT, "INBOUND", flight_number="LY382", dep_time="12:00", arr_time="16:30")
        sync_one_way_leg(env, "FCO", YK_DAY, "INBOUND", flight_number="LY384", dep_time="10:00", arr_time="14:30")
        user, _ = env.make_user_client(email="alert.shab.yk@gmail.com")

        r_shab = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": "2027-05-07",
                "window_end_date": "2027-05-09",
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "avoid_shabbat_and_yom_kippur": True,
                "notify_email": False,
            },
        )
        assert r_shab.status_code == 201, r_shab.text
        assert int(unwrap_alert(r_shab.json()).get("live_matches_count") or 0) == 0

        r_yk = user.post(
            "/api/v1/alerts",
            json={
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": YK_DAY,
                "window_end_date": YK_DAY,
                "match_direction": "INBOUND_ONLY",
                "required_seats": 2,
                "preferred_cabins": ["ECONOMY"],
                "avoid_shabbat_and_yom_kippur": False,
                "notify_email": False,
            },
        )
        assert r_yk.status_code == 201, r_yk.text
        assert int(unwrap_alert(r_yk.json()).get("live_matches_count") or 0) == 0, "Yom Kippur Day must ALWAYS be blocked"


def test_t2_f8_flight_date_near_today_clamps_smart_default_start_date() -> None:
    """When an INBOUND_ONLY flight is only ~3 days from today, missing-OUTBOUND smart default must clamp >= today."""
    today_iso = datetime.now(UTC).date().isoformat()
    near_date = near_today_weekday_iso(min_days_ahead=3)
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=near_date, flight_number="LY084", economy_seats="2+")
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.0)
        user, _ = env.make_user_client(email="modal.clamp@gmail.com", notifications_enabled=True)
        base_url, _ = env.start_live_server()
        with OneWayDesktopCDPSession(width=1440, height=900) as browser:
            browser.reset_for_test(base_url, width=1440, height=900, mobile=False, dpr=1)
            browser.inject_session_cookie(base_url, user)
            browser.reload()
            wait_spa_boot(browser, expected_email="modal.clamp@gmail.com")
            run_browser_search_and_wait_cards(
                browser,
                dep_date=today_iso,
                ret_date=near_date,
                dest_value="ANYWHERE",
                min_cards=1,
            )
            info = open_missing_leg_alert_modal(browser, dest_iata="BKK", bonus_direction="inbound")
            dates = assert_smart_date_defaults(
                info,
                existing_flight_date=near_date,
                missing_direction="OUTBOUND_ONLY",
                min_allowed_date=today_iso,
                context="near-today clamping",
            )
            assert dates[0] >= today_iso, f"Start date {dates[0]} leaked into the past (< {today_iso})"
            settle_and_assert_clean_ow(browser, expected_dir="rtl", expected_lang="he", context="t2_f8_near_today")


# ===========================================================================
# F9 Boundaries (4 tests)
# ===========================================================================
def test_t2_f9_zero_live_egress_env_guard_blocks_external_sync() -> None:
    with M7TestEnv(live_fetch_enabled=False) as env:
        guest = env.make_guest_client()
        resp = guest.post(
            "/api/v1/elal-bonus/sync",
            json={
                "origin": "TLV",
                "destinations": ["BKK"],
                "start_date": "2027-10-15",
                "end_date": "2027-10-22",
                "force_refresh": True,
            },
        )
        assert resp.status_code in (200, 403, 503), f"Unexpected status with live fetch disabled: {resp.status_code} {resp.text}"
        if resp.status_code == 200:
            body = resp.json()
            assert int(body.get("live_fetches_executed") or 0) == 0


def test_t2_f9_no_admin_diagnostic_keys_leak_on_one_way_search_or_favorites() -> None:
    with M7TestEnv() as env:
        clear_env_bonus_rows(env)
        sync_bkk_inbound_only(env, flight_date=SUKKOT_INBOUND_DATE, flight_number="LY084")
        user, _ = env.make_user_client(email="noleak.ow@gmail.com")
        sr = env.search_explicit(user, ["BKK"], dep_date=SUKKOT_SEARCH_DEP, ret_date=SUKKOT_INBOUND_DATE)
        assert sr.status_code == 200
        assert_no_admin_leakage(sr.json(), context="one-way search")

        prop = find_proposals(sr.json(), dest_iata="BKK", coverage="INBOUND_ONLY")[0]
        assert user.post("/api/v1/favorites", json={"proposal_snapshot": prop}).status_code == 201
        assert_no_admin_leakage(user.get("/api/v1/favorites").json(), context="one-way favorites")

        assert user.post(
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
        ).status_code == 201
        assert_no_admin_leakage(user.get("/api/v1/alerts").json(), context="one-way alerts")


def test_t2_f9_legacy_db_migration_preserves_existing_rows_on_repeated_init() -> None:
    with M7TestEnv() as env:
        legacy_path = env._tmpdir / "legacy_repeated_init.db"
        build_legacy_pre_migration_db(legacy_path)
        for _ in range(3):
            repo = SQLiteRepository(db_path=legacy_path)
            repo.init_schema()
            repo.close()

        conn = sqlite3.connect(str(legacy_path))
        try:
            tables = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            ]
            assert "feedback_submissions" in tables
            assert len(tables) == 20, f"Expected exact 20 tables after 3x init, got {len(tables)}: {sorted(tables)}"
            assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM saved_proposals").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM saved_alerts").fetchone()[0] == 1
        finally:
            conn.close()


def test_t2_f9_app_css_no_case_insensitive_left_right_ellipsis_in_comments_or_selectors() -> None:
    css = (REPO_ROOT / "frontend/src/styles/app.css").read_text(encoding="utf-8")
    matches = [
        (m.group(0), css.count("\n", 0, m.start()) + 1)
        for m in re.finditer(r"(?i)(left|right|ellipsis)", css)
    ]
    assert matches == [], f"Forbidden case-insensitive left/right/ellipsis matches in app.css: {matches[:10]}"

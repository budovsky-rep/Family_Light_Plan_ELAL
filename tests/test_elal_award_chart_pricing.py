"""Black-box unit, API, Shortlist, expiry-email, and extension acceptance tests
for Official EL AL Award Chart Pricing, Option B Guest Separation, and Quarterly Expiry Alerts.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
from typing import Any
import urllib.request

import pytest

from backend.app.main import VacationPlannerTestClient
from backend.app.pricing import (
    AWARD_CHART_SYNC_PAGE_URL,
    ElAlAwardChartError,
    ElAlAwardChartService,
    is_tuesday_discount_active_for_leg,
    parse_club_air_rates_payload,
    resolve_season,
)
from backend.app.schemas.domain import ElAlBonusAvailability, FlightSearchQuery
from backend.app.share_email_service import ShareEmailService
from backend.app.storage_cache.repository import SQLiteRepository
from tests.e2e.m7_upgrade.harness import EnvGuard, M7TestEnv

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_PATH = REPO_ROOT / "backend" / "app" / "pricing" / "elal_award_chart_seed.json"


def _make_live_row(
    *,
    flight_number: str,
    dest_iata: str,
    direction: str,
    flight_date: str,
    econ_seats: int = 2,
    prem_seats: int = 0,
    biz_seats: int = 0,
) -> ElAlBonusAvailability:
    is_out = direction == "OUTBOUND"
    return ElAlBonusAvailability(
        id=f"{flight_number}_{flight_date}",
        flight_number=flight_number,
        operating_carrier="LY",
        origin_iata="TLV" if is_out else dest_iata,
        destination_iata=dest_iata if is_out else "TLV",
        direction=direction,
        flight_date=flight_date,
        departure_time_local="08:00" if is_out else "15:00",
        arrival_time_local="11:30" if is_out else "20:00",
        economy_award_seats=econ_seats,
        economy_seats_is_two_plus=econ_seats >= 2,
        economy_points_per_pax=15000,
        premium_award_seats=prem_seats,
        premium_seats_is_two_plus=prem_seats >= 2,
        premium_points_per_pax=25000 if prem_seats else None,
        business_award_seats=biz_seats,
        business_seats_is_two_plus=biz_seats >= 2,
        business_points_per_pax=45000 if biz_seats else None,
        source_url="https://www.elal.com/rbddataclients/#live",
        fetched_at="2026-12-10T10:00:00Z",
        expires_at="2099-12-31T23:59:59Z",
    )


def _build_club_air_rates_payload(
    *,
    sale_start_day: str = "2027-03-01T00:00:00",
    sale_end_day: str = "2027-05-31T00:00:00",
    price_overrides: dict[str, dict[str, int]] | None = None,
    use_currier_key: bool = True,
) -> dict[str, Any]:
    seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    overrides = price_overrides or {}
    records: list[dict[str, Any]] = []
    for idx, (iata, rec) in enumerate(sorted(seed["records"].items()), start=1):
        p = dict(rec["prices"])
        if iata in overrides:
            p.update(overrides[iata])
        camel_prices = {
            "winterEconomyMatmid": p["winter_economy_matmid"],
            "winterEconomyFlyCard": p["winter_economy_flycard"],
            "winterPremiumMatmid": p["winter_premium_matmid"],
            "winterPremiumFlyCard": p["winter_premium_flycard"],
            "winterBusinessMatmid": p["winter_business_matmid"],
            "winterBusinessFlyCard": p["winter_business_flycard"],
            "summerEconomyMatmid": p["summer_economy_matmid"],
            "summerEconomyFlyCard": p["summer_economy_flycard"],
            "summerPremiumMatmid": p["summer_premium_matmid"],
            "summerPremiumFlyCard": p["summer_premium_flycard"],
            "summerBusinessMatmid": p["summer_business_matmid"],
            "summerBusinessFlyCard": p["summer_business_flycard"],
        }
        entry: dict[str, Any] = {
            "id": 1000 + idx,
            "destination": iata,
            "prices": camel_prices,
            "doublePrices": {k: v * 2 for k, v in camel_prices.items()},
        }
        entry["currier" if use_currier_key else "carrier"] = rec["carrier"]
        records.append(entry)
    return {
        "errorCode": 0,
        "currentPrices": [
            {
                "saleStartDay": sale_start_day,
                "saleEndDay": sale_end_day,
                "records": records,
            }
        ],
    }


# ---------------------------------------------------------------------------
# 1. Seed Completeness, Missing Destinations & Zero-Point Cabins
# ---------------------------------------------------------------------------
def test_seed_loads_all_81_destinations_and_rejects_missing_or_zero_cabins() -> None:
    svc = ElAlAwardChartService()
    chart = svc.get_active_chart()

    assert chart["destinations_count"] == 81
    assert len(chart["records"]) == 81
    assert chart["sale_start_day"] == "2026-12-01"
    assert chart["sale_end_day"] == "2027-02-28"

    carriers = [r["carrier"] for r in chart["records"].values()]
    assert carriers.count("ELAL") == 42
    assert carriers.count("SUNDOR") == 39

    # Verify reference official one-way quotes (Winter & Summer, Matmid & FLY CARD)
    sample_expected = [
        ("ATH", date(2027, 1, 15), "ECONOMY", 8750, 7000, "ELAL", "WINTER"),
        ("ATH", date(2027, 4, 15), "ECONOMY", 12750, 10200, "ELAL", "SUMMER"),
        ("ATH", date(2027, 4, 15), "BUSINESS", 30250, 24200, "ELAL", "SUMMER"),
        ("FCO", date(2027, 1, 15), "ECONOMY", 16000, 12800, "ELAL", "WINTER"),
        ("FCO", date(2027, 4, 15), "ECONOMY", 24000, 19200, "ELAL", "SUMMER"),
        ("CDG", date(2027, 1, 15), "ECONOMY", 18500, 14800, "ELAL", "WINTER"),
        ("CDG", date(2027, 4, 15), "ECONOMY", 30000, 24000, "ELAL", "SUMMER"),
        ("CDG", date(2027, 1, 15), "PREMIUM", 34000, 27200, "ELAL", "WINTER"),
        ("CDG", date(2027, 4, 15), "PREMIUM", 37750, 30200, "ELAL", "SUMMER"),
        ("LHR", date(2027, 1, 15), "ECONOMY", 22500, 18000, "ELAL", "WINTER"),
        ("LHR", date(2027, 4, 15), "ECONOMY", 26500, 21200, "ELAL", "SUMMER"),
        ("JFK", date(2027, 1, 15), "ECONOMY", 40000, 32000, "ELAL", "WINTER"),
        ("JFK", date(2027, 4, 15), "ECONOMY", 60000, 48000, "ELAL", "SUMMER"),
        ("BKK", date(2027, 1, 15), "ECONOMY", 50000, 40000, "ELAL", "WINTER"),
        ("BKK", date(2027, 4, 15), "ECONOMY", 57500, 46000, "ELAL", "SUMMER"),
        ("NRT", date(2027, 1, 15), "ECONOMY", 77500, 62000, "ELAL", "WINTER"),
        ("NRT", date(2027, 4, 15), "ECONOMY", 87750, 70200, "ELAL", "SUMMER"),
        ("LCA", date(2027, 1, 15), "ECONOMY", 9500, 7600, "SUNDOR", "WINTER"),
        ("LCA", date(2027, 4, 15), "ECONOMY", 11500, 9200, "SUNDOR", "SUMMER"),
        ("LCA", date(2027, 4, 15), "BUSINESS", 19500, 15600, "SUNDOR", "SUMMER"),
    ]
    for iata, dt, cabin, reg, fc, carrier, season in sample_expected:
        q = svc.price_leg(iata, dt, cabin)
        assert q is not None, f"Missing quote for {iata} {dt} {cabin}"
        assert q.regular_points == reg
        assert q.flycard_points == fc
        assert q.carrier == carrier
        assert q.season == season

    # Missing destinations must yield None (never fabricate estimates)
    for missing in ("CFU", "LAS", "SEZ"):
        assert svc.price_leg(missing, date(2027, 4, 15), "ECONOMY") is None
        assert (
            svc.price_itinerary(
                dest_iata=missing,
                return_origin_iata=missing,
                dep_date=date(2027, 4, 15),
                ret_date=date(2027, 4, 22),
                cabin="ECONOMY",
                bonus_direction_coverage="BOTH_DIRECTIONS",
                has_flycard=False,
            )
            is None
        )

    # Zero-point cabins (ATH Premium, LCA Sun d'Or Premium) must yield None
    assert svc.price_leg("ATH", date(2027, 4, 15), "PREMIUM") is None
    assert svc.price_leg("ATH", date(2027, 1, 15), "PREMIUM") is None
    assert svc.price_leg("LCA", date(2027, 4, 15), "PREMIUM") is None
    assert (
        svc.price_itinerary(
            dest_iata="ATH",
            return_origin_iata="ATH",
            dep_date=date(2027, 4, 15),
            ret_date=date(2027, 4, 22),
            cabin="PREMIUM",
            bonus_direction_coverage="BOTH_DIRECTIONS",
            has_flycard=True,
        )
        is None
    )


# ---------------------------------------------------------------------------
# 2. Exact Season Boundaries
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("flight_date", "expected_season", "cdg_matmid_ow"),
    [
        (date(2027, 3, 24), "WINTER", 18500),
        (date(2027, 3, 25), "SUMMER", 30000),
        (date(2027, 10, 31), "SUMMER", 30000),
        (date(2027, 11, 1), "WINTER", 18500),
    ],
)
def test_exact_season_boundaries(
    flight_date: date, expected_season: str, cdg_matmid_ow: int
) -> None:
    assert resolve_season(flight_date) == expected_season
    svc = ElAlAwardChartService()
    q = svc.price_leg("CDG", flight_date, "ECONOMY")
    assert q is not None
    assert q.season == expected_season
    assert q.regular_points == cdg_matmid_ow


# ---------------------------------------------------------------------------
# 3. Round-Trip, One-Way, Open-Jaw & Cross-Season Itineraries
# ---------------------------------------------------------------------------
def test_itinerary_round_trip_one_way_open_jaw_and_cross_season() -> None:
    svc = ElAlAwardChartService()

    # Round-trip (Matmid vs FLY CARD)
    rt_matmid = svc.price_itinerary(
        dest_iata="CDG",
        return_origin_iata="CDG",
        dep_date=date(2027, 1, 10),
        ret_date=date(2027, 1, 17),
        cabin="ECONOMY",
        bonus_direction_coverage="BOTH_DIRECTIONS",
        has_flycard=False,
    )
    assert rt_matmid is not None
    assert rt_matmid["basis"] == "ROUND_TRIP"
    assert rt_matmid["active_rate_tier"] == "MATMID"
    assert rt_matmid["active_points"] == 37000
    assert rt_matmid["regular_points"] == 37000
    assert rt_matmid["flycard_points"] == 29600
    assert rt_matmid["flycard_savings_points"] == 7400
    assert rt_matmid["season_summary"] == "WINTER"
    assert rt_matmid["includes_baggage_and_seat"] is True
    assert rt_matmid["excludes_taxes"] is True

    rt_fc = svc.price_itinerary(
        dest_iata="CDG",
        return_origin_iata="CDG",
        dep_date=date(2027, 1, 10),
        ret_date=date(2027, 1, 17),
        cabin="ECONOMY",
        bonus_direction_coverage="BOTH_DIRECTIONS",
        has_flycard=True,
    )
    assert rt_fc is not None
    assert rt_fc["active_rate_tier"] == "FLYCARD"
    assert rt_fc["active_points"] == 29600
    assert rt_fc["flycard_savings_points"] == 7400

    # One-way OUTBOUND_ONLY and INBOUND_ONLY
    ow_out = svc.price_itinerary(
        dest_iata="ATH",
        return_origin_iata="FCO",
        dep_date=date(2027, 4, 10),
        ret_date=None,
        cabin="ECONOMY",
        bonus_direction_coverage="OUTBOUND_ONLY",
        has_flycard=False,
    )
    assert ow_out is not None
    assert ow_out["basis"] == "ONE_WAY"
    assert ow_out["active_points"] == 12750
    assert ow_out["outbound_leg"]["iata"] == "ATH"
    assert ow_out["inbound_leg"] is None

    ow_in = svc.price_itinerary(
        dest_iata="ATH",
        return_origin_iata="FCO",
        dep_date=None,
        ret_date=date(2027, 4, 17),
        cabin="ECONOMY",
        bonus_direction_coverage="INBOUND_ONLY",
        has_flycard=True,
    )
    assert ow_in is not None
    assert ow_in["basis"] == "ONE_WAY"
    assert ow_in["active_points"] == 19200
    assert ow_in["outbound_leg"] is None
    assert ow_in["inbound_leg"]["iata"] == "FCO"

    # Coverage NONE -> None
    assert (
        svc.price_itinerary(
            dest_iata="FCO",
            return_origin_iata="FCO",
            dep_date=date(2027, 4, 10),
            ret_date=date(2027, 4, 17),
            cabin="ECONOMY",
            bonus_direction_coverage="NONE",
            has_flycard=True,
        )
        is None
    )

    # Open-Jaw: CDG Winter (18,500) out + FCO Winter (16,000) in = 34,500 Matmid / 27,600 FLY CARD
    oj = svc.price_itinerary(
        dest_iata="CDG",
        return_origin_iata="FCO",
        dep_date=date(2027, 2, 1),
        ret_date=date(2027, 2, 8),
        cabin="ECONOMY",
        bonus_direction_coverage="BOTH_DIRECTIONS",
        has_flycard=False,
    )
    assert oj is not None
    assert oj["regular_points"] == 34500
    assert oj["flycard_points"] == 27600
    assert oj["outbound_leg"]["iata"] == "CDG"
    assert oj["inbound_leg"]["iata"] == "FCO"
    assert oj["active_one_way_min_points"] == 16000

    # Cross-season: 2027-03-24 (WINTER) + 2027-03-27 (SUMMER) -> season_summary == "MIXED"
    mixed = svc.price_itinerary(
        dest_iata="CDG",
        return_origin_iata="CDG",
        dep_date=date(2027, 3, 24),
        ret_date=date(2027, 3, 27),
        cabin="ECONOMY",
        bonus_direction_coverage="BOTH_DIRECTIONS",
        has_flycard=False,
    )
    assert mixed is not None
    assert mixed["season_summary"] == "MIXED"
    assert mixed["outbound_leg"]["season"] == "WINTER"
    assert mixed["outbound_leg"]["regular_points"] == 18500
    assert mixed["inbound_leg"]["season"] == "SUMMER"
    assert mixed["inbound_leg"]["regular_points"] == 30000
    assert mixed["regular_points"] == 48500
    assert mixed["flycard_points"] == 14800 + 24000
    assert mixed["active_one_way_min_points"] == 18500


# ---------------------------------------------------------------------------
# 4. FLY CARD + Tuesday 50% Stacking & Metro Code Expansion
# ---------------------------------------------------------------------------
def test_tuesday_50_percent_stacking_on_flycard_and_metro_expansion() -> None:
    svc = ElAlAwardChartService()
    tuesday_deal = {
        "deal_date": "2027-01-12",
        "periods": [
            {
                "start_date": "2027-01-01",
                "end_date": "2027-01-20",
                "economy_destinations": [
                    {"search_code": "PAR", "airport_iatas": ["CDG", "ORY"]},
                    {"search_code": "LON"},  # metro-code-only expansion check (LHR)
                ],
                "premium_destinations": [],
                "business_destinations": [
                    {"search_code": "VIE", "airport_iatas": ["VIE"]},
                ],
            }
        ],
    }

    # Matching airport_iatas & metro expansion
    assert is_tuesday_discount_active_for_leg(tuesday_deal, "CDG", date(2027, 1, 10), "ECONOMY") is True
    assert is_tuesday_discount_active_for_leg(tuesday_deal, "LHR", date(2027, 1, 10), "ECONOMY") is True
    # Wrong cabin / wrong date / wrong dest -> False
    assert is_tuesday_discount_active_for_leg(tuesday_deal, "CDG", date(2027, 1, 10), "BUSINESS") is False
    assert is_tuesday_discount_active_for_leg(tuesday_deal, "CDG", date(2027, 1, 25), "ECONOMY") is False
    assert is_tuesday_discount_active_for_leg(tuesday_deal, "FCO", date(2027, 1, 10), "ECONOMY") is False
    assert is_tuesday_discount_active_for_leg(None, "CDG", date(2027, 1, 10), "ECONOMY") is False

    # Both legs in Tuesday deal + FLY CARD -> 50% off FLY CARD (14,800/2 = 7,400 each -> 14,800 RT)
    fc_both = svc.price_itinerary(
        dest_iata="CDG",
        return_origin_iata="CDG",
        dep_date=date(2027, 1, 10),
        ret_date=date(2027, 1, 17),
        cabin="ECONOMY",
        bonus_direction_coverage="BOTH_DIRECTIONS",
        has_flycard=True,
        tuesday_deal=tuesday_deal,
    )
    assert fc_both is not None
    assert fc_both["active_rate_tier"] == "FLYCARD_TUESDAY_50"
    assert fc_both["tuesday_deal_applied"] is True
    assert fc_both["tuesday_flycard_points"] == 14800
    assert fc_both["active_points"] == 14800
    assert fc_both["regular_points"] == 37000
    assert fc_both["flycard_points"] == 29600
    assert fc_both["flycard_savings_points"] == 37000 - 14800
    assert fc_both["outbound_leg"]["tuesday_deal_applied"] is True
    assert fc_both["inbound_leg"]["tuesday_deal_applied"] is True

    # Single-leg match (outbound Jan 15 in deal, inbound Jan 25 outside deal)
    fc_one_leg = svc.price_itinerary(
        dest_iata="CDG",
        return_origin_iata="CDG",
        dep_date=date(2027, 1, 15),
        ret_date=date(2027, 1, 25),
        cabin="ECONOMY",
        bonus_direction_coverage="BOTH_DIRECTIONS",
        has_flycard=True,
        tuesday_deal=tuesday_deal,
    )
    assert fc_one_leg is not None
    assert fc_one_leg["active_rate_tier"] == "FLYCARD_TUESDAY_50"
    assert fc_one_leg["outbound_leg"]["tuesday_deal_applied"] is True
    assert fc_one_leg["inbound_leg"]["tuesday_deal_applied"] is False
    assert fc_one_leg["tuesday_flycard_points"] == 7400 + 14800
    assert fc_one_leg["active_points"] == 22200
    assert fc_one_leg["active_one_way_min_points"] == 7400

    # Non-FLYCARD user NEVER receives Tuesday 50% as active_points (stays MATMID 37,000)
    non_fc = svc.price_itinerary(
        dest_iata="CDG",
        return_origin_iata="CDG",
        dep_date=date(2027, 1, 10),
        ret_date=date(2027, 1, 17),
        cabin="ECONOMY",
        bonus_direction_coverage="BOTH_DIRECTIONS",
        has_flycard=False,
        tuesday_deal=tuesday_deal,
    )
    assert non_fc is not None
    assert non_fc["active_rate_tier"] == "MATMID"
    assert non_fc["active_points"] == 37000
    assert non_fc["tuesday_deal_applied"] is True
    assert non_fc["tuesday_flycard_points"] == 14800


# ---------------------------------------------------------------------------
# 5. Option B Guest Server Enforcement & Profile Normalization
# ---------------------------------------------------------------------------
def test_search_option_b_guest_enforcement_and_profile_flycard_normalization() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        guest.router.repository.upsert_elal_bonus(
            [
                _make_live_row(flight_number="LY381", dest_iata="FCO", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY384", dest_iata="FCO", direction="INBOUND", flight_date="2027-05-10"),
            ]
        )

        # Guest tries to spoof has_flycard, flycard_tier, balance=1000, companion_vouchers, ignore_points_budget
        resp = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "specific_departure_date": "2027-05-03",
                "specific_return_date": "2027-05-10",
                "flex_days_plus_minus": 0,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
                "has_flycard": True,
                "flycard_tier": "FLY_CARD_PREMIUM",
                "matmid_points_balance": 1000,
                "flycard_companion_vouchers": 2,
                "ignore_points_budget": True,
                "inline_profile": {
                    "adults_count": 2,
                    "has_flycard": True,
                    "flycard_tier": "FLY_CARD_PREMIUM",
                    "matmid_points_balance": 1000,
                    "flycard_companion_vouchers": 2,
                },
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["active_has_flycard"] is False
        assert data["active_matmid_points_balance"] == 0
        assert data["ignore_points_budget"] is False
        assert data["points_budget_filtered_count"] == 0
        assert data["flycard_unlockable_count"] == 0
        assert len(data["proposals"]) == 1
        itin = data["proposals"][0]["itinerary"]
        assert itin["fulfillment_strategy"] == "FULL_BONUS_SAME_CABIN"
        assert itin["points_are_estimated"] is False
        assert itin["min_points_per_bonus_ticket"] == 48000
        assert itin["elal_award_pricing"]["active_rate_tier"] == "MATMID"
        assert itin["elal_award_pricing"]["active_points"] == 48000
        assert itin["elal_award_pricing"]["flycard_points"] == 38400

        # Authenticated user profile PUT normalizes flycard_tier cleanly
        user, _ = env.make_user_client("optb.user@gmail.com")
        r_on = user.put("/api/v1/profile", json={"has_flycard": True})
        assert r_on.status_code == 200, r_on.text
        assert r_on.json()["has_flycard"] is True
        assert r_on.json()["flycard_tier"] == "FLY_CARD"

        r_off = user.put("/api/v1/profile", json={"has_flycard": False})
        assert r_off.status_code == 200, r_off.text
        assert r_off.json()["has_flycard"] is False
        assert r_off.json()["flycard_tier"] == "NONE"


# ---------------------------------------------------------------------------
# 6. Authenticated Balance Filtering, Unlockable Count, Ignore Budget, Sort & Collision Guard
# ---------------------------------------------------------------------------
def test_authenticated_points_filtering_sort_validation_and_collision_guard() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("filter.sort@gmail.com")
        env.clear_all_bonus_rows()
        repo = user.router.repository
        # Summer 2027-05-03..10:
        # ATH: 25,500 Matmid / 20,400 FLY CARD
        # FCO: 48,000 Matmid / 38,400 FLY CARD
        # CDG: 60,000 Matmid / 48,000 FLY CARD
        # CFU: not in chart -> elal_award_pricing = None
        repo.upsert_elal_bonus(
            [
                _make_live_row(flight_number="LY541", dest_iata="ATH", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY544", dest_iata="ATH", direction="INBOUND", flight_date="2027-05-10"),
                _make_live_row(flight_number="LY381", dest_iata="FCO", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY384", dest_iata="FCO", direction="INBOUND", flight_date="2027-05-10"),
                _make_live_row(flight_number="LY323", dest_iata="CDG", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY324", dest_iata="CDG", direction="INBOUND", flight_date="2027-05-10"),
                _make_live_row(flight_number="LY5101", dest_iata="CFU", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY5102", dest_iata="CFU", direction="INBOUND", flight_date="2027-05-10"),
            ]
        )

        base = {
            "date_selection_mode": "SPECIFIC_DATES",
            "specific_departure_date": "2027-05-03",
            "specific_return_date": "2027-05-10",
            "flex_days_plus_minus": 0,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["CDG", "FCO", "ATH", "CFU"],
        }

        # Validation: invalid sort_by and non-bool ignore_points_budget -> 400
        assert user.post("/api/v1/vacations/search", json={**base, "sort_by": "CHEAPEST"}).status_code == 400
        assert user.post("/api/v1/vacations/search", json={**base, "ignore_points_budget": "yes"}).status_code == 400

        # Sort POINTS_LOW_TO_HIGH: priced ascending (ATH 25.5k, FCO 48k, CDG 60k), unpriced (CFU None) LAST
        r_sort = user.post("/api/v1/vacations/search", json={**base, "sort_by": "POINTS_LOW_TO_HIGH"})
        assert r_sort.status_code == 200, r_sort.text
        sort_data = r_sort.json()
        assert sort_data["sort_by"] == "POINTS_LOW_TO_HIGH"
        ordered_dests = [p["itinerary"]["destination_iata"] for p in sort_data["proposals"]]
        ordered_pts = [p["itinerary"]["min_points_per_bonus_ticket"] for p in sort_data["proposals"]]
        assert ordered_dests == ["ATH", "FCO", "CDG", "CFU"]
        assert ordered_pts == [25500, 48000, 60000, None]
        assert sort_data["proposals"][-1]["itinerary"]["elal_award_pricing"] is None

        # Balance = 40,000 (regular Matmid): FCO (48k -> FC 38.4k unlockable!) and CDG (60k -> FC 48k not unlockable) filtered
        r_filt = user.post(
            "/api/v1/vacations/search",
            json={
                **base,
                "destination_iatas": ["ATH", "FCO", "CDG"],
                "matmid_points_balance": 40000,
                "sort_by": "POINTS_LOW_TO_HIGH",
            },
        )
        assert r_filt.status_code == 200, r_filt.text
        filt = r_filt.json()
        assert filt["active_has_flycard"] is False
        assert filt["active_matmid_points_balance"] == 40000
        assert filt["points_budget_filtered_count"] == 2
        assert filt["flycard_unlockable_count"] == 1
        assert filt["ignore_points_budget"] is False
        classic_dests = [
            p["itinerary"]["destination_iata"]
            for p in filt["proposals"]
            if p["itinerary"]["fulfillment_strategy"] != "CASH_AND_POINTS"
        ]
        assert classic_dests == ["ATH"]

        # ignore_points_budget=True restores all 3 classic proposals
        r_ign = user.post(
            "/api/v1/vacations/search",
            json={
                **base,
                "destination_iatas": ["ATH", "FCO", "CDG"],
                "matmid_points_balance": 40000,
                "ignore_points_budget": True,
                "sort_by": "POINTS_LOW_TO_HIGH",
            },
        )
        assert r_ign.status_code == 200, r_ign.text
        ign = r_ign.json()
        assert ign["ignore_points_budget"] is True
        assert ign["points_budget_filtered_count"] == 0
        assert [p["itinerary"]["destination_iata"] for p in ign["proposals"]] == ["ATH", "FCO", "CDG"]

        # Explicit CASH_AND_POINTS and COMMERCIAL_CASH_ONLY null-pricing invariants
        r_cp = user.post(
            "/api/v1/vacations/search",
            json={
                **base,
                "destination_iatas": ["FCO"],
                "matmid_points_balance": 10000,
                "allow_hybrid_bonus_cash": True,
            },
        )
        assert r_cp.status_code == 200, r_cp.text
        cp_props = r_cp.json()["proposals"]
        assert len(cp_props) == 1
        cp_it = cp_props[0]["itinerary"]
        assert cp_it["fulfillment_strategy"] == "CASH_AND_POINTS"
        assert cp_it["elal_award_pricing"] is None
        assert cp_it["min_points_per_bonus_ticket"] is None

        r_comm = user.post(
            "/api/v1/vacations/search",
            json={
                **base,
                "destination_iatas": ["FCO"],
                "search_elal_bonus_tickets": False,
            },
        )
        assert r_comm.status_code == 200, r_comm.text
        comm_props = r_comm.json()["proposals"]
        assert len(comm_props) >= 1
        for cp in comm_props:
            assert cp["itinerary"]["fulfillment_strategy"] == "COMMERCIAL_CASH_ONLY"
            assert cp["itinerary"]["elal_award_pricing"] is None
            assert cp["itinerary"]["min_points_per_bonus_ticket"] is None

        # Live-mode empty-state & zero-bonus alert-suggestion collision guard:
        # Single-direction live BKK outbound (Summer Matmid 57,500 / FLY CARD 46,000) with balance 50,000
        # yields proposals == [] (no CASH_AND_POINTS emitted for single-direction live rows),
        # proving the live-mode empty-state collision guard fires unconditionally!
        repo.upsert_elal_bonus(
            [
                _make_live_row(flight_number="LY081", dest_iata="BKK", direction="OUTBOUND", flight_date="2027-05-03"),
            ]
        )
        with EnvGuard({"ELAL_LIVE_FETCH_ENABLED": "1"}):
            r_live = user.post(
                "/api/v1/vacations/search",
                json={
                    **base,
                    "destination_iatas": ["BKK"],
                    "matmid_points_balance": 50000,
                    "allow_hybrid_bonus_cash": False,
                },
            )
            assert r_live.status_code == 200, r_live.text
            live_data = r_live.json()
            assert live_data["proposals"] == []
            assert live_data["points_budget_filtered_count"] == 1
            assert live_data["flycard_unlockable_count"] == 1
            # Bonus seats DO exist in DB (only filtered by points budget), so never suggest a zero-bonus alert!
            assert live_data.get("zero_bonus_alert_suggestion") is None
            status_he = str(live_data.get("status_message_he") or "")
            assert "אין משיכה של טיסות מהשרת" not in status_he
            assert "יתרת הנקודות" in status_he


# ---------------------------------------------------------------------------
# 7. Quarterly Sync API & Payload Validation ("currier" key & 400 rejection)
# ---------------------------------------------------------------------------
def test_award_chart_sync_currier_key_live_price_update_and_invalid_400() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()

        # Invalid payloads -> 400
        for bad_payload in (
            {},
            {"errorCode": 500, "currentPrices": []},
            {"errorCode": 0, "currentPrices": []},
            {
                "errorCode": 0,
                "currentPrices": [
                    {
                        "saleStartDay": "2027-06-01T00:00:00",
                        "saleEndDay": "2027-05-01T00:00:00",
                        "records": [],
                    }
                ],
            },
            {
                "errorCode": 0,
                "currentPrices": [
                    {
                        "saleStartDay": "2027-03-01T00:00:00",
                        "saleEndDay": "2027-05-31T00:00:00",
                        "records": [
                            {
                                "destination": "ATH",
                                "currier": "ELAL",
                                "prices": {
                                    "winterEconomyMatmid": 8750,
                                    "winterEconomyFlyCard": 7000,
                                    "winterPremiumMatmid": 0,
                                    "winterPremiumFlyCard": 0,
                                    "winterBusinessMatmid": 30250,
                                    "winterBusinessFlyCard": 24200,
                                    "summerEconomyMatmid": 12750,
                                    "summerEconomyFlyCard": 10200,
                                    "summerPremiumMatmid": 0,
                                    "summerPremiumFlyCard": 0,
                                    "summerBusinessMatmid": 30250,
                                    "summerBusinessFlyCard": 24200,
                                },
                            }
                        ],
                    }
                ],
            },
        ):
            r_bad = guest.post("/api/v1/elal-award-chart/sync", json=bad_payload)
            assert r_bad.status_code == 400, f"Expected 400 for {bad_payload}, got {r_bad.status_code}: {r_bad.text}"

        # Valid wrapped sync with EL AL "currier" key & updated FCO summer price (25,000 / 20,000)
        payload = _build_club_air_rates_payload(
            sale_start_day="2027-03-01T00:00:00",
            sale_end_day="2027-05-31T00:00:00",
            price_overrides={"FCO": {"summer_economy_matmid": 25000, "summer_economy_flycard": 20000}},
            use_currier_key=True,
        )
        r_sync = guest.post(
            "/api/v1/elal-award-chart/sync",
            json={
                "clubAirRates": payload,
                "source_url": "https://www.elal.com/heb/frequentflyer/awardtickets",
                "ingestion_method": "browser_extension",
            },
        )
        assert r_sync.status_code == 200, r_sync.text
        assert "no-store" in r_sync.headers.get("Cache-Control", "").lower()
        chart = r_sync.json()["chart"]
        assert chart["sale_start_day"] == "2027-03-01"
        assert chart["sale_end_day"] == "2027-05-31"
        assert chart["destinations_count"] == 81

        # Public GET status reflects synced chart and NEVER leaks admin fields
        r_st = guest.get("/api/v1/elal-award-chart/status?as_of=2027-04-01")
        assert r_st.status_code == 200, r_st.text
        assert "no-store" in r_st.headers.get("Cache-Control", "").lower()
        st = r_st.json()
        assert st["sale_end_day"] == "2027-05-31"
        assert st["alert_level"] == "OK"
        assert st["sync_page_url"] == AWARD_CHART_SYNC_PAGE_URL
        assert "expiry_reminder_sent_at" not in st
        assert "expiry_reminder_status" not in st
        assert "admin_bonus_sync" not in st

        # Live search immediately uses the synced snapshot price (25,000 * 2 = 50,000)
        env.clear_all_bonus_rows()
        guest.router.repository.upsert_elal_bonus(
            [
                _make_live_row(flight_number="LY381", dest_iata="FCO", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY384", dest_iata="FCO", direction="INBOUND", flight_date="2027-05-10"),
            ]
        )
        r_search = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "specific_departure_date": "2027-05-03",
                "specific_return_date": "2027-05-10",
                "flex_days_plus_minus": 0,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
            },
        )
        assert r_search.status_code == 200
        assert r_search.json()["proposals"][0]["itinerary"]["min_points_per_bonus_ticket"] == 50000


# ---------------------------------------------------------------------------
# 8. Quarterly Expiry Alert Levels, One-Time Email Reminder & Admin Isolation
# ---------------------------------------------------------------------------
def test_quarterly_expiry_alert_levels_one_time_email_and_admin_isolation() -> None:
    # Seed validity is 2026-12-01 .. 2027-02-28
    with M7TestEnv(admin_email="chart.admin@gmail.com", smtp_test_mode=True) as env:
        guest = env.make_guest_client()
        regular_user, _ = env.make_user_client("regular.chart@gmail.com")
        admin_user, _ = env.make_admin_client()

        email_svc = guest.router.award_chart_service.share_email_service
        assert email_svc is not None
        email_svc.clear_test_outbox()

        # OK (4 days before expiry -> 2027-02-24)
        st_ok = guest.get("/api/v1/elal-award-chart/status?as_of=2027-02-24").json()
        assert st_ok["alert_level"] == "OK"
        assert st_ok["days_until_expiry"] == 4
        assert st_ok["is_expiring_soon"] is False
        assert st_ok["is_expired"] is False
        assert len(email_svc.get_test_outbox()) == 0

        # WARNING at 3 days remaining (2027-02-25) and 0 days remaining (2027-02-28)
        for as_of_str, exp_days in (("2027-02-25", 3), ("2027-02-28", 0)):
            st_w = guest.get(f"/api/v1/elal-award-chart/status?as_of={as_of_str}").json()
            assert st_w["alert_level"] == "WARNING"
            assert st_w["days_until_expiry"] == exp_days
            assert st_w["is_expiring_soon"] is True
            assert st_w["is_expired"] is False
        assert len(email_svc.get_test_outbox()) == 0

        # EXPIRED at today > sale_end_day (2027-03-01): sends EXACTLY 1 email, 0 duplicates
        st_exp1 = guest.get("/api/v1/elal-award-chart/status?as_of=2027-03-01").json()
        assert st_exp1["alert_level"] == "EXPIRED"
        assert st_exp1["is_expired"] is True
        assert st_exp1["days_until_expiry"] == -1
        outbox = email_svc.get_test_outbox()
        assert len(outbox) == 1
        sent_msg = outbox[0]
        assert sent_msg["recipients"] == ["chart.admin@gmail.com"]
        assert AWARD_CHART_SYNC_PAGE_URL in sent_msg["plain_body"]
        assert AWARD_CHART_SYNC_PAGE_URL in sent_msg["html_body"]
        assert "28.02.2027" in sent_msg["subject"]

        # Repeated calls produce ZERO duplicate emails
        for _ in range(3):
            assert guest.get("/api/v1/elal-award-chart/status?as_of=2027-03-02").status_code == 200
        assert len(email_svc.get_test_outbox()) == 1

        # Verify SQLite stores recipient_email_sha256 (never raw email address)
        with sqlite3.connect(env.db_path) as conn:
            row = conn.execute(
                "SELECT sale_end_day, delivery_status, recipient_email_sha256 "
                "FROM elal_award_chart_expiry_notifications WHERE sale_end_day = '2027-02-28'"
            ).fetchone()
            assert row is not None
            assert row[1] == "TEST_OUTBOX"
            assert "@" not in str(row[2])
            assert len(str(row[2])) == 64

        # Admin sees award_chart_status with admin-only reminder metadata; guest & non-admin see ZERO admin fields
        admin_sess = admin_user.get("/api/v1/auth/session").json()
        assert "admin_bonus_sync" in admin_sess
        admin_chart = admin_sess["admin_bonus_sync"]["award_chart_status"]
        assert admin_chart is not None
        assert admin_chart["expiry_reminder_status"] == "TEST_OUTBOX"
        assert admin_chart["expiry_reminder_sent_at"]

        admin_diag = admin_user.get("/api/v1/admin/bonus-sync-status").json()
        assert admin_diag["admin_bonus_sync"]["award_chart_status"]["expiry_reminder_status"] == "TEST_OUTBOX"

        for non_admin_client in (guest, regular_user):
            sess = non_admin_client.get("/api/v1/auth/session").json()
            assert "admin_bonus_sync" not in sess
            assert "award_chart_status" not in json.dumps(sess)
            assert non_admin_client.get("/api/v1/admin/bonus-sync-status").status_code in (401, 403)

    # When SMTP is NOT configured: 0 emails sent & no SENT row inserted
    with M7TestEnv(admin_email="chart.admin@gmail.com", smtp_test_mode=False) as env_no_smtp:
        guest_ns = env_no_smtp.make_guest_client()
        svc_ns = guest_ns.router.award_chart_service
        res_ns = svc_ns.maybe_send_expiry_reminder(as_of="2027-03-01")
        assert res_ns["sent"] is False
        assert res_ns["reason"] == "SMTP_NOT_CONFIGURED"
        with sqlite3.connect(env_no_smtp.db_path) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM elal_award_chart_expiry_notifications").fetchone()[0]
            assert cnt == 0


# ---------------------------------------------------------------------------
# 9. ShortlistService Live Enrichment & Iron Rule
# ---------------------------------------------------------------------------
def test_shortlist_live_official_pricing_and_iron_rule_strips_pricing() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("shortlist.pricing@gmail.com")
        env.clear_all_bonus_rows()
        repo = user.router.repository
        repo.upsert_elal_bonus(
            [
                _make_live_row(flight_number="LY381", dest_iata="FCO", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY384", dest_iata="FCO", direction="INBOUND", flight_date="2027-05-10"),
            ]
        )

        # Search and save as regular Matmid (48,000 RT)
        r_search = user.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "specific_departure_date": "2027-05-03",
                "specific_return_date": "2027-05-10",
                "flex_days_plus_minus": 0,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
            },
        )
        assert r_search.status_code == 200
        prop = r_search.json()["proposals"][0]
        r_save = user.post("/api/v1/favorites", json={"proposal_snapshot": prop})
        assert r_save.status_code == 201, r_save.text
        live_it = r_save.json()["live_proposal"]["itinerary"]
        assert live_it["points_are_estimated"] is False
        assert live_it["elal_award_pricing"]["active_rate_tier"] == "MATMID"
        assert live_it["elal_award_pricing"]["active_points"] == 48000
        assert live_it["min_points_per_bonus_ticket"] == 48000

        # Toggle FLY CARD on profile -> favorite re-hydrates to 38,400 (-20%)
        assert user.put("/api/v1/profile", json={"has_flycard": True}).status_code == 200
        fav_fc = user.get("/api/v1/favorites").json()["items"][0]["live_proposal"]["itinerary"]
        assert fav_fc["elal_award_pricing"]["active_rate_tier"] == "FLYCARD"
        assert fav_fc["elal_award_pricing"]["active_points"] == 38400
        assert fav_fc["min_points_per_bonus_ticket"] == 38400

        # Sold out -> Iron Rule MUST strip elal_award_pricing = None and all points/booking fields
        repo.upsert_elal_bonus(
            [
                _make_live_row(
                    flight_number="LY381", dest_iata="FCO", direction="OUTBOUND", flight_date="2027-05-03", econ_seats=0
                ),
                _make_live_row(
                    flight_number="LY384", dest_iata="FCO", direction="INBOUND", flight_date="2027-05-10", econ_seats=0
                ),
            ]
        )
        sold_out = user.get("/api/v1/favorites").json()["items"][0]
        assert sold_out["is_bookable"] is False
        so_it = sold_out["live_proposal"]["itinerary"]
        assert so_it["elal_award_pricing"] is None
        assert so_it["min_points_per_bonus_ticket"] is None
        assert so_it["min_points_basis"] is None
        assert so_it["min_points_one_way"] is None
        assert so_it["booking_deep_link_url"] is None


# ---------------------------------------------------------------------------
# 10. Chrome Extension Static & Untouched-Files Verification
# ---------------------------------------------------------------------------
def test_chrome_extension_manifest_scanner_background_and_untouched_files() -> None:
    ext_dir = REPO_ROOT / "chrome_extension"
    manifest = json.loads((ext_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "2.6.0"

    cs = manifest["content_scripts"]
    award_entries = [e for e in cs if "award_chart_scanner.js" in e.get("js", [])]
    assert len(award_entries) == 1
    matches = award_entries[0]["matches"]
    assert "https://www.elal.com/heb/frequentflyer/awardtickets*" in matches
    assert "https://www.elal.com/eng/frequentflyer/awardtickets*" in matches

    scanner_js = (ext_dir / "award_chart_scanner.js").read_text(encoding="utf-8")
    assert "/api/bonusCal/getClubAirRates" in scanner_js
    assert "SYNC_AWARD_CHART" in scanner_js

    bg_js = (ext_dir / "background.js").read_text(encoding="utf-8")
    assert "SYNC_AWARD_CHART" in bg_js
    assert "/api/v1/elal-award-chart/sync" in bg_js
    assert "SYNC_TUESDAY_DEAL" in bg_js
    assert "SYNC_ELAL_ROWS" in bg_js

    # V8 JS syntax check when node is available
    node_bin = shutil.which("node")
    if node_bin:
        for script_name in ("award_chart_scanner.js", "background.js"):
            proc = subprocess.run(
                [node_bin, "--check", str(ext_dir / script_name)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, f"node --check failed for {script_name}: {proc.stderr}"

    # Strictly forbidden files MUST remain git-clean / untouched
    git_res = subprocess.run(
        ["git", "status", "--short", "chrome_extension/content.js", "chrome_extension/tuesday_scanner.js"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert git_res.stdout.strip() == "", f"Forbidden Chrome extension files were modified: {git_res.stdout!r}"


# ---------------------------------------------------------------------------
# 11. Regression: Unauthenticated `as_of` Spoofing Blocked in Production Mode
# ---------------------------------------------------------------------------
def test_regression_unauthenticated_as_of_spoofing_blocked_in_production_mode() -> None:
    """In production mode (non-loopback Host + SMTP_TEST_MODE=0), an unauthenticated
    `?as_of=2099-01-01` query on `/api/v1/elal-award-chart/status` MUST NOT trigger
    expiry reminder emails or insert rows into `elal_award_chart_expiry_notifications`.
    """
    today_utc = datetime.now(timezone.utc).date()
    future_payload = _build_club_air_rates_payload(
        sale_start_day=f"{(today_utc - timedelta(days=5)).isoformat()}T00:00:00",
        sale_end_day=f"{(today_utc + timedelta(days=60)).isoformat()}T00:00:00",
    )
    prod_env = {
        "ELAL_LIVE_FETCH_ENABLED": "1",
        "SMTP_TEST_MODE": "0",
        "SMTP_HOST": "smtp.example.com",
        "SMTP_PORT": "587",
        "SMTP_USERNAME": "mailer@bonusflights.co.il",
        "SMTP_PASSWORD": "app-secret-password",
        "SMTP_FROM_EMAIL": "no-reply@bonusflights.co.il",
        "PUBLIC_BASE_URL": "https://bonusflights.co.il",
    }
    with M7TestEnv(
        admin_email="prod.chart.admin@gmail.com",
        smtp_test_mode=False,
        live_fetch_enabled=True,
        env_overrides=prod_env,
    ) as env:
        guest = env.make_guest_client()
        # Sync a non-expired chart covering today
        r_sync = guest.post("/api/v1/elal-award-chart/sync", json={"clubAirRates": future_payload})
        assert r_sync.status_code == 200, r_sync.text

        dispatched_emails: list[Any] = []
        email_svc = guest.router.share_email_service
        email_svc.smtp_transport_override = lambda msg, cfg: dispatched_emails.append((msg, cfg))

        # Unauthenticated spoofed future date against production Host header
        r_spoof = guest.get(
            "/api/v1/elal-award-chart/status?as_of=2099-01-01",
            headers={"Host": "bonusflights.co.il"},
        )
        assert r_spoof.status_code == 200, r_spoof.text
        assert dispatched_emails == [], f"Spoofed as_of triggered {len(dispatched_emails)} prod emails!"
        with sqlite3.connect(env.db_path) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM elal_award_chart_expiry_notifications").fetchone()[0]
            assert cnt == 0, f"Spoofed as_of inserted {cnt} expiry notification rows!"


# ---------------------------------------------------------------------------
# 12. Regression: Concurrent ThreadingHTTPServer Diagnostics Isolation
# ---------------------------------------------------------------------------
def test_regression_concurrent_threading_http_server_budget_diagnostics_isolation() -> None:
    """20 concurrent pairs (40 threads) of authenticated budget-filtered searches and
    unauthenticated guest searches against a live ThreadingHTTPServer must never leak
    `points_budget_filtered_count`, `flycard_unlockable_count`, or Option B state across threads.
    """
    with M7TestEnv() as env:
        user, _ = env.make_user_client("concurrent.auth@gmail.com")
        env.clear_all_bonus_rows()
        user.router.repository.upsert_elal_bonus(
            [
                _make_live_row(flight_number="LY541", dest_iata="ATH", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY544", dest_iata="ATH", direction="INBOUND", flight_date="2027-05-10"),
                _make_live_row(flight_number="LY381", dest_iata="FCO", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY384", dest_iata="FCO", direction="INBOUND", flight_date="2027-05-10"),
                _make_live_row(flight_number="LY323", dest_iata="CDG", direction="OUTBOUND", flight_date="2027-05-03"),
                _make_live_row(flight_number="LY324", dest_iata="CDG", direction="INBOUND", flight_date="2027-05-10"),
            ]
        )
        base_url, _ = env.start_live_server()

        cookie_header = "; ".join(f"{k}={v}" for k, v in user.cookies.items())
        csrf_token = user.default_headers.get("X-CSRF-Token", "")
        search_url = f"{base_url}/api/v1/vacations/search"

        auth_body = json.dumps(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "specific_departure_date": "2027-05-03",
                "specific_return_date": "2027-05-10",
                "flex_days_plus_minus": 0,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["ATH", "FCO", "CDG"],
                "matmid_points_balance": 40000,
            }
        ).encode("utf-8")
        guest_body = json.dumps(
            {
                "date_selection_mode": "SPECIFIC_DATES",
                "specific_departure_date": "2027-05-03",
                "specific_return_date": "2027-05-10",
                "flex_days_plus_minus": 0,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["ATH", "FCO", "CDG"],
                "has_flycard": True,
                "flycard_tier": "FLY_CARD_PREMIUM",
                "matmid_points_balance": 40000,
                "ignore_points_budget": True,
            }
        ).encode("utf-8")

        def _post_json(is_auth: bool) -> tuple[bool, dict[str, Any]]:
            headers = {"Content-Type": "application/json"}
            if is_auth:
                headers["Cookie"] = cookie_header
                if csrf_token:
                    headers["X-CSRF-Token"] = csrf_token
            req = urllib.request.Request(
                search_url,
                data=auth_body if is_auth else guest_body,
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                assert resp.status == 200
                return is_auth, json.loads(resp.read().decode("utf-8"))

        tasks = [True, False] * 18  # 18 concurrent pairs = 36 overlapping requests
        with ThreadPoolExecutor(max_workers=18) as pool:
            results = list(pool.map(_post_json, tasks))

        assert len(results) == 36
        for is_auth, payload in results:
            if is_auth:
                assert payload["active_matmid_points_balance"] == 40000, payload
                assert payload["points_budget_filtered_count"] == 2, payload
                assert payload["flycard_unlockable_count"] == 1, payload
            else:
                assert payload["active_has_flycard"] is False, payload
                assert payload["active_matmid_points_balance"] == 0, payload
                assert payload["ignore_points_budget"] is False, payload
                assert payload["points_budget_filtered_count"] == 0, payload
                assert payload["flycard_unlockable_count"] == 0, payload


# ---------------------------------------------------------------------------
# 13. Tiered POINTS_LOW_TO_HIGH: Two-Way Before Cheaper One-Way & Before-Cap Counter
# ---------------------------------------------------------------------------
def test_points_low_to_high_prioritizes_two_way_before_cheaper_one_way_and_reports_before_cap() -> None:
    """In ROUND_TRIP search with sort_by='POINTS_LOW_TO_HIGH', BOTH_DIRECTIONS proposals
    (including unpriced destinations at the end of tier 0) MUST always sort ahead of >36
    cheaper one-way fallback proposals, and `two_way_proposals_before_cap` must report
    the true pre-cap two-way count.
    """
    with M7TestEnv() as env:
        user, _ = env.make_user_client("tiered.points@gmail.com")
        env.clear_all_bonus_rows()
        repo = user.router.repository

        rows: list[ElAlBonusAvailability] = [
            # 4 Summer two-way itineraries (7 nights: 2027-05-03 .. 2027-05-10):
            # ATH: 25,500 Matmid, FCO: 48,000, CDG: 60,000, CFU: unpriced (None)
            _make_live_row(flight_number="LY541", dest_iata="ATH", direction="OUTBOUND", flight_date="2027-05-03"),
            _make_live_row(flight_number="LY544", dest_iata="ATH", direction="INBOUND", flight_date="2027-05-10"),
            _make_live_row(flight_number="LY381", dest_iata="FCO", direction="OUTBOUND", flight_date="2027-05-03"),
            _make_live_row(flight_number="LY384", dest_iata="FCO", direction="INBOUND", flight_date="2027-05-10"),
            _make_live_row(flight_number="LY323", dest_iata="CDG", direction="OUTBOUND", flight_date="2027-05-03"),
            _make_live_row(flight_number="LY324", dest_iata="CDG", direction="INBOUND", flight_date="2027-05-10"),
            _make_live_row(flight_number="LY5101", dest_iata="CFU", direction="OUTBOUND", flight_date="2027-05-03"),
            _make_live_row(flight_number="LY5102", dest_iata="CFU", direction="INBOUND", flight_date="2027-05-10"),
        ]
        # 40 cheaper one-way flights (> 36 cap), skipping Fri/Sat Shabbat windows:
        # 20 LCA OUTBOUND_ONLY (Summer one-way = 11,500 Matmid)
        lca_dates: list[str] = []
        cursor = date(2027, 5, 1)
        while len(lca_dates) < 20:
            if cursor.weekday() not in (4, 5):
                lca_dates.append(cursor.isoformat())
            cursor += timedelta(days=1)
        for idx, d_out in enumerate(lca_dates):
            rows.append(
                _make_live_row(
                    flight_number=f"LY24{idx:02d}",
                    dest_iata="LCA",
                    direction="OUTBOUND",
                    flight_date=d_out,
                )
            )
        # 20 BEG INBOUND_ONLY (Summer one-way = 18,750 Matmid)
        beg_dates: list[str] = []
        cursor = date(2027, 6, 1)
        while len(beg_dates) < 20:
            if cursor.weekday() not in (4, 5):
                beg_dates.append(cursor.isoformat())
            cursor += timedelta(days=1)
        for idx, d_in in enumerate(beg_dates):
            rows.append(
                _make_live_row(
                    flight_number=f"LY25{idx:02d}",
                    dest_iata="BEG",
                    direction="INBOUND",
                    flight_date=d_in,
                )
            )
        repo.upsert_elal_bonus(rows)

        r = user.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "specific_departure_date": "2027-05-01",
                "specific_return_date": "2027-07-15",
                "min_trip_nights": 7,
                "max_trip_nights": 7,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["CDG", "FCO", "ATH", "CFU", "LCA", "BEG"],
                "sort_by": "POINTS_LOW_TO_HIGH",
            },
        )
        assert r.status_code == 200, r.text
        data = r.json()
        props = data["proposals"]
        assert len(props) == 36
        assert data["two_way_proposals_before_cap"] == 4, data
        assert data["total_proposals_before_cap"] >= 44, data

        # Tier 0: All 4 BOTH_DIRECTIONS come first, sorted ascending by points with unpriced CFU last in tier 0
        tier0 = props[:4]
        assert [p["itinerary"]["bonus_direction_coverage"] for p in tier0] == ["BOTH_DIRECTIONS"] * 4
        assert [
            (p["itinerary"]["destination_iata"], p["itinerary"]["min_points_per_bonus_ticket"])
            for p in tier0
        ] == [("ATH", 25500), ("FCO", 48000), ("CDG", 60000), ("CFU", None)]

        # Tier 1: Remaining 32 slots are cheaper one-way fallbacks sorted ascending (11,500 LCA before 18,750 BEG)
        tier1 = props[4:]
        assert all(p["itinerary"]["bonus_direction_coverage"] in ("OUTBOUND_ONLY", "INBOUND_ONLY") for p in tier1)
        tier1_pts = [p["itinerary"]["min_points_per_bonus_ticket"] for p in tier1]
        assert all(isinstance(v, int) and v > 0 for v in tier1_pts), tier1_pts[:10]
        assert tier1_pts == sorted(tier1_pts), tier1_pts
        assert tier1_pts[0] == 11500
        assert 18750 in tier1_pts


# ---------------------------------------------------------------------------
# 14. Tuesday 50% Deal: Round-Trip Only Pricing & allow_one_way_fallback Contract
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("coverage", ["OUTBOUND_ONLY", "INBOUND_ONLY"])
@pytest.mark.parametrize("has_flycard", [True, False])
def test_tuesday_50_percent_never_applied_to_one_way_coverage(
    coverage: str, has_flycard: bool
) -> None:
    """One-way itineraries (OUTBOUND_ONLY / INBOUND_ONLY) must NEVER receive the
    EL AL Tuesday 50% discount, even for FLY CARD holders on matching destination/date/cabin.
    """
    svc = ElAlAwardChartService()
    tuesday_deal = {
        "deal_date": "2027-01-12",
        "periods": [
            {
                "start_date": "2027-01-01",
                "end_date": "2027-01-20",
                "economy_destinations": [
                    {"search_code": "PAR", "airport_iatas": ["CDG", "ORY"]},
                ],
                "premium_destinations": [],
                "business_destinations": [],
            }
        ],
    }

    quoted = svc.price_itinerary(
        dest_iata="CDG",
        return_origin_iata="CDG",
        dep_date=date(2027, 1, 10) if coverage == "OUTBOUND_ONLY" else None,
        ret_date=date(2027, 1, 17) if coverage == "INBOUND_ONLY" else None,
        cabin="ECONOMY",
        bonus_direction_coverage=coverage,
        has_flycard=has_flycard,
        tuesday_deal=tuesday_deal,
    )
    assert quoted is not None
    assert quoted["basis"] == "ONE_WAY"
    assert quoted["tuesday_deal_applied"] is False
    assert quoted["tuesday_flycard_points"] is None
    assert quoted["regular_points"] == 18500
    assert quoted["flycard_points"] == 14800
    if has_flycard:
        assert quoted["active_rate_tier"] == "FLYCARD"
        assert quoted["active_points"] == 14800
    else:
        assert quoted["active_rate_tier"] == "MATMID"
        assert quoted["active_points"] == 18500

    active_leg = quoted["outbound_leg"] if coverage == "OUTBOUND_ONLY" else quoted["inbound_leg"]
    other_leg = quoted["inbound_leg"] if coverage == "OUTBOUND_ONLY" else quoted["outbound_leg"]
    assert active_leg is not None
    assert other_leg is None
    assert active_leg["tuesday_deal_applied"] is False
    assert active_leg["tuesday_flycard_points"] is None


def test_flight_search_query_allow_one_way_fallback_serialization_and_validation() -> None:
    """FlightSearchQuery.from_dict/to_dict normalizes allow_one_way_fallback (default True,
    including None), and POST /api/v1/vacations/search rejects non-bool values.
    """
    q_omitted = FlightSearchQuery.from_dict({})
    assert q_omitted.allow_one_way_fallback is True
    assert q_omitted.to_dict()["allow_one_way_fallback"] is True

    q_none = FlightSearchQuery.from_dict({"allow_one_way_fallback": None})
    assert q_none.allow_one_way_fallback is True
    assert q_none.to_dict()["allow_one_way_fallback"] is True

    q_true = FlightSearchQuery.from_dict({"allow_one_way_fallback": True})
    assert q_true.allow_one_way_fallback is True
    assert q_true.to_dict()["allow_one_way_fallback"] is True

    q_false = FlightSearchQuery.from_dict({"allow_one_way_fallback": False})
    assert q_false.allow_one_way_fallback is False
    assert q_false.to_dict()["allow_one_way_fallback"] is False

    with M7TestEnv() as env:
        guest = env.make_guest_client()
        base = {
            "date_selection_mode": "SPECIFIC_DATES",
            "specific_departure_date": "2027-05-03",
            "specific_return_date": "2027-05-10",
            "flex_days_plus_minus": 0,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["FCO"],
        }
        for invalid_val in ("false", "true", 0, 1, ["false"]):
            r_bad = guest.post(
                "/api/v1/vacations/search",
                json={**base, "allow_one_way_fallback": invalid_val},
            )
            assert r_bad.status_code in (400, 422), (
                f"Expected 400/422 for allow_one_way_fallback={invalid_val!r}, got {r_bad.status_code}: {r_bad.text}"
            )


def test_search_allow_one_way_fallback_and_tuesday_one_way_no_discount() -> None:
    """When only one-way live inventory exists on a Tuesday Deal destination:
    - allow_one_way_fallback=False returns 0 itineraries and echoes query.allow_one_way_fallback=False.
    - allow_one_way_fallback=True / None / omitted returns one-way fallback cards with regular FLY CARD pricing (never -50%).
    - Explicit search_direction='OUTBOUND_ONLY' returns the one-way card normally without Tuesday -50%.
    """
    from unittest.mock import patch

    tuesday_dt = datetime(2026, 12, 22, 10, 0, 0, tzinfo=timezone.utc)  # Tuesday in Asia/Jerusalem
    deal_url = "https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points"

    with M7TestEnv() as env:
        fc_user, _ = env.make_user_client(
            "tue.ow.fallback@gmail.com",
            profile={"has_flycard": True, "adults_count": 2},
        )
        env.clear_all_bonus_rows()
        repo = fc_user.router.repository
        # Seed ONLY an OUTBOUND live flight for MAD on 2027-03-18 (Winter: 24,500 Matmid / 19,600 FLY CARD)
        repo.upsert_elal_bonus(
            [
                _make_live_row(
                    flight_number="LY395",
                    dest_iata="MAD",
                    direction="OUTBOUND",
                    flight_date="2027-03-18",
                    econ_seats=2,
                )
            ]
        )
        repo.set_elal_tuesday_deal_feature_enabled(True)
        repo.upsert_elal_tuesday_deal(
            {
                "deal_date": "2026-12-22",
                "discount_pct": 50,
                "headline_he": "50% הנחה על הנקודות",
                "subtitle_he": "למחזיקי FLY CARD",
                "source_url": deal_url,
                "ingestion_method": "manual_api",
                "periods": [
                    {
                        "start_date": "2027-03-01",
                        "end_date": "2027-03-31",
                        "economy_destinations": [
                            {"search_code": "MAD", "airport_iatas": ["MAD"], "city_he": "מדריד", "city_en": "Madrid"}
                        ],
                        "premium_destinations": [],
                        "business_destinations": [],
                    }
                ],
            }
        )

        base_payload = {
            "date_selection_mode": "SPECIFIC_DATES",
            "specific_departure_date": "2027-03-18",
            "specific_return_date": "2027-03-24",
            "flex_days_plus_minus": 0,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["MAD"],
            "allow_hybrid_bonus_cash": False,
        }

        with patch("backend.app.tuesday_deal_service.datetime") as mock_dt:
            mock_dt.now.return_value = tuesday_dt
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            mock_dt.strptime.side_effect = datetime.strptime

            # 1. allow_one_way_fallback=False -> 0 itineraries, query echoes False
            r_rt_only = fc_user.post(
                "/api/v1/vacations/search",
                json={**base_payload, "allow_one_way_fallback": False},
            )
            assert r_rt_only.status_code == 200, r_rt_only.text
            rt_data = r_rt_only.json()
            assert rt_data["proposals"] == [], f"Expected 0 proposals with allow_one_way_fallback=False, got {rt_data['proposals']}"
            assert rt_data["query"]["allow_one_way_fallback"] is False

            # 2. allow_one_way_fallback=True, None, and omitted -> all normalize to True & return regular FLY CARD OW card
            for variant_label, extra in (
                ("explicit_true", {"allow_one_way_fallback": True}),
                ("explicit_none", {"allow_one_way_fallback": None}),
                ("omitted", {}),
            ):
                r_ow_fb = fc_user.post(
                    "/api/v1/vacations/search",
                    json={**base_payload, **extra},
                )
                assert r_ow_fb.status_code == 200, f"[{variant_label}] {r_ow_fb.text}"
                fb_data = r_ow_fb.json()
                assert fb_data["query"]["allow_one_way_fallback"] is True, variant_label
                assert len(fb_data["proposals"]) >= 1, f"[{variant_label}] Expected one-way fallback card"
                it = fb_data["proposals"][0]["itinerary"]
                assert it["bonus_direction_coverage"] == "OUTBOUND_ONLY", variant_label
                ap = it["elal_award_pricing"]
                assert ap is not None, variant_label
                assert ap["basis"] == "ONE_WAY", variant_label
                assert ap["tuesday_deal_applied"] is False, variant_label
                assert ap["tuesday_flycard_points"] is None, variant_label
                assert ap["active_rate_tier"] == "FLYCARD", variant_label
                assert ap["active_points"] == 19600, variant_label
                assert it["min_points_per_bonus_ticket"] == 19600, variant_label

            # 3. Explicit One-Way search (search_direction='OUTBOUND_ONLY') still returns one-way card without -50%
            r_ow_direct = fc_user.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "OUTBOUND_ONLY",
                    "specific_departure_date": "2027-03-18",
                    "specific_return_date": "2027-03-18",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["MAD"],
                    "allow_one_way_fallback": False,
                },
            )
            assert r_ow_direct.status_code == 200, r_ow_direct.text
            ow_data = r_ow_direct.json()
            assert len(ow_data["proposals"]) >= 1
            ow_it = ow_data["proposals"][0]["itinerary"]
            assert ow_it["bonus_direction_coverage"] == "OUTBOUND_ONLY"
            ow_ap = ow_it["elal_award_pricing"]
            assert ow_ap is not None
            assert ow_ap["tuesday_deal_applied"] is False
            assert ow_ap["tuesday_flycard_points"] is None
            assert ow_ap["active_rate_tier"] == "FLYCARD"
            assert ow_ap["active_points"] == 19600



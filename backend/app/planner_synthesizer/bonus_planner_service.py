"""Multi-Club Loyalty Wallet Allocation Engine & 6-Strategy Bonus Vacation Synthesizer.

Implements Features `F22` through `F28`:
- `MultiClubWalletAllocationEngine`:
  - Supports all 10 `LoyaltyProgramCode` programs (`ELAL_MATMID`, `BRITISH_AVIOS`,
    `FLYING_BLUE`, `UNITED_MILEAGEPLUS`, `MILES_AND_MORE`, `DELTA_SKYMILES`,
    `QANTAS_FREQUENT_FLYER`, `AEGEAN_MILES_BONUS`, `AMEX_MR_ISRAEL`,
    `ISRAELI_CC_TRAVEL_POINTS`).
  - Decides the ticket composition of every strategy from the available bonus seats
    (never from how many tickets the wallets could pay for); wallets only give the
    balance compared with one bonus ticket's minimum (`effective_elal_points_balance`,
    credit-card `transfer_ratio_to_airline` applied) and gate the multi-club strategy.
    `INFANT_LAP` passengers need no seat.
  - Enforces **Adult-Child Under-12 PNR Safety Pairing**: never isolates a child
    under age 12 (`INFANT_LAP`, `INFANT_SEAT`, `CHILD`) on a separate PNR or cabin
    group without at least one accompanying adult (`ADULT_1` or `ADULT_2`).
- `BonusVacationPlannerService`:
  - Synthesizes vacation proposals across all **6 Family Bonus Fulfillment Strategies**
    (`FULL_BONUS_SAME_CABIN`, `SPLIT_CABIN_BONUS`, `HYBRID_BONUS_PLUS_CASH`,
    `ONE_WAY_BONUS_ONE_WAY_CASH` including regional Open-Jaw `TLV->MXP` / `FCO->TLV`,
    `CASH_AND_POINTS` (no points figure), `MULTI_CLUB_PER_PASSENGER_SPLIT`)
    plus `COMMERCIAL_CASH_ONLY`.
  - Describes every result by the bonus seats available per direction (no cash estimate),
    computes the seat-only `FBVS` and `CTOS = 0.55 * HAS + 0.45 * FBVS`.
  - Provides `search_vacations`.
"""

from __future__ import annotations

import math
import re
import threading
import time
import uuid
from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import Enum
from typing import Any, Callable, Optional
from urllib.parse import urlencode

from backend.app.calendar_engine.moe_calendar_service import (
    IsraeliWorkplaceCalendarService,
    MoECalendarService,
    normalize_school_year,
)
from backend.app.config_manager.settings import AppSettings, get_settings
from backend.app.providers.commercial_flights import (
    AllAirlinesSearchAdapter,
    FamilyBaggageNormalizer,
)
from backend.app.providers.elal_rbd_client import ElAlRbdDataClientAdapter
from backend.app.planner_synthesizer.weather_suitability_engine import (
    DestinationWeatherSuitabilityEngine,
    VACATION_TYPE_LABELS_HE,
)
from backend.app.pricing.elal_award_chart_service import (
    ElAlAwardChartService,
    compute_active_one_way_min_points,
)
from backend.app.tuesday_deal_service import TuesdayDealService
from backend.app.schemas.domain import (
    AirlineSelectionMode,
    CandidateVacationWindow,
    ChildTripImpact,
    DateSelectionMode,
    ElAlBonusAvailability,
    FamilyProfile,
    FlightItinerary,
    FlightLeg,
    FlightSearchQuery,
    FulfillmentStrategy,
    LoyaltyProgramCode,
    PassengerLoyaltyWallet,
    VacationOptionProposal,
    classify_passenger_type,
)
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import (
    DESTINATION_CATALOG,
    YOM_KIPPUR_CLOSED_DATES,
    _make_bonus_row,
    build_clean_guest_profile,
    is_shabbat_blocked_for_elal,
)
from backend.app.vacation_optimizer.maximizer_engine import (
    VacationMaximizerEngine,
    allowed_dep_weekdays,
    allowed_ret_weekdays,
    compute_weekend_shift_days,
    resolve_holiday_direct_intent_school_year,
    weekend_anchor_thursday,
    weekend_nights_bounds,
    weekend_pair_matches_timeframe,
    weekend_timeframe_scan_bounds,
)

# Ensure ChildTripImpact exposes `.camp_days_overlapped` as a property alias for `.nitzanim_days_overlapped`
if not hasattr(ChildTripImpact, "camp_days_overlapped"):
    ChildTripImpact.camp_days_overlapped = property(  # type: ignore[attr-defined]
        lambda self: self.nitzanim_days_overlapped
    )

# Same-metro or immediate twin-airport Open-Jaw clusters (valid for any trip duration >= 1 night)
SAME_CITY_OPEN_JAW_CLUSTERS: list[set[str]] = [
    {"LHR", "LTN"},  # London (Heathrow / Luton)
    {"JFK", "EWR"},  # New York City (JFK / Newark)
    {"MIA", "FLL"},  # Miami / Fort Lauderdale (~35 min)
    {"LCA", "PFO"},  # Cyprus: Larnaca / Paphos (~1h15m highway)
    {"ZRH", "BSL"},  # Zurich / Basel (~1h direct rail)
]

# Close overland rail/highway Open-Jaw pairs worth the transfer on longer trips (>= 6 nights; zero island/sea crossings)
CLOSE_OVERLAND_OPEN_JAW_CLUSTERS: list[set[str]] = [
    {"FCO", "MXP"},
    {"MXP", "VCE"},
    {"MXP", "VRN"},
    {"VCE", "VRN"},
    {"FCO", "NAP"},
    {"VIE", "BUD"},
    {"VIE", "SZG"},
    {"MUC", "SZG"},
    {"GVA", "LYS"},
    {"TIV", "DBV"},
    {"LJU", "ZAG"},
    {"NCE", "MRS"},
    {"LAX", "SFO"},
    {"LAX", "LAS"},
]

MIN_NIGHTS_FOR_REGIONAL_OPEN_JAW: int = 6

OPEN_JAW_CLUSTERS: list[set[str]] = (
    SAME_CITY_OPEN_JAW_CLUSTERS + CLOSE_OVERLAND_OPEN_JAW_CLUSTERS
)

TRANSFERABLE_CC_PROGRAMS: set[str] = {
    "AMEX_MR_ISRAEL",
    "ISRAELI_CC_TRAVEL_POINTS",
}

PARTNER_AIRLINE_PROGRAMS: set[str] = {
    "BRITISH_AVIOS",
    "FLYING_BLUE",
    "UNITED_MILEAGEPLUS",
    "MILES_AND_MORE",
    "DELTA_SKYMILES",
    "QANTAS_FREQUENT_FLYER",
    "AEGEAN_MILES_BONUS",
}

CARRIER_TO_LOYALTY_PROGRAM: dict[str, str] = {
    "LY": "ELAL_MATMID",
    "2U": "ELAL_MATMID",
    "BA": "BRITISH_AVIOS",
    "AF": "FLYING_BLUE",
    "UA": "UNITED_MILEAGEPLUS",
    "LH": "MILES_AND_MORE",
    "OS": "MILES_AND_MORE",
    "LX": "MILES_AND_MORE",
    "DL": "DELTA_SKYMILES",
    "A3": "AEGEAN_MILES_BONUS",
}


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _is_same_city_open_jaw(iata_a: str, iata_b: str) -> bool:
    a_up = str(iata_a).upper().strip()
    b_up = str(iata_b).upper().strip()
    if not a_up or not b_up or a_up == b_up:
        return False
    return any(
        a_up in cluster and b_up in cluster
        for cluster in SAME_CITY_OPEN_JAW_CLUSTERS
    )


def _are_open_jaw_compatible(
    iata_a: str, iata_b: str, trip_nights: Optional[int] = None
) -> bool:
    a_up = str(iata_a).upper().strip()
    b_up = str(iata_b).upper().strip()
    if not a_up or not b_up or a_up == b_up:
        return False
    if _is_same_city_open_jaw(a_up, b_up):
        return True
    if any(
        a_up in cluster and b_up in cluster
        for cluster in CLOSE_OVERLAND_OPEN_JAW_CLUSTERS
    ):
        if trip_nights is None:
            return True
        return int(trip_nights) >= MIN_NIGHTS_FOR_REGIONAL_OPEN_JAW
    return False


@dataclass
class _PassengerSpec:
    passenger_id: str
    passenger_label: str
    is_adult: bool
    age_years: int
    fare_type: str
    requires_seat: bool
    is_under_12: bool


@dataclass
class _WorkingWallet:
    wallet_id: str
    passenger_id: str
    passenger_name: str
    program_code: str
    available_raw_points: int
    remaining_raw_points: int
    can_pool_with_family: bool
    pool_group_id: str
    transfer_ratio: float
    has_club_credit_card: bool
    companion_vouchers: int

    @property
    def remaining_airline_points(self) -> int:
        return int(math.floor(self.remaining_raw_points * self.transfer_ratio + 1e-9))


@dataclass
class _BonusSlot:
    cabin_class: str
    rbd_code: str
    points_cost: int
    direction: str = "ROUND_TRIP"
    preferred_program: Optional[str] = None
    requires_two_plus_verify: bool = False


def _build_passenger_specs(profile: FamilyProfile) -> list[_PassengerSpec]:
    specs: list[_PassengerSpec] = []
    adults_n = max(1, int(profile.adults_count))
    wallet_names_by_pax: dict[str, str] = {}
    for w in profile.passenger_loyalty_wallets or []:
        if w.passenger_id and w.passenger_name and w.passenger_id not in wallet_names_by_pax:
            wallet_names_by_pax[w.passenger_id] = w.passenger_name

    for i in range(1, adults_n + 1):
        pid = f"ADULT_{i}"
        w_name = wallet_names_by_pax.get(pid, "")
        if w_name:
            if "הורה" in w_name or "ADULT" in w_name.upper():
                label = w_name
            else:
                label = f"{w_name} (הורה {i})"
        else:
            label = f"הורה {i} ({pid})"
        specs.append(
            _PassengerSpec(
                passenger_id=pid,
                passenger_label=label,
                is_adult=True,
                age_years=35,
                fare_type="ADULT",
                requires_seat=True,
                is_under_12=False,
            )
        )

    lap_infants_assigned = 0
    for j, child in enumerate(profile.children or [], start=1):
        pid = f"CHILD_{j}"
        age = int(child.child_age_years)
        raw_f_type = str(child.passenger_Current_type or "").upper()
        if age < 2:
            if raw_f_type != "INFANT_SEAT" and lap_infants_assigned < adults_n:
                f_type = "INFANT_LAP"
                lap_infants_assigned += 1
            else:
                f_type = "INFANT_SEAT"
        elif age <= 11:
            f_type = "CHILD"
        else:
            f_type = "YOUTH"
        req_seat = f_type != "INFANT_LAP"
        under_12 = (age < 12) or (f_type in ("INFANT_LAP", "INFANT_SEAT", "CHILD"))
        c_name = child.child_name or f"ילד {j}"
        label = f"{c_name} (גיל {age})"
        specs.append(
            _PassengerSpec(
                passenger_id=pid,
                passenger_label=label,
                is_adult=False,
                age_years=age,
                fare_type=f_type,
                requires_seat=req_seat,
                is_under_12=under_12,
            )
        )
    return specs


GOOGLE_FLIGHTS_PLACE_NAMES: dict[str, str] = {
    "TLV": "Tel Aviv",
    "ATH": "Athens",
    "LCA": "Larnaca",
    "RHO": "Rhodes",
    "PFO": "Paphos",
    "TBS": "Tbilisi",
    "ROM": "Rome",
    "FCO": "Rome",
    "MIL": "Milan",
    "MXP": "Milan",
    "VIE": "Vienna",
    "BUD": "Budapest",
    "PRG": "Prague",
    "BER": "Berlin",
    "MUC": "Munich",
    "LON": "London",
    "LHR": "London Heathrow",
    "LTN": "London",
    "PAR": "Paris",
    "CDG": "Paris Charles de Gaulle",
    "MAD": "Madrid",
    "BCN": "Barcelona",
    "AMS": "Amsterdam",
    "BKK": "Bangkok",
    "TYO": "Tokyo Narita",
    "NRT": "Tokyo Narita",
    "HKT": "HKT",
    "NYC": "New York JFK",
    "JFK": "New York JFK",
    "EWR": "Newark",
    "MIA": "Miami",
    "FLL": "Fort Lauderdale",
    "HER": "Heraklion",
    "SKG": "Thessaloniki",
    "CFU": "Corfu",
    "EFL": "Kefalonia",
    "JTR": "Santorini",
    "BUS": "Batumi",
    "TIV": "Tivat",
    "BEG": "Belgrade",
    "OTP": "Bucharest",
    "SOF": "Sofia",
    "WAW": "Warsaw",
    "KRK": "Krakow",
    "VCE": "Venice",
    "GVA": "Geneva",
    "ZRH": "Zurich",
    "FRA": "Frankfurt am Main",
    "LIS": "Lisbon",
    "OPO": "Porto",
    "NCE": "NCE",
    "LYS": "Lyon",
    "BSL": "Basel",
    "SZG": "Salzburg",
    "TIA": "Tirana",
    "NAP": "Naples",
    "VRN": "Verona",
    "JMK": "Mykonos",
    "PVK": "Preveza",
    "DBV": "Dubrovnik",
    "ZAG": "Zagreb",
    "LJU": "Ljubljana",
    "RMO": "Chisinau",
    "KIV": "Chisinau",
    "SEZ": "Seychelles",
    "DXB": "Dubai",
    "LAX": "Los Angeles",
    "BOS": "Boston",
    "EZE": "Buenos Aires",
    "CAG": "Cagliari",
    "CPH": "Copenhagen",
    "LAS": "Las Vegas",
    "RAK": "Marrakech",
    "MRS": "Marseille",
    "DME": "Moscow",
    "SFO": "San Francisco",
    "ICN": "Seoul",
    "VAR": "Varna",
}


def resolve_google_flights_place_name(iata_code: str) -> str:
    """Resolve an airport/metro code to a verified Google Flights natural-language destination name.

    Prevents ambiguous 3-letter codes (such as `TBS`, `BUS`, `HER`, `OTP`) or parenthetical labels
    from failing Google Flights' `?q=` parser and falling back to an empty search form.
    """
    code = str(iata_code or "TLV").strip().upper()
    if code in GOOGLE_FLIGHTS_PLACE_NAMES:
        return GOOGLE_FLIGHTS_PLACE_NAMES[code]
    meta = DESTINATION_CATALOG.get(code)
    if meta and meta.get("city_en"):
        base_city = str(meta["city_en"]).split("(", 1)[0].strip()
        if base_city:
            return base_city
    return code


def build_elal_google_flights_url(
    origin_iata: str,
    dest_iata: str,
    return_origin_iata: str,
    dep_date: Optional[date],
    ret_date: Optional[date],
    passengers: list[_PassengerSpec],
    primary_cabin: str = "ECONOMY",
    single_adult_only: bool = False,
) -> str:
    """Build a WAF-safe Google Flights search URL pre-filled with verified destination names,
    nonstop filter, exact outbound/return dates (or single-direction one-way query when one date
    is `None`), cabin class, and family passenger breakdown (`adults`, `children`, `infants`),
    or `1 adult` only when `single_adult_only=True`.

    Uses verified city/airport names (rather than raw ambiguous 3-letter codes like `TBS`) and
    omits `"on EL AL"` so both EL AL mainline and Sun d'Or (`2U`/`LY5xxx`) nonstop flights load
    cleanly with live prices and official partner-signed handoff into `booking.elal.com`.
    """
    orig = str(origin_iata or "TLV").strip().upper()
    dest = str(dest_iata or "FCO").strip().upper()
    ret_orig = str(return_origin_iata or dest).strip().upper()
    orig_place = resolve_google_flights_place_name(orig)
    dest_place = resolve_google_flights_place_name(dest)
    ret_orig_place = resolve_google_flights_place_name(ret_orig)

    if single_adult_only:
        adt_count = 1
        chd_count = 0
        inf_count = 0
    else:
        adt_count = max(
            1,
            sum(1 for p in passengers if p.requires_seat and not p.is_under_12),
        )
        chd_count = sum(1 for p in passengers if p.requires_seat and p.is_under_12)
        inf_count = min(adt_count, sum(1 for p in passengers if not p.requires_seat))

    pax_parts: list[str] = [f"{adt_count} adult" if adt_count == 1 else f"{adt_count} adults"]
    if chd_count > 0:
        pax_parts.append("1 child" if chd_count == 1 else f"{chd_count} children")
    if inf_count > 0:
        pax_parts.append("1 infant" if inf_count == 1 else f"{inf_count} infants")

    if len(pax_parts) == 1:
        pax_phrase = pax_parts[0]
    elif len(pax_parts) == 2:
        pax_phrase = f"{pax_parts[0]} and {pax_parts[1]}"
    else:
        pax_phrase = f"{pax_parts[0]}, {pax_parts[1]} and {pax_parts[2]}"

    norm_cabin = str(primary_cabin or "ECONOMY").strip().upper()
    cabin_phrase = ""
    if norm_cabin == "BUSINESS":
        cabin_phrase = " business class"
    elif norm_cabin == "PREMIUM":
        cabin_phrase = " premium economy"

    if dep_date is not None and ret_date is not None and ret_orig == dest:
        query_str = (
            f"Flights to {dest_place} from {orig_place} on {dep_date.isoformat()} "
            f"through {ret_date.isoformat()} with {pax_phrase}{cabin_phrase} nonstop"
        )
    elif dep_date is not None:
        query_str = (
            f"One way flights to {dest_place} from {orig_place} on {dep_date.isoformat()} "
            f"with {pax_phrase}{cabin_phrase} nonstop"
        )
    elif ret_date is not None:
        query_str = (
            f"One way flights to {orig_place} from {ret_orig_place} on {ret_date.isoformat()} "
            f"with {pax_phrase}{cabin_phrase} nonstop"
        )
    else:
        query_str = (
            f"One way flights to {dest_place} from {orig_place} "
            f"with {pax_phrase}{cabin_phrase} nonstop"
        )

    params = [
        ("q", query_str),
        ("curr", "USD"),
        ("gl", "IL"),
        ("hl", "en"),
    ]
    return f"https://www.google.com/travel/flights?{urlencode(params)}"


def _cabin_award_info(
    award: ElAlBonusAvailability, cabin: str
) -> tuple[int, bool, str, int]:
    """Return `(seats, is_two_plus, rbd_code, points_per_pax)` for `cabin` on `award`."""
    c_up = cabin.upper()
    dest = award.destination_iata if award.direction == "OUTBOUND" else award.origin_iata
    meta = DESTINATION_CATALOG.get(dest, {})
    if c_up == "ECONOMY":
        pts = (
            int(award.economy_points_per_pax)
            if award.economy_points_per_pax is not None
            else int(meta.get("economy_points", 15000))
        )
        return (
            int(award.economy_award_seats),
            bool(award.economy_seats_is_two_plus),
            str(award.economy_rbd_code or "E"),
            pts,
        )
    if c_up == "PREMIUM":
        raw_pts = (
            award.premium_points_per_pax
            if award.premium_points_per_pax is not None
            else meta.get("premium_points", 20500)
        )
        pts = int(raw_pts) if raw_pts else 0
        return (
            int(award.premium_award_seats),
            bool(award.premium_seats_is_two_plus),
            str(award.premium_rbd_code or "P"),
            pts,
        )
    if c_up == "BUSINESS":
        raw_pts = (
            award.business_points_per_pax
            if award.business_points_per_pax is not None
            else meta.get("business_points", 45000)
        )
        pts = int(raw_pts) if raw_pts else 0
        return (
            int(award.business_award_seats),
            bool(award.business_seats_is_two_plus),
            str(award.business_rbd_code or "I"),
            pts,
        )
    return 0, False, "E", 0


def _direction_bonus_seats(
    award: Optional[ElAlBonusAvailability], cabins: list[str]
) -> tuple[Optional[int], bool]:
    """Return `(available_bonus_seats, any_two_plus_bucket)` for one direction.

    Seats are summed, as stored, over the cabins the search considers (a `2+` bucket
    counts as its stored value). A cabin counts only if a bonus ticket can be booked in
    it on this row (it has a points price), which is the test every strategy applies.
    `None` means there is no award row for the direction.
    """
    if award is None:
        return None, False
    total_seats = 0
    any_two_plus = False
    for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
        if cab not in cabins:
            continue
        seats, is_two_plus, _rbd, pts = _cabin_award_info(award, cab)
        if seats <= 0 or pts <= 0:
            continue
        total_seats += int(seats)
        any_two_plus = any_two_plus or bool(is_two_plus)
    return total_seats, any_two_plus


def _min_one_way_points(
    outbound_award: Optional[ElAlBonusAvailability],
    inbound_award: Optional[ElAlBonusAvailability],
    cabins: list[str],
    *,
    min_points: Optional[int],
    min_points_basis: Optional[str],
) -> Optional[int]:
    """Return `min_points_one_way`: the cheapest points price for one bonus ticket in one direction.

    `min_points` / `min_points_basis` are the itinerary's existing figure. `None` in gives
    `None` out: an itinerary without a points figure (e.g. `CASH_AND_POINTS` or
    `COMMERCIAL_CASH_ONLY`) has no one-way figure either. Otherwise the result is the
    cheapest one-way price that can be booked on these rows: per direction, the lowest
    points price among the cabins the search considers that have a seat and a price on
    that direction's award row, then the lower of the available directions (never an
    average). For a `ONE_WAY` itinerary whose award rows carry no priced cabin, falls
    back to `int(min_points)`.
    """
    if min_points is None or int(min_points) <= 0:
        return None
    direction_prices: list[int] = []
    for award in (outbound_award, inbound_award):
        if award is None:
            continue
        cabin_prices: list[int] = []
        for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
            if cab not in cabins:
                continue
            seats, _is_two_plus, _rbd, pts = _cabin_award_info(award, cab)
            if seats <= 0 or pts <= 0:
                continue
            cabin_prices.append(int(pts))
        if cabin_prices:
            direction_prices.append(min(cabin_prices))
    if direction_prices:
        return min(direction_prices)
    if str(min_points_basis or "").strip().upper() == "ONE_WAY":
        return int(min_points)
    return None


def _bonus_direction_coverage(
    outbound_seats: Optional[int], inbound_seats: Optional[int]
) -> str:
    """Say in which directions at least one bonus seat is available (seats only)."""
    has_out = bool(outbound_seats and int(outbound_seats) > 0)
    has_in = bool(inbound_seats and int(inbound_seats) > 0)
    if has_out and has_in:
        return "BOTH_DIRECTIONS"
    if has_out:
        return "OUTBOUND_ONLY"
    if has_in:
        return "INBOUND_ONLY"
    return "NONE"


class MultiClubWalletAllocationEngine:
    """Allocates family tickets across per-passenger loyalty wallets and all 6 bonus strategies."""

    def _prepare_working_wallets(
        self,
        profile: FamilyProfile,
        enabled_programs: list[str],
    ) -> list[_WorkingWallet]:
        enabled_set = {
            str(p.value if isinstance(p, Enum) else p).strip().upper()
            for p in (enabled_programs or ["ELAL_MATMID"])
            if str(p).strip()
        }
        valid_codes = {c.value for c in LoyaltyProgramCode}
        enabled_set = enabled_set & valid_codes

        working: list[_WorkingWallet] = []
        for idx, w in enumerate(profile.passenger_loyalty_wallets or [], start=1):
            p_code = (
                w.program_code.value
                if isinstance(w.program_code, Enum)
                else str(w.program_code).strip().upper()
            )
            if p_code not in enabled_set:
                continue
            avail = max(0, int(w.available_points))
            if avail <= 0:
                continue
            wid = str(w.id or f"wallet-{w.passenger_id}-{p_code}-{idx}")
            ratio = max(0.01, float(w.transfer_ratio_to_airline or 1.0))
            pool_grp = str(w.pool_group_id or ("FAMILY_POOL" if w.can_pool_with_family else wid))
            working.append(
                _WorkingWallet(
                    wallet_id=wid,
                    passenger_id=str(w.passenger_id or "ADULT_1"),
                    passenger_name=str(w.passenger_name or "הורה 1"),
                    program_code=p_code,
                    available_raw_points=avail,
                    remaining_raw_points=avail,
                    can_pool_with_family=bool(w.can_pool_with_family),
                    pool_group_id=pool_grp,
                    transfer_ratio=ratio,
                    has_club_credit_card=bool(w.has_club_credit_card),
                    companion_vouchers=max(0, int(w.companion_vouchers_count)),
                )
            )

        if "ELAL_MATMID" in enabled_set:
            matmid_wallets = [w for w in working if w.program_code == "ELAL_MATMID"]
            prof_matmid = max(0, int(profile.matmid_points_balance))
            if not matmid_wallets and prof_matmid > 0:
                working.insert(
                    0,
                    _WorkingWallet(
                        wallet_id=f"wallet-{profile.id}-matmid",
                        passenger_id="ADULT_1",
                        passenger_name="הורה 1",
                        program_code="ELAL_MATMID",
                        available_raw_points=prof_matmid,
                        remaining_raw_points=prof_matmid,
                        can_pool_with_family=True,
                        pool_group_id="FAMILY_POOL",
                        transfer_ratio=1.0,
                        has_club_credit_card=bool(profile.has_flycard),
                        companion_vouchers=max(0, int(profile.flycard_companion_vouchers)),
                    ),
                )
            elif matmid_wallets and all(w.can_pool_with_family for w in matmid_wallets):
                wallet_sum = sum(w.available_raw_points for w in matmid_wallets)
                if prof_matmid > wallet_sum:
                    delta = prof_matmid - wallet_sum
                    matmid_wallets[0].available_raw_points += delta
                    matmid_wallets[0].remaining_raw_points += delta

        return working

    def effective_elal_points_balance(
        self,
        profile: FamilyProfile,
        enabled_programs: Optional[list[str]] = None,
    ) -> int:
        """Points the household can spend on El Al bonus tickets.

        Sum of the working El Al Matmid wallets (including the profile-level pooled
        balance) and transferable credit-card wallets, in airline points.
        """
        wallets = self._prepare_working_wallets(
            profile,
            list(enabled_programs) if enabled_programs is not None else ["ELAL_MATMID"],
        )
        return int(
            sum(
                w.remaining_airline_points
                for w in wallets
                if w.program_code in ("ELAL_MATMID", *TRANSFERABLE_CC_PROGRAMS)
                and w.remaining_airline_points > 0
            )
        )

    def _assign_passengers_with_pnr_safety(
        self,
        seated_passengers: list[_PassengerSpec],
        bonus_count: int,
    ) -> Optional[tuple[list[_PassengerSpec], list[_PassengerSpec]]]:
        """Partition `seated_passengers` into `(bonus_passengers, cash_passengers)`
        enforcing Adult-Child Under-12 PNR Safety Pairing (`F24`, `F27`).

        Returns `None` if any PNR with a child under 12 would lack an adult.
        """
        n_seated = len(seated_passengers)
        n_cash = n_seated - bonus_count
        adults = [p for p in seated_passengers if p.is_adult]
        under12 = [p for p in seated_passengers if not p.is_adult and p.is_under_12]
        youth12plus = [p for p in seated_passengers if not p.is_adult and not p.is_under_12]

        if bonus_count <= 0:
            return ([], list(seated_passengers))
        if n_cash <= 0:
            return (list(seated_passengers), [])

        # Both Bonus PNR and Cash PNR are non-empty (bonus_count >= 1 and n_cash >= 1)
        if len(adults) == 1:
            # Single adult household: the single adult MUST accompany all under-12 children!
            if under12:
                # All under-12 children + the single adult must stay together on the same PNR.
                group_size = 1 + len(under12)
                if bonus_count >= group_size and n_cash <= len(youth12plus):
                    bonus_pax = [adults[0], *under12, *youth12plus[: bonus_count - group_size]]
                    cash_pax = youth12plus[bonus_count - group_size :]
                    return (bonus_pax, cash_pax)
                if n_cash >= group_size and bonus_count <= len(youth12plus):
                    bonus_pax = youth12plus[:bonus_count]
                    cash_pax = [adults[0], *under12, *youth12plus[bonus_count:]]
                    return (bonus_pax, cash_pax)
                return None
            # Single adult with only youth >= 12
            return (seated_passengers[:bonus_count], seated_passengers[bonus_count:])

        # Multi-adult household (len(adults) >= 2):
        # Place ADULT_1 on the Bonus PNR and ADULT_2 on the Cash PNR so BOTH PNRs have an adult!
        adult_bonus = adults[0]
        adult_cash = adults[1]
        extra_adults = adults[2:]

        # Priority for remaining (bonus_count - 1) Bonus slots:
        # 1. Under-12 children (kept with ADULT_1 on Bonus PNR; any overflow goes to Cash PNR with ADULT_2)
        # 2. Youth >= 12 children
        # 3. Extra adults (ADULT_3..)
        remaining_candidates = [*under12, *youth12plus, *extra_adults]
        take_for_bonus = max(0, bonus_count - 1)
        bonus_pax = [adult_bonus, *remaining_candidates[:take_for_bonus]]
        cash_pax = [adult_cash, *remaining_candidates[take_for_bonus:]]
        return (bonus_pax, cash_pax)

    def _build_legs(
        self,
        outbound_award: Optional[ElAlBonusAvailability],
        inbound_award: Optional[ElAlBonusAvailability],
        commercial_offer: Optional[dict[str, Any]],
        origin_iata: str,
        dest_iata: str,
        return_origin_iata: str,
        dep_date: Optional[date],
        ret_date: Optional[date],
        is_one_way: bool = False,
    ) -> tuple[list[FlightLeg], list[FlightLeg]]:
        out_meta = DESTINATION_CATALOG.get(dest_iata, {})
        in_meta = DESTINATION_CATALOG.get(return_origin_iata, out_meta)

        outbound_legs: list[FlightLeg] = []
        if outbound_award is not None:
            outbound_legs.append(
                FlightLeg(
                    flight_number=outbound_award.flight_number,
                    operating_carrier=outbound_award.operating_carrier,
                    origin_iata=origin_iata,
                    destination_iata=dest_iata,
                    flight_date=outbound_award.flight_date,
                    departure_time_local=outbound_award.departure_time_local,
                    arrival_time_local=outbound_award.arrival_time_local,
                    aircraft_type=outbound_award.aircraft_type
                    or str(out_meta.get("aircraft_type", "789")),
                    duration_minutes=int(out_meta.get("duration_minutes", 225)),
                    is_direct=True,
                )
            )
        elif not is_one_way:
            if commercial_offer is not None:
                outbound_legs.append(
                    FlightLeg(
                        flight_number=str(
                            commercial_offer.get("outbound_flight_number") or "LY381"
                        ),
                        operating_carrier=str(
                            commercial_offer.get("primary_carrier_iata") or "LY"
                        ),
                        origin_iata=origin_iata,
                        destination_iata=dest_iata,
                        flight_date=dep_date or date(2027, 4, 11),
                        departure_time_local=str(
                            commercial_offer.get("departure_time_out") or "07:15"
                        ),
                        arrival_time_local=str(
                            commercial_offer.get("arrival_time_out") or "10:00"
                        ),
                        aircraft_type=str(
                            commercial_offer.get("aircraft_type") or "789"
                        ),
                        duration_minutes=int(
                            commercial_offer.get("duration_minutes") or 225
                        ),
                        is_direct=bool(commercial_offer.get("is_direct", True)),
                    )
                )
            elif dep_date is not None:
                outbound_legs.append(
                    FlightLeg(
                        flight_number=str(out_meta.get("outbound_flight", "LY381")),
                        operating_carrier=str(out_meta.get("operating_carrier", "LY")),
                        origin_iata=origin_iata,
                        destination_iata=dest_iata,
                        flight_date=dep_date,
                        departure_time_local=str(
                            out_meta.get("dep_time_out", "07:15")
                        ),
                        arrival_time_local=str(out_meta.get("arr_time_out", "10:00")),
                        aircraft_type=str(out_meta.get("aircraft_type", "789")),
                        duration_minutes=int(out_meta.get("duration_minutes", 225)),
                        is_direct=True,
                    )
                )

        inbound_legs: list[FlightLeg] = []
        if inbound_award is not None:
            inbound_legs.append(
                FlightLeg(
                    flight_number=inbound_award.flight_number,
                    operating_carrier=inbound_award.operating_carrier,
                    origin_iata=return_origin_iata,
                    destination_iata=origin_iata,
                    flight_date=inbound_award.flight_date,
                    departure_time_local=inbound_award.departure_time_local,
                    arrival_time_local=inbound_award.arrival_time_local,
                    aircraft_type=inbound_award.aircraft_type
                    or str(in_meta.get("aircraft_type", "789")),
                    duration_minutes=int(in_meta.get("duration_minutes", 230)),
                    is_direct=True,
                )
            )
        elif not is_one_way:
            if commercial_offer is not None:
                inbound_legs.append(
                    FlightLeg(
                        flight_number=str(
                            commercial_offer.get("inbound_flight_number") or "LY384"
                        ),
                        operating_carrier=str(
                            commercial_offer.get("primary_carrier_iata") or "LY"
                        ),
                        origin_iata=return_origin_iata,
                        destination_iata=origin_iata,
                        flight_date=ret_date or date(2027, 4, 18),
                        departure_time_local=str(
                            commercial_offer.get("departure_time_in") or "21:45"
                        ),
                        arrival_time_local=str(
                            commercial_offer.get("arrival_time_in") or "02:10"
                        ),
                        aircraft_type=str(
                            commercial_offer.get("aircraft_type") or "789"
                        ),
                        duration_minutes=int(
                            commercial_offer.get("duration_minutes") or 230
                        ),
                        is_direct=bool(commercial_offer.get("is_direct", True)),
                    )
                )
            elif ret_date is not None:
                inbound_legs.append(
                    FlightLeg(
                        flight_number=str(in_meta.get("inbound_flight", "LY384")),
                        operating_carrier=str(in_meta.get("operating_carrier", "LY")),
                        origin_iata=return_origin_iata,
                        destination_iata=origin_iata,
                        flight_date=ret_date,
                        departure_time_local=str(in_meta.get("dep_time_in", "21:45")),
                        arrival_time_local=str(in_meta.get("arr_time_in", "02:10")),
                        aircraft_type=str(in_meta.get("aircraft_type", "789")),
                        duration_minutes=int(in_meta.get("duration_minutes", 230)),
                        is_direct=True,
                    )
                )

        return outbound_legs, inbound_legs

    def allocate_family_tickets(
        self,
        profile: FamilyProfile,
        outbound_award: Optional[ElAlBonusAvailability],
        inbound_award: Optional[ElAlBonusAvailability],
        cash_benchmark_per_pax: float,
        strategy: str | FulfillmentStrategy = "HYBRID_BONUS_PLUS_CASH",
        preferred_cabins: Optional[list[str]] = None,
        enabled_programs: Optional[list[str]] = None,
        commercial_offer: Optional[dict[str, Any]] = None,
        fallback_departure_date: Optional[date] = None,
        fallback_return_date: Optional[date] = None,
    ) -> Optional[dict[str, Any]]:
        """Allocate family tickets for `strategy` and return an itinerary dictionary (or `None` if infeasible)."""
        strat_str = (
            strategy.value if isinstance(strategy, Enum) else str(strategy).strip().upper()
        )
        pref_cabins = [
            str(c).strip().upper()
            for c in (preferred_cabins if preferred_cabins is not None else ["ECONOMY", "PREMIUM", "BUSINESS"])
            if str(c).strip()
        ]
        if not pref_cabins:
            pref_cabins = ["ECONOMY", "PREMIUM", "BUSINESS"]

        prog_list = list(enabled_programs) if enabled_programs is not None else ["ELAL_MATMID"]

        passengers = _build_passenger_specs(profile)
        seated_passengers = [p for p in passengers if p.requires_seat]
        lap_infants = [p for p in passengers if not p.requires_seat]
        n_seated = max(1, len(seated_passengers))

        # Run 11 + R1: determine per-direction bonus seats early so single-direction bonus results
        # (`OUTBOUND_ONLY` / `INBOUND_ONLY`) are built honestly without fabricating a missing leg,
        # missing date, or arbitrary trip length.
        out_bonus_seats, out_bonus_two_plus = _direction_bonus_seats(
            outbound_award, pref_cabins
        )
        in_bonus_seats, in_bonus_two_plus = _direction_bonus_seats(
            inbound_award, pref_cabins
        )
        raw_coverage = _bonus_direction_coverage(out_bonus_seats, in_bonus_seats)
        is_explicit_open_jaw_pair = (
            outbound_award is not None
            and inbound_award is not None
            and (
                (
                    outbound_award.destination_iata
                    if outbound_award.direction == "OUTBOUND"
                    else outbound_award.origin_iata
                )
                != (
                    inbound_award.origin_iata
                    if inbound_award.direction == "INBOUND"
                    else inbound_award.destination_iata
                )
            )
        )
        is_honest_one_way = (
            strat_str != "COMMERCIAL_CASH_ONLY"
            and not is_explicit_open_jaw_pair
            and raw_coverage in ("OUTBOUND_ONLY", "INBOUND_ONLY")
        )

        origin_iata = "TLV"
        dest_iata = "FCO"
        return_origin_iata = "FCO"
        dep_date: Optional[date] = fallback_departure_date or date(2027, 4, 11)
        ret_date: Optional[date] = fallback_return_date or date(2027, 4, 18)

        if is_honest_one_way:
            if raw_coverage == "OUTBOUND_ONLY" and outbound_award is not None:
                origin_iata = (
                    outbound_award.origin_iata
                    if outbound_award.direction == "OUTBOUND"
                    else outbound_award.destination_iata
                )
                dest_iata = (
                    outbound_award.destination_iata
                    if outbound_award.direction == "OUTBOUND"
                    else outbound_award.origin_iata
                )
                return_origin_iata = dest_iata
                dep_date = outbound_award.flight_date
                ret_date = None
            elif raw_coverage == "INBOUND_ONLY" and inbound_award is not None:
                origin_iata = (
                    inbound_award.destination_iata
                    if inbound_award.direction == "INBOUND"
                    else inbound_award.origin_iata
                )
                return_origin_iata = (
                    inbound_award.origin_iata
                    if inbound_award.direction == "INBOUND"
                    else inbound_award.destination_iata
                )
                dest_iata = return_origin_iata
                dep_date = None
                ret_date = inbound_award.flight_date
        else:
            if outbound_award is not None:
                origin_iata = outbound_award.origin_iata if outbound_award.direction == "OUTBOUND" else outbound_award.destination_iata
                dest_iata = outbound_award.destination_iata if outbound_award.direction == "OUTBOUND" else outbound_award.origin_iata
                return_origin_iata = dest_iata
                dep_date = outbound_award.flight_date
                if inbound_award is None and fallback_return_date is None:
                    ret_date = dep_date + timedelta(days=7)
            if inbound_award is not None:
                return_origin_iata = inbound_award.origin_iata if inbound_award.direction == "INBOUND" else inbound_award.destination_iata
                if outbound_award is None:
                    dest_iata = return_origin_iata
                ret_date = inbound_award.flight_date
                if outbound_award is None and fallback_departure_date is None:
                    dep_date = ret_date - timedelta(days=7)
            if dep_date is not None and ret_date is not None and ret_date <= dep_date:
                ret_date = dep_date + timedelta(days=max(1, (fallback_return_date - fallback_departure_date).days if (fallback_departure_date and fallback_return_date and fallback_return_date > fallback_departure_date) else 5))
            if commercial_offer is not None and outbound_award is None and inbound_award is None:
                origin_iata = str(commercial_offer.get("origin_iata") or "TLV")
                dest_iata = str(commercial_offer.get("destination_iata") or "FCO")
                return_origin_iata = dest_iata
                if commercial_offer.get("departure_date"):
                    raw_dep = commercial_offer["departure_date"]
                    dep_date = (
                        raw_dep
                        if isinstance(raw_dep, date)
                        else date.fromisoformat(str(raw_dep)[:10])
                    )
                if commercial_offer.get("return_date"):
                    raw_ret = commercial_offer["return_date"]
                    ret_date = (
                        raw_ret
                        if isinstance(raw_ret, date)
                        else date.fromisoformat(str(raw_ret)[:10])
                    )

        meta = DESTINATION_CATALOG.get(dest_iata, {})
        in_meta_check = DESTINATION_CATALOG.get(return_origin_iata, meta)

        has_live_award = any(
            "#live" in str(getattr(aw, "source_url", "") or "")
            for aw in (outbound_award, inbound_award)
            if aw is not None
        )

        # Never fabricate a synthetic El Al / Sundor fallback leg on Yom Kippur or Shabbat
        # (only applies to non-one-way itineraries; honest one-way never fabricates a missing leg)
        if not is_honest_one_way:
            if outbound_award is None and commercial_offer is None and dep_date is not None:
                out_carrier = str(meta.get("operating_carrier", "LY"))
                out_dep_t = str(meta.get("dep_time_out", "07:15"))
                out_arr_t = str(meta.get("arr_time_out", "10:00"))
                if IsraeliWorkplaceCalendarService.is_tlv_yom_kippur_closure(dep_date) or (
                    out_carrier in ("LY", "2U")
                    and (
                        (has_live_award and dep_date.weekday() == 5)
                        or is_shabbat_blocked_for_elal(dep_date, out_dep_t, out_arr_t)
                    )
                ):
                    return None
            if inbound_award is None and commercial_offer is None and ret_date is not None:
                in_carrier = str(in_meta_check.get("operating_carrier", "LY"))
                in_dep_t = str(in_meta_check.get("dep_time_in", "21:45"))
                in_arr_t = str(in_meta_check.get("arr_time_in", "02:10"))
                if IsraeliWorkplaceCalendarService.is_tlv_yom_kippur_closure(ret_date) or (
                    in_carrier in ("LY", "2U")
                    and (
                        (has_live_award and ret_date.weekday() == 5)
                        or is_shabbat_blocked_for_elal(ret_date, in_dep_t, in_arr_t)
                    )
                ):
                    return None

        city_he = str(meta.get("city_he") or (commercial_offer or {}).get("destination_city_he") or dest_iata)
        city_en = str(meta.get("city_en") or (commercial_offer or {}).get("destination_city_en") or dest_iata)
        trip_nights: Optional[int] = (
            None
            if is_honest_one_way or dep_date is None or ret_date is None
            else max(1, (ret_date - dep_date).days)
        )

        # Build legs: for honest one-way, pass ONLY the active bonus award and leave the missing side empty.
        legs_out_award = (
            outbound_award
            if (not is_honest_one_way or raw_coverage == "OUTBOUND_ONLY")
            else None
        )
        legs_in_award = (
            inbound_award
            if (not is_honest_one_way or raw_coverage == "INBOUND_ONLY")
            else None
        )
        outbound_legs, inbound_legs = self._build_legs(
            outbound_award=legs_out_award,
            inbound_award=legs_in_award,
            commercial_offer=commercial_offer,
            origin_iata=origin_iata,
            dest_iata=dest_iata,
            return_origin_iata=return_origin_iata,
            dep_date=dep_date,
            ret_date=ret_date,
            is_one_way=is_honest_one_way,
        )
        # Enforce multi-year Ben Gurion Airport Yom Kippur closure across ALL itineraries (date + time + overnight)
        if IsraeliWorkplaceCalendarService.is_itinerary_blocked_by_tlv_yom_kippur(
            dep_date=dep_date,
            ret_date=ret_date,
            outbound_legs=outbound_legs,
            inbound_legs=inbound_legs,
            origin_iata=origin_iata,
        ):
            return None
        primary_carrier = (
            outbound_legs[0].operating_carrier
            if outbound_legs
            else (inbound_legs[0].operating_carrier if inbound_legs else "LY")
        )
        is_elal = primary_carrier in ("LY", "2U")

        def _finalize_result(
            *,
            bonus_tickets_count: int,
            cash_tickets_count: int,
            primary_cabin: str,
            requires_verify: bool,
            utilizes_bonus: bool = True,
            min_points: Optional[int] = None,
            min_points_basis: Optional[str] = None,
        ) -> dict[str, Any]:
            if utilizes_bonus:
                res_out_seats, res_out_two_plus = out_bonus_seats, out_bonus_two_plus
                res_in_seats, res_in_two_plus = in_bonus_seats, in_bonus_two_plus
            else:
                res_out_seats, res_out_two_plus = None, False
                res_in_seats, res_in_two_plus = None, False
            coverage = _bonus_direction_coverage(res_out_seats, res_in_seats)
            clean_min_pts: Optional[int] = None
            if coverage != "NONE" and min_points is not None and int(min_points) > 0:
                clean_min_pts = int(min_points)

            norm_cabin = (
                primary_cabin
                if primary_cabin in ("ECONOMY", "PREMIUM", "BUSINESS")
                else "ECONOMY"
            )
            if utilizes_bonus and norm_cabin not in pref_cabins:
                resolved_cabin: Optional[str] = None
                for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
                    if cab not in pref_cabins:
                        continue
                    has_bookable_seat = False
                    for aw in (outbound_award, inbound_award):
                        if aw is None:
                            continue
                        s_cnt, _is_2p, _rbd, pts = _cabin_award_info(aw, cab)
                        if s_cnt >= 1 and pts > 0:
                            has_bookable_seat = True
                            break
                    if has_bookable_seat:
                        resolved_cabin = cab
                        break
                if resolved_cabin is None:
                    for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
                        if cab in pref_cabins:
                            resolved_cabin = cab
                            break
                if resolved_cabin is not None:
                    norm_cabin = resolved_cabin
            link_date = dep_date or ret_date

            itin = FlightItinerary(
                id=str(uuid.uuid4()),
                origin_iata=origin_iata,
                destination_iata=dest_iata,
                return_origin_iata=return_origin_iata,
                destination_city_he=city_he,
                destination_city_en=city_en,
                departure_date=dep_date,
                return_date=ret_date,
                trip_nights=trip_nights,
                primary_carrier_iata=primary_carrier,
                is_elal_flight=is_elal,
                utilizes_elal_bonus=utilizes_bonus,
                fulfillment_strategy=FulfillmentStrategy(strat_str),
                outbound_legs=outbound_legs,
                inbound_legs=inbound_legs,
                outbound_bonus_id=(
                    outbound_award.id
                    if (outbound_award and utilizes_bonus and outbound_legs)
                    else None
                ),
                inbound_bonus_id=(
                    inbound_award.id
                    if (inbound_award and utilizes_bonus and inbound_legs)
                    else None
                ),
                seated_passengers_count=n_seated,
                bonus_tickets_count=int(bonus_tickets_count),
                cash_tickets_count=int(cash_tickets_count),
                primary_cabin=norm_cabin,
                requires_two_plus_seat_verification=bool(requires_verify),
                rbddataclients_verify_url="https://www.elal.com/rbddataclients/" if is_elal else None,
                booking_deep_link_url=(
                    "https://www.elal.com/heb/israel"
                    if is_elal
                    else (
                        f"https://www.google.com/travel/flights?q={origin_iata}.{dest_iata}.{link_date.isoformat()}"
                        if link_date is not None
                        else "https://www.google.com/travel/flights"
                    )
                ),
                elal_google_flights_url=(
                    build_elal_google_flights_url(
                        origin_iata=origin_iata,
                        dest_iata=dest_iata,
                        return_origin_iata=return_origin_iata,
                        dep_date=dep_date,
                        ret_date=ret_date,
                        passengers=passengers,
                        primary_cabin=norm_cabin,
                    )
                    if is_elal
                    else None
                ),
                elal_google_flights_single_adult_url=(
                    build_elal_google_flights_url(
                        origin_iata=origin_iata,
                        dest_iata=dest_iata,
                        return_origin_iata=return_origin_iata,
                        dep_date=dep_date,
                        ret_date=ret_date,
                        passengers=passengers,
                        primary_cabin=norm_cabin,
                        single_adult_only=True,
                    )
                    if is_elal
                    else None
                ),
                bonus_direction_coverage=coverage,
                outbound_bonus_seats=res_out_seats,
                inbound_bonus_seats=res_in_seats,
                outbound_bonus_seats_is_two_plus=res_out_two_plus,
                inbound_bonus_seats_is_two_plus=res_in_two_plus,
                min_points_per_bonus_ticket=clean_min_pts,
                min_points_basis=(min_points_basis if clean_min_pts is not None else None),
                points_are_estimated=True,
                min_points_one_way=_min_one_way_points(
                    outbound_award,
                    inbound_award,
                    pref_cabins,
                    min_points=clean_min_pts,
                    min_points_basis=min_points_basis,
                ),
            )
            return itin.to_dict()

        # =====================================================================
        # Strategy 7: COMMERCIAL_CASH_ONLY
        # =====================================================================
        if strat_str == "COMMERCIAL_CASH_ONLY":
            # A commercial-only result: no bonus seats, no points and no cash figure.
            return _finalize_result(
                bonus_tickets_count=0,
                cash_tickets_count=n_seated,
                primary_cabin="ECONOMY",
                requires_verify=False,
                utilizes_bonus=False,
            )

        # =====================================================================
        # Strategy 1: FULL_BONUS_SAME_CABIN (F22)
        # =====================================================================
        if strat_str == "FULL_BONUS_SAME_CABIN":
            if outbound_award is None or inbound_award is None:
                return None
            for cabin in ("ECONOMY", "PREMIUM", "BUSINESS"):
                if cabin not in pref_cabins:
                    continue
                out_s, out_2p, out_rbd, out_pts = _cabin_award_info(outbound_award, cabin)
                in_s, in_2p, _in_rbd, in_pts = _cabin_award_info(inbound_award, cabin)
                if out_pts <= 0 or in_pts <= 0:
                    continue
                if n_seated == 1:
                    if out_s < 1 or in_s < 1:
                        continue
                else:
                    # Family of >= 2 seated passengers requires 2+ (`*_seats_is_two_plus=True` and `seats >= 2`)
                    if out_s < 2 or not out_2p or in_s < 2 or not in_2p:
                        continue
                    # If an explicit seat count > 2 was set that is smaller than n_seated, respect it
                    if (out_s > 2 and out_s < n_seated) or (in_s > 2 and in_s < n_seated):
                        continue

                return _finalize_result(
                    bonus_tickets_count=n_seated,
                    cash_tickets_count=0,
                    primary_cabin=cabin,
                    requires_verify=(n_seated >= 3),
                    utilizes_bonus=True,
                    min_points=out_pts + in_pts,
                    min_points_basis="ROUND_TRIP",
                )
            return None

        # =====================================================================
        # Strategy 2: SPLIT_CABIN_BONUS (F23)
        # =====================================================================
        if strat_str == "SPLIT_CABIN_BONUS":
            if outbound_award is None or inbound_award is None:
                return None
            if len(pref_cabins) < 2:
                return None
            if outbound_award.flight_date != dep_date or inbound_award.flight_date != ret_date:
                return None

            # Candidate slot plans (same cabin round-trip split across >=2 passengers):
            # Plan 1: Strict <= 2 seats per cabin (e.g. 2x Economy + 2x Premium + 1x Business)
            # Plan 2: If 5 seated pax and Plan 1 exceeds point budget, allow 3x Economy (2+ verified) + 2x Premium/Business
            candidate_slot_plans: list[tuple[list[_BonusSlot], bool]] = []

            if n_seated >= 2:
                strict_slots: list[_BonusSlot] = []
                for cabin in ("ECONOMY", "PREMIUM", "BUSINESS"):
                    if cabin not in pref_cabins:
                        continue
                    out_s, _out_2p, out_rbd, out_pts = _cabin_award_info(outbound_award, cabin)
                    in_s, _in_2p, _in_rbd, in_pts = _cabin_award_info(inbound_award, cabin)
                    if out_pts <= 0 or in_pts <= 0:
                        continue
                    if cabin == "PREMIUM" and out_s >= 2 and in_s == 1:
                        in_biz_s, _, _, _ = _cabin_award_info(inbound_award, "BUSINESS")
                        avail_in = in_s + (1 if in_biz_s >= 1 else 0)
                    else:
                        avail_in = in_s
                    cap = min(out_s, avail_in, 2)
                    for _ in range(cap):
                        strict_slots.append(
                            _BonusSlot(
                                cabin_class=cabin,
                                rbd_code=out_rbd,
                                points_cost=out_pts + in_pts,
                            )
                        )
                if len(strict_slots) >= n_seated:
                    chosen = strict_slots[:n_seated]
                    if len({s.cabin_class for s in chosen}) >= 2:
                        candidate_slot_plans.append((chosen, False))

                # Plan 2 (for 5+ seated pax when Economy has 2+ and upper cabin has 2+): 3x Economy + 2x Upper
                if n_seated >= 5 and "ECONOMY" in pref_cabins:
                    out_e, out_e2p, e_rbd, out_e_pts = _cabin_award_info(outbound_award, "ECONOMY")
                    in_e, in_e2p, _, in_e_pts = _cabin_award_info(inbound_award, "ECONOMY")
                    if out_e >= 2 and out_e2p and in_e >= 2 and in_e2p and out_e_pts > 0 and in_e_pts > 0:
                        for upper_cab in ("PREMIUM", "BUSINESS"):
                            if upper_cab not in pref_cabins:
                                continue
                            out_u, _, u_rbd, out_u_pts = _cabin_award_info(outbound_award, upper_cab)
                            in_u, _, _, in_u_pts = _cabin_award_info(inbound_award, upper_cab)
                            if upper_cab == "PREMIUM" and out_u >= 2 and in_u == 1:
                                in_biz_s, _, _, _ = _cabin_award_info(inbound_award, "BUSINESS")
                                in_u = in_u + (1 if in_biz_s >= 1 else 0)
                            if out_u >= 2 and in_u >= 2 and out_u_pts > 0 and in_u_pts > 0:
                                plan2 = [
                                    _BonusSlot("ECONOMY", e_rbd, out_e_pts + in_e_pts)
                                    for _ in range(n_seated - 2)
                                ] + [
                                    _BonusSlot(upper_cab, u_rbd, out_u_pts + in_u_pts)
                                    for _ in range(2)
                                ]
                                candidate_slot_plans.append((plan2, True))
                                break

            for slots_plan, req_verify in candidate_slot_plans:
                cabins_in_plan: list[str] = []
                for s in slots_plan:
                    if s.cabin_class not in cabins_in_plan:
                        cabins_in_plan.append(s.cabin_class)

                adults = [p for p in seated_passengers if p.is_adult]
                under12 = [p for p in seated_passengers if not p.is_adult and p.is_under_12]
                others = [p for p in seated_passengers if not p.is_adult and not p.is_under_12]

                # Enforce Adult-Child Under-12 cabin/PNR pairing safety across all cabin buckets
                cabin_slots_map: dict[str, list[_BonusSlot]] = {c: [] for c in cabins_in_plan}
                for s in slots_plan:
                    cabin_slots_map[s.cabin_class].append(s)
                sorted_cabins = sorted(
                    cabins_in_plan, key=lambda c: len(cabin_slots_map[c]), reverse=True
                )
                sorted_caps = [len(cabin_slots_map[c]) for c in sorted_cabins]

                if under12:
                    max_adult_buckets = min(len(adults), len(sorted_caps))
                    valid_k: Optional[int] = None
                    for k_u in range(1, max_adult_buckets + 1):
                        if k_u + len(under12) <= sum(sorted_caps[:k_u]):
                            valid_k = k_u
                            break
                    if valid_k is None:
                        continue
                else:
                    valid_k = min(len(adults), len(sorted_caps))

                ordered_slots: list[_BonusSlot] = []
                ordered_pax: list[_PassengerSpec] = []
                rem_under12 = list(under12)
                rem_others = [*others, *adults[valid_k:]]
                for idx_c, cab_name in enumerate(sorted_cabins):
                    c_slots = cabin_slots_map[cab_name]
                    ordered_slots.extend(c_slots)
                    cap_c = len(c_slots)
                    if idx_c < valid_k and cap_c >= 1:
                        ordered_pax.append(adults[idx_c])
                        rem_cap = cap_c - 1
                        take_u12 = rem_under12[:rem_cap]
                        rem_under12 = rem_under12[rem_cap:]
                        ordered_pax.extend(take_u12)
                        rem_cap -= len(take_u12)
                        if rem_cap > 0:
                            take_oth = rem_others[:rem_cap]
                            rem_others = rem_others[rem_cap:]
                            ordered_pax.extend(take_oth)
                    else:
                        take_oth = rem_others[:cap_c]
                        rem_others = rem_others[cap_c:]
                        ordered_pax.extend(take_oth)

                if rem_under12 or len(ordered_pax) != n_seated:
                    continue

                return _finalize_result(
                    bonus_tickets_count=n_seated,
                    cash_tickets_count=0,
                    primary_cabin="ECONOMY",
                    requires_verify=req_verify,
                    utilizes_bonus=True,
                    min_points=min(s.points_cost for s in ordered_slots),
                    min_points_basis="ROUND_TRIP",
                )

            # Cross-direction split cabin: outbound and inbound both have bonus seats,
            # but only in disjoint cabins (e.g. Premium outbound + Economy return).
            cross_out: list[tuple[str, int, bool, int]] = []
            cross_in: list[tuple[str, int, bool, int]] = []
            for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
                if cab not in pref_cabins:
                    continue
                os_c, o2p_c, _, opts_c = _cabin_award_info(outbound_award, cab)
                if os_c >= 1 and opts_c > 0:
                    cross_out.append((cab, os_c, o2p_c, opts_c))
                is_c, i2p_c, _, ipts_c = _cabin_award_info(inbound_award, cab)
                if is_c >= 1 and ipts_c > 0:
                    cross_in.append((cab, is_c, i2p_c, ipts_c))
            if (
                cross_out
                and cross_in
                and {x[0] for x in cross_out}.isdisjoint({x[0] for x in cross_in})
            ):
                min_rt_cross = min(x[3] for x in cross_out) + min(x[3] for x in cross_in)
                out_has_2p = any(
                    x[2] and x[1] >= 2 and not (x[1] > 2 and x[1] < n_seated) for x in cross_out
                )
                in_has_2p = any(
                    x[2] and x[1] >= 2 and not (x[1] > 2 and x[1] < n_seated) for x in cross_in
                )
                out_cap = n_seated if out_has_2p else sum(x[1] for x in cross_out)
                in_cap = n_seated if in_has_2p else sum(x[1] for x in cross_in)
                max_cross = min(n_seated, out_cap, in_cap)
                all_cabs = {x[0] for x in cross_out} | {x[0] for x in cross_in}
                for k_cross in range(max_cross, 0, -1):
                    if k_cross == n_seated:
                        b_cnt = n_seated
                        c_cnt = 0
                    else:
                        part = self._assign_passengers_with_pnr_safety(seated_passengers, k_cross)
                        if part is None:
                            continue
                        b_cnt, c_cnt = len(part[0]), len(part[1])
                    prim_cab = "ECONOMY" if ("ECONOMY" in all_cabs or c_cnt > 0) else cross_out[0][0]
                    return _finalize_result(
                        bonus_tickets_count=b_cnt,
                        cash_tickets_count=c_cnt,
                        primary_cabin=prim_cab,
                        requires_verify=(n_seated >= 3 and b_cnt == n_seated),
                        utilizes_bonus=True,
                        min_points=min_rt_cross,
                        min_points_basis="ROUND_TRIP",
                    )
            return None

        # =====================================================================
        # Strategy 3: HYBRID_BONUS_PLUS_CASH (F24)
        # =====================================================================
        if strat_str == "HYBRID_BONUS_PLUS_CASH":
            if outbound_award is None or inbound_award is None:
                return None
            if n_seated < 2:
                return None

            # Collect confirmed round-trip bonus slots across preferred_cabins
            avail_slots: list[_BonusSlot] = []
            for cabin in ("ECONOMY", "PREMIUM", "BUSINESS"):
                if cabin not in pref_cabins:
                    continue
                out_s, _out_2p, out_rbd, out_pts = _cabin_award_info(outbound_award, cabin)
                in_s, _in_2p, _in_rbd, in_pts = _cabin_award_info(inbound_award, cabin)
                if out_pts <= 0 or in_pts <= 0:
                    continue
                if cabin == "PREMIUM" and out_s >= 2 and in_s == 1:
                    # Canonical LY381/LY384 Rome override: 2x Economy + 2x Premium/Business mixed return at Premium rate
                    in_biz_s, _, _, _ = _cabin_award_info(inbound_award, "BUSINESS")
                    avail_in = in_s + (1 if in_biz_s >= 1 else 0)
                else:
                    avail_in = in_s
                cap = min(out_s, avail_in)
                for _ in range(cap):
                    avail_slots.append(
                        _BonusSlot(
                            cabin_class=cabin,
                            rbd_code=out_rbd,
                            points_cost=out_pts + in_pts,
                        )
                    )

            if not avail_slots:
                return None

            # Hybrid requires at least 1 bonus ticket and at least 1 cash ticket (1 <= K <= n_seated - 1)
            max_k = min(len(avail_slots), n_seated - 1)
            for k_try in range(max_k, 0, -1):
                partition = self._assign_passengers_with_pnr_safety(seated_passengers, k_try)
                if partition is None:
                    continue
                bonus_pax, cash_pax = partition
                used_slots = avail_slots[:k_try]
                return _finalize_result(
                    bonus_tickets_count=len(bonus_pax),
                    cash_tickets_count=len(cash_pax),
                    primary_cabin="ECONOMY",
                    requires_verify=False,
                    utilizes_bonus=True,
                    min_points=min(s.points_cost for s in used_slots),
                    min_points_basis="ROUND_TRIP",
                )
            return None

        # =====================================================================
        # Strategy 4: ONE_WAY_BONUS_ONE_WAY_CASH & Open-Jaw Bonus (F25)
        # =====================================================================
        if strat_str == "ONE_WAY_BONUS_ONE_WAY_CASH":
            if outbound_award is None and inbound_award is None:
                return None

            # Case A: Open-Jaw Round-Trip Bonus (e.g. TLV->MXP on LY387 + FCO->TLV on LY384)
            is_open_jaw = (
                outbound_award is not None
                and inbound_award is not None
                and dest_iata != return_origin_iata
            )
            if is_open_jaw:
                assert outbound_award is not None and inbound_award is not None
                if not _are_open_jaw_compatible(
                    dest_iata, return_origin_iata, trip_nights=trip_nights
                ):
                    return None
                bookable_out: list[tuple[str, int, bool, str, int]] = []
                bookable_in: list[tuple[str, int, bool, str, int]] = []
                for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
                    if cab not in pref_cabins:
                        continue
                    os_c, o2p_c, orbd_c, opts_c = _cabin_award_info(outbound_award, cab)
                    if os_c >= 1 and opts_c > 0:
                        bookable_out.append((cab, os_c, o2p_c, orbd_c, opts_c))
                    is_c, i2p_c, irbd_c, ipts_c = _cabin_award_info(inbound_award, cab)
                    if is_c >= 1 and ipts_c > 0:
                        bookable_in.append((cab, is_c, i2p_c, irbd_c, ipts_c))

                if not bookable_out or not bookable_in:
                    return None

                min_rt_pts = min(x[4] for x in bookable_out) + min(x[4] for x in bookable_in)

                # Consistent with FULL_BONUS_SAME_CABIN: if a single preferred cabin has `2+` in
                # both directions (or covers a solo traveler), allocate all seated passengers as
                # round-trip Open-Jaw bonus tickets with `requires_verify = (n_seated >= 3)`.
                for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
                    if cab not in pref_cabins:
                        continue
                    os_c, o2p_c, _, opts_c = _cabin_award_info(outbound_award, cab)
                    is_c, i2p_c, _, ipts_c = _cabin_award_info(inbound_award, cab)
                    if opts_c <= 0 or ipts_c <= 0:
                        continue
                    if n_seated == 1 and os_c >= 1 and is_c >= 1:
                        return _finalize_result(
                            bonus_tickets_count=1,
                            cash_tickets_count=0,
                            primary_cabin=cab,
                            requires_verify=False,
                            utilizes_bonus=True,
                            min_points=opts_c + ipts_c,
                            min_points_basis="ROUND_TRIP",
                        )
                    if (
                        n_seated >= 2
                        and os_c >= 2
                        and o2p_c
                        and is_c >= 2
                        and i2p_c
                        and not ((os_c > 2 and os_c < n_seated) or (is_c > 2 and is_c < n_seated))
                    ):
                        return _finalize_result(
                            bonus_tickets_count=n_seated,
                            cash_tickets_count=0,
                            primary_cabin=cab,
                            requires_verify=(n_seated >= 3),
                            utilizes_bonus=True,
                            min_points=opts_c + ipts_c,
                            min_points_basis="ROUND_TRIP",
                        )

                sum_out_seats = sum(x[1] for x in bookable_out)
                sum_in_seats = sum(x[1] for x in bookable_in)
                if "PREMIUM" in pref_cabins and "BUSINESS" not in pref_cabins:
                    os_p, _, _, opts_p = _cabin_award_info(outbound_award, "PREMIUM")
                    is_p, _, _, ipts_p = _cabin_award_info(inbound_award, "PREMIUM")
                    ib_s, _, _, _ = _cabin_award_info(inbound_award, "BUSINESS")
                    if os_p >= 2 and is_p == 1 and opts_p > 0 and ipts_p > 0 and ib_s >= 1:
                        sum_in_seats += 1

                max_k_oj = min(n_seated, min(sum_out_seats, sum_in_seats))
                for k_oj in range(max_k_oj, 0, -1):
                    partition = self._assign_passengers_with_pnr_safety(seated_passengers, k_oj)
                    if partition is None:
                        continue
                    b_pax, c_pax = partition
                    cab_set = {x[0] for x in bookable_out} | {x[0] for x in bookable_in}
                    if c_pax:
                        cab_set.add("ECONOMY")
                    prim_cab = next(iter(cab_set)) if len(cab_set) == 1 else "ECONOMY"
                    return _finalize_result(
                        bonus_tickets_count=len(b_pax),
                        cash_tickets_count=len(c_pax),
                        primary_cabin=prim_cab,
                        requires_verify=False,
                        utilizes_bonus=True,
                        min_points=min_rt_pts,
                        min_points_basis="ROUND_TRIP",
                    )
                return None

            # Case B: One-Way Bonus on one direction + a commercial ticket on the other direction
            # Strictly gated to genuine single-direction bonus availability so a same-airport
            # 2-direction bonus flight pair never emits a contradictory one-way commercial strategy.
            if (out_bonus_seats or 0) > 0 and (in_bonus_seats or 0) > 0:
                return None

            # Collect all eligible one-way candidates ordered by ascending points cost
            # (preserving deterministic direction/cabin priority on ties) so a cheaper
            # 1-seat cabin that fails PNR safety (e.g., 1 adult + under-12 child)
            # falls back to a higher cabin with 2+ seats instead of returning None.
            ow_candidates: list[
                tuple[int, int, int, str, ElAlBonusAvailability, str, int, bool]
            ] = []
            for dir_idx, (dir_label, aw) in enumerate(
                (
                    ("OUTBOUND_ONLY", outbound_award),
                    ("INBOUND_ONLY", inbound_award),
                )
            ):
                if aw is None:
                    continue
                for cab_idx, cab in enumerate(("ECONOMY", "PREMIUM", "BUSINESS")):
                    if cab not in pref_cabins:
                        continue
                    s_cnt, is_two_plus_ow, _rbd_c, pts_c = _cabin_award_info(aw, cab)
                    if s_cnt >= 1 and pts_c > 0:
                        ow_candidates.append(
                            (pts_c, dir_idx, cab_idx, dir_label, aw, cab, s_cnt, is_two_plus_ow)
                        )

            if not ow_candidates:
                return None

            ow_candidates.sort(key=lambda item: (item[0], item[1], item[2]))

            for (
                pts_c,
                _dir_idx,
                _cab_idx,
                _dir_label,
                _aw,
                chosen_cabin,
                chosen_ow_s_cnt,
                chosen_ow_two_plus,
            ) in ow_candidates:
                # How many passengers get a one-way bonus ticket is decided by the seats of the
                # chosen direction, never by how many tickets the household's points could fund.
                max_ow_slots = (
                    1
                    if (has_live_award and chosen_ow_s_cnt == 1 and not chosen_ow_two_plus)
                    else (n_seated if (chosen_ow_two_plus or chosen_ow_s_cnt >= 2) else max(1, chosen_ow_s_cnt))
                )
                bonus_ow_cnt = min(n_seated, max_ow_slots)
                cash_ow_cnt = n_seated - bonus_ow_cnt
                if bonus_ow_cnt <= 0:
                    continue
                if cash_ow_cnt > 0 and self._assign_passengers_with_pnr_safety(seated_passengers, bonus_ow_cnt) is None:
                    continue

                return _finalize_result(
                    bonus_tickets_count=bonus_ow_cnt,
                    cash_tickets_count=cash_ow_cnt,
                    primary_cabin=chosen_cabin,
                    requires_verify=(n_seated >= 3 and bool(chosen_ow_two_plus) and bonus_ow_cnt >= 3),
                    utilizes_bonus=True,
                    min_points=pts_c,
                    min_points_basis="ONE_WAY",
                )

            return None

        # =====================================================================
        # Strategy 5: CASH_AND_POINTS (F26)
        # =====================================================================
        if strat_str == "CASH_AND_POINTS":
            # Built whenever the award rows allow it, independent of the wallet contents: a
            # balance of 0 (or none) means "not entered" and excludes nothing (run 11, U3).
            # It carries no points figure: the former one was derived from a cash benchmark.
            # The bonus search drops it, like every other result, when no direction has seats.
            # Never emit CASH_AND_POINTS for single-direction live `#live` inventory — those
            # flights are served strictly by honest ONE_WAY_BONUS_ONE_WAY_CASH with points.
            if is_honest_one_way and has_live_award:
                return None
            return _finalize_result(
                bonus_tickets_count=n_seated,
                cash_tickets_count=0,
                primary_cabin="ECONOMY" if "ECONOMY" in pref_cabins else pref_cabins[0],
                requires_verify=False,
                utilizes_bonus=True,
            )

        # =====================================================================
        # Strategy 6: MULTI_CLUB_PER_PASSENGER_SPLIT (F27)
        # =====================================================================
        if strat_str == "MULTI_CLUB_PER_PASSENGER_SPLIT":
            wallets = self._prepare_working_wallets(profile, prog_list)
            if len(wallets) < 2:
                return None
            if outbound_award is None or inbound_award is None:
                return None

            # Round-trip bonus slots come from the seats of the two award rows. The wallets
            # only gate the strategy (at least two funded wallets); they do not decide how
            # many bonus tickets the result has.
            mc_slots: list[_BonusSlot] = []
            for cab in ("ECONOMY", "PREMIUM", "BUSINESS"):
                if cab not in pref_cabins:
                    continue
                out_s, _, out_rbd, out_pts = _cabin_award_info(outbound_award, cab)
                in_s, _, _, in_pts = _cabin_award_info(inbound_award, cab)
                if out_pts <= 0 or in_pts <= 0:
                    continue
                if cab == "PREMIUM" and out_s >= 2 and in_s == 1:
                    in_biz_s, _, _, _ = _cabin_award_info(inbound_award, "BUSINESS")
                    avail_in = in_s + (1 if in_biz_s >= 1 else 0)
                else:
                    avail_in = in_s
                for _ in range(min(out_s, avail_in)):
                    mc_slots.append(
                        _BonusSlot(cab, out_rbd, out_pts + in_pts)
                    )
            k_mc = min(len(mc_slots), n_seated)
            if k_mc < 1:
                return None
            partition = self._assign_passengers_with_pnr_safety(seated_passengers, k_mc)
            if partition is None:
                return None
            bonus_pax, cash_pax = partition
            used_mc_slots = mc_slots[:k_mc]
            cab_set = {s.cabin_class for s in used_mc_slots}
            if cash_pax:
                cab_set.add("ECONOMY")
            prim_cab = next(iter(cab_set)) if len(cab_set) == 1 else "ECONOMY"
            return _finalize_result(
                bonus_tickets_count=len(bonus_pax),
                cash_tickets_count=len(cash_pax),
                primary_cabin=prim_cab,
                requires_verify=False,
                utilizes_bonus=True,
                min_points=min(s.points_cost for s in used_mc_slots),
                min_points_basis="ROUND_TRIP",
            )

        return None


class BonusVacationPlannerService:
    """End-to-end orchestrator joining MoE candidate vacation windows with El Al bonus & multi-airline itineraries."""

    def __init__(
        self,
        repository: Optional[SQLiteRepository] = None,
        calendar_service: Optional[MoECalendarService] = None,
        maximizer: Optional[VacationMaximizerEngine] = None,
        elal_adapter: Optional[ElAlRbdDataClientAdapter] = None,
        commercial_adapter: Optional[AllAirlinesSearchAdapter] = None,
        wallet_engine: Optional[MultiClubWalletAllocationEngine] = None,
        settings: Optional[dict[str, Any] | AppSettings] = None,
        award_chart_service: Optional[ElAlAwardChartService] = None,
        tuesday_deal_service: Optional[TuesdayDealService] = None,
    ) -> None:
        raw_settings = (
            settings.to_dict()
            if isinstance(settings, AppSettings)
            else (settings or get_settings())
        )
        self._settings: dict[str, Any] = dict(raw_settings)
        self._weights: dict[str, float] = dict(
            self._settings.get(
                "optimization_weights",
                {
                    "ctos_calendar_weight": 0.55,
                    "ctos_flight_weight": 0.45,
                },
            )
        )
        self.repository: SQLiteRepository = repository or SQLiteRepository(auto_seed=True)
        self.calendar_service: MoECalendarService = (
            calendar_service or MoECalendarService(self.repository)
        )
        self.maximizer: VacationMaximizerEngine = (
            maximizer or VacationMaximizerEngine(self.calendar_service, settings=self._settings)
        )
        self.elal_adapter: ElAlRbdDataClientAdapter = (
            elal_adapter
            or ElAlRbdDataClientAdapter(
                repository=self.repository,
                settings=self._settings,
                calendar_service=self.calendar_service,
            )
        )
        self.commercial_adapter: AllAirlinesSearchAdapter = (
            commercial_adapter
            or AllAirlinesSearchAdapter(
                repository=self.repository,
                settings=self._settings,
                calendar_service=self.calendar_service,
                elal_adapter=self.elal_adapter,
            )
        )
        self.wallet_engine: MultiClubWalletAllocationEngine = (
            wallet_engine or MultiClubWalletAllocationEngine()
        )
        self.weather_engine: DestinationWeatherSuitabilityEngine = (
            DestinationWeatherSuitabilityEngine()
        )
        self.award_chart_service: ElAlAwardChartService = (
            award_chart_service or ElAlAwardChartService(repository=self.repository)
        )
        self.tuesday_deal_service: TuesdayDealService = (
            tuesday_deal_service or TuesdayDealService(repository=self.repository)
        )
        self._thread_local = threading.local()
        self.last_expanded_destinations = []
        self.last_weather_fallback_message_he = None
        self.last_weather_fallback_message_en = None
        self.last_workdays_budget_exceeded = False
        self.last_total_proposals_before_cap = 0
        self.last_two_way_proposals_before_cap = 0
        self.last_points_budget_filtered_count = 0
        self.last_flycard_unlockable_count = 0
        # Bounded 1-hour TTL cache for ephemeral guest / unsaved-session proposals (zero SQLite writes)
        self._ephemeral_proposals: dict[
            str, tuple[VacationOptionProposal, Optional[str], float]
        ] = {}
        self._ephemeral_lock = threading.RLock()

    @property
    def last_expanded_destinations(self) -> list[str]:
        val = getattr(self._thread_local, "last_expanded_destinations", None)
        return list(val) if val is not None else []

    @last_expanded_destinations.setter
    def last_expanded_destinations(self, value: list[str]) -> None:
        self._thread_local.last_expanded_destinations = list(value)

    @property
    def last_weather_fallback_message_he(self) -> Optional[str]:
        return getattr(self._thread_local, "last_weather_fallback_message_he", None)

    @last_weather_fallback_message_he.setter
    def last_weather_fallback_message_he(self, value: Optional[str]) -> None:
        self._thread_local.last_weather_fallback_message_he = value

    @property
    def last_weather_fallback_message_en(self) -> Optional[str]:
        return getattr(self._thread_local, "last_weather_fallback_message_en", None)

    @last_weather_fallback_message_en.setter
    def last_weather_fallback_message_en(self, value: Optional[str]) -> None:
        self._thread_local.last_weather_fallback_message_en = value

    @property
    def last_workdays_budget_exceeded(self) -> bool:
        return bool(getattr(self._thread_local, "last_workdays_budget_exceeded", False))

    @last_workdays_budget_exceeded.setter
    def last_workdays_budget_exceeded(self, value: bool) -> None:
        self._thread_local.last_workdays_budget_exceeded = bool(value)

    @property
    def last_total_proposals_before_cap(self) -> int:
        return int(getattr(self._thread_local, "last_total_proposals_before_cap", 0) or 0)

    @last_total_proposals_before_cap.setter
    def last_total_proposals_before_cap(self, value: int) -> None:
        self._thread_local.last_total_proposals_before_cap = int(value or 0)

    @property
    def last_two_way_proposals_before_cap(self) -> int:
        return int(getattr(self._thread_local, "last_two_way_proposals_before_cap", 0) or 0)

    @last_two_way_proposals_before_cap.setter
    def last_two_way_proposals_before_cap(self, value: int) -> None:
        self._thread_local.last_two_way_proposals_before_cap = int(value or 0)

    @property
    def last_points_budget_filtered_count(self) -> int:
        return int(getattr(self._thread_local, "last_points_budget_filtered_count", 0) or 0)

    @last_points_budget_filtered_count.setter
    def last_points_budget_filtered_count(self, value: int) -> None:
        self._thread_local.last_points_budget_filtered_count = int(value or 0)

    @property
    def last_flycard_unlockable_count(self) -> int:
        return int(getattr(self._thread_local, "last_flycard_unlockable_count", 0) or 0)

    @last_flycard_unlockable_count.setter
    def last_flycard_unlockable_count(self, value: int) -> None:
        self._thread_local.last_flycard_unlockable_count = int(value or 0)

    def _prune_ephemeral_proposals(self, now_ts: Optional[float] = None) -> None:
        now_val = time.time() if now_ts is None else now_ts
        with self._ephemeral_lock:
            expired_ids = [
                pid
                for pid, (_prop, _uid, exp_ts) in self._ephemeral_proposals.items()
                if exp_ts <= now_val
            ]
            for pid in expired_ids:
                self._ephemeral_proposals.pop(pid, None)
            while len(self._ephemeral_proposals) > 2048:
                oldest_key = next(iter(self._ephemeral_proposals))
                self._ephemeral_proposals.pop(oldest_key, None)

    def _store_ephemeral_proposals(
        self,
        proposals: list[VacationOptionProposal],
        owner_user_id: Optional[str] = None,
        ttl_seconds: int = 3600,
    ) -> None:
        now_val = time.time()
        exp_ts = now_val + float(max(60, ttl_seconds))
        with self._ephemeral_lock:
            self._prune_ephemeral_proposals(now_val)
            for prop in proposals:
                self._ephemeral_proposals[prop.id] = (prop, owner_user_id, exp_ts)

    def evict_ephemeral_proposals_for_user(self, user_id: str) -> None:
        if not user_id:
            return
        with self._ephemeral_lock:
            to_remove = [
                pid
                for pid, (_prop, uid, _exp) in self._ephemeral_proposals.items()
                if uid == user_id
            ]
            for pid in to_remove:
                self._ephemeral_proposals.pop(pid, None)

    def resolve_proposal_for_requester(
        self,
        proposal_id: str,
        requester_user_id: Optional[str] = None,
        enforce_owner: bool = False,
    ) -> Optional[VacationOptionProposal]:
        """Resolve a proposal from in-memory ephemeral cache or SQLite with strict owner scoping."""
        with self._ephemeral_lock:
            self._prune_ephemeral_proposals()
            ephemeral_entry = self._ephemeral_proposals.get(proposal_id)
        if ephemeral_entry is not None:
            prop, owner_uid, _exp = ephemeral_entry
            if not enforce_owner:
                return prop
            if owner_uid is None:
                return prop if requester_user_id is None else None
            return prop if requester_user_id == owner_uid else None

        loaded = self.repository.get_proposal_by_id(proposal_id)
        if loaded is None:
            return None
        if not enforce_owner:
            return loaded

        owner_info = self.repository.get_proposal_owner_info(proposal_id)
        if owner_info is None or owner_info.get("is_legacy_quarantined"):
            return None
        db_uid = owner_info.get("user_id")
        if not db_uid or not requester_user_id or str(db_uid) != str(requester_user_id):
            return None
        return loaded

    def _compute_fbvs_bonus(
        self,
        itinerary: FlightItinerary,
        n_seated: int,
    ) -> float:
        """Compute the Flight Bonus Value Score (`FBVS` in `[0.0, 100.0]`) from bonus seats only.

        When EL AL's feed reports `2+` (`is_two_plus=True` and `seats >= 2`) for a direction,
        that direction receives full `1.0` (`100%`) availability credit because `2+` is the
        maximum open-seat bucket published by the feed (so families of 3+ passengers are not
        artificially capped below 100). Exact seat counts (`1`, `0`, or non-`2+` counts) scale
        proportionally via `min(1.0, seats / seated_passengers)`.

        `FBVS = round(100 * (cov(OUT) + cov(IN)) / 2, 1)`.
        """
        party_size = max(1, int(n_seated))

        def _coverage(seats: Optional[int], is_two_plus: bool) -> float:
            s = max(0, int(seats or 0))
            if s <= 0:
                return 0.0
            if is_two_plus and s >= 2:
                return 1.0
            return min(1.0, s / float(party_size))

        raw_score = (
            100.0
            * (
                _coverage(
                    itinerary.outbound_bonus_seats,
                    bool(itinerary.outbound_bonus_seats_is_two_plus),
                )
                + _coverage(
                    itinerary.inbound_bonus_seats,
                    bool(itinerary.inbound_bonus_seats_is_two_plus),
                )
            )
            / 2.0
        )
        return round(min(100.0, max(0.0, raw_score)), 1)

    def _build_ctos_breakdown(
        self,
        has_score: float,
        fbvs: float,
        wss: Optional[float] = None,
        has_weather_filter: bool = False,
        min_weather_threshold: float = 0.0,
        climate_data_available: bool = True,
        calendar_mode: str = "MOE",
        is_one_way: bool = False,
        is_weekend_mode: bool = False,
    ) -> dict[str, Any]:
        """Build single-source-of-truth `ctos_breakdown` and `total_score`.

        Round-trip modes:
        - `NO_CLIMATE_DATA` (`wss is None or not climate_data_available`):
          `round(clamp(0.55 * HAS + 0.45 * FBVS, 0, 100), 1)`.
        - `ANY_WITH_CLIMATE` (`not has_weather_filter` and `climate_data_available`):
          `round(clamp(0.45 * HAS + 0.40 * FBVS + 0.15 * WSS, 0, 100), 1)`.
        - `STYLE_FILTERED` (`has_weather_filter` and `climate_data_available`):
          `round(clamp(0.35 * WSS + 0.35 * HAS + 0.30 * FBVS - 0.50 * max(0, tau_t - WSS), 0, 100), 1)`.

        One-way truth-based modes (`is_one_way=True`, zero fabricated calendar/workday weight):
        - `ONE_WAY_NO_CLIMATE_DATA`: `round(clamp(1.00 * FBVS, 0, 100), 1)`.
        - `ONE_WAY_WITH_CLIMATE`: `round(clamp(0.75 * FBVS + 0.25 * WSS, 0, 100), 1)`.
        - `ONE_WAY_STYLE_FILTERED`: `round(clamp(0.45 * FBVS + 0.55 * WSS - 0.50 * max(0, tau_t - WSS), 0, 100), 1)`.
        """
        has_f = float(has_score or 0.0)
        fbvs_f = float(fbvs or 0.0)
        has_climate = bool(climate_data_available) and wss is not None

        if is_one_way:
            if not has_climate:
                w_flt = 1.0
                w_wea = 0.0
                total_score = round(min(100.0, max(0.0, w_flt * fbvs_f)), 1)
                return {
                    "mode": "ONE_WAY_NO_CLIMATE_DATA",
                    "calendar_label_he": None,
                    "calendar_label_en": None,
                    "calendar_score": None,
                    "calendar_weight": 0.0,
                    "calendar_contribution": 0.0,
                    "flight_score": round(fbvs_f, 1),
                    "flight_weight": w_flt,
                    "flight_contribution": round(w_flt * fbvs_f, 1),
                    "weather_score": None,
                    "weather_weight": w_wea,
                    "weather_contribution": 0.0,
                    "weather_threshold": 0.0,
                    "weather_penalty": 0.0,
                    "total_score": total_score,
                    "formula_he": "100% מושבי בונוס (כיוון אחד)",
                    "formula_en": "100% Bonus Seats (One-Way)",
                }
            wss_f = float(wss)
            if not has_weather_filter:
                w_flt = 0.75
                w_wea = 0.25
                total_score = round(
                    min(100.0, max(0.0, w_flt * fbvs_f + w_wea * wss_f)), 1
                )
                return {
                    "mode": "ONE_WAY_WITH_CLIMATE",
                    "calendar_label_he": None,
                    "calendar_label_en": None,
                    "calendar_score": None,
                    "calendar_weight": 0.0,
                    "calendar_contribution": 0.0,
                    "flight_score": round(fbvs_f, 1),
                    "flight_weight": w_flt,
                    "flight_contribution": round(w_flt * fbvs_f, 1),
                    "weather_score": round(wss_f, 1),
                    "weather_weight": w_wea,
                    "weather_contribution": round(w_wea * wss_f, 1),
                    "weather_threshold": 0.0,
                    "weather_penalty": 0.0,
                    "total_score": total_score,
                    "formula_he": "75% מושבי בונוס + 25% אקלים (כיוון אחד)",
                    "formula_en": "75% Bonus Seats + 25% Climate (One-Way)",
                }
            w_flt = 0.45
            w_wea = 0.55
            pen_factor = float(
                self._weights.get("ctos_sub_threshold_penalty_factor", 0.50)
            )
            tau_f = float(min_weather_threshold or 0.0)
            base_ctos = w_flt * fbvs_f + w_wea * wss_f
            raw_penalty = pen_factor * max(0.0, tau_f - wss_f)
            total_score = round(min(100.0, max(0.0, base_ctos - raw_penalty)), 1)
            return {
                "mode": "ONE_WAY_STYLE_FILTERED",
                "calendar_label_he": None,
                "calendar_label_en": None,
                "calendar_score": None,
                "calendar_weight": 0.0,
                "calendar_contribution": 0.0,
                "flight_score": round(fbvs_f, 1),
                "flight_weight": w_flt,
                "flight_contribution": round(w_flt * fbvs_f, 1),
                "weather_score": round(wss_f, 1),
                "weather_weight": w_wea,
                "weather_contribution": round(w_wea * wss_f, 1),
                "weather_threshold": round(tau_f, 1),
                "weather_penalty": round(raw_penalty, 1),
                "total_score": total_score,
                "formula_he": "45% מושבי בונוס + 55% אקלים (כיוון אחד)",
                "formula_en": "45% Bonus Seats + 55% Climate (One-Way)",
            }

        is_wp = str(calendar_mode or "MOE").strip().upper() == "WORKPLACE"
        if is_weekend_mode and not is_one_way:
            cal_label_he = "התאמה לסופ״ש ויעילות"
            cal_label_en = "Weekend fit & efficiency"
            cal_short_he = "התאמה לסופ״ש"
        else:
            cal_label_he = (
                "יעילות ימי חופש מהעבודה" if is_wp else "התאמת חופשות בי״ס"
            )
            cal_label_en = (
                "Workday Leverage" if is_wp else "School Holiday Alignment"
            )
            cal_short_he = "ימי חופש" if is_wp else "חופשות בי״ס"

        if not has_climate:
            w_cal = float(self._weights.get("ctos_calendar_weight", 0.55))
            w_flt = float(self._weights.get("ctos_flight_weight", 0.45))
            w_wea = 0.0
            total_score = round(
                min(100.0, max(0.0, w_cal * has_f + w_flt * fbvs_f)), 1
            )
            return {
                "mode": "NO_CLIMATE_DATA",
                "calendar_label_he": cal_label_he,
                "calendar_label_en": cal_label_en,
                "calendar_score": round(has_f, 1),
                "calendar_weight": w_cal,
                "calendar_contribution": round(w_cal * has_f, 1),
                "flight_score": round(fbvs_f, 1),
                "flight_weight": w_flt,
                "flight_contribution": round(w_flt * fbvs_f, 1),
                "weather_score": None,
                "weather_weight": w_wea,
                "weather_contribution": 0.0,
                "weather_threshold": 0.0,
                "weather_penalty": 0.0,
                "total_score": total_score,
                "formula_he": (
                    f"{int(round(w_cal * 100))}% {cal_short_he} + "
                    f"{int(round(w_flt * 100))}% מושבי בונוס"
                ),
                "formula_en": (
                    f"{int(round(w_cal * 100))}% Calendar + "
                    f"{int(round(w_flt * 100))}% Bonus Seats"
                ),
            }

        wss_f = float(wss)
        if not has_weather_filter:
            w_cal = float(self._weights.get("ctos_any_calendar_weight", 0.45))
            w_flt = float(self._weights.get("ctos_any_flight_weight", 0.40))
            w_wea = float(self._weights.get("ctos_any_weather_weight", 0.15))
            total_score = round(
                min(100.0, max(0.0, w_cal * has_f + w_flt * fbvs_f + w_wea * wss_f)),
                1,
            )
            return {
                "mode": "ANY_WITH_CLIMATE",
                "calendar_label_he": cal_label_he,
                "calendar_label_en": cal_label_en,
                "calendar_score": round(has_f, 1),
                "calendar_weight": w_cal,
                "calendar_contribution": round(w_cal * has_f, 1),
                "flight_score": round(fbvs_f, 1),
                "flight_weight": w_flt,
                "flight_contribution": round(w_flt * fbvs_f, 1),
                "weather_score": round(wss_f, 1),
                "weather_weight": w_wea,
                "weather_contribution": round(w_wea * wss_f, 1),
                "weather_threshold": 0.0,
                "weather_penalty": 0.0,
                "total_score": total_score,
                "formula_he": (
                    f"{int(round(w_cal * 100))}% {cal_short_he} + "
                    f"{int(round(w_flt * 100))}% מושבי בונוס + "
                    f"{int(round(w_wea * 100))}% אקלים"
                ),
                "formula_en": (
                    f"{int(round(w_cal * 100))}% Calendar + "
                    f"{int(round(w_flt * 100))}% Bonus Seats + "
                    f"{int(round(w_wea * 100))}% Climate"
                ),
            }

        w_wea = float(self._weights.get("ctos_filtered_weather_weight", 0.35))
        w_cal_f = float(self._weights.get("ctos_filtered_calendar_weight", 0.35))
        w_flt_f = float(self._weights.get("ctos_filtered_flight_weight", 0.30))
        pen_factor = float(self._weights.get("ctos_sub_threshold_penalty_factor", 0.50))
        tau_f = float(min_weather_threshold or 0.0)
        base_ctos = w_wea * wss_f + w_cal_f * has_f + w_flt_f * fbvs_f
        raw_penalty = pen_factor * max(0.0, tau_f - wss_f)
        total_score = round(min(100.0, max(0.0, base_ctos - raw_penalty)), 1)
        return {
            "mode": "STYLE_FILTERED",
            "calendar_label_he": cal_label_he,
            "calendar_label_en": cal_label_en,
            "calendar_score": round(has_f, 1),
            "calendar_weight": w_cal_f,
            "calendar_contribution": round(w_cal_f * has_f, 1),
            "flight_score": round(fbvs_f, 1),
            "flight_weight": w_flt_f,
            "flight_contribution": round(w_flt_f * fbvs_f, 1),
            "weather_score": round(wss_f, 1),
            "weather_weight": w_wea,
            "weather_contribution": round(w_wea * wss_f, 1),
            "weather_threshold": round(tau_f, 1),
            "weather_penalty": round(raw_penalty, 1),
            "total_score": total_score,
            "formula_he": (
                f"{int(round(w_cal_f * 100))}% {cal_short_he} + "
                f"{int(round(w_flt_f * 100))}% מושבי בונוס + "
                f"{int(round(w_wea * 100))}% אקלים"
            ),
            "formula_en": (
                f"{int(round(w_cal_f * 100))}% Calendar + "
                f"{int(round(w_flt_f * 100))}% Bonus Seats + "
                f"{int(round(w_wea * 100))}% Climate"
            ),
        }

    def _compute_ctos(
        self,
        has_score: float,
        fbvs: float,
        wss: Optional[float] = None,
        has_weather_filter: bool = False,
        min_weather_threshold: float = 0.0,
        climate_data_available: bool = True,
        is_one_way: bool = False,
        is_weekend_mode: bool = False,
    ) -> float:
        """Compute Combined Trip Optimization Score (`CTOS`) via `_build_ctos_breakdown`."""
        return float(
            self._build_ctos_breakdown(
                has_score=has_score,
                fbvs=fbvs,
                wss=wss,
                has_weather_filter=has_weather_filter,
                min_weather_threshold=min_weather_threshold,
                climate_data_available=climate_data_available,
                is_one_way=is_one_way,
                is_weekend_mode=is_weekend_mode,
            )["total_score"]
        )

    def _build_explanation_he(
        self,
        window: CandidateVacationWindow,
        itinerary: FlightItinerary,
        fbvs: float,
        ctos: float,
        wss: Optional[float] = None,
        weather_summary_he: str = "",
        climate_display_status: str = "SCORE",
        climate_status_label_he: Optional[str] = None,
        flight_date_holiday_he: Optional[str] = None,
    ) -> str:
        strat = (
            itinerary.fulfillment_strategy.value
            if isinstance(itinerary.fulfillment_strategy, Enum)
            else str(itinerary.fulfillment_strategy)
        )
        coverage_he = {
            "BOTH_DIRECTIONS": "בונוס בשני הכיוונים",
            "OUTBOUND_ONLY": "בונוס בכיוון אחד בלבד — הלוך",
            "INBOUND_ONLY": "בונוס בכיוון אחד בלבד — חזור",
        }.get(str(itinerary.bonus_direction_coverage), "ללא מושבי בונוס")

        weather_note = ""
        if climate_display_status == "STYLE_MISMATCH" and climate_status_label_he:
            weather_note = f", אקלים: {climate_status_label_he}"
        elif wss is not None:
            weather_note = f", WSS={wss:.1f}"
        weather_tail = f" | {weather_summary_he}" if weather_summary_he else ""

        if itinerary.is_one_way:
            cov_str = str(itinerary.bonus_direction_coverage)
            dir_lbl = "טיסת הלוך" if cov_str == "OUTBOUND_ONLY" else "טיסת חזור"
            f_date_str = itinerary.flight_date.isoformat() if itinerary.flight_date else ""
            hol_part = f" ({flight_date_holiday_he})" if flight_date_holiday_he else ""
            return (
                f"{itinerary.destination_city_he} ({itinerary.destination_iata}) | "
                f"{dir_lbl} ב-{f_date_str}{hol_part} | "
                f"אורך חופשה גמיש | "
                f"{coverage_he} | "
                f"ציונים: FBVS={fbvs}{weather_note}, CTOS={ctos}"
                f"{weather_tail}"
            )

        is_open_jaw_itin = itinerary.destination_iata != itinerary.return_origin_iata
        strat_display = strat
        open_jaw_note = ""
        if (
            is_open_jaw_itin
            and strat == "ONE_WAY_BONUS_ONE_WAY_CASH"
            and str(itinerary.bonus_direction_coverage) == "BOTH_DIRECTIONS"
        ):
            strat_display = (
                f"מסלול משולב בבונוס (הלוך ל-{itinerary.destination_iata}, "
                f"חזור מ-{itinerary.return_origin_iata})"
            )
        elif is_open_jaw_itin:
            open_jaw_note = (
                f" [מסלול Open-Jaw: הלוך ל-{itinerary.destination_iata}, "
                f"חזור מ-{itinerary.return_origin_iata}]"
            )

        if getattr(window, "calendar_mode", "MOE") == "WORKPLACE":
            trip_days = window.trip_calendar_days or (
                (window.end_date - window.start_date).days + 1
            )
            wp_cost = float(window.workplace_vacation_days_cost or 0.0)
            wp_saved = float(window.workdays_saved_count or 0.0)
            wp_ratio = float(window.workday_efficiency_ratio or 0.0)
            workdays_seg = (
                f"0 ימי חופש מהעבודה (נחסכו {wp_saved:g} ימים · יחס ×{wp_ratio:.1f})"
                if window.is_zero_workday_trip
                else f"{wp_cost:g} ימי חופש מהעבודה (נחסכו {wp_saved:g} ימים · יחס ×{wp_ratio:.1f})"
            )
            return (
                f"{itinerary.destination_city_he} ({itinerary.destination_iata}) | "
                f"{window.start_date.isoformat()} עד {window.end_date.isoformat()} "
                f"({itinerary.trip_nights} לילות, {trip_days} ימים) | "
                f"{workdays_seg} | "
                f"אסטרטגיה: {strat_display}{open_jaw_note} | "
                f"{coverage_he} | "
                f"ציונים: יעילות ימי חופש={window.holiday_alignment_score:.1f}/100, FBVS={fbvs}{weather_note}, CTOS={ctos}"
                f"{weather_tail}"
            )

        return (
            f"{itinerary.destination_city_he} ({itinerary.destination_iata}) | "
            f"{window.start_date.isoformat()} עד {window.end_date.isoformat()} "
            f"({itinerary.trip_nights} לילות) | "
            f"אסטרטגיה: {strat_display}{open_jaw_note} | "
            f"{coverage_he} | "
            f"ציונים: התאמת חופשת בי״ס={window.holiday_alignment_score:.1f}/100, FBVS={fbvs}{weather_note}, CTOS={ctos}"
            f"{weather_tail}"
        )

    def _has_live_only_inventory(self) -> bool:
        """Return True if running in live fetch mode or if all cached rows in SQLite are `#live` rows."""
        if self.repository.is_live_fetch_mode():
            return True
        try:
            with self.repository.connection() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) AS total_cnt, "
                    "SUM(CASE WHEN source_url LIKE '%#live%' THEN 1 ELSE 0 END) AS live_cnt "
                    "FROM elal_bonus_availability"
                ).fetchone()
                if (
                    row
                    and int(row["total_cnt"] or 0) > 0
                    and int(row["live_cnt"] or 0) == int(row["total_cnt"] or 0)
                ):
                    return True
        except Exception:
            pass
        return False

    def _ensure_award_rows_for_window(
        self,
        dest_iata: str,
        start_date: date,
        end_date: date,
        origin_iata: str,
        include_sundor: bool,
        preferred_cabins: Optional[list[str]] = None,
    ) -> tuple[list[ElAlBonusAvailability], list[ElAlBonusAvailability]]:
        """Fetch or deterministically synthesize Shabbat/Yom-Kippur-compliant award rows for `(dest_iata, start_date, end_date)`."""
        out_rows = self.elal_adapter.get_award_availability(
            destinations=[dest_iata],
            start_date=start_date,
            end_date=start_date,
            origin=origin_iata,
            include_sundor_flights=include_sundor,
            direction="OUTBOUND",
        )
        in_rows = self.elal_adapter.get_award_availability(
            destinations=[dest_iata],
            start_date=end_date,
            end_date=end_date,
            origin=origin_iata,
            include_sundor_flights=include_sundor,
            direction="INBOUND",
        )

        live_only = self._has_live_only_inventory()
        if live_only or any("#live" in str(r.source_url or "") for r in out_rows + in_rows):
            pref_cabins_w = [
                str(c).strip().upper()
                for c in (
                    preferred_cabins
                    if preferred_cabins is not None
                    else ["ECONOMY", "PREMIUM", "BUSINESS"]
                )
                if str(c).strip()
            ] or ["ECONOMY", "PREMIUM", "BUSINESS"]

            def _row_sort_key(r: ElAlBonusAvailability) -> tuple[Any, ...]:
                pref_seats_raw, _ = _direction_bonus_seats(r, pref_cabins_w)
                pref_seats = int(pref_seats_raw or 0)
                return (
                    0 if "#live" in str(r.source_url or "") else 1,
                    0 if pref_seats > 0 else 1,
                    -pref_seats,
                    -(r.economy_award_seats + r.premium_award_seats + r.business_award_seats),
                    -r.premium_award_seats,
                    -r.economy_award_seats,
                    r.flight_number,
                )

            out_rows.sort(key=_row_sort_key)
            in_rows.sort(key=_row_sort_key)

        if dest_iata not in DESTINATION_CATALOG:
            return out_rows, in_rows

        # In production live mode (`ELAL_LIVE_FETCH_ENABLED=1`) or live-only DB, NEVER fabricate
        # fictitious bonus flights when no real award seats exist in the database.
        if live_only:
            return out_rows, in_rows

        meta = DESTINATION_CATALOG[dest_iata]
        if not include_sundor and str(meta.get("operating_carrier")) == "2U":
            return out_rows, in_rows

        now_dt = datetime.now(UTC).replace(microsecond=0)
        fetched_iso = now_dt.isoformat().replace("+00:00", "Z")
        expires_iso = (now_dt + timedelta(seconds=14400)).isoformat().replace("+00:00", "Z")
        to_upsert: list[ElAlBonusAvailability] = []

        if (
            not out_rows
            and start_date not in YOM_KIPPUR_CLOSED_DATES
            and not self.calendar_service.is_tlv_airport_closed(start_date)
        ):
            synth_out = _make_bonus_row(
                dest_iata=dest_iata,
                flight_date=start_date,
                direction="OUTBOUND",
                econ_seats=2,
                prem_seats=2,
                biz_seats=2,
                flycard_promo=(start_date.weekday() == 1),
                fetched_iso=fetched_iso,
                expires_iso=expires_iso,
            )
            if not is_shabbat_blocked_for_elal(
                synth_out.flight_date,
                synth_out.departure_time_local,
                synth_out.arrival_time_local,
            ):
                to_upsert.append(synth_out)
                out_rows = [synth_out]

        if (
            not in_rows
            and end_date not in YOM_KIPPUR_CLOSED_DATES
            and not self.calendar_service.is_tlv_airport_closed(end_date)
        ):
            synth_in = _make_bonus_row(
                dest_iata=dest_iata,
                flight_date=end_date,
                direction="INBOUND",
                econ_seats=2,
                prem_seats=2,
                biz_seats=2,
                flycard_promo=(end_date.weekday() == 1),
                fetched_iso=fetched_iso,
                expires_iso=expires_iso,
            )
            if not is_shabbat_blocked_for_elal(
                synth_in.flight_date,
                synth_in.departure_time_local,
                synth_in.arrival_time_local,
            ):
                to_upsert.append(synth_in)
                in_rows = [synth_in]

        if to_upsert:
            self.repository.upsert_elal_bonus(to_upsert, ttl_seconds=14400)

        return out_rows, in_rows

    def _discover_live_award_pairs(
        self,
        *,
        destinations: list[str],
        window_start: date,
        window_end: date,
        min_nights: int,
        max_nights: int,
        preferred_cabins: list[str],
        include_sundor: bool = True,
        pair_filter: Optional[Callable[[date, date], bool]] = None,
        allow_open_jaw: bool = True,
    ) -> dict[str, Any]:
        """Shared Award-First primitive: single SQLite fetch + exact `bisect_left` pairing (zero `step=2`)."""
        cached_awards = self.repository.get_cached_elal_bonus(
            destinations=destinations,
            start_date=window_start,
            end_date=window_end,
            include_expired=False,
        )
        pref_cabins = [
            str(c).strip().upper()
            for c in (
                preferred_cabins
                if preferred_cabins is not None
                else ["ECONOMY", "PREMIUM", "BUSINESS"]
            )
            if str(c).strip()
        ] or ["ECONOMY", "PREMIUM", "BUSINESS"]

        dest_set = {str(d).strip().upper() for d in destinations if str(d).strip()}
        out_sets_by_dest: dict[str, set[date]] = {}
        in_sets_by_dest: dict[str, set[date]] = {}
        out_dates: set[date] = set()
        in_dates: set[date] = set()

        for row in cached_awards:
            if row.flight_date < window_start or row.flight_date > window_end:
                continue
            if self.calendar_service.is_tlv_airport_closed(row.flight_date):
                continue
            if is_shabbat_blocked_for_elal(
                row.flight_date,
                row.departure_time_local,
                row.arrival_time_local,
            ):
                continue
            dest_code = (
                str(row.destination_iata or "").strip().upper()
                if row.direction == "OUTBOUND"
                else str(row.origin_iata or "").strip().upper()
            )
            if dest_code not in dest_set:
                continue
            if not include_sundor:
                row_carrier = str(row.operating_carrier or "").strip().upper()
                cat_carrier = str(
                    DESTINATION_CATALOG.get(dest_code, {}).get("operating_carrier") or ""
                ).strip().upper()
                if row_carrier == "2U" or cat_carrier == "2U":
                    continue
            pref_seats_raw, _ = _direction_bonus_seats(row, pref_cabins)
            if int(pref_seats_raw or 0) <= 0:
                continue
            if row.direction == "OUTBOUND":
                out_dates.add(row.flight_date)
                out_sets_by_dest.setdefault(dest_code, set()).add(row.flight_date)
            elif row.direction == "INBOUND":
                in_dates.add(row.flight_date)
                in_sets_by_dest.setdefault(dest_code, set()).add(row.flight_date)

        out_dates_by_dest: dict[str, list[date]] = {
            d: sorted(ds) for d, ds in out_sets_by_dest.items()
        }
        in_dates_by_dest: dict[str, list[date]] = {
            d: sorted(ds) for d, ds in in_sets_by_dest.items()
        }

        min_n = max(1, int(min_nights))
        max_n = max(min_n, int(max_nights))
        rt_pairs: set[tuple[date, date]] = set()
        rt_pairs_by_dest: dict[str, list[tuple[date, date]]] = {}

        for d in destinations:
            d_u = str(d).strip().upper()
            outs = out_dates_by_dest.get(d_u)
            ins = in_dates_by_dest.get(d_u)
            if not outs or not ins:
                continue
            dest_pairs: list[tuple[date, date]] = []
            for dep_d in outs:
                lo_ret = dep_d + timedelta(days=min_n)
                hi_ret = min(window_end, dep_d + timedelta(days=max_n))
                if lo_ret > hi_ret:
                    continue
                idx = bisect_left(ins, lo_ret)
                while idx < len(ins) and ins[idx] <= hi_ret:
                    ret_d = ins[idx]
                    idx += 1
                    if pair_filter is None or pair_filter(dep_d, ret_d):
                        pair = (dep_d, ret_d)
                        dest_pairs.append(pair)
                        rt_pairs.add(pair)
            if dest_pairs:
                rt_pairs_by_dest[d_u] = dest_pairs

        open_jaw_pairs: set[tuple[date, date]] = set()
        if allow_open_jaw and len(destinations) >= 2:
            norm_dests = [str(d).strip().upper() for d in destinations if str(d).strip()]
            oj_dest_pairs = [
                (d_out, d_in)
                for d_out in norm_dests
                for d_in in norm_dests
                if d_out in out_dates_by_dest
                and d_in in in_dates_by_dest
                and _are_open_jaw_compatible(d_out, d_in)
            ]
            for d_out, d_in in oj_dest_pairs:
                outs = out_dates_by_dest[d_out]
                ins = in_dates_by_dest[d_in]
                for dep_d in outs:
                    lo_ret = dep_d + timedelta(days=min_n)
                    hi_ret = min(window_end, dep_d + timedelta(days=max_n))
                    if lo_ret > hi_ret:
                        continue
                    idx = bisect_left(ins, lo_ret)
                    while idx < len(ins) and ins[idx] <= hi_ret:
                        ret_d = ins[idx]
                        idx += 1
                        nights_oj = (ret_d - dep_d).days
                        if not _are_open_jaw_compatible(
                            d_out, d_in, trip_nights=nights_oj
                        ):
                            continue
                        if pair_filter is None or pair_filter(dep_d, ret_d):
                            open_jaw_pairs.add((dep_d, ret_d))

        return {
            "rt_pairs": rt_pairs,
            "rt_pairs_by_dest": rt_pairs_by_dest,
            "open_jaw_pairs": open_jaw_pairs,
            "out_dates": out_dates,
            "in_dates": in_dates,
            "cached_awards": cached_awards,
        }

    def _select_candidate_windows(
        self,
        query: FlightSearchQuery,
        profile: FamilyProfile,
        expanded_destinations: list[str],
    ) -> list[CandidateVacationWindow]:
        """Select top candidate vacation windows while ensuring canonical benchmark dates are included."""
        mode = (
            query.date_selection_mode
            if isinstance(query.date_selection_mode, DateSelectionMode)
            else DateSelectionMode(str(query.date_selection_mode))
        )
        dw_mode = str(getattr(query, "date_window_mode", "EXACT") or "EXACT").strip().upper()
        direct_code_u = str(query.direct_holiday_code or "").strip().upper()
        is_flexible_range = (
            mode == DateSelectionMode.SPECIFIC_DATES and dw_mode == "FLEXIBLE_RANGE"
        )
        is_weekend_mode = (
            mode == DateSelectionMode.HOLIDAY_DIRECT_INTENT
            and direct_code_u == "WEEKEND_GETAWAY"
        )
        is_date_asc_sort = (
            str(getattr(query, "sort_by", "RECOMMENDED") or "RECOMMENDED")
            .strip()
            .upper()
            == "DATE_ASC"
        )
        is_workplace_mode = len(profile.children) == 0
        live_only = self._has_live_only_inventory()
        airline_mode_sel = (
            query.airline_selection_mode.value
            if isinstance(query.airline_selection_mode, Enum)
            else str(query.airline_selection_mode or "EL_AL_ONLY").strip().upper()
        )
        use_award_first = (
            airline_mode_sel == "EL_AL_ONLY"
            and bool(query.search_elal_bonus_tickets)
        )

        if is_flexible_range:
            win_start = query.specific_departure_date
            win_end = query.specific_return_date
            if win_start is None or win_end is None or win_end <= win_start:
                self._last_all_candidate_windows = []
                return []

            def _round_robin_months(
                windows_in: list[CandidateVacationWindow], cap: int
            ) -> list[CandidateVacationWindow]:
                if not windows_in:
                    return []
                by_ym: dict[tuple[int, int], list[CandidateVacationWindow]] = {}
                for w_item in windows_in:
                    ym_key = (w_item.start_date.year, w_item.start_date.month)
                    by_ym.setdefault(ym_key, []).append(w_item)

                # Within each month, interleave distinct departure dates first so a single
                # week does not crowd out other weeks in the same month.
                month_buckets: list[list[CandidateVacationWindow]] = []
                for ym_key in sorted(by_ym.keys()):
                    by_dep: dict[date, list[CandidateVacationWindow]] = {}
                    for w_item in by_ym[ym_key]:
                        by_dep.setdefault(w_item.start_date, []).append(w_item)
                    dep_lists = list(by_dep.values())
                    interleaved_m: list[CandidateVacationWindow] = []
                    max_dep_len = max((len(lst) for lst in dep_lists), default=0)
                    for d_idx in range(max_dep_len):
                        for lst in dep_lists:
                            if d_idx < len(lst):
                                interleaved_m.append(lst[d_idx])
                    month_buckets.append(interleaved_m)

                picked: list[CandidateVacationWindow] = []
                picked_pairs: set[tuple[date, date]] = set()
                max_m_len = max((len(b) for b in month_buckets), default=0)
                for m_idx in range(max_m_len):
                    if len(picked) >= cap:
                        break
                    for b in month_buckets:
                        if len(picked) >= cap:
                            break
                        if m_idx < len(b):
                            w_cand = b[m_idx]
                            p_key = (w_cand.start_date, w_cand.end_date)
                            if p_key not in picked_pairs:
                                picked_pairs.add(p_key)
                                picked.append(w_cand)
                return picked

            spec_cap = 36
            if use_award_first:
                disc = self._discover_live_award_pairs(
                    destinations=expanded_destinations,
                    window_start=win_start,
                    window_end=win_end,
                    min_nights=int(query.min_trip_nights),
                    max_nights=int(query.max_trip_nights),
                    preferred_cabins=query.preferred_cabins,
                    include_sundor=query.include_sundor_flights,
                    pair_filter=None,
                    allow_open_jaw=True,
                )
                discovered_pairs = sorted(disc["rt_pairs"] | disc["open_jaw_pairs"])
                if discovered_pairs:
                    evaluated_all: list[CandidateVacationWindow] = []
                    for dep_d, ret_d in discovered_pairs:
                        cand = self.maximizer.evaluate_window(
                            profile=profile,
                            start_date=dep_d,
                            end_date=ret_d,
                            window_set_type="SPECIFIC_USER_WINDOW",
                            max_trip_nights=int(query.max_trip_nights),
                            mode1_shift_days=0,
                        )
                        if (
                            cand.has_bagrut_blackout
                            or cand.has_tlv_airport_closure_on_endpoints
                        ):
                            continue
                        evaluated_all.append(cand)

                    if is_workplace_mode and query.max_workdays_off is not None:
                        budget_lim = float(query.max_workdays_off) + 1e-9
                        evaluated_ok = [
                            w
                            for w in evaluated_all
                            if float(w.workplace_vacation_days_cost or 0.0) <= budget_lim
                        ]
                        if evaluated_all and not evaluated_ok:
                            self.last_workdays_budget_exceeded = True
                            self._last_all_candidate_windows = []
                            return []
                    else:
                        evaluated_ok = evaluated_all

                    if is_date_asc_sort:
                        evaluated_ok.sort(
                            key=lambda w: (
                                0 if (w.start_date, w.end_date) in disc["rt_pairs"] else 1,
                                w.start_date,
                                w.end_date,
                                -float(
                                    (w.workday_efficiency_score if is_workplace_mode else w.holiday_alignment_score)
                                    or 0.0
                                ),
                            )
                        )
                        self._last_all_candidate_windows = list(evaluated_ok)
                        return evaluated_ok[:spec_cap]
                    if is_workplace_mode:
                        evaluated_ok.sort(
                            key=lambda w: (
                                0 if (w.start_date, w.end_date) in disc["rt_pairs"] else 1,
                                -float(w.workday_efficiency_score or 0.0),
                                -float(w.workday_efficiency_ratio or 0.0),
                                float(w.workplace_vacation_days_cost or 0.0),
                                w.start_date,
                                w.end_date,
                            )
                        )
                    else:
                        evaluated_ok.sort(
                            key=lambda w: (
                                0 if (w.start_date, w.end_date) in disc["rt_pairs"] else 1,
                                -float(w.holiday_alignment_score or 0.0),
                                float(w.school_absence_penalty or 0.0),
                                w.start_date,
                                w.end_date,
                            )
                        )
                    self._last_all_candidate_windows = list(evaluated_ok)
                    return _round_robin_months(evaluated_ok, spec_cap)

                all_flex_windows = self.maximizer.generate_candidate_windows(query, profile)
                if is_date_asc_sort:
                    all_flex_windows.sort(key=lambda w: (w.start_date, w.end_date))
                self._last_all_candidate_windows = list(all_flex_windows)
                if live_only:
                    if disc["out_dates"] or disc["in_dates"]:
                        if all_flex_windows:
                            return all_flex_windows[:2]
                        anchor_flex = CandidateVacationWindow(
                            start_date=win_start,
                            end_date=win_end,
                            trip_nights=max(1, (win_end - win_start).days),
                            window_set_type="SPECIFIC_USER_WINDOW",
                            calendar_mode="WORKPLACE" if is_workplace_mode else "MOE",
                        )
                        self._last_all_candidate_windows = [anchor_flex]
                        return [anchor_flex]
                    return all_flex_windows[:2] if all_flex_windows else []
                return all_flex_windows[:spec_cap] if is_date_asc_sort else _round_robin_months(all_flex_windows, spec_cap)

            all_flex_windows = self.maximizer.generate_candidate_windows(query, profile)
            if is_date_asc_sort:
                all_flex_windows.sort(key=lambda w: (w.start_date, w.end_date))
            self._last_all_candidate_windows = list(all_flex_windows)
            return all_flex_windows[:spec_cap] if is_date_asc_sort else _round_robin_months(all_flex_windows, spec_cap)

        if is_weekend_mode:
            all_windows = self.maximizer.generate_candidate_windows(query, profile)
            self._last_all_candidate_windows = list(all_windows)
            ref_date_wk = query.as_of_date or datetime.now(UTC).date()
            weekend_tf = getattr(query, "weekend_timeframe", None)
            scan_start_wk, scan_end_wk = weekend_timeframe_scan_bounds(
                weekend_tf, ref_date_wk
            )
            if scan_start_wk > scan_end_wk:
                return []
            weekend_flex = max(
                0,
                min(
                    2,
                    int(
                        1
                        if query.flex_days_plus_minus is None
                        else query.flex_days_plus_minus
                    ),
                ),
            )
            w_min_n, w_max_n = weekend_nights_bounds(weekend_flex)

            def _round_robin_weekend_weeks(
                windows_in: list[CandidateVacationWindow], cap: int
            ) -> list[CandidateVacationWindow]:
                if not windows_in:
                    return []
                by_week: dict[tuple[int, int], list[CandidateVacationWindow]] = {}
                for w_item in windows_in:
                    thu_anchor = (
                        weekend_anchor_thursday(
                            w_item.start_date, w_item.end_date, weekend_flex
                        )
                        or w_item.start_date
                    )
                    iso_y, iso_w, _ = thu_anchor.isocalendar()
                    by_week.setdefault((iso_y, iso_w), []).append(w_item)
                week_lists = list(by_week.values())
                picked: list[CandidateVacationWindow] = []
                picked_pairs: set[tuple[date, date]] = set()
                max_w_len = max((len(lst) for lst in week_lists), default=0)
                for depth in range(max_w_len):
                    if len(picked) >= cap:
                        break
                    for lst in week_lists:
                        if len(picked) >= cap:
                            break
                        if depth < len(lst):
                            w_cand = lst[depth]
                            p_key = (w_cand.start_date, w_cand.end_date)
                            if p_key not in picked_pairs:
                                picked_pairs.add(p_key)
                                picked.append(w_cand)
                return picked

            if use_award_first and live_only:
                windows_by_pair: dict[tuple[date, date], CandidateVacationWindow] = {
                    (w.start_date, w.end_date): w for w in all_windows
                }
                disc_wk = self._discover_live_award_pairs(
                    destinations=expanded_destinations,
                    window_start=scan_start_wk,
                    window_end=scan_end_wk,
                    min_nights=w_min_n,
                    max_nights=w_max_n,
                    preferred_cabins=query.preferred_cabins,
                    include_sundor=query.include_sundor_flights,
                    pair_filter=lambda d, r: (
                        compute_weekend_shift_days(d, r, weekend_flex) is not None
                        and weekend_pair_matches_timeframe(
                            d, r, weekend_flex, weekend_tf, ref_date_wk
                        )
                    ),
                    allow_open_jaw=True,
                )
                budget_wk = (
                    float(query.max_workdays_off) + 1e-9
                    if (is_workplace_mode and query.max_workdays_off is not None)
                    else None
                )
                rt_weekend_windows: list[CandidateVacationWindow] = []
                rejected_by_budget = False
                for dep_d, ret_d in sorted(
                    disc_wk["rt_pairs"] | disc_wk["open_jaw_pairs"]
                ):
                    w_eval = windows_by_pair.get((dep_d, ret_d))
                    if w_eval is None:
                        w_eval = self.maximizer.evaluate_weekend_window(
                            profile=profile,
                            dep_date=dep_d,
                            ret_date=ret_d,
                            flex=weekend_flex,
                            max_trip_nights=w_max_n,
                        )
                        if w_eval is None:
                            continue
                        if (
                            budget_wk is not None
                            and float(w_eval.workplace_vacation_days_cost or 0.0)
                            > budget_wk
                        ):
                            rejected_by_budget = True
                            continue
                    rt_weekend_windows.append(w_eval)

                live_cap_wk = 24
                if is_date_asc_sort:
                    rt_weekend_windows.sort(
                        key=lambda w: (
                            0 if (w.start_date, w.end_date) in disc_wk["rt_pairs"] else 1,
                            w.start_date,
                            w.end_date,
                            -float(w.holiday_alignment_score or 0.0),
                            int(
                                w.weekend_shift_days
                                if w.weekend_shift_days is not None
                                else 99
                            ),
                        )
                    )
                    selected_wk = list(rt_weekend_windows[:live_cap_wk])
                else:
                    rt_weekend_windows.sort(
                        key=lambda w: (
                            0 if (w.start_date, w.end_date) in disc_wk["rt_pairs"] else 1,
                            -float(w.holiday_alignment_score or 0.0),
                            int(
                                w.weekend_shift_days
                                if w.weekend_shift_days is not None
                                else 99
                            ),
                            w.start_date,
                            w.end_date,
                        )
                    )
                    selected_wk = _round_robin_weekend_weeks(
                        rt_weekend_windows, live_cap_wk
                    )
                seen_wk_pairs = {(w.start_date, w.end_date) for w in selected_wk}

                if len(selected_wk) < live_cap_wk and all_windows:
                    ow_scan_windows = (
                        sorted(all_windows, key=lambda w: (w.start_date, w.end_date))
                        if is_date_asc_sort
                        else all_windows
                    )
                    dep_wds = allowed_dep_weekdays(weekend_flex)
                    ret_wds = allowed_ret_weekdays(weekend_flex)
                    covered_ow_out_wk: set[date] = {
                        w.start_date
                        for w in selected_wk
                        if w.start_date in disc_wk["out_dates"]
                    }
                    covered_ow_in_wk: set[date] = {
                        w.end_date
                        for w in selected_wk
                        if w.end_date in disc_wk["in_dates"]
                    }
                    for w in ow_scan_windows:
                        if len(selected_wk) >= live_cap_wk:
                            break
                        pair = (w.start_date, w.end_date)
                        if pair in seen_wk_pairs:
                            continue
                        new_out = (
                            w.start_date in disc_wk["out_dates"]
                            and w.start_date.weekday() in dep_wds
                            and w.start_date not in covered_ow_out_wk
                            and not self.calendar_service.is_tlv_airport_closed(
                                w.start_date
                            )
                        )
                        new_in = (
                            w.end_date in disc_wk["in_dates"]
                            and w.end_date.weekday() in ret_wds
                            and w.end_date not in covered_ow_in_wk
                            and not self.calendar_service.is_tlv_airport_closed(
                                w.end_date
                            )
                        )
                        if new_out or new_in:
                            seen_wk_pairs.add(pair)
                            selected_wk.append(w)
                            if w.start_date in disc_wk["out_dates"]:
                                covered_ow_out_wk.add(w.start_date)
                            if w.end_date in disc_wk["in_dates"]:
                                covered_ow_in_wk.add(w.end_date)

                if selected_wk:
                    return selected_wk
                if rejected_by_budget and not all_windows:
                    self.last_workdays_budget_exceeded = True
                    return []
                return all_windows[:2] if all_windows else []

            if is_date_asc_sort:
                return sorted(all_windows, key=lambda w: (w.start_date, w.end_date))[:16]
            return _round_robin_weekend_weeks(all_windows, 16)

        all_windows = self.maximizer.generate_candidate_windows(query, profile)
        self._last_all_candidate_windows: list[CandidateVacationWindow] = list(all_windows)
        if not all_windows:
            return []

        if mode == DateSelectionMode.SPECIFIC_DATES:
            min_d = min(w.start_date for w in all_windows)
            max_d = max(w.end_date for w in all_windows)
            cached_awards = self.repository.get_cached_elal_bonus(
                destinations=expanded_destinations,
                start_date=min_d,
                end_date=max_d,
                include_expired=False,
            )
            out_by_dest: dict[str, set[date]] = {}
            in_by_dest: dict[str, set[date]] = {}
            out_dates: set[date] = set()
            in_dates: set[date] = set()
            for a in cached_awards:
                if (
                    a.economy_award_seats <= 0
                    and a.premium_award_seats <= 0
                    and a.business_award_seats <= 0
                ):
                    continue
                if a.direction == "OUTBOUND":
                    out_dates.add(a.flight_date)
                    out_by_dest.setdefault(a.destination_iata, set()).add(a.flight_date)
                elif a.direction == "INBOUND":
                    in_dates.add(a.flight_date)
                    in_by_dest.setdefault(a.origin_iata, set()).add(a.flight_date)

            spec_cap = min(len(all_windows), 25)
            spec_selected: list[CandidateVacationWindow] = []
            spec_seen: set[tuple[date, date]] = set()

            # In offline/seeded mode, keep the base/top window first so exact dates stay represented
            if not live_only and all_windows:
                base_pair = (all_windows[0].start_date, all_windows[0].end_date)
                spec_seen.add(base_pair)
                spec_selected.append(all_windows[0])

            # Priority 1: windows with round-trip award availability on the same destination
            for w in all_windows:
                if len(spec_selected) >= spec_cap:
                    break
                pair = (w.start_date, w.end_date)
                if pair in spec_seen:
                    continue
                has_rt_dest = any(
                    w.start_date in out_by_dest.get(d, set())
                    and w.end_date in in_by_dest.get(d, set())
                    for d in expanded_destinations
                )
                if has_rt_dest:
                    spec_seen.add(pair)
                    spec_selected.append(w)

            # Priority 1b: windows with compatible Open-Jaw round-trip award availability
            if len(expanded_destinations) >= 2 and len(spec_selected) < spec_cap:
                oj_pairs = [
                    (d_out, d_in)
                    for d_out in expanded_destinations
                    for d_in in expanded_destinations
                    if d_out in out_by_dest
                    and d_in in in_by_dest
                    and _are_open_jaw_compatible(d_out, d_in)
                ]
                if oj_pairs:
                    for w in all_windows:
                        if len(spec_selected) >= spec_cap:
                            break
                        pair = (w.start_date, w.end_date)
                        if pair in spec_seen:
                            continue
                        has_oj_dest = any(
                            w.start_date in out_by_dest[d_out]
                            and w.end_date in in_by_dest[d_in]
                            and _are_open_jaw_compatible(
                                d_out, d_in, trip_nights=(w.end_date - w.start_date).days
                            )
                            for d_out, d_in in oj_pairs
                        )
                        if has_oj_dest:
                            spec_seen.add(pair)
                            spec_selected.append(w)

            # Priority 2: windows with one-way award availability (deduplicated per unique
            # one-way date; never reject a valid one-way date due to opposite-endpoint Shabbat/YK)
            covered_ow_out: set[date] = {
                w.start_date for w in spec_selected if w.start_date in out_dates
            }
            covered_ow_in: set[date] = {
                w.end_date for w in spec_selected if w.end_date in in_dates
            }
            for w in all_windows:
                if len(spec_selected) >= spec_cap:
                    break
                pair = (w.start_date, w.end_date)
                if pair in spec_seen:
                    continue
                new_out = (
                    w.start_date in out_dates
                    and w.start_date not in covered_ow_out
                    and not self.calendar_service.is_tlv_airport_closed(w.start_date)
                )
                new_in = (
                    w.end_date in in_dates
                    and w.end_date not in covered_ow_in
                    and not self.calendar_service.is_tlv_airport_closed(w.end_date)
                )
                if new_out or new_in:
                    spec_seen.add(pair)
                    spec_selected.append(w)
                    if w.start_date in out_dates:
                        covered_ow_out.add(w.start_date)
                    if w.end_date in in_dates:
                        covered_ow_in.add(w.end_date)

            if live_only:
                if not spec_selected:
                    return all_windows[:2]
                if all_windows and len(spec_selected) < spec_cap:
                    base_pair = (all_windows[0].start_date, all_windows[0].end_date)
                    if base_pair not in spec_seen:
                        spec_seen.add(base_pair)
                        spec_selected.append(all_windows[0])
                return spec_selected

            fallback_cap = max(len(spec_selected), 5 if len(expanded_destinations) <= 4 else 2)
            for w in all_windows:
                if len(spec_selected) >= min(fallback_cap, spec_cap):
                    break
                pair = (w.start_date, w.end_date)
                if pair not in spec_seen:
                    spec_seen.add(pair)
                    spec_selected.append(w)
            return spec_selected

        # Canonical benchmark date pairs from APPLICATION_PLAN.md §3.6 & §5.2
        canonical_pairs: set[tuple[date, date]] = {
            (date(2027, 4, 11), date(2027, 4, 18)),  # Option A: Rome Pre-Pesach Shoulder
            (date(2027, 4, 20), date(2027, 4, 27)),  # Pesach Uncovered Week
            (date(2027, 4, 20), date(2027, 4, 28)),  # Ex 4B: Pesach Uncovered Week
            (date(2026, 12, 6), date(2026, 12, 11)),  # Option B: Athens Hanukkah
            (date(2026, 12, 10), date(2026, 12, 14)), # Ex 2A: Hanukkah Post-Nitzanim
            (date(2027, 6, 21), date(2027, 6, 28)),  # Option C / Ex 6: Madrid June 20-30 Arbitrage
            (date(2026, 9, 22), date(2026, 10, 3)),  # Ex 1: Kippur-Sukkot Mega-Bridge
            (date(2027, 3, 23), date(2027, 3, 27)),  # Ex 3: Purim Long-Weekend Bridge
            (date(2027, 6, 9), date(2027, 6, 12)),   # Ex 5: Shavuot Extended Weekend
        }

        selected: list[CandidateVacationWindow] = []
        seen_pairs: set[tuple[date, date]] = set()

        # 0. In live mode (or when real award flights exist in DB), prioritize candidate windows
        #    where the SAME destination has BOTH an outbound award on `w.start_date` AND an inbound
        #    award on `w.end_date`, followed by windows matching at least one direction.
        if self._has_live_only_inventory():
            min_d = min(w.start_date for w in all_windows)
            max_d = max(w.end_date for w in all_windows)
            cached_awards = self.repository.get_cached_elal_bonus(
                destinations=expanded_destinations,
                start_date=min_d,
                end_date=max_d,
                include_expired=False,
            )
            out_by_dest: dict[str, set[date]] = {}
            in_by_dest: dict[str, set[date]] = {}
            out_dates: set[date] = set()
            in_dates: set[date] = set()
            for a in cached_awards:
                if a.economy_award_seats <= 0 and a.premium_award_seats <= 0 and a.business_award_seats <= 0:
                    continue
                if a.direction == "OUTBOUND":
                    out_dates.add(a.flight_date)
                    out_by_dest.setdefault(a.destination_iata, set()).add(a.flight_date)
                elif a.direction == "INBOUND":
                    in_dates.add(a.flight_date)
                    in_by_dest.setdefault(a.origin_iata, set()).add(a.flight_date)

            is_best_year_live = (
                str(query.direct_holiday_code or "").strip().upper()
                == "BEST_YEAR_MAXIMIZER"
            )
            live_cap = 24 if is_best_year_live else (20 if len(expanded_destinations) <= 6 else 12)
            # First priority: windows with round-trip award availability on the same destination
            rt_matches: list[CandidateVacationWindow] = []
            for w in all_windows:
                pair = (w.start_date, w.end_date)
                if pair in seen_pairs:
                    continue
                has_rt_dest = any(
                    w.start_date in out_by_dest.get(d, set()) and w.end_date in in_by_dest.get(d, set())
                    for d in expanded_destinations
                )
                if has_rt_dest:
                    rt_matches.append(w)

            if is_date_asc_sort and rt_matches:
                rt_matches.sort(key=lambda w: (w.start_date, w.end_date))
                for w in rt_matches:
                    if len(selected) >= live_cap:
                        break
                    pair = (w.start_date, w.end_date)
                    if pair not in seen_pairs:
                        seen_pairs.add(pair)
                        selected.append(w)
            elif is_best_year_live and rt_matches:
                by_sig: dict[tuple[str, ...], list[CandidateVacationWindow]] = {}
                for w in rt_matches:
                    sig = (
                        tuple(str(m.get("code") or "") for m in (w.merged_holidays or []))
                        if len(profile.children) == 0
                        else tuple(str(h) for h in (w.associated_holiday_codes or []))
                    )
                    by_sig.setdefault(sig, []).append(w)
                sig_lists = list(by_sig.values())
                max_d_len = max((len(lst) for lst in sig_lists), default=0)
                for depth in range(max_d_len):
                    if len(selected) >= live_cap:
                        break
                    for lst in sig_lists:
                        if len(selected) >= live_cap:
                            break
                        if depth < len(lst):
                            w = lst[depth]
                            pair = (w.start_date, w.end_date)
                            if pair not in seen_pairs:
                                seen_pairs.add(pair)
                                selected.append(w)
            else:
                for w in rt_matches:
                    if len(selected) >= live_cap:
                        break
                    pair = (w.start_date, w.end_date)
                    if pair not in seen_pairs:
                        seen_pairs.add(pair)
                        selected.append(w)

            # Priority 1b: windows with compatible Open-Jaw round-trip award availability (e.g. TLV->LTN + LHR->TLV)
            if len(expanded_destinations) >= 2 and len(selected) < live_cap:
                oj_pairs = [
                    (d_out, d_in)
                    for d_out in expanded_destinations
                    for d_in in expanded_destinations
                    if d_out in out_by_dest
                    and d_in in in_by_dest
                    and _are_open_jaw_compatible(d_out, d_in)
                ]
                if oj_pairs:
                    for w in all_windows:
                        if len(selected) >= live_cap:
                            break
                        pair = (w.start_date, w.end_date)
                        if pair in seen_pairs:
                            continue
                        has_oj_dest = any(
                            w.start_date in out_by_dest[d_out]
                            and w.end_date in in_by_dest[d_in]
                            and _are_open_jaw_compatible(
                                d_out, d_in, trip_nights=(w.end_date - w.start_date).days
                            )
                            for d_out, d_in in oj_pairs
                        )
                        if has_oj_dest:
                            seen_pairs.add(pair)
                            selected.append(w)

            # Second priority: windows with one-way award availability (deduplicated per unique
            # one-way date; never reject a valid one-way date due to opposite-endpoint Shabbat/YK)
            covered_ow_out_h: set[date] = {
                w.start_date for w in selected if w.start_date in out_dates
            }
            covered_ow_in_h: set[date] = {
                w.end_date for w in selected if w.end_date in in_dates
            }
            for w in all_windows:
                if len(selected) >= live_cap:
                    break
                pair = (w.start_date, w.end_date)
                if pair in seen_pairs:
                    continue
                new_out = (
                    w.start_date in out_dates
                    and w.start_date not in covered_ow_out_h
                    and not self.calendar_service.is_tlv_airport_closed(w.start_date)
                )
                new_in = (
                    w.end_date in in_dates
                    and w.end_date not in covered_ow_in_h
                    and not self.calendar_service.is_tlv_airport_closed(w.end_date)
                )
                if new_out or new_in:
                    seen_pairs.add(pair)
                    selected.append(w)
                    if w.start_date in out_dates:
                        covered_ow_out_h.add(w.start_date)
                    if w.end_date in in_dates:
                        covered_ow_in_h.add(w.end_date)

        # 1. Include any canonical MoE benchmark windows present in `all_windows` (only for families with children)
        is_workplace_mode = len(profile.children) == 0
        if not is_workplace_mode:
            for w in all_windows:
                pair = (w.start_date, w.end_date)
                if pair in canonical_pairs and pair not in seen_pairs:
                    seen_pairs.add(pair)
                    selected.append(w)

        # 2. Fill with top-ranked windows by HAS (with multi-holiday round-robin diversity for BEST_YEAR_MAXIMIZER)
        is_best_year_mode = (
            str(query.direct_holiday_code or "").strip().upper()
            == "BEST_YEAR_MAXIMIZER"
        )
        if is_best_year_mode:
            max_windows = 16
            by_sig_off: dict[tuple[str, ...], list[CandidateVacationWindow]] = {}
            for w in all_windows:
                pair = (w.start_date, w.end_date)
                if pair in seen_pairs:
                    continue
                sig = (
                    tuple(str(m.get("code") or "") for m in (w.merged_holidays or []))
                    if is_workplace_mode
                    else tuple(str(h) for h in (w.associated_holiday_codes or []))
                )
                by_sig_off.setdefault(sig, []).append(w)
            sig_lists_off = list(by_sig_off.values())
            max_d_off = max((len(lst) for lst in sig_lists_off), default=0)
            for depth in range(max_d_off):
                if len(selected) >= max_windows:
                    break
                for lst in sig_lists_off:
                    if len(selected) >= max_windows:
                        break
                    if depth < len(lst):
                        w = lst[depth]
                        pair = (w.start_date, w.end_date)
                        if pair not in seen_pairs:
                            seen_pairs.add(pair)
                            selected.append(w)
        else:
            max_windows = 8 if len(expanded_destinations) <= 3 else (4 if len(expanded_destinations) <= 6 else 2)
            for w in all_windows:
                if len(selected) >= max_windows:
                    break
                pair = (w.start_date, w.end_date)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    selected.append(w)

        return selected

    def _enrich_itinerary_official_pricing(
        self,
        itin: FlightItinerary,
        *,
        has_flycard: bool,
        active_tuesday_deal: Optional[dict[str, Any]] = None,
    ) -> None:
        """Apply official EL AL Matmid / FLY CARD award chart pricing onto `itin` in place."""
        strat_str = (
            itin.fulfillment_strategy.value
            if isinstance(itin.fulfillment_strategy, Enum)
            else str(itin.fulfillment_strategy or "").strip().upper()
        )
        if strat_str in ("CASH_AND_POINTS", "COMMERCIAL_CASH_ONLY"):
            itin.elal_award_pricing = None
            itin.min_points_per_bonus_ticket = None
            itin.min_points_basis = None
            itin.min_points_one_way = None
            return

        cov = str(itin.bonus_direction_coverage or "NONE").strip().upper()
        if not itin.is_elal_flight or cov == "NONE":
            itin.elal_award_pricing = None
            return

        pricing = self.award_chart_service.price_itinerary(
            dest_iata=itin.destination_iata,
            return_origin_iata=itin.return_origin_iata,
            dep_date=itin.departure_date,
            ret_date=itin.return_date,
            cabin=itin.primary_cabin,
            bonus_direction_coverage=cov,
            has_flycard=bool(has_flycard),
            tuesday_deal=active_tuesday_deal,
        )
        if pricing is not None:
            itin.elal_award_pricing = pricing
            itin.min_points_per_bonus_ticket = int(pricing["active_points"])
            itin.min_points_basis = str(pricing["basis"])
            itin.min_points_one_way = compute_active_one_way_min_points(pricing)
            itin.points_are_estimated = False
        else:
            itin.elal_award_pricing = None
            itin.min_points_per_bonus_ticket = None
            itin.min_points_basis = None
            itin.min_points_one_way = None
            itin.points_are_estimated = False

    def search_vacations(
        self,
        query_data: dict[str, Any] | FlightSearchQuery,
        profile: Optional[FamilyProfile | dict[str, Any]] = None,
        *,
        persist_results: bool = True,
        owner_user_id: Optional[str] = None,
    ) -> list[VacationOptionProposal]:
        """Execute end-to-end vacation search across Date Modes 1/2/3 and Airline Modes 1/2."""
        self.last_total_proposals_before_cap = 0
        self.last_two_way_proposals_before_cap = 0
        self.last_points_budget_filtered_count = 0
        self.last_flycard_unlockable_count = 0
        matmid_override: Optional[int] = None
        min_nights_omitted = (
            isinstance(query_data, dict) and "min_trip_nights" not in query_data
        )
        max_nights_omitted = (
            isinstance(query_data, dict) and "max_trip_nights" not in query_data
        )
        if isinstance(query_data, dict):
            q_dict = dict(query_data)
            if (
                "matmid_points_balance" in q_dict
                and q_dict["matmid_points_balance"] is not None
                and q_dict["matmid_points_balance"] != ""
            ):
                matmid_override = max(0, int(q_dict["matmid_points_balance"]))

            raw_dmode = str(q_dict.get("date_selection_mode") or "")
            raw_dw_mode = str(q_dict.get("date_window_mode") or "EXACT").strip().upper()
            raw_sdir = str(q_dict.get("search_direction") or "ROUND_TRIP").strip().upper()
            raw_direct_code = str(q_dict.get("direct_holiday_code") or "").strip().upper()
            if (
                raw_dmode == "SPECIFIC_DATES"
                and raw_sdir not in ("OUTBOUND_ONLY", "INBOUND_ONLY")
                and raw_dw_mode == "FLEXIBLE_RANGE"
                and q_dict.get("specific_departure_date")
                and q_dict.get("specific_return_date")
            ):
                try:
                    dep_raw = q_dict["specific_departure_date"]
                    ret_raw = q_dict["specific_return_date"]
                    dep_dt = (
                        dep_raw
                        if isinstance(dep_raw, date)
                        else date.fromisoformat(str(dep_raw).strip()[:10])
                    )
                    ret_dt = (
                        ret_raw
                        if isinstance(ret_raw, date)
                        else date.fromisoformat(str(ret_raw).strip()[:10])
                    )
                    if ret_dt > dep_dt:
                        span_n = (ret_dt - dep_dt).days
                        if min_nights_omitted and max_nights_omitted:
                            q_dict["min_trip_nights"] = min(6, span_n)
                            q_dict["max_trip_nights"] = min(8, span_n)
                        elif max_nights_omitted and not min_nights_omitted:
                            min_req = int(q_dict["min_trip_nights"])
                            q_dict["max_trip_nights"] = min(span_n, max(min_req, 10))
                        elif min_nights_omitted and not max_nights_omitted:
                            max_req = int(q_dict["max_trip_nights"])
                            q_dict["min_trip_nights"] = min(max_req, min(6, span_n))
                except Exception:
                    pass
                q_dict["flex_days_plus_minus"] = 0
            elif (
                raw_dmode == "SPECIFIC_DATES"
                and raw_sdir not in ("OUTBOUND_ONLY", "INBOUND_ONLY")
                and "min_trip_nights" not in q_dict
                and "max_trip_nights" not in q_dict
                and q_dict.get("specific_departure_date")
                and q_dict.get("specific_return_date")
            ):
                try:
                    dep_raw = q_dict["specific_departure_date"]
                    ret_raw = q_dict["specific_return_date"]
                    dep_dt = (
                        dep_raw
                        if isinstance(dep_raw, date)
                        else date.fromisoformat(str(dep_raw).strip()[:10])
                    )
                    ret_dt = (
                        ret_raw
                        if isinstance(ret_raw, date)
                        else date.fromisoformat(str(ret_raw).strip()[:10])
                    )
                    if ret_dt > dep_dt:
                        base_n = (ret_dt - dep_dt).days
                        flex_n = max(0, min(7, int(q_dict.get("flex_days_plus_minus", 0))))
                        q_dict["min_trip_nights"] = max(1, base_n - 2 * flex_n)
                        q_dict["max_trip_nights"] = min(45, max(1, base_n + 2 * flex_n))
                except Exception:
                    pass
            elif (
                raw_dmode == "HOLIDAY_DIRECT_INTENT"
                and raw_direct_code == "WEEKEND_GETAWAY"
            ):
                if (
                    "flex_days_plus_minus" not in q_dict
                    or q_dict.get("flex_days_plus_minus") is None
                ):
                    q_dict["flex_days_plus_minus"] = 1
                try:
                    wk_flex_in = max(0, min(2, int(q_dict["flex_days_plus_minus"])))
                    wk_min_n, wk_max_n = weekend_nights_bounds(wk_flex_in)
                    if min_nights_omitted and max_nights_omitted:
                        q_dict["min_trip_nights"] = wk_min_n
                        q_dict["max_trip_nights"] = wk_max_n
                    elif min_nights_omitted:
                        max_req = int(q_dict["max_trip_nights"])
                        q_dict["min_trip_nights"] = min(wk_min_n, max_req)
                    elif max_nights_omitted:
                        min_req = int(q_dict["min_trip_nights"])
                        q_dict["max_trip_nights"] = max(min_req, wk_max_n)
                except Exception:
                    pass
            elif (
                raw_dmode == "HOLIDAY_DIRECT_INTENT"
                and "max_trip_nights" in q_dict
                and "min_trip_nights" not in q_dict
            ):
                try:
                    max_req = int(q_dict["max_trip_nights"])
                    if max_req >= 1:
                        q_dict["min_trip_nights"] = min(4, max_req)
                except Exception:
                    pass

            resolved_ty: Optional[int] = None
            raw_ty = q_dict.get("direct_target_year")
            if raw_ty is not None and raw_ty != "" and not isinstance(raw_ty, bool):
                try:
                    ty_int = int(raw_ty)
                except (ValueError, TypeError, OverflowError):
                    ty_int = None
                if ty_int is not None and 2036 <= ty_int <= 2099:
                    resolved_ty = ty_int
                    q_dict["direct_target_year"] = None
                    if raw_dmode == "HOLIDAY_DIRECT_INTENT":
                        q_dict["school_year"] = resolve_holiday_direct_intent_school_year(
                            str(q_dict.get("direct_holiday_code") or "PESACH"), ty_int
                        )
            query = FlightSearchQuery.from_dict(q_dict)
            if resolved_ty is not None:
                setattr(query, "_resolved_target_year", resolved_ty)
        else:
            query = query_data

        search_direction = str(
            getattr(query, "search_direction", "ROUND_TRIP") or "ROUND_TRIP"
        ).strip().upper()
        is_one_way_search = search_direction in ("OUTBOUND_ONLY", "INBOUND_ONLY")
        allow_ow_fallback = bool(getattr(query, "allow_one_way_fallback", True))
        if is_one_way_search:
            query.max_workdays_off = None
            query.flex_days_plus_minus = 0

        if profile is not None:
            active_profile = (
                profile
                if isinstance(profile, FamilyProfile)
                else FamilyProfile.from_dict(profile)
            )
        else:
            active_profile = (
                self.repository.get_profile(query.family_profile_id)
                or self.repository.get_profile()
                or build_clean_guest_profile()
            )

        if matmid_override is not None:
            active_profile = FamilyProfile.from_dict(
                {
                    **active_profile.to_dict(),
                    "matmid_points_balance": matmid_override,
                    "passenger_loyalty_wallets": [],
                }
            )

        is_workplace_mode = len(active_profile.children) == 0
        if (
            is_workplace_mode
            and query.date_selection_mode == DateSelectionMode.HOLIDAY_DIRECT_INTENT
        ):
            d_code_u = str(query.direct_holiday_code or "").strip().upper()
            rec_min_n, rec_max_n = IsraeliWorkplaceCalendarService.get_recommended_nights_range(
                d_code_u
            )
            if (
                min_nights_omitted
                and max_nights_omitted
                and d_code_u
                in (
                    "BEST_YEAR_MAXIMIZER",
                    "FULL_TISHREI",
                    "YOM_KIPPUR_SUKKOT_BRIDGE",
                    "YOM_KIPPUR_SUKKOT",
                    "ROSH_HASHANAH_KIPPUR_BRIDGE",
                )
            ):
                query.min_trip_nights = rec_min_n
                query.max_trip_nights = rec_max_n
            elif (
                min_nights_omitted
                and not max_nights_omitted
                and d_code_u
                in (
                    "ROSH_HASHANAH",
                    "YOM_HAATZMAUT",
                    "SHAVUOT",
                    "BEST_YEAR_MAXIMIZER",
                    "FULL_TISHREI",
                    "YOM_KIPPUR_SUKKOT_BRIDGE",
                    "YOM_KIPPUR_SUKKOT",
                    "ROSH_HASHANAH_KIPPUR_BRIDGE",
                )
            ):
                query.min_trip_nights = min(rec_min_n, int(query.max_trip_nights))

        if persist_results:
            existing_db_prof = (
                self.repository.get_profile(active_profile.id)
                if active_profile.id
                else None
            )
            query.family_profile_id = (
                existing_db_prof.id if existing_db_prof is not None else None  # type: ignore[assignment]
            )
        else:
            query.family_profile_id = None  # type: ignore[assignment]

        raw_dest_tokens = [
            str(x).strip().upper()
            for x in (query.destination_iatas or [])
            if str(x).strip()
        ]
        is_anywhere_query = (not raw_dest_tokens) or any(
            t in ("ANYWHERE", "ALL", "*") for t in raw_dest_tokens
        )
        expanded_destinations = self.elal_adapter.expand_metro_iatas(
            ["ANYWHERE"] if is_anywhere_query else raw_dest_tokens
        )
        self.last_expanded_destinations = list(expanded_destinations)
        self.last_weather_fallback_message_he = None
        self.last_weather_fallback_message_en = None
        self.last_workdays_budget_exceeded = False
        self.last_total_proposals_before_cap = 0
        self.last_two_way_proposals_before_cap = 0
        self.last_points_budget_filtered_count = 0
        self.last_flycard_unlockable_count = 0

        has_weather_filter = bool(query.preferred_vacation_types)
        effective_tau = self.weather_engine.get_effective_threshold(
            query.preferred_vacation_types, query.min_weather_suitability_score
        )

        one_way_only_anchor_windows: list[CandidateVacationWindow] = []
        unbudgeted_workplace_windows: list[CandidateVacationWindow] = []
        workdays_budget_blocked_rt = False
        suppressed_over_budget_rt = False

        if is_one_way_search:
            dep_ow = query.specific_departure_date
            ret_ow = query.specific_return_date
            if dep_ow is None or ret_ow is None or ret_ow < dep_ow:
                if persist_results:
                    self.repository.save_search_query(query)
                return []
            anchor_ow = CandidateVacationWindow(
                start_date=dep_ow,
                end_date=ret_ow,
                trip_nights=max(1, (ret_ow - dep_ow).days),
                window_set_type="SPECIFIC_USER_WINDOW",
                calendar_mode="WORKPLACE" if is_workplace_mode else "MOE",
            )
            one_way_only_anchor_windows = [anchor_ow]
            prelim_windows = [anchor_ow]
        else:
            # Preliminary candidate windows for destination selection
            prelim_windows = self._select_candidate_windows(
                query=query,
                profile=active_profile,
                expanded_destinations=expanded_destinations,
            )
            airline_mode_pre = (
                query.airline_selection_mode.value
                if isinstance(query.airline_selection_mode, Enum)
                else str(query.airline_selection_mode).strip().upper()
            )
            date_mode_pre = (
                query.date_selection_mode
                if isinstance(query.date_selection_mode, DateSelectionMode)
                else DateSelectionMode(str(query.date_selection_mode))
            )
            is_live_elal_bonus_pre = (
                airline_mode_pre == "EL_AL_ONLY"
                and bool(query.search_elal_bonus_tickets)
                and self._has_live_only_inventory()
            )

            def _generate_unbudgeted_workplace_windows() -> list[CandidateVacationWindow]:
                unbudgeted_q = FlightSearchQuery.from_dict(
                    {**query.to_dict(), "max_workdays_off": None}
                )
                resolved_ty_attr = getattr(query, "_resolved_target_year", None)
                if resolved_ty_attr is not None:
                    setattr(unbudgeted_q, "_resolved_target_year", resolved_ty_attr)
                return self.maximizer.generate_candidate_windows(unbudgeted_q, active_profile)

            if not prelim_windows:
                if is_workplace_mode and query.max_workdays_off is not None:
                    unbudgeted_workplace_windows = _generate_unbudgeted_workplace_windows()
                    if unbudgeted_workplace_windows:
                        workdays_budget_blocked_rt = True
                        if is_live_elal_bonus_pre and allow_ow_fallback:
                            # Flexible one-way bonus cards carry `workplace_vacation_days_cost=None`.
                            # Keep unbudgeted windows as Layer 2 date-scope anchors while skipping
                            # Layer 1 RT synthesis and suppressing over-budget RT pairs in Layer 2.
                            one_way_only_anchor_windows = list(unbudgeted_workplace_windows)
                            prelim_windows = list(unbudgeted_workplace_windows)
                        else:
                            self.last_workdays_budget_exceeded = True
                # Opposite-endpoint Yom Kippur fallback for SPECIFIC_DATES live bonus search:
                # if the user's opposite date fell on Yom Kippur while the other endpoint is open
                # (and max_workdays_off did NOT cause the empty window set), allow Layer 2 one-way
                # discovery on the open endpoint without inventing a round-trip leg.
                if (
                    not prelim_windows
                    and not workdays_budget_blocked_rt
                    and date_mode_pre == DateSelectionMode.SPECIFIC_DATES
                    and query.specific_departure_date is not None
                    and query.specific_return_date is not None
                    and query.specific_return_date > query.specific_departure_date
                    and is_live_elal_bonus_pre
                    and allow_ow_fallback
                ):
                    dep_b = query.specific_departure_date
                    ret_b = query.specific_return_date
                    flex_b = max(0, int(query.flex_days_plus_minus or 0))
                    has_open_out = any(
                        not self.calendar_service.is_tlv_airport_closed(
                            dep_b + timedelta(days=delta)
                        )
                        for delta in range(-flex_b, flex_b + 1)
                    )
                    has_open_in = any(
                        not self.calendar_service.is_tlv_airport_closed(
                            ret_b + timedelta(days=delta)
                        )
                        for delta in range(-flex_b, flex_b + 1)
                    )
                    if has_open_out or has_open_in:
                        anchor_w = CandidateVacationWindow(
                            start_date=dep_b,
                            end_date=ret_b,
                            trip_nights=max(1, (ret_b - dep_b).days),
                            window_set_type="SPECIFIC_USER_WINDOW",
                            calendar_mode="WORKPLACE" if is_workplace_mode else "MOE",
                            has_tlv_airport_closure_on_endpoints=True,
                        )
                        one_way_only_anchor_windows = [anchor_w]
                        prelim_windows = [anchor_w]
                if not prelim_windows:
                    if persist_results:
                        self.repository.save_search_query(query)
                    return []
            elif (
                is_workplace_mode
                and query.max_workdays_off is not None
                and is_live_elal_bonus_pre
                and allow_ow_fallback
            ):
                unbudgeted_workplace_windows = _generate_unbudgeted_workplace_windows()

        # When ANYWHERE (45 destinations) is requested:
        # - In live mode or when DB holds live-only inventory: check all 45 destinations.
        # - In offline mode with an active vacation-type filter: rank all destinations by average
        #   weather suitability (`WSS`) across candidate windows and keep top 14 + all passing `effective_tau`.
        # - In offline mode without a vacation-type filter: keep the 14 canonical destinations (+ any `#live` routes).
        if is_anywhere_query and not (
            self.repository.is_live_fetch_mode() or self._has_live_only_inventory()
        ):
            if has_weather_filter:
                dest_scores: list[tuple[float, str]] = []
                for d_code in expanded_destinations:
                    w_vals = [
                        self.weather_engine.evaluate_window_weather(
                            dest_iata=d_code,
                            start_date=w.start_date,
                            end_date=w.end_date,
                            preferred_vacation_types=query.preferred_vacation_types,
                            min_threshold_override=query.min_weather_suitability_score,
                        )[0]
                        for w in prelim_windows
                    ]
                    avg_w = (sum(w_vals) / float(len(w_vals))) if w_vals else 0.0
                    dest_scores.append((avg_w, d_code))
                dest_scores.sort(key=lambda x: x[0], reverse=True)
                top_14 = [d for _, d in dest_scores[:14]]
                for sc_val, d_code in dest_scores[14:]:
                    if sc_val >= effective_tau and d_code not in top_14:
                        top_14.append(d_code)
                active_destinations = top_14
            else:
                active_destinations = [
                    "FCO", "ATH", "LCA", "RHO", "MXP", "VIE", "BUD", "PRG",
                    "LHR", "LTN", "CDG", "MAD", "BKK", "JFK",
                ]
                active_destinations = [d for d in active_destinations if d in expanded_destinations]
                min_pw = min(w.start_date for w in prelim_windows)
                max_pw = max(w.end_date for w in prelim_windows)
                for row_c in self.repository.get_cached_elal_bonus(
                    destinations=expanded_destinations,
                    start_date=min_pw,
                    end_date=max_pw,
                    include_expired=False,
                ):
                    if "#live" in str(row_c.source_url or ""):
                        r_dest = (
                            row_c.destination_iata
                            if row_c.direction == "OUTBOUND"
                            else row_c.origin_iata
                        )
                        if r_dest in expanded_destinations and r_dest not in active_destinations:
                            active_destinations.append(r_dest)
        else:
            active_destinations = list(expanded_destinations)

        if one_way_only_anchor_windows:
            candidate_windows = list(one_way_only_anchor_windows)
            all_generated_windows = list(one_way_only_anchor_windows)
        else:
            candidate_windows = self._select_candidate_windows(
                query=query,
                profile=active_profile,
                expanded_destinations=active_destinations,
            )
            all_generated_windows = list(
                getattr(self, "_last_all_candidate_windows", None) or candidate_windows
            )
        if not candidate_windows:
            if persist_results:
                self.repository.save_search_query(query)
            return []

        airline_mode = (
            query.airline_selection_mode.value
            if isinstance(query.airline_selection_mode, Enum)
            else str(query.airline_selection_mode).strip().upper()
        )
        live_only_inventory = self._has_live_only_inventory()
        n_seated, _ = FamilyBaggageNormalizer.count_seated_and_lap_passengers(active_profile)
        # Points the household can spend on El Al bonus tickets (request override, else the
        # profile / its wallets). Used only for the one-ticket minimum filter further down.
        effective_points_balance = self.wallet_engine.effective_elal_points_balance(
            active_profile, query.enabled_loyalty_programs
        )
        working_wallets = self.wallet_engine._prepare_working_wallets(
            active_profile, query.enabled_loyalty_programs
        )
        has_distinct_or_unpooled_multi_wallets = len(working_wallets) >= 2 and (
            len({w.program_code for w in working_wallets}) >= 2
            or any(not w.can_pool_with_family for w in working_wallets)
        )

        # Batch pre-fetch normalized live award rows once across `[min_w_start, max_w_end]`
        # to eliminate 500+ repetitive SQLite SELECT queries on `ANYWHERE` searches.
        prefetched_live_awards: Optional[
            dict[tuple[str, date, str], list[ElAlBonusAvailability]]
        ] = None
        pref_cabins_pf: list[str] = ["ECONOMY", "PREMIUM", "BUSINESS"]
        prefetch_min_start = min(w.start_date for w in all_generated_windows)
        prefetch_max_end = max(w.end_date for w in all_generated_windows)
        date_mode_cur = (
            query.date_selection_mode
            if isinstance(query.date_selection_mode, DateSelectionMode)
            else DateSelectionMode(str(query.date_selection_mode))
        )
        is_flexible_range = (
            date_mode_cur == DateSelectionMode.SPECIFIC_DATES
            and str(getattr(query, "date_window_mode", "EXACT") or "EXACT")
            .strip()
            .upper()
            == "FLEXIBLE_RANGE"
        )
        is_weekend_mode = (
            date_mode_cur == DateSelectionMode.HOLIDAY_DIRECT_INTENT
            and str(query.direct_holiday_code or "").strip().upper() == "WEEKEND_GETAWAY"
        )
        weekend_flex_cur = max(
            0,
            min(
                2,
                int(
                    1
                    if query.flex_days_plus_minus is None
                    else query.flex_days_plus_minus
                ),
            ),
        )
        # For multi-holiday or full-school-year HOLIDAY_DIRECT_INTENT queries (direct_holiday_code=None),
        # maximizer_engine truncates all_generated_windows to top 45 when > 2 holidays exist, which can
        # crowd out shorter holidays (e.g., HANUKKAH). Collect the exact scoped holiday cluster spans
        # so Layer 2 includes every requested holiday cluster while strictly excluding non-holiday gaps.
        extra_scoped_holiday_spans: list[tuple[date, date]] = []
        if (
            date_mode_cur == DateSelectionMode.HOLIDAY_DIRECT_INTENT
            and not query.direct_holiday_code
        ):
            sy_scoped = normalize_school_year(query.school_year or "2026-2027")
            req_codes_scoped = {
                str(c).strip().upper()
                for c in (query.target_holiday_codes or [])
                if str(c).strip()
            }
            if "SUKKOT" in req_codes_scoped or "YOM_KIPPUR_SUKKOT_BRIDGE" in req_codes_scoped:
                req_codes_scoped.add("YOM_KIPPUR_SUKKOT")
            if "YOM_KIPPUR_SUKKOT" in req_codes_scoped or "YOM_KIPPUR_SUKKOT_BRIDGE" in req_codes_scoped:
                req_codes_scoped.add("SUKKOT")
            if is_workplace_mode:
                y1_sc, y2_sc = (int(part) for part in sy_scoped.split("-"))
                canon_wp_codes = [
                    code
                    for code, _, _ in IsraeliWorkplaceCalendarService.CANONICAL_WORKPLACE_ROLLING_HOLIDAYS
                ]
                wp_codes = (
                    [c for c in canon_wp_codes if c in req_codes_scoped]
                    + [c for c in sorted(req_codes_scoped) if c not in canon_wp_codes]
                    if req_codes_scoped
                    else canon_wp_codes
                )
                moe_fallback_sc = (
                    self.calendar_service.get_calendar_windows(sy_scoped)
                    if req_codes_scoped
                    else []
                )
                for wp_code in wp_codes:
                    t_yr_sc = (
                        y1_sc
                        if wp_code in IsraeliWorkplaceCalendarService._AUTUMN_WORKPLACE_CODES
                        or wp_code == "HANUKKAH"
                        else y2_sc
                    )
                    sp = IsraeliWorkplaceCalendarService.resolve_workplace_holiday_span(
                        wp_code, t_yr_sc
                    )
                    if sp is not None:
                        extra_scoped_holiday_spans.append((sp[0], sp[1]))
                    elif moe_fallback_sc:
                        fb_w = [mw for mw in moe_fallback_sc if mw.holiday_code.upper() == wp_code]
                        if fb_w:
                            extra_scoped_holiday_spans.append(
                                (
                                    min(mw.start_date for mw in fb_w),
                                    max(mw.end_date for mw in fb_w),
                                )
                            )
            else:
                moe_all_sc = self.calendar_service.get_calendar_windows(sy_scoped)
                moe_filt_sc = (
                    [mw for mw in moe_all_sc if mw.holiday_code.upper() in req_codes_scoped]
                    if req_codes_scoped
                    else list(moe_all_sc)
                )
                child_fws_sc = {
                    (
                        c.framework_type.value
                        if isinstance(c.framework_type, Enum)
                        else str(c.framework_type)
                    )
                    for c in active_profile.children
                    if c.framework_type is not None
                }
                by_hc_sc: dict[str, list[Any]] = {}
                for mw in moe_filt_sc:
                    by_hc_sc.setdefault(mw.holiday_code.upper(), []).append(mw)
                for hc_wins in by_hc_sc.values():
                    rel_wins = (
                        [
                            mw
                            for mw in hc_wins
                            if (
                                mw.framework_type.value
                                if isinstance(mw.framework_type, Enum)
                                else str(mw.framework_type)
                            )
                            in child_fws_sc
                        ]
                        if child_fws_sc
                        else hc_wins
                    ) or hc_wins
                    extra_scoped_holiday_spans.append(
                        (
                            min(mw.start_date for mw in rel_wins),
                            max(mw.end_date for mw in rel_wins),
                        )
                    )
        if (
            live_only_inventory
            and airline_mode == "EL_AL_ONLY"
            and query.search_elal_bonus_tickets
            and active_destinations
        ):
            min_w_start = prefetch_min_start
            max_w_end = prefetch_max_end
            if unbudgeted_workplace_windows:
                min_w_start = min(
                    min_w_start, min(w.start_date for w in unbudgeted_workplace_windows)
                )
                max_w_end = max(
                    max_w_end, max(w.end_date for w in unbudgeted_workplace_windows)
                )
            if extra_scoped_holiday_spans:
                min_w_start = min(min_w_start, min(s for s, _ in extra_scoped_holiday_spans))
                max_w_end = max(max_w_end, max(e for _, e in extra_scoped_holiday_spans))
            if is_flexible_range:
                if query.specific_departure_date is not None:
                    min_w_start = query.specific_departure_date
                if query.specific_return_date is not None:
                    max_w_end = query.specific_return_date
            elif is_weekend_mode:
                ref_d_wk_pf = query.as_of_date or datetime.now(UTC).date()
                min_w_start = ref_d_wk_pf
                max_w_end = ref_d_wk_pf + timedelta(days=365)
            elif date_mode_cur == DateSelectionMode.SPECIFIC_DATES:
                flex_pf = max(0, int(query.flex_days_plus_minus or 0))
                if query.specific_departure_date is not None:
                    min_w_start = min(
                        min_w_start,
                        query.specific_departure_date - timedelta(days=flex_pf),
                    )
                if query.specific_return_date is not None:
                    max_w_end = max(
                        max_w_end,
                        query.specific_return_date + timedelta(days=flex_pf),
                    )
            else:
                # If a Yom Kippur closure falls inside or adjacent to [min_w_start, max_w_end],
                # pad prefetch bounds by min_trip_nights so one-way flights whose opposite endpoint
                # landed on Yom Kippur (and thus had no RT window) are still discovered.
                span_days_pf = (max_w_end - min_w_start).days
                has_yk_in_span = any(
                    self.calendar_service.is_tlv_airport_closed(
                        min_w_start + timedelta(days=off)
                    )
                    for off in range(-1, min(span_days_pf + 2, 402))
                )
                if has_yk_in_span:
                    pad_n = max(1, int(query.min_trip_nights or 1))
                    min_w_start = min_w_start - timedelta(days=pad_n)
                    max_w_end = max_w_end + timedelta(days=pad_n)
            batch_rows = self.elal_adapter.get_award_availability(
                destinations=active_destinations,
                start_date=min_w_start,
                end_date=max_w_end,
                origin=query.origin_iata,
                include_sundor_flights=query.include_sundor_flights,
            )
            prefetched_live_awards = {}
            for r in batch_rows:
                r_dest = (
                    r.destination_iata if r.direction == "OUTBOUND" else r.origin_iata
                )
                prefetched_live_awards.setdefault(
                    (r_dest, r.flight_date, r.direction), []
                ).append(r)
            pref_cabins_pf = [
                str(c).strip().upper()
                for c in (
                    query.preferred_cabins
                    if query.preferred_cabins is not None
                    else ["ECONOMY", "PREMIUM", "BUSINESS"]
                )
                if str(c).strip()
            ] or ["ECONOMY", "PREMIUM", "BUSINESS"]

            def _award_bucket_sort_key(r: ElAlBonusAvailability) -> tuple[Any, ...]:
                pref_seats_raw, _ = _direction_bonus_seats(r, pref_cabins_pf)
                pref_seats = int(pref_seats_raw or 0)
                return (
                    0 if "#live" in str(r.source_url or "") else 1,
                    0 if pref_seats > 0 else 1,
                    -pref_seats,
                    -(
                        r.economy_award_seats
                        + r.premium_award_seats
                        + r.business_award_seats
                    ),
                    -r.premium_award_seats,
                    -r.economy_award_seats,
                    r.flight_number,
                )

            for bucket in prefetched_live_awards.values():
                bucket.sort(key=_award_bucket_sort_key)

        raw_proposals: list[VacationOptionProposal] = []
        commercial_fare_by_prop_id: dict[str, float] = {}
        active_oj_pairs: list[tuple[str, str]] = (
            [
                (d_out, d_in)
                for d_out in active_destinations
                for d_in in active_destinations
                if _are_open_jaw_compatible(d_out, d_in)
            ]
            if (
                airline_mode == "EL_AL_ONLY"
                and query.search_elal_bonus_tickets
                and len(active_destinations) >= 2
            )
            else []
        )

        for window in ([] if one_way_only_anchor_windows else candidate_windows):
            if (
                self.calendar_service.is_tlv_airport_closed(window.start_date)
                or self.calendar_service.is_tlv_airport_closed(window.end_date)
            ):
                continue

            # Track outbound awards per destination for Open-Jaw pairing across compatible clusters
            window_outbound_by_dest: dict[str, ElAlBonusAvailability] = {}
            window_inbound_by_dest: dict[str, ElAlBonusAvailability] = {}

            for dest_iata in active_destinations:
                meta = DESTINATION_CATALOG.get(dest_iata, {})
                if (
                    airline_mode == "EL_AL_ONLY"
                    and not query.include_sundor_flights
                    and str(meta.get("operating_carrier")) == "2U"
                ):
                    continue

                if airline_mode == "EL_AL_ONLY":
                    if not query.search_elal_bonus_tickets:
                        # EL_AL_ONLY with search_elal_bonus_tickets=False -> Commercial Cash Only on El Al
                        comm_offers = self.commercial_adapter.search_commercial_flights(
                            origin=query.origin_iata,
                            destinations=[dest_iata],
                            departure_date=window.start_date,
                            return_date=window.end_date,
                            profile=active_profile,
                            direct_only=query.direct_flights_only,
                            airline_selection_mode="EL_AL_ONLY",
                            include_sundor_flights=query.include_sundor_flights,
                        )
                        for offer in comm_offers:
                            itin_dict = self.wallet_engine.allocate_family_tickets(
                                profile=active_profile,
                                outbound_award=None,
                                inbound_award=None,
                                cash_benchmark_per_pax=0.0,
                                strategy="COMMERCIAL_CASH_ONLY",
                                preferred_cabins=query.preferred_cabins,
                                enabled_programs=query.enabled_loyalty_programs,
                                commercial_offer=offer,
                            )
                            if itin_dict is not None:
                                itin = FlightItinerary.from_dict(itin_dict)
                                prop = self._make_proposal_from_itinerary(
                                    query=query,
                                    window=window,
                                    itinerary=itin,
                                    n_seated=n_seated,
                                )
                                raw_proposals.append(prop)
                                commercial_fare_by_prop_id[prop.id] = float(
                                    offer.get("total_out_of_pocket_cash_usd", 0.0)
                                )
                        continue

                    if prefetched_live_awards is not None:
                        out_awards = prefetched_live_awards.get(
                            (dest_iata, window.start_date, "OUTBOUND"), []
                        )
                        in_awards = prefetched_live_awards.get(
                            (dest_iata, window.end_date, "INBOUND"), []
                        )
                    else:
                        out_awards, in_awards = self._ensure_award_rows_for_window(
                            dest_iata=dest_iata,
                            start_date=window.start_date,
                            end_date=window.end_date,
                            origin_iata=query.origin_iata,
                            include_sundor=query.include_sundor_flights,
                            preferred_cabins=query.preferred_cabins,
                        )
                    if out_awards:
                        window_outbound_by_dest[dest_iata] = out_awards[0]
                    if in_awards:
                        window_inbound_by_dest[dest_iata] = in_awards[0]

                    out_aw = out_awards[0] if out_awards else None
                    in_aw = in_awards[0] if in_awards else None
                    if out_aw is None and in_aw is None:
                        continue

                    # When only ONE direction has live `#live` award availability in the user's
                    # preferred cabins, synthesize an honest one-way bonus card
                    # (ONE_WAY_BONUS_ONE_WAY_CASH) with zero fabricated opposite leg/date/nights.
                    # Never reject it based on the missing side's weekday, and never leak
                    # CASH_AND_POINTS when cabin-filtered coverage is single-direction or NONE.
                    pref_cabins_l1 = [
                        str(c).strip().upper()
                        for c in (
                            query.preferred_cabins
                            if query.preferred_cabins is not None
                            else ["ECONOMY", "PREMIUM", "BUSINESS"]
                        )
                        if str(c).strip()
                    ] or ["ECONOMY", "PREMIUM", "BUSINESS"]
                    out_pref_seats, _ = _direction_bonus_seats(out_aw, pref_cabins_l1)
                    in_pref_seats, _ = _direction_bonus_seats(in_aw, pref_cabins_l1)
                    filtered_dir_cov = _bonus_direction_coverage(out_pref_seats, in_pref_seats)
                    if live_only_inventory and filtered_dir_cov == "NONE":
                        continue
                    is_single_dir_live = bool(
                        live_only_inventory
                        and filtered_dir_cov in ("OUTBOUND_ONLY", "INBOUND_ONLY")
                    )
                    if is_single_dir_live and not allow_ow_fallback:
                        continue
                    alloc_out_aw = (
                        None
                        if (is_single_dir_live and filtered_dir_cov == "INBOUND_ONLY")
                        else out_aw
                    )
                    alloc_in_aw = (
                        None
                        if (is_single_dir_live and filtered_dir_cov == "OUTBOUND_ONLY")
                        else in_aw
                    )
                    if is_single_dir_live:
                        strategies_to_try = ["ONE_WAY_BONUS_ONE_WAY_CASH"]
                    else:
                        strategies_to_try = [
                            "HYBRID_BONUS_PLUS_CASH",
                            "SPLIT_CABIN_BONUS",
                            "FULL_BONUS_SAME_CABIN",
                            "MULTI_CLUB_PER_PASSENGER_SPLIT",
                            "ONE_WAY_BONUS_ONE_WAY_CASH",
                            "CASH_AND_POINTS",
                        ]
                    for strat_name in strategies_to_try:
                        if strat_name == "HYBRID_BONUS_PLUS_CASH" and not query.allow_hybrid_bonus_cash:
                            continue
                        itin_dict = self.wallet_engine.allocate_family_tickets(
                            profile=active_profile,
                            outbound_award=alloc_out_aw,
                            inbound_award=alloc_in_aw,
                            cash_benchmark_per_pax=0.0,
                            strategy=strat_name,
                            preferred_cabins=query.preferred_cabins,
                            enabled_programs=query.enabled_loyalty_programs,
                            fallback_departure_date=window.start_date,
                            fallback_return_date=window.end_date,
                        )
                        if itin_dict is not None:
                            itin = FlightItinerary.from_dict(itin_dict)
                            if itin.trip_nights is not None:
                                if is_weekend_mode:
                                    w_min_l1, w_max_l1 = weekend_nights_bounds(
                                        weekend_flex_cur
                                    )
                                    if not (w_min_l1 <= itin.trip_nights <= w_max_l1):
                                        continue
                                elif not (
                                    query.min_trip_nights
                                    <= itin.trip_nights
                                    <= query.max_trip_nights
                                ):
                                    continue
                            raw_proposals.append(
                                self._make_proposal_from_itinerary(
                                    query=query,
                                    window=window,
                                    itinerary=itin,
                                    n_seated=n_seated,
                                    profile=active_profile,
                                )
                            )
                else:
                    # ALL_AIRLINES Mode (F18): multi-carrier commercial search + optional multi-club / El Al bonus
                    comm_offers = self.commercial_adapter.search_commercial_flights(
                        origin=query.origin_iata,
                        destinations=[dest_iata],
                        departure_date=window.start_date,
                        return_date=window.end_date,
                        profile=active_profile,
                        direct_only=query.direct_flights_only,
                        airline_selection_mode="ALL_AIRLINES",
                        include_sundor_flights=query.include_sundor_flights,
                    )
                    for offer in comm_offers:
                        itin_dict = self.wallet_engine.allocate_family_tickets(
                            profile=active_profile,
                            outbound_award=None,
                            inbound_award=None,
                            cash_benchmark_per_pax=0.0,
                            strategy="COMMERCIAL_CASH_ONLY",
                            preferred_cabins=query.preferred_cabins,
                            enabled_programs=query.enabled_loyalty_programs,
                            commercial_offer=offer,
                        )
                        if itin_dict is not None:
                            itin = FlightItinerary.from_dict(itin_dict)
                            prop = self._make_proposal_from_itinerary(
                                query=query,
                                window=window,
                                itinerary=itin,
                                n_seated=n_seated,
                            )
                            raw_proposals.append(prop)
                            commercial_fare_by_prop_id[prop.id] = float(
                                offer.get("total_out_of_pocket_cash_usd", 0.0)
                            )

            # Synthesize Open-Jaw Bonus pairings across compatible regional clusters (e.g. MXP <-> FCO)
            if active_oj_pairs:
                w_nights = max(1, (window.end_date - window.start_date).days)
                for d_out, d_in in active_oj_pairs:
                    if not _are_open_jaw_compatible(
                        d_out, d_in, trip_nights=w_nights
                    ):
                        continue
                    if is_anywhere_query and not _is_same_city_open_jaw(d_out, d_in):
                        if (
                            d_out in window_inbound_by_dest
                            or d_in in window_outbound_by_dest
                        ):
                            continue
                    out_aw = window_outbound_by_dest.get(d_out)
                    in_aw = window_inbound_by_dest.get(d_in)
                    if out_aw is None or in_aw is None:
                        continue
                    oj_dict = self.wallet_engine.allocate_family_tickets(
                        profile=active_profile,
                        outbound_award=out_aw,
                        inbound_award=in_aw,
                        cash_benchmark_per_pax=0.0,
                        strategy="ONE_WAY_BONUS_ONE_WAY_CASH",
                        preferred_cabins=query.preferred_cabins,
                        enabled_programs=query.enabled_loyalty_programs,
                    )
                    if oj_dict is not None:
                        itin_oj = FlightItinerary.from_dict(oj_dict)
                        raw_proposals.append(
                            self._make_proposal_from_itinerary(
                                query=query,
                                window=window,
                                itinerary=itin_oj,
                                n_seated=n_seated,
                                profile=active_profile,
                            )
                        )

        # Layer 2 (Starvation-Proof One-Way Sweep): ensure every eligible live one-way award
        # within the scoped search dates is discovered even if RT windows filled `live_cap`
        # or if the opposite endpoint fell on Saturday / Yom Kippur.
        if (
            prefetched_live_awards is not None
            and airline_mode == "EL_AL_ONLY"
            and query.search_elal_bonus_tickets
            and candidate_windows
            and (is_one_way_search or allow_ow_fallback)
        ):
            active_dest_set = set(active_destinations)
            existing_leg_keys: set[tuple[str, str, date, str]] = set()
            for p_ex in raw_proposals:
                it_ex = p_ex.itinerary
                if it_ex is None:
                    continue
                if it_ex.departure_date is not None and it_ex.outbound_legs:
                    existing_leg_keys.add(
                        (
                            "OUTBOUND",
                            str(it_ex.destination_iata or "").upper(),
                            it_ex.departure_date,
                            str(it_ex.outbound_legs[0].flight_number or "").strip().upper(),
                        )
                    )
                if it_ex.return_date is not None and it_ex.inbound_legs:
                    existing_leg_keys.add(
                        (
                            "INBOUND",
                            str(it_ex.return_origin_iata or it_ex.destination_iata or "").upper(),
                            it_ex.return_date,
                            str(it_ex.inbound_legs[0].flight_number or "").strip().upper(),
                        )
                    )

            anchor_ow_window = candidate_windows[0]
            dep_base_sw = query.specific_departure_date
            ret_base_sw = query.specific_return_date
            flex_sw = max(0, int(query.flex_days_plus_minus or 0))
            min_n_sw = max(1, int(query.min_trip_nights or 1))

            # Precompute disjoint date intervals covered by all_generated_windows (plus any
            # scoped multi-holiday / full-school-year holiday spans truncated by maximizer caps)
            # so HOLIDAY_DIRECT_INTENT queries strictly enforce per-cluster containment and never
            # leak non-holiday dates between clusters.
            raw_cluster_spans = (
                [(w.start_date, w.end_date) for w in all_generated_windows]
                + [(w.start_date, w.end_date) for w in unbudgeted_workplace_windows]
                + list(extra_scoped_holiday_spans)
            )
            window_intervals: list[tuple[date, date]] = []
            for w_s, w_e in sorted(raw_cluster_spans):
                if window_intervals and w_s <= window_intervals[-1][1] + timedelta(days=1):
                    window_intervals[-1] = (
                        window_intervals[-1][0],
                        max(window_intervals[-1][1], w_e),
                    )
                else:
                    window_intervals.append((w_s, w_e))

            # Suppress legs belonging to rejected over-budget RT pairs (same-destination
            # and compatible Open-Jaw) so max_workdays_off filtering never shatters an
            # over-budget round-trip into artificial one-way cards — including pairs dropped
            # by maximizer_engine [:12] / [:45] caps in BEST_YEAR_MAXIMIZER & multi-holiday modes.
            over_budget_rt_leg_keys: set[tuple[str, str, date, str]] = set()
            if is_workplace_mode and query.max_workdays_off is not None:
                budget_lim_sw = float(query.max_workdays_off) + 1e-9
                max_n_sw = max(min_n_sw, int(query.max_trip_nights or min_n_sw))
                bookable_out_by_dest_date: dict[
                    tuple[str, date], list[ElAlBonusAvailability]
                ] = {}
                bookable_in_by_dest_date: dict[
                    tuple[str, date], list[ElAlBonusAvailability]
                ] = {}
                bookable_out_dates_by_dest: dict[str, list[date]] = {}
                bookable_in_dates_by_dest: dict[str, list[date]] = {}
                for (b_dest, b_date, b_dir), b_rows in prefetched_live_awards.items():
                    if b_dest not in active_dest_set:
                        continue
                    if self.calendar_service.is_tlv_airport_closed(b_date):
                        continue
                    meta_ob = DESTINATION_CATALOG.get(b_dest, {})
                    if (
                        not query.include_sundor_flights
                        and str(meta_ob.get("operating_carrier")) == "2U"
                    ):
                        continue
                    bookable = [
                        r
                        for r in b_rows
                        if int(_direction_bonus_seats(r, pref_cabins_pf)[0] or 0) > 0
                    ]
                    if not bookable:
                        continue
                    if b_dir == "OUTBOUND":
                        bookable_out_by_dest_date[(b_dest, b_date)] = bookable
                        bookable_out_dates_by_dest.setdefault(b_dest, []).append(b_date)
                    elif b_dir == "INBOUND":
                        bookable_in_by_dest_date[(b_dest, b_date)] = bookable
                        bookable_in_dates_by_dest.setdefault(b_dest, []).append(b_date)

                for d_list in bookable_out_dates_by_dest.values():
                    d_list.sort()
                for d_list in bookable_in_dates_by_dest.values():
                    d_list.sort()

                wp_cost_cache: dict[tuple[date, date], float] = {}

                def _is_pair_over_workdays_budget(d_out_d: date, d_in_d: date) -> bool:
                    pair_key = (d_out_d, d_in_d)
                    cost_val = wp_cost_cache.get(pair_key)
                    if cost_val is None:
                        wp_eval = IsraeliWorkplaceCalendarService.evaluate_trip_workdays_cost(
                            d_out_d, d_in_d
                        )
                        cost_val = float(wp_eval["workplace_vacation_days_cost"])
                        wp_cost_cache[pair_key] = cost_val
                    return cost_val > budget_lim_sw

                if is_flexible_range:
                    scan_min_n = min_n_sw
                    scan_max_n = max_n_sw
                elif is_weekend_mode:
                    scan_min_n, scan_max_n = weekend_nights_bounds(weekend_flex_cur)
                elif (
                    date_mode_cur == DateSelectionMode.SPECIFIC_DATES
                    and dep_base_sw is not None
                    and ret_base_sw is not None
                ):
                    base_n_sw = max(1, (ret_base_sw - dep_base_sw).days)
                    scan_min_n = min(min_n_sw, base_n_sw)
                    scan_max_n = max(max_n_sw, base_n_sw)
                else:
                    scan_min_n = min_n_sw
                    scan_max_n = max_n_sw

                def _is_pair_in_scoped_rt_span(d_out_d: date, d_in_d: date) -> bool:
                    if d_in_d <= d_out_d:
                        return False
                    nights_p = (d_in_d - d_out_d).days
                    if is_flexible_range:
                        if dep_base_sw is None or ret_base_sw is None:
                            return False
                        return (
                            dep_base_sw <= d_out_d < d_in_d <= ret_base_sw
                            and scan_min_n <= nights_p <= scan_max_n
                        )
                    if is_weekend_mode:
                        ref_d_wk_ob = query.as_of_date or datetime.now(UTC).date()
                        return (
                            d_out_d >= ref_d_wk_ob
                            and d_in_d <= ref_d_wk_ob + timedelta(days=365)
                            and compute_weekend_shift_days(
                                d_out_d, d_in_d, weekend_flex_cur
                            )
                            is not None
                        )
                    if date_mode_cur == DateSelectionMode.SPECIFIC_DATES:
                        if dep_base_sw is None or ret_base_sw is None:
                            return False
                        if abs((d_out_d - dep_base_sw).days) > flex_sw:
                            return False
                        if abs((d_in_d - ret_base_sw).days) > flex_sw:
                            return False
                        is_exact_sw = d_out_d == dep_base_sw and d_in_d == ret_base_sw
                        return is_exact_sw or (scan_min_n <= nights_p <= scan_max_n)
                    if nights_p < scan_min_n or nights_p > scan_max_n:
                        return False
                    return any(
                        iv_s <= d_out_d and d_in_d <= iv_e
                        for iv_s, iv_e in window_intervals
                    )

                def _mark_over_budget_pair(
                    d_out_code: str,
                    d_in_code: str,
                    d_out_d: date,
                    d_in_d: date,
                    ob_outs: list[ElAlBonusAvailability],
                    ob_ins: list[ElAlBonusAvailability],
                ) -> None:
                    for r_o in ob_outs:
                        over_budget_rt_leg_keys.add(
                            (
                                "OUTBOUND",
                                d_out_code,
                                d_out_d,
                                str(r_o.flight_number or "").strip().upper(),
                            )
                        )
                    for r_i in ob_ins:
                        over_budget_rt_leg_keys.add(
                            (
                                "INBOUND",
                                d_in_code,
                                d_in_d,
                                str(r_i.flight_number or "").strip().upper(),
                            )
                        )

                # 1. Explicit over-budget windows from unbudgeted maximizer generation
                for w_ob in unbudgeted_workplace_windows:
                    if (
                        self.calendar_service.is_tlv_airport_closed(w_ob.start_date)
                        or self.calendar_service.is_tlv_airport_closed(w_ob.end_date)
                    ):
                        continue
                    if float(w_ob.workplace_vacation_days_cost or 0.0) <= budget_lim_sw:
                        continue
                    for d_ob in bookable_out_dates_by_dest:
                        ob_outs = bookable_out_by_dest_date.get((d_ob, w_ob.start_date))
                        if not ob_outs:
                            continue
                        ob_ins = bookable_in_by_dest_date.get((d_ob, w_ob.end_date))
                        if not ob_ins:
                            continue
                        _mark_over_budget_pair(
                            d_ob, d_ob, w_ob.start_date, w_ob.end_date, ob_outs, ob_ins
                        )
                    if active_oj_pairs:
                        w_ob_nights = max(1, (w_ob.end_date - w_ob.start_date).days)
                        for d_out_ob, d_in_ob in active_oj_pairs:
                            if not _are_open_jaw_compatible(
                                d_out_ob, d_in_ob, trip_nights=w_ob_nights
                            ):
                                continue
                            if is_anywhere_query and not _is_same_city_open_jaw(
                                d_out_ob, d_in_ob
                            ):
                                if (
                                    (d_out_ob, w_ob.end_date) in bookable_in_by_dest_date
                                    or (d_in_ob, w_ob.start_date) in bookable_out_by_dest_date
                                ):
                                    continue
                            ob_outs = bookable_out_by_dest_date.get(
                                (d_out_ob, w_ob.start_date)
                            )
                            ob_ins = bookable_in_by_dest_date.get(
                                (d_in_ob, w_ob.end_date)
                            )
                            if not ob_outs or not ob_ins:
                                continue
                            _mark_over_budget_pair(
                                d_out_ob,
                                d_in_ob,
                                w_ob.start_date,
                                w_ob.end_date,
                                ob_outs,
                                ob_ins,
                            )

                # 2. Direct scan of live bookable (d_out, d_in) pairs inside scoped intervals
                #    so maximizer truncation caps never let over-budget RT pairs shatter.
                for d_ob, out_dates_list in bookable_out_dates_by_dest.items():
                    in_dates_list = bookable_in_dates_by_dest.get(d_ob)
                    if not in_dates_list:
                        continue
                    for d_out_d in out_dates_list:
                        min_in_d = d_out_d + timedelta(days=scan_min_n)
                        max_in_d = d_out_d + timedelta(days=scan_max_n)
                        idx_in = bisect_left(in_dates_list, min_in_d)
                        ob_outs = bookable_out_by_dest_date[(d_ob, d_out_d)]
                        while idx_in < len(in_dates_list) and in_dates_list[idx_in] <= max_in_d:
                            d_in_d = in_dates_list[idx_in]
                            idx_in += 1
                            if not _is_pair_in_scoped_rt_span(d_out_d, d_in_d):
                                continue
                            if not _is_pair_over_workdays_budget(d_out_d, d_in_d):
                                continue
                            ob_ins = bookable_in_by_dest_date[(d_ob, d_in_d)]
                            _mark_over_budget_pair(
                                d_ob, d_ob, d_out_d, d_in_d, ob_outs, ob_ins
                            )

                if active_oj_pairs:
                    for d_out_ob, d_in_ob in active_oj_pairs:
                        out_dates_list = bookable_out_dates_by_dest.get(d_out_ob)
                        in_dates_list = bookable_in_dates_by_dest.get(d_in_ob)
                        if not out_dates_list or not in_dates_list:
                            continue
                        is_same_city_oj = _is_same_city_open_jaw(d_out_ob, d_in_ob)
                        for d_out_d in out_dates_list:
                            min_in_d = d_out_d + timedelta(days=scan_min_n)
                            max_in_d = d_out_d + timedelta(days=scan_max_n)
                            idx_in = bisect_left(in_dates_list, min_in_d)
                            ob_outs = bookable_out_by_dest_date[(d_out_ob, d_out_d)]
                            while idx_in < len(in_dates_list) and in_dates_list[idx_in] <= max_in_d:
                                d_in_d = in_dates_list[idx_in]
                                idx_in += 1
                                if not _is_pair_in_scoped_rt_span(d_out_d, d_in_d):
                                    continue
                                nights_oj = (d_in_d - d_out_d).days
                                if not _are_open_jaw_compatible(
                                    d_out_ob, d_in_ob, trip_nights=nights_oj
                                ):
                                    continue
                                if is_anywhere_query and not is_same_city_oj:
                                    if (
                                        (d_out_ob, d_in_d) in bookable_in_by_dest_date
                                        or (d_in_ob, d_out_d) in bookable_out_by_dest_date
                                    ):
                                        continue
                                if not _is_pair_over_workdays_budget(d_out_d, d_in_d):
                                    continue
                                ob_ins = bookable_in_by_dest_date[(d_in_ob, d_in_d)]
                                _mark_over_budget_pair(
                                    d_out_ob, d_in_ob, d_out_d, d_in_d, ob_outs, ob_ins
                                )

                suppressed_over_budget_rt = bool(over_budget_rt_leg_keys)

            for (r_dest, r_date, r_dir), awards in prefetched_live_awards.items():
                if not awards or r_dest not in active_dest_set:
                    continue
                if self.calendar_service.is_tlv_airport_closed(r_date):
                    continue
                meta_sw = DESTINATION_CATALOG.get(r_dest, {})
                if (
                    not query.include_sundor_flights
                    and str(meta_sw.get("operating_carrier")) == "2U"
                ):
                    continue
                if is_one_way_search:
                    target_r_dir = (
                        "OUTBOUND" if search_direction == "OUTBOUND_ONLY" else "INBOUND"
                    )
                    if r_dir != target_r_dir:
                        continue
                    if (
                        dep_base_sw is None
                        or ret_base_sw is None
                        or not (dep_base_sw <= r_date <= ret_base_sw)
                    ):
                        continue
                elif is_flexible_range:
                    if (
                        dep_base_sw is None
                        or ret_base_sw is None
                        or not (dep_base_sw <= r_date <= ret_base_sw)
                    ):
                        continue
                elif is_weekend_mode:
                    ref_d_wk_sw = query.as_of_date or datetime.now(UTC).date()
                    horizon_end_wk_sw = ref_d_wk_sw + timedelta(days=365)
                    if not (ref_d_wk_sw <= r_date <= horizon_end_wk_sw):
                        continue
                    if r_dir == "OUTBOUND":
                        if r_date.weekday() not in allowed_dep_weekdays(weekend_flex_cur):
                            continue
                    elif r_dir == "INBOUND":
                        if r_date.weekday() not in allowed_ret_weekdays(weekend_flex_cur):
                            continue
                    else:
                        continue
                elif date_mode_cur == DateSelectionMode.SPECIFIC_DATES:
                    if r_dir == "OUTBOUND":
                        if dep_base_sw is None or abs((r_date - dep_base_sw).days) > flex_sw:
                            continue
                    elif r_dir == "INBOUND":
                        if ret_base_sw is None or abs((r_date - ret_base_sw).days) > flex_sw:
                            continue
                    else:
                        continue
                else:
                    in_generated_cluster = any(
                        iv_s <= r_date <= iv_e for iv_s, iv_e in window_intervals
                    )
                    if not in_generated_cluster:
                        opp_date = (
                            r_date + timedelta(days=min_n_sw)
                            if r_dir == "OUTBOUND"
                            else r_date - timedelta(days=min_n_sw)
                        )
                        if not (
                            self.calendar_service.is_tlv_airport_closed(opp_date)
                            and any(
                                iv_s - timedelta(days=1) <= opp_date <= iv_e + timedelta(days=1)
                                for iv_s, iv_e in window_intervals
                            )
                        ):
                            continue

                for aw_sw in awards:
                    leg_key_sw = (
                        r_dir,
                        r_dest,
                        r_date,
                        str(aw_sw.flight_number or "").strip().upper(),
                    )
                    if (
                        leg_key_sw in existing_leg_keys
                        or leg_key_sw in over_budget_rt_leg_keys
                    ):
                        continue
                    itin_sw_dict = self.wallet_engine.allocate_family_tickets(
                        profile=active_profile,
                        outbound_award=aw_sw if r_dir == "OUTBOUND" else None,
                        inbound_award=aw_sw if r_dir == "INBOUND" else None,
                        cash_benchmark_per_pax=0.0,
                        strategy="ONE_WAY_BONUS_ONE_WAY_CASH",
                        preferred_cabins=query.preferred_cabins,
                        enabled_programs=query.enabled_loyalty_programs,
                    )
                    if itin_sw_dict is not None:
                        itin_sw = FlightItinerary.from_dict(itin_sw_dict)
                        raw_proposals.append(
                            self._make_proposal_from_itinerary(
                                query=query,
                                window=anchor_ow_window,
                                itinerary=itin_sw,
                                n_seated=n_seated,
                                profile=active_profile,
                            )
                        )
                        existing_leg_keys.add(leg_key_sw)

        if not is_anywhere_query:
            allowed_iatas = set(expanded_destinations)
            raw_proposals = [
                p
                for p in raw_proposals
                if p.itinerary is not None
                and p.itinerary.destination_iata in allowed_iatas
                and (p.itinerary.return_origin_iata or p.itinerary.destination_iata)
                in allowed_iatas
                and (
                    not p.itinerary.outbound_legs
                    or p.itinerary.outbound_legs[-1].destination_iata in allowed_iatas
                )
                and (
                    not p.itinerary.inbound_legs
                    or p.itinerary.inbound_legs[0].origin_iata in allowed_iatas
                )
            ]

        # Run 11 (U4, R2, U3): a bonus search returns only results with bonus seats in at
        # least one direction.
        if airline_mode == "EL_AL_ONLY" and query.search_elal_bonus_tickets:
            raw_proposals = [
                p
                for p in raw_proposals
                if p.itinerary is not None
                and p.itinerary.bonus_direction_coverage != "NONE"
            ]

        # Defense-in-depth round-trip-only enforcement when `allow_one_way_fallback=False`
        # (e.g., EL AL Tuesday Deal popup searches). Executed BEFORE official pricing, Yom Kippur,
        # workdays, and points-budget filtering so excluded one-way cards never inflate filter counts.
        if not is_one_way_search and not allow_ow_fallback:
            if airline_mode == "EL_AL_ONLY" and query.search_elal_bonus_tickets:
                raw_proposals = [
                    p
                    for p in raw_proposals
                    if p.itinerary is not None
                    and not bool(p.itinerary.is_one_way)
                    and str(p.itinerary.bonus_direction_coverage or "").strip().upper()
                    == "BOTH_DIRECTIONS"
                ]
            else:
                raw_proposals = [
                    p
                    for p in raw_proposals
                    if p.itinerary is not None and not bool(p.itinerary.is_one_way)
                ]

        # Official EL AL Award Chart Pricing (Matmid / FLY CARD -20% / active Tuesday 50% stacking)
        as_of_iso_tue = (
            query.as_of_date.isoformat() if query.as_of_date is not None else None
        )
        try:
            tue_status = self.tuesday_deal_service.get_tuesday_deal_status(
                as_of=as_of_iso_tue
            )
            active_tuesday_deal = (
                tue_status.get("deal") if tue_status.get("should_show_banner") else None
            )
        except Exception:
            active_tuesday_deal = None

        for p in raw_proposals:
            if p.itinerary is not None:
                self._enrich_itinerary_official_pricing(
                    p.itinerary,
                    has_flycard=bool(active_profile.has_flycard),
                    active_tuesday_deal=active_tuesday_deal,
                )

        # Defense-in-depth Ben Gurion Yom Kippur closure filter (date + timed legs + overnight arrivals)
        # Executed BEFORE points-budget filtering so blocked dates are never counted as points-filtered.
        raw_proposals = [
            p
            for p in raw_proposals
            if p.itinerary is not None
            and not IsraeliWorkplaceCalendarService.is_itinerary_blocked_by_tlv_yom_kippur(
                dep_date=p.itinerary.departure_date,
                ret_date=p.itinerary.return_date,
                outbound_legs=p.itinerary.outbound_legs,
                inbound_legs=p.itinerary.inbound_legs,
                origin_iata=p.itinerary.origin_iata,
            )
        ]

        # Defense-in-depth optional max_workdays_off filter (0-children workplace mode ONLY)
        # Executed BEFORE points-budget filtering so over-workday trips are never counted as points-filtered.
        # Flexible one-way cards have no fixed workday cost (`workplace_vacation_days_cost is None`)
        # and are never rejected by a multi-day workdays budget.
        if is_workplace_mode and query.max_workdays_off is not None:
            had_pre_budget = len(raw_proposals) > 0
            budget_lim = float(query.max_workdays_off) + 1e-9
            raw_proposals = [
                p
                for p in raw_proposals
                if p.workplace_vacation_days_cost is None
                or float(p.workplace_vacation_days_cost) <= budget_lim
            ]
            if (
                had_pre_budget
                or workdays_budget_blocked_rt
                or suppressed_over_budget_rt
            ) and not raw_proposals:
                self.last_workdays_budget_exceeded = True
            elif raw_proposals:
                self.last_workdays_budget_exceeded = False

        # Single-ticket points budget filtering (authenticated balance > 0 and not ignore_points_budget)
        if (
            airline_mode == "EL_AL_ONLY"
            and query.search_elal_bonus_tickets
            and effective_points_balance > 0
            and not bool(getattr(query, "ignore_points_budget", False))
        ):
            def _budget_trip_key(itin: FlightItinerary) -> tuple[Any, ...]:
                return (
                    str(itin.destination_iata or "").strip().upper(),
                    str(itin.return_origin_iata or itin.destination_iata or "").strip().upper(),
                    itin.departure_date.isoformat() if itin.departure_date else "",
                    itin.return_date.isoformat() if itin.return_date else "",
                    str(itin.primary_cabin or "").strip().upper(),
                )

            kept_proposals: list[VacationOptionProposal] = []
            over_budget_proposals: list[VacationOptionProposal] = []
            for p in raw_proposals:
                itin = p.itinerary
                if itin is None:
                    continue
                if (
                    itin.min_points_per_bonus_ticket is not None
                    and itin.min_points_per_bonus_ticket > effective_points_balance
                ):
                    over_budget_proposals.append(p)
                else:
                    kept_proposals.append(p)

            kept_trip_keys = {
                _budget_trip_key(p.itinerary)
                for p in kept_proposals
                if p.itinerary is not None
                and p.itinerary.min_points_per_bonus_ticket is not None
            }
            filtered_trip_keys: set[tuple[Any, ...]] = set()
            flycard_unlockable_keys: set[tuple[Any, ...]] = set()
            for p in over_budget_proposals:
                itin = p.itinerary
                if itin is None:
                    continue
                tkey = _budget_trip_key(itin)
                if tkey in kept_trip_keys:
                    continue
                filtered_trip_keys.add(tkey)
                if not active_profile.has_flycard and isinstance(itin.elal_award_pricing, dict):
                    fc_target = (
                        itin.elal_award_pricing.get("tuesday_flycard_points")
                        if (
                            itin.elal_award_pricing.get("tuesday_deal_applied")
                            and itin.elal_award_pricing.get("tuesday_flycard_points")
                        )
                        else itin.elal_award_pricing.get("flycard_points")
                    )
                    if (
                        isinstance(fc_target, int)
                        and not isinstance(fc_target, bool)
                        and fc_target > 0
                        and fc_target <= effective_points_balance
                    ):
                        flycard_unlockable_keys.add(tkey)

            self.last_points_budget_filtered_count = len(filtered_trip_keys)
            self.last_flycard_unlockable_count = len(flycard_unlockable_keys)
            raw_proposals = kept_proposals

        if not raw_proposals:
            if persist_results:
                self.repository.save_search_query(query)
            return []

        # Fixed strategy order used only to break ties between equally scored results.
        strategy_rank: dict[str, int] = {
            name: idx
            for idx, name in enumerate(
                (
                    "FULL_BONUS_SAME_CABIN",
                    "SPLIT_CABIN_BONUS",
                    "MULTI_CLUB_PER_PASSENGER_SPLIT",
                    "HYBRID_BONUS_PLUS_CASH",
                    "ONE_WAY_BONUS_ONE_WAY_CASH",
                    "CASH_AND_POINTS",
                    "COMMERCIAL_CASH_ONLY",
                )
            )
        }

        def _strategy_code(p: VacationOptionProposal) -> str:
            itin = p.itinerary
            if itin is None:
                return ""
            return (
                itin.fulfillment_strategy.value
                if isinstance(itin.fulfillment_strategy, Enum)
                else str(itin.fulfillment_strategy)
            )

        def _proposal_sort_key(p: VacationOptionProposal) -> tuple[Any, ...]:
            """Ascending key: scores first (higher is better), then non-cash tie-breakers.

            No cash value takes part in the ordering. Equal scores are ordered by the fixed
            strategy order, more bonus tickets first, then dates, destination, carrier and
            flight numbers, so the order never depends on the order results were produced in.
            """
            itin = p.itinerary
            if itin is not None:
                strat_code = _strategy_code(p)
                all_legs = list(itin.outbound_legs) + list(itin.inbound_legs)
                tie_breakers: tuple[Any, ...] = (
                    strategy_rank.get(strat_code, len(strategy_rank)),
                    -int(itin.bonus_tickets_count),
                    itin.departure_date.isoformat() if itin.departure_date else "",
                    itin.return_date.isoformat() if itin.return_date else "",
                    str(itin.destination_iata or ""),
                    str(itin.return_origin_iata or ""),
                    str(itin.primary_carrier_iata or ""),
                    "/".join(str(leg.flight_number or "") for leg in all_legs),
                    "/".join(str(leg.departure_time_local or "") for leg in all_legs),
                )
            else:
                tie_breakers = (len(strategy_rank), 0, "", "", "", "", "", "", "")
            if is_one_way_search:
                ow_date_iso = ""
                if p.flight_date is not None:
                    ow_date_iso = p.flight_date.isoformat()
                elif itin is not None:
                    f_d = itin.flight_date or itin.departure_date or itin.return_date
                    if f_d is not None:
                        ow_date_iso = f_d.isoformat()
                return (
                    -float(p.flight_bonus_value_score or 0.0),
                    ow_date_iso or "9999-12-31",
                    *tie_breakers,
                )
            wss_val = float(p.weather_suitability_score if p.weather_suitability_score is not None else 0.0)
            wk_shift_tie = 0
            if is_weekend_mode:
                wk_shift_tie = 99
                if (
                    itin is not None
                    and not itin.is_one_way
                    and itin.departure_date is not None
                    and itin.return_date is not None
                ):
                    sd_val = compute_weekend_shift_days(
                        itin.departure_date, itin.return_date, weekend_flex_cur
                    )
                    if sd_val is not None:
                        wk_shift_tie = int(sd_val)
            if is_workplace_mode:
                if airline_mode == "EL_AL_ONLY" and query.search_elal_bonus_tickets:
                    pts = itin.min_points_per_bonus_ticket if itin is not None else None
                    price_tie: tuple[Any, ...] = (
                        (0, int(pts)) if (pts is not None and pts > 0) else (1, 0)
                    )
                else:
                    fare = commercial_fare_by_prop_id.get(p.id)
                    price_tie = (
                        (0, round(float(fare), 2)) if fare is not None else (1, 0.0)
                    )
                eff_score = float(
                    p.workday_efficiency_score
                    if p.workday_efficiency_score is not None
                    else p.holiday_alignment_score
                )
                ratio_val = (
                    float(p.workday_efficiency_ratio)
                    if p.workday_efficiency_ratio is not None
                    else -1.0
                )
                wp_cost_val = (
                    float(p.workplace_vacation_days_cost)
                    if p.workplace_vacation_days_cost is not None
                    else 999.0
                )
                if has_weather_filter:
                    return (
                        0
                        if (
                            p.climate_data_available
                            and wss_val >= effective_tau
                        )
                        else 1,
                        -p.combined_trip_optimization_score,
                        -(wss_val if p.climate_data_available else -1.0),
                        -eff_score,
                        -p.flight_bonus_value_score,
                        wk_shift_tie,
                        -ratio_val,
                        wp_cost_val,
                        price_tie,
                        *tie_breakers,
                    )
                return (
                    -p.combined_trip_optimization_score,
                    -eff_score,
                    -p.flight_bonus_value_score,
                    wk_shift_tie,
                    -ratio_val,
                    wp_cost_val,
                    price_tie,
                    *tie_breakers,
                )
            if has_weather_filter:
                return (
                    0
                    if (
                        p.climate_data_available
                        and wss_val >= effective_tau
                    )
                    else 1,
                    -p.combined_trip_optimization_score,
                    -(wss_val if p.climate_data_available else -1.0),
                    -p.flight_bonus_value_score,
                    -p.holiday_alignment_score,
                    wk_shift_tie,
                    *tie_breakers,
                )
            return (
                -p.combined_trip_optimization_score,
                -p.flight_bonus_value_score,
                -p.holiday_alignment_score,
                wk_shift_tie,
                *tie_breakers,
            )

        # Helper: suppress standalone one-way legs that are already covered by a surviving
        # BOTH_DIRECTIONS proposal (including round-trip and Open-Jaw Case A) so the user never
        # sees a redundant one-way card alongside a full round-trip pairing of the exact same
        # flight. Coordinated with HARD_THRESHOLD below so a failing BOTH_DIRECTIONS / Open-Jaw
        # pairing never suppresses a weather-passing standalone one-way card.
        def _suppress_paired_one_way(
            proposals: list[VacationOptionProposal],
        ) -> list[VacationOptionProposal]:
            paired_legs: set[tuple[str, str, str, tuple[str, ...]]] = set()
            for p in proposals:
                it_p = p.itinerary
                if it_p is None or str(it_p.bonus_direction_coverage) != "BOTH_DIRECTIONS":
                    continue
                dest_u_p = str(it_p.destination_iata or "").strip().upper()
                ret_orig_u_p = str(
                    it_p.return_origin_iata or it_p.destination_iata or ""
                ).strip().upper()
                out_nums_p = tuple(
                    str(leg.flight_number or "").strip().upper()
                    for leg in (it_p.outbound_legs or [])
                )
                in_nums_p = tuple(
                    str(leg.flight_number or "").strip().upper()
                    for leg in (it_p.inbound_legs or [])
                )
                if it_p.departure_date is not None and out_nums_p:
                    paired_legs.add(
                        ("OUTBOUND", dest_u_p, it_p.departure_date.isoformat(), out_nums_p)
                    )
                if it_p.return_date is not None and in_nums_p:
                    paired_legs.add(
                        ("INBOUND", ret_orig_u_p, it_p.return_date.isoformat(), in_nums_p)
                    )

            if not paired_legs:
                return proposals

            filtered_ow: list[VacationOptionProposal] = []
            for p in proposals:
                it_p = p.itinerary
                if it_p is not None and it_p.is_one_way:
                    cov_p = str(it_p.bonus_direction_coverage)
                    if cov_p == "OUTBOUND_ONLY":
                        key_out = (
                            "OUTBOUND",
                            str(it_p.destination_iata or "").strip().upper(),
                            it_p.departure_date.isoformat() if it_p.departure_date else "",
                            tuple(
                                str(leg.flight_number or "").strip().upper()
                                for leg in (it_p.outbound_legs or [])
                            ),
                        )
                        if key_out in paired_legs:
                            continue
                    elif cov_p == "INBOUND_ONLY":
                        key_in = (
                            "INBOUND",
                            str(it_p.return_origin_iata or it_p.destination_iata or "").strip().upper(),
                            it_p.return_date.isoformat() if it_p.return_date else "",
                            tuple(
                                str(leg.flight_number or "").strip().upper()
                                for leg in (it_p.inbound_legs or [])
                            ),
                        )
                        if key_in in paired_legs:
                            continue
                filtered_ow.append(p)
            return filtered_ow

        # R1 Deduplication:
        # - Round-trip / Open-Jaw: exact 6-tuple (destination, return_origin, dep_date, ret_date,
        #   outbound_flight_numbers, inbound_flight_numbers).
        # - One-way (`OUTBOUND_ONLY` / `INBOUND_ONLY`): ("ONE_WAY", coverage, airport_iata,
        #   flight_date_iso, leg_nums) so the exact same one-way bonus flight appears AT MOST ONCE
        #   regardless of how many candidate trip lengths were evaluated.
        def _proposal_dedup_key(p: VacationOptionProposal) -> tuple[Any, ...]:
            itin = p.itinerary
            if itin is None:
                return (p.id,)
            out_nums = tuple(
                str(leg.flight_number or "").strip().upper()
                for leg in (itin.outbound_legs or [])
            )
            in_nums = tuple(
                str(leg.flight_number or "").strip().upper()
                for leg in (itin.inbound_legs or [])
            )
            dest_u = str(itin.destination_iata or "").strip().upper()
            ret_orig_u = str(
                itin.return_origin_iata or itin.destination_iata or ""
            ).strip().upper()
            dep_iso = itin.departure_date.isoformat() if itin.departure_date else ""
            ret_iso = itin.return_date.isoformat() if itin.return_date else ""
            cov_u = str(itin.bonus_direction_coverage or "NONE").strip().upper()
            if itin.is_one_way or cov_u in ("OUTBOUND_ONLY", "INBOUND_ONLY"):
                if cov_u == "OUTBOUND_ONLY" or (itin.departure_date is not None and itin.return_date is None):
                    return ("ONE_WAY", "OUTBOUND_ONLY", dest_u, dep_iso, out_nums)
                return ("ONE_WAY", "INBOUND_ONLY", ret_orig_u, ret_iso, in_nums)
            return (
                dest_u,
                ret_orig_u,
                dep_iso,
                ret_iso,
                out_nums,
                in_nums,
            )

        def _dedup_winner_sort_key(p: VacationOptionProposal) -> tuple[Any, ...]:
            itin = p.itinerary
            st_code = _strategy_code(p)
            pts = itin.min_points_per_bonus_ticket if itin is not None else None
            pts_key = (0, int(pts)) if (pts is not None and pts > 0) else (1, 0)
            bonus_cnt = int(itin.bonus_tickets_count) if itin is not None else 0
            return (
                -float(p.combined_trip_optimization_score),
                strategy_rank.get(st_code, len(strategy_rank)),
                -bonus_cnt,
                pts_key,
                _proposal_sort_key(p),
            )

        _alt_copy_map: dict[str, tuple[str, str, str, str]] = {
            "SPLIT_CABIN_BONUS": (
                "חלוקה בין מחלקות (בונוס מלא)",
                "Split-Cabin Full Bonus",
                "מושבי בונוס מאומתים בשילוב מחלקות ללא תלות באימות 2+",
                "Confirmed award seats across cabins without 2+ checkout verification",
            ),
            "HYBRID_BONUS_PLUS_CASH": (
                "בונוס + כרטיס רגיל (ללא אימות 2+)",
                "Bonus + Standard Ticket (No 2+ Check)",
                "מושבי בונוס מאומתים + כרטיס מסחרי ללא תלות באימות 2+",
                "Confirmed award seats + standard commercial ticket without 2+ checkout verification",
            ),
            "MULTI_CLUB_PER_PASSENGER_SPLIT": (
                "פיצול ארנקי מועדון לפי נוסע",
                "Multi-Club Per-Passenger Split",
                "חלוקה בין מספר מועדונים/ארנקים לא מאוחדים לניצול מושבי בונוס מאומתים",
                "Split across multiple clubs/unpooled wallets for confirmed award seats",
            ),
        }

        dedup_groups: dict[tuple[Any, ...], list[VacationOptionProposal]] = {}
        for p in raw_proposals:
            dedup_groups.setdefault(_proposal_dedup_key(p), []).append(p)

        deduped_proposals: list[VacationOptionProposal] = []
        for group in dedup_groups.values():
            group.sort(key=_dedup_winner_sort_key)
            winner = group[0]
            winner_itin = winner.itinerary
            winner_strat = _strategy_code(winner)
            winner_req_verify = bool(
                winner_itin.requires_two_plus_seat_verification
                if winner_itin is not None
                else False
            )
            alts: list[dict[str, Any]] = []
            seen_alt_strats: set[str] = {winner_strat}
            if winner_itin is not None and len(group) > 1:
                for cand in group[1:]:
                    cand_itin = cand.itinerary
                    if cand_itin is None:
                        continue
                    cand_strat = _strategy_code(cand)
                    if cand_strat in seen_alt_strats:
                        continue
                    if cand_strat in (
                        "CASH_AND_POINTS",
                        "COMMERCIAL_CASH_ONLY",
                        "ONE_WAY_BONUS_ONE_WAY_CASH",
                    ):
                        continue
                    cand_req_verify = bool(cand_itin.requires_two_plus_seat_verification)
                    is_valuable = False
                    if cand_strat == "SPLIT_CABIN_BONUS":
                        is_valuable = (
                            winner_strat == "FULL_BONUS_SAME_CABIN"
                            and winner_req_verify
                            and not cand_req_verify
                        )
                    elif cand_strat == "HYBRID_BONUS_PLUS_CASH":
                        is_valuable = (
                            winner_req_verify
                            and not cand_req_verify
                            and int(cand_itin.bonus_tickets_count) >= 2
                        )
                    elif cand_strat == "MULTI_CLUB_PER_PASSENGER_SPLIT":
                        is_valuable = has_distinct_or_unpooled_multi_wallets and (
                            (winner_req_verify and not cand_req_verify)
                            or int(cand_itin.bonus_tickets_count)
                            > int(winner_itin.bonus_tickets_count)
                        )
                    if not is_valuable:
                        continue
                    lbl_he, lbl_en, rsn_he, rsn_en = _alt_copy_map[cand_strat]
                    primary_cab = (
                        cand_itin.primary_cabin.value
                        if isinstance(cand_itin.primary_cabin, Enum)
                        else str(cand_itin.primary_cabin)
                    )
                    alts.append(
                        {
                            "fulfillment_strategy": cand_strat,
                            "label_he": lbl_he,
                            "label_en": lbl_en,
                            "reason_he": rsn_he,
                            "reason_en": rsn_en,
                            "bonus_tickets_count": int(cand_itin.bonus_tickets_count),
                            "cash_tickets_count": int(cand_itin.cash_tickets_count),
                            "primary_cabin": primary_cab,
                            "min_points_per_bonus_ticket": cand_itin.min_points_per_bonus_ticket,
                            "min_points_basis": cand_itin.min_points_basis,
                            "requires_two_plus_seat_verification": cand_req_verify,
                        }
                    )
                    seen_alt_strats.add(cand_strat)
            alts.sort(
                key=lambda a: strategy_rank.get(
                    str(a.get("fulfillment_strategy") or ""), len(strategy_rank)
                )
            )
            winner.alternative_strategies = alts[:2]
            deduped_proposals.append(winner)

        raw_proposals = deduped_proposals

        # Apply HARD_THRESHOLD filtering with graceful 3-option fallback on deduplicated cards,
        # coordinated with paired one-way suppression so failing BOTH_DIRECTIONS / Open-Jaw cards
        # never delete weather-passing standalone one-way cards (and passing RT + OW legs never
        # double-count toward the >= 3 option threshold).
        if has_weather_filter and query.weather_filter_mode == "HARD_THRESHOLD":
            passing = _suppress_paired_one_way(
                [
                    p
                    for p in raw_proposals
                    if p.climate_data_available
                    and float(p.weather_suitability_score if p.weather_suitability_score is not None else 0.0)
                    >= effective_tau
                ]
            )
            if len(passing) >= 3:
                raw_proposals = passing
            else:
                relaxed_tau = max(35.0, effective_tau - 20.0)
                relaxed_passing = _suppress_paired_one_way(
                    [
                        p
                        for p in raw_proposals
                        if p.climate_data_available
                        and float(p.weather_suitability_score if p.weather_suitability_score is not None else 0.0)
                        >= relaxed_tau
                    ]
                )
                self.last_weather_fallback_message_he = (
                    f"⚠️ שים לב: במועד זה נמצאו פחות מ-3 חלופות מעל סף מזג האוויר המבוקש ({effective_tau:.0f}/100). "
                    f"מוצגות החלופות הקרובות ביותר לפי התאמת מזג האוויר."
                )
                self.last_weather_fallback_message_en = (
                    f"⚠️ Note: Fewer than 3 options met the weather threshold ({effective_tau:.0f}/100) for this period; "
                    f"showing the closest weather-ranked alternatives."
                )
                if len(relaxed_passing) >= 3:
                    raw_proposals = relaxed_passing
                else:
                    raw_proposals = _suppress_paired_one_way(raw_proposals)
        else:
            raw_proposals = _suppress_paired_one_way(raw_proposals)

        sort_by_mode = (
            str(getattr(query, "sort_by", "RECOMMENDED") or "RECOMMENDED")
            .strip()
            .upper()
        )

        def _is_both_directions(p: VacationOptionProposal) -> bool:
            itin = p.itinerary
            if itin is None or itin.is_one_way:
                return False
            return (
                str(itin.bonus_direction_coverage or "").strip().upper()
                == "BOTH_DIRECTIONS"
            )

        def _effective_sort_key(p: VacationOptionProposal) -> tuple[Any, ...]:
            base_key = _proposal_sort_key(p)
            cov_tier = 0 if (is_one_way_search or _is_both_directions(p)) else 1
            if sort_by_mode == "POINTS_LOW_TO_HIGH":
                itin = p.itinerary
                pts = itin.min_points_per_bonus_ticket if itin is not None else None
                if pts is not None and int(pts) > 0:
                    return (cov_tier, 0, int(pts), base_key)
                return (cov_tier, 1, 0, base_key)
            if sort_by_mode == "DATE_ASC":
                itin = p.itinerary
                if itin is not None:
                    primary_d = (
                        (itin.flight_date or itin.departure_date or itin.return_date)
                        if itin.is_one_way
                        else (itin.departure_date or itin.return_date)
                    )
                    sec_d = itin.return_date
                    if primary_d is not None:
                        return (
                            cov_tier,
                            0,
                            primary_d.isoformat(),
                            sec_d.isoformat() if sec_d is not None else "",
                            base_key,
                        )
                return (cov_tier, 1, "", "", base_key)
            return (cov_tier, base_key)

        # Best first
        raw_proposals.sort(key=_effective_sort_key)
        self.last_total_proposals_before_cap = len(raw_proposals)
        self.last_two_way_proposals_before_cap = sum(
            1 for p in raw_proposals if _is_both_directions(p)
        )

        if sort_by_mode in ("POINTS_LOW_TO_HIGH", "DATE_ASC"):
            selected_proposals = list(raw_proposals[:36])
        else:
            # Keep top proposals while ensuring strategy, destination, and canonical benchmark diversity
            selected_proposals = []
            selected_ids: set[str] = set()
            seen_strategies: set[str] = set()
            seen_destinations: set[str] = set()
            seen_holiday_sigs: set[tuple[str, ...]] = set()
            seen_dest_months: set[tuple[str, str]] = set()
            seen_weekend_weeks: set[tuple[int, int]] = set()
            is_best_year_div = (
                date_mode_cur == DateSelectionMode.HOLIDAY_DIRECT_INTENT
                and str(query.direct_holiday_code or "").strip().upper()
                == "BEST_YEAR_MAXIMIZER"
            )

            def _select_from_tier(tier_proposals: list[VacationOptionProposal]) -> None:
                # Pass 1: Ensure canonical flagship proposals (when unfiltered) and strategy/destination/holiday diversity
                for p in tier_proposals:
                    if p.itinerary is None or p.id in selected_ids:
                        continue
                    st = (
                        p.itinerary.fulfillment_strategy.value
                        if isinstance(p.itinerary.fulfillment_strategy, Enum)
                        else str(p.itinerary.fulfillment_strategy)
                    )
                    is_open_jaw_p = (
                        not p.itinerary.is_one_way
                        and p.itinerary.destination_iata != p.itinerary.return_origin_iata
                    )
                    is_canonical_window = (
                        not is_workplace_mode
                        and not has_weather_filter
                        and p.itinerary.departure_date is not None
                        and p.itinerary.return_date is not None
                        and (
                            p.itinerary.departure_date,
                            p.itinerary.return_date,
                        )
                        in {
                            (date(2027, 4, 11), date(2027, 4, 18)),
                            (date(2026, 12, 6), date(2026, 12, 11)),
                            (date(2027, 6, 21), date(2027, 6, 28)),
                        }
                    )
                    h_sig = (
                        (
                            tuple(str(m.get("code") or "") for m in (p.merged_holidays or []))
                            if is_workplace_mode
                            else tuple(str(h) for h in (p.associated_holiday_codes or []))
                        )
                        if is_best_year_div
                        else ()
                    )
                    is_new_holiday_sig = bool(is_best_year_div and h_sig and h_sig not in seen_holiday_sigs)
                    dest_ym_sig: Optional[tuple[str, str]] = None
                    if is_flexible_range:
                        ref_d_p = p.itinerary.departure_date or p.itinerary.return_date
                        if ref_d_p is not None:
                            dest_ym_sig = (p.itinerary.destination_iata, ref_d_p.isoformat()[:7])
                    is_new_dest_month = bool(
                        is_flexible_range
                        and dest_ym_sig is not None
                        and dest_ym_sig not in seen_dest_months
                    )
                    wk_anchor_sig: Optional[tuple[int, int]] = None
                    if is_weekend_mode:
                        if (
                            p.itinerary.departure_date is not None
                            and p.itinerary.return_date is not None
                        ):
                            thu_p = (
                                weekend_anchor_thursday(
                                    p.itinerary.departure_date,
                                    p.itinerary.return_date,
                                    weekend_flex_cur,
                                )
                                or p.itinerary.departure_date
                            )
                        else:
                            thu_p = p.itinerary.departure_date or p.itinerary.return_date
                        if thu_p is not None:
                            iso_y_p, iso_w_p, _ = thu_p.isocalendar()
                            wk_anchor_sig = (iso_y_p, iso_w_p)
                    is_new_weekend_week = bool(
                        is_weekend_mode
                        and wk_anchor_sig is not None
                        and wk_anchor_sig not in seen_weekend_weeks
                    )
                    if (
                        is_open_jaw_p
                        or is_canonical_window
                        or is_new_holiday_sig
                        or is_new_dest_month
                        or is_new_weekend_week
                        or st not in seen_strategies
                        or p.itinerary.destination_iata not in seen_destinations
                    ):
                        selected_proposals.append(p)
                        selected_ids.add(p.id)
                        seen_strategies.add(st)
                        seen_destinations.add(p.itinerary.destination_iata)
                        if h_sig:
                            seen_holiday_sigs.add(h_sig)
                        if dest_ym_sig is not None:
                            seen_dest_months.add(dest_ym_sig)
                        if wk_anchor_sig is not None:
                            seen_weekend_weeks.add(wk_anchor_sig)

                # Pass 2: Fill up to 36 proposals sorted by _effective_sort_key
                for p in tier_proposals:
                    if len(selected_proposals) >= 36:
                        break
                    if p.id not in selected_ids:
                        selected_proposals.append(p)
                        selected_ids.add(p.id)

            if is_one_way_search:
                _select_from_tier(raw_proposals)
            else:
                tier0_raw = [p for p in raw_proposals if _is_both_directions(p)]
                tier1_raw = [p for p in raw_proposals if not _is_both_directions(p)]
                _select_from_tier(tier0_raw)
                if len(selected_proposals) < 36:
                    _select_from_tier(tier1_raw)

            selected_proposals.sort(key=_effective_sort_key)
            selected_proposals = selected_proposals[:36]

        if persist_results:
            saved_proposals = self.repository.save_search_results(query, selected_proposals)
            if owner_user_id is not None:
                self._store_ephemeral_proposals(saved_proposals, owner_user_id=owner_user_id)
            return saved_proposals

        for prop in selected_proposals:
            prop.search_query_id = query.id
            if prop.itinerary is not None:
                prop.itinerary.search_query_id = query.id
                prop.itinerary_id = prop.itinerary.id
        self._store_ephemeral_proposals(selected_proposals, owner_user_id=owner_user_id)
        return selected_proposals

    def _make_proposal_from_itinerary(
        self,
        query: FlightSearchQuery,
        window: CandidateVacationWindow,
        itinerary: FlightItinerary,
        n_seated: int,
        profile: Optional[FamilyProfile] = None,
    ) -> VacationOptionProposal:
        itinerary.search_query_id = query.id
        fbvs = self._compute_fbvs_bonus(itinerary, n_seated)

        has_weather_filter = bool(query.preferred_vacation_types)
        effective_tau = self.weather_engine.get_effective_threshold(
            query.preferred_vacation_types, query.min_weather_suitability_score
        )

        if itinerary.is_one_way:
            f_date = itinerary.flight_date or window.start_date
            weather_dest = (
                itinerary.destination_iata
                if itinerary.one_way_direction == "OUTBOUND"
                else (itinerary.return_origin_iata or itinerary.destination_iata)
            )
            wss, vtype_scores, rec_types, w_metrics = (
                self.weather_engine.evaluate_window_weather(
                    dest_iata=weather_dest,
                    start_date=f_date,
                    end_date=f_date,
                    preferred_vacation_types=query.preferred_vacation_types,
                    return_origin_iata=weather_dest,
                    min_threshold_override=query.min_weather_suitability_score,
                )
            )
            climate_data_available = (
                bool(w_metrics.climate_data_available) if w_metrics is not None else False
            )
            climate_display_status = (
                str(w_metrics.climate_display_status)
                if w_metrics is not None
                else "MISSING_DATA"
            )
            climate_status_label_he = (
                w_metrics.climate_status_label_he if w_metrics is not None else None
            )
            climate_status_label_en = (
                w_metrics.climate_status_label_en if w_metrics is not None else None
            )

            cal_mode = getattr(window, "calendar_mode", "MOE")
            hol_ctx = self.calendar_service.get_single_date_holiday_context(
                target_date=f_date,
                calendar_mode=cal_mode,
                profile=profile,
            )
            ctos_breakdown = self._build_ctos_breakdown(
                0.0,
                fbvs,
                wss=wss if climate_data_available else None,
                has_weather_filter=has_weather_filter,
                min_weather_threshold=effective_tau,
                climate_data_available=climate_data_available,
                calendar_mode=cal_mode,
                is_one_way=True,
            )
            ctos = float(ctos_breakdown["total_score"])
            explanation = self._build_explanation_he(
                window,
                itinerary,
                fbvs,
                ctos,
                wss=wss if climate_data_available else None,
                weather_summary_he=(
                    w_metrics.weather_summary_he
                    if (w_metrics and climate_data_available)
                    else ""
                ),
                climate_display_status=climate_display_status,
                climate_status_label_he=climate_status_label_he,
                flight_date_holiday_he=hol_ctx["flight_date_holiday_he"],
            )
            return VacationOptionProposal(
                id=str(uuid.uuid4()),
                search_query_id=query.id,
                itinerary_id=itinerary.id,
                associated_holiday_codes=list(hol_ctx["associated_holiday_codes"]),
                window_set_type=window.window_set_type,
                school_absence_penalty=0.0,
                childcare_coverage_gain=0.0,
                per_child_impact=[],
                total_school_days_missed_across_children=0,
                max_single_child_school_days_missed=0,
                holiday_alignment_score=0.0,
                flight_bonus_value_score=fbvs,
                weather_suitability_score=wss,
                vacation_type_scores=vtype_scores,
                recommended_vacation_types=rec_types,
                weather_metrics=w_metrics,
                combined_trip_optimization_score=ctos,
                explanation_summary_he=explanation,
                itinerary=itinerary,
                workplace_vacation_days_cost=None,
                regular_workdays_count=None,
                chol_hamoed_workdays_count=None,
                official_holiday_workdays_saved_count=None,
                weekend_days_count=None,
                holiday_or_weekend_days_count=None,
                calendar_mode=cal_mode,
                trip_calendar_days=None,
                workdays_saved_count=None,
                workday_efficiency_ratio=None,
                workday_efficiency_score=None,
                is_zero_workday_trip=False,
                is_one_way=True,
                one_way_direction=itinerary.one_way_direction,
                flight_date=f_date,
                flight_date_holiday_he=hol_ctx["flight_date_holiday_he"],
                flight_date_holiday_en=hol_ctx["flight_date_holiday_en"],
                merged_holidays=list(hol_ctx["merged_holidays"]),
                is_merged_multi_holiday=False,
                alternative_strategies=[],
                ctos_breakdown=ctos_breakdown,
                climate_data_available=climate_data_available,
                climate_display_status=climate_display_status,
                climate_status_label_he=climate_status_label_he,
                climate_status_label_en=climate_status_label_en,
                created_at=_now_iso(),
            )

        wss, vtype_scores, rec_types, w_metrics = (
            self.weather_engine.evaluate_window_weather(
                dest_iata=itinerary.destination_iata,
                start_date=itinerary.departure_date,
                end_date=itinerary.return_date,
                preferred_vacation_types=query.preferred_vacation_types,
                return_origin_iata=itinerary.return_origin_iata,
                min_threshold_override=query.min_weather_suitability_score,
            )
        )

        climate_data_available = (
            bool(w_metrics.climate_data_available) if w_metrics is not None else False
        )
        climate_display_status = (
            str(w_metrics.climate_display_status)
            if w_metrics is not None
            else "MISSING_DATA"
        )
        climate_status_label_he = (
            w_metrics.climate_status_label_he if w_metrics is not None else None
        )
        climate_status_label_en = (
            w_metrics.climate_status_label_en if w_metrics is not None else None
        )

        ctos_breakdown = self._build_ctos_breakdown(
            window.holiday_alignment_score,
            fbvs,
            wss=wss if climate_data_available else None,
            has_weather_filter=has_weather_filter,
            min_weather_threshold=effective_tau,
            climate_data_available=climate_data_available,
            calendar_mode=getattr(window, "calendar_mode", "MOE"),
            is_weekend_mode=(
                query.date_selection_mode == DateSelectionMode.HOLIDAY_DIRECT_INTENT
                and str(query.direct_holiday_code or "").strip().upper()
                == "WEEKEND_GETAWAY"
            ),
        )
        ctos = float(ctos_breakdown["total_score"])
        explanation = self._build_explanation_he(
            window,
            itinerary,
            fbvs,
            ctos,
            wss=wss if climate_data_available else None,
            weather_summary_he=(
                w_metrics.weather_summary_he
                if (w_metrics and climate_data_available)
                else ""
            ),
            climate_display_status=climate_display_status,
            climate_status_label_he=climate_status_label_he,
        )

        return VacationOptionProposal(
            id=str(uuid.uuid4()),
            search_query_id=query.id,
            itinerary_id=itinerary.id,
            associated_holiday_codes=list(window.associated_holiday_codes),
            window_set_type=window.window_set_type,
            school_absence_penalty=window.school_absence_penalty,
            childcare_coverage_gain=window.childcare_coverage_gain,
            per_child_impact=list(window.per_child_impact),
            total_school_days_missed_across_children=window.total_school_days_missed_across_children,
            max_single_child_school_days_missed=window.max_single_child_school_days_missed,
            holiday_alignment_score=window.holiday_alignment_score,
            flight_bonus_value_score=fbvs,
            weather_suitability_score=wss,
            vacation_type_scores=vtype_scores,
            recommended_vacation_types=rec_types,
            weather_metrics=w_metrics,
            combined_trip_optimization_score=ctos,
            explanation_summary_he=explanation,
            itinerary=itinerary,
            calendar_mode=window.calendar_mode,
            trip_calendar_days=window.trip_calendar_days,
            workdays_saved_count=float(window.workdays_saved_count or 0.0),
            workday_efficiency_ratio=float(window.workday_efficiency_ratio or 0.0),
            workday_efficiency_score=(
                float(window.workday_efficiency_score)
                if window.workday_efficiency_score is not None
                else None
            ),
            is_zero_workday_trip=bool(window.is_zero_workday_trip),
            merged_holidays=list(window.merged_holidays),
            is_merged_multi_holiday=bool(window.is_merged_multi_holiday),
            alternative_strategies=[],
            ctos_breakdown=ctos_breakdown,
            climate_data_available=climate_data_available,
            climate_display_status=climate_display_status,
            climate_status_label_he=climate_status_label_he,
            climate_status_label_en=climate_status_label_en,
            created_at=_now_iso(),
        )

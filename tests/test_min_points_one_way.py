"""Unit tests for the itinerary field `min_points_one_way`.

The field is the number of points for ONE bonus ticket in ONE direction. It is additive:
`min_points_per_bonus_ticket` / `min_points_basis` keep their meaning (`ROUND_TRIP` is the
sum of the two directions), and every test here also pins those two unchanged values.

Covered: the schema (`FlightItinerary` default, normalisation, `to_dict` / `from_dict`), the
helper `_min_one_way_points`, the allocation engine for a symmetric both-direction pair, an
asymmetric pair (promo row, open-jaw), outbound-only, inbound-only and results without a
points figure, the search API, and the three favorites paths (live proposal, patched figure,
deterministic fallback) plus the unavailable favorite.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from datetime import date
from unittest import mock

from backend.app.main import VacationPlannerTestClient
from backend.app.planner_synthesizer.bonus_planner_service import (
    MultiClubWalletAllocationEngine,
    _min_one_way_points,
)
from backend.app.schemas.domain import ElAlBonusAvailability, FlightItinerary
from backend.app.storage_cache.seed_data import build_clean_guest_profile

DEP = "2027-04-14"
RET = "2027-04-20"


class _EnvCtx:
    def __init__(self, updates: dict[str, str | None]) -> None:
        self._updates = updates
        self._prev: dict[str, str | None] = {}

    def __enter__(self) -> "_EnvCtx":
        for key, value in self._updates.items():
            self._prev[key] = os.environ.get(key)
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return self

    def __exit__(self, *args: object) -> None:
        for key, prev in self._prev.items():
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev


def _award(
    *,
    direction: str,
    airport: str = "FCO",
    flight_number: str | None = None,
    flight_date: str | None = None,
    economy_seats: int = 2,
    economy_points: int | None = 15000,
    premium_seats: int = 0,
    premium_points: int | None = None,
    business_seats: int = 0,
    business_points: int | None = None,
    live: bool = True,
) -> ElAlBonusAvailability:
    """One award row between TLV and `airport` in `direction`.

    `live=True` marks the row as synced from EL AL (`#live`). The search normalises the
    economy price of such rows to the catalog price of the destination; a row that is not
    marked keeps the price it was stored with.
    """
    is_out = direction == "OUTBOUND"
    flt = flight_number or ("LY385" if is_out else "LY386")
    day = flight_date or (DEP if is_out else RET)
    return ElAlBonusAvailability(
        id=f"{flt}_{day}",
        flight_number=flt,
        operating_carrier="LY",
        origin_iata="TLV" if is_out else airport,
        destination_iata=airport if is_out else "TLV",
        direction=direction,
        flight_date=day,
        departure_time_local="08:00" if is_out else "14:00",
        arrival_time_local="10:45" if is_out else "18:30",
        economy_award_seats=economy_seats,
        economy_seats_is_two_plus=economy_seats >= 2,
        economy_points_per_pax=economy_points,
        premium_award_seats=premium_seats,
        premium_seats_is_two_plus=premium_seats >= 2,
        premium_points_per_pax=premium_points,
        business_award_seats=business_seats,
        business_seats_is_two_plus=business_seats >= 2,
        business_points_per_pax=business_points,
        source_url=(
            "https://www.elal.com/rbddataclients/#live"
            if live
            else "https://www.elal.com/rbddataclients/"
        ),
        fetched_at="2026-11-28T10:00:00Z",
        expires_at="2029-12-31T00:00:00Z",
    )


class TestMinPointsOneWaySchema(unittest.TestCase):
    def test_default_is_none_and_key_is_always_serialized(self) -> None:
        itin = FlightItinerary()
        self.assertIsNone(itin.min_points_one_way)
        data = itin.to_dict()
        self.assertIn("min_points_one_way", data)
        self.assertIsNone(data["min_points_one_way"])

    def test_to_dict_from_dict_round_trip_keeps_all_three_points_fields(self) -> None:
        itin = FlightItinerary(
            bonus_direction_coverage="BOTH_DIRECTIONS",
            outbound_bonus_seats=2,
            inbound_bonus_seats=2,
            min_points_per_bonus_ticket=22500,
            min_points_basis="ROUND_TRIP",
            min_points_one_way=7500,
        )
        data = itin.to_dict()
        self.assertEqual(data["min_points_one_way"], 7500)
        self.assertEqual(data["min_points_per_bonus_ticket"], 22500)
        self.assertEqual(data["min_points_basis"], "ROUND_TRIP")

        again = FlightItinerary.from_dict(data)
        self.assertEqual(again.min_points_one_way, 7500)
        self.assertEqual(again.min_points_per_bonus_ticket, 22500)
        self.assertEqual(again.min_points_basis, "ROUND_TRIP")
        self.assertEqual(again.to_dict()["min_points_one_way"], 7500)

    def test_from_dict_without_the_key_gives_none(self) -> None:
        data = FlightItinerary(
            min_points_per_bonus_ticket=30000, min_points_basis="ROUND_TRIP"
        ).to_dict()
        del data["min_points_one_way"]
        old_payload = FlightItinerary.from_dict(data)
        self.assertIsNone(old_payload.min_points_one_way)
        self.assertEqual(old_payload.min_points_per_bonus_ticket, 30000)
        self.assertEqual(old_payload.min_points_basis, "ROUND_TRIP")

    def test_value_is_normalised_to_a_positive_int_or_none(self) -> None:
        self.assertEqual(FlightItinerary(min_points_one_way="16250").min_points_one_way, 16250)
        self.assertEqual(FlightItinerary(min_points_one_way=16250.0).min_points_one_way, 16250)
        self.assertIsNone(FlightItinerary(min_points_one_way=0).min_points_one_way)
        self.assertIsNone(FlightItinerary(min_points_one_way=-5).min_points_one_way)
        self.assertIsInstance(
            FlightItinerary(min_points_one_way="16250").to_dict()["min_points_one_way"], int
        )


class TestMinOneWayPointsHelper(unittest.TestCase):
    ALL = ["ECONOMY", "PREMIUM", "BUSINESS"]

    def test_no_points_figure_gives_none(self) -> None:
        out, inn = _award(direction="OUTBOUND"), _award(direction="INBOUND")
        for figure in (None, 0, -1):
            self.assertIsNone(
                _min_one_way_points(
                    out, inn, self.ALL, min_points=figure, min_points_basis="ROUND_TRIP"
                ),
                f"min_points={figure!r}",
            )

    def test_one_way_basis_picks_cheapest_bookable_cabin_on_row(self) -> None:
        # Even for a ONE_WAY figure, the helper picks the cheapest bookable cabin on
        # the row (e.g. Business 16,000 cheaper than Premium 18,000) and falls back to
        # `min_points` only when no award row carries a priced cabin.
        out = _award(
            direction="OUTBOUND",
            economy_points=16250,
            premium_seats=2,
            premium_points=12000,
        )
        self.assertEqual(
            _min_one_way_points(
                out, None, self.ALL, min_points=16250, min_points_basis="ONE_WAY"
            ),
            12000,
        )
        self.assertEqual(
            _min_one_way_points(
                None, out, self.ALL, min_points=16250, min_points_basis="one_way"
            ),
            12000,
        )
        self.assertEqual(
            _min_one_way_points(
                None, None, self.ALL, min_points=16250, min_points_basis="ONE_WAY"
            ),
            16250,
        )

    def test_symmetric_round_trip_is_the_price_of_one_direction(self) -> None:
        out, inn = _award(direction="OUTBOUND"), _award(direction="INBOUND")
        self.assertEqual(
            _min_one_way_points(
                out, inn, ["ECONOMY"], min_points=30000, min_points_basis="ROUND_TRIP"
            ),
            15000,
        )

    def test_asymmetric_round_trip_is_the_cheaper_direction_never_the_average(self) -> None:
        cheap_out = _award(direction="OUTBOUND", economy_points=7500)
        full_in = _award(direction="INBOUND", economy_points=15000)
        result = _min_one_way_points(
            cheap_out, full_in, ["ECONOMY"], min_points=22500, min_points_basis="ROUND_TRIP"
        )
        self.assertEqual(result, 7500)
        self.assertNotEqual(result, 22500 // 2)

        # The cheaper direction is found whichever side it is on
        self.assertEqual(
            _min_one_way_points(
                _award(direction="OUTBOUND", economy_points=15000),
                _award(direction="INBOUND", economy_points=7500),
                ["ECONOMY"],
                min_points=22500,
                min_points_basis="ROUND_TRIP",
            ),
            7500,
        )

    def test_only_searched_cabins_with_a_seat_and_a_price_count(self) -> None:
        out = _award(
            direction="OUTBOUND",
            economy_seats=0,
            economy_points=9000,
            premium_seats=2,
            premium_points=20500,
            business_seats=2,
            business_points=5000,
        )
        inn = _award(
            direction="INBOUND",
            economy_seats=2,
            economy_points=0,
            premium_seats=2,
            premium_points=21000,
        )
        # Economy out has no seat, economy in has no price, business is not searched
        self.assertEqual(
            _min_one_way_points(
                out,
                inn,
                ["ECONOMY", "PREMIUM"],
                min_points=41500,
                min_points_basis="ROUND_TRIP",
            ),
            20500,
        )
        # With business searched, its seat and price on the outbound row count
        self.assertEqual(
            _min_one_way_points(
                out, inn, self.ALL, min_points=41500, min_points_basis="ROUND_TRIP"
            ),
            5000,
        )

    def test_result_is_never_above_half_of_a_round_trip_sum_of_the_same_rows(self) -> None:
        for out_pts, in_pts in ((15000, 15000), (7500, 15000), (17500, 14000), (3750, 20000)):
            out = _award(direction="OUTBOUND", economy_points=out_pts)
            inn = _award(direction="INBOUND", economy_points=in_pts)
            result = _min_one_way_points(
                out,
                inn,
                ["ECONOMY"],
                min_points=out_pts + in_pts,
                min_points_basis="ROUND_TRIP",
            )
            self.assertEqual(result, min(out_pts, in_pts))
            self.assertIn(result, (out_pts, in_pts), "a price of one of the two rows")
            self.assertLessEqual(result * 2, out_pts + in_pts)

    def test_no_bookable_row_gives_none(self) -> None:
        empty = _award(direction="OUTBOUND", economy_seats=0)
        self.assertIsNone(
            _min_one_way_points(
                empty, None, self.ALL, min_points=30000, min_points_basis="ROUND_TRIP"
            )
        )
        self.assertIsNone(
            _min_one_way_points(
                None, None, self.ALL, min_points=30000, min_points_basis="ROUND_TRIP"
            )
        )


class TestMinPointsOneWayFromAllocationEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = MultiClubWalletAllocationEngine()
        self.couple = build_clean_guest_profile()

    def _allocate(self, out, inn, strategy: str, cabins=("ECONOMY",)):
        return self.engine.allocate_family_tickets(
            profile=self.couple,
            outbound_award=out,
            inbound_award=inn,
            cash_benchmark_per_pax=0.0,
            strategy=strategy,
            preferred_cabins=list(cabins),
            fallback_departure_date=date.fromisoformat(DEP),
            fallback_return_date=date.fromisoformat(RET),
        )

    def test_symmetric_both_directions(self) -> None:
        res = self._allocate(
            _award(direction="OUTBOUND"), _award(direction="INBOUND"), "FULL_BONUS_SAME_CABIN"
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["bonus_direction_coverage"], "BOTH_DIRECTIONS")
        self.assertEqual(res["min_points_per_bonus_ticket"], 30000)
        self.assertEqual(res["min_points_basis"], "ROUND_TRIP")
        self.assertEqual(res["min_points_one_way"], 15000)

    def test_asymmetric_both_directions_promo_row(self) -> None:
        # A half-price outbound row: 7,500 out + 15,000 back
        res = self._allocate(
            _award(direction="OUTBOUND", economy_points=7500),
            _award(direction="INBOUND", economy_points=15000),
            "FULL_BONUS_SAME_CABIN",
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["min_points_per_bonus_ticket"], 22500)
        self.assertEqual(res["min_points_basis"], "ROUND_TRIP")
        self.assertEqual(res["min_points_one_way"], 7500)
        self.assertNotEqual(res["min_points_one_way"], 11250)

    def test_asymmetric_both_directions_open_jaw(self) -> None:
        res = self._allocate(
            _award(direction="OUTBOUND", airport="MXP", flight_number="LY387", economy_points=14000),
            _award(direction="INBOUND", airport="FCO", flight_number="LY384", economy_points=15000),
            "ONE_WAY_BONUS_ONE_WAY_CASH",
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["destination_iata"], "MXP")
        self.assertEqual(res["return_origin_iata"], "FCO")
        self.assertEqual(res["bonus_direction_coverage"], "BOTH_DIRECTIONS")
        self.assertEqual(res["min_points_per_bonus_ticket"], 29000)
        self.assertEqual(res["min_points_basis"], "ROUND_TRIP")
        self.assertEqual(res["min_points_one_way"], 14000)

    def test_both_directions_other_round_trip_strategies(self) -> None:
        out = _award(direction="OUTBOUND", economy_points=17500, premium_seats=2, premium_points=24000)
        inn = _award(direction="INBOUND", economy_points=14000, premium_seats=2, premium_points=24000)
        for strategy in ("HYBRID_BONUS_PLUS_CASH", "FULL_BONUS_SAME_CABIN"):
            res = self._allocate(out, inn, strategy, cabins=("ECONOMY", "PREMIUM"))
            self.assertIsNotNone(res, strategy)
            self.assertEqual(res["min_points_basis"], "ROUND_TRIP", strategy)
            self.assertEqual(res["min_points_per_bonus_ticket"], 31500, strategy)
            self.assertEqual(res["min_points_one_way"], 14000, strategy)
            self.assertLessEqual(
                res["min_points_one_way"] * 2, res["min_points_per_bonus_ticket"], strategy
            )

    def test_outbound_only_equals_the_existing_one_way_figure(self) -> None:
        res = self._allocate(
            _award(direction="OUTBOUND", airport="ATH", economy_points=16250),
            None,
            "ONE_WAY_BONUS_ONE_WAY_CASH",
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["bonus_direction_coverage"], "OUTBOUND_ONLY")
        self.assertEqual(res["min_points_per_bonus_ticket"], 16250)
        self.assertEqual(res["min_points_basis"], "ONE_WAY")
        self.assertEqual(res["min_points_one_way"], 16250)
        self.assertTrue(res["is_one_way"])
        self.assertEqual(res["one_way_direction"], "OUTBOUND")
        self.assertIsNone(res["return_date"])
        self.assertIsNone(res["trip_nights"])
        self.assertEqual(res["inbound_legs"], [])

    def test_inbound_only_equals_the_existing_one_way_figure(self) -> None:
        res = self._allocate(
            None,
            _award(direction="INBOUND", airport="LCA", economy_points=9000),
            "ONE_WAY_BONUS_ONE_WAY_CASH",
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["bonus_direction_coverage"], "INBOUND_ONLY")
        self.assertEqual(res["min_points_per_bonus_ticket"], 9000)
        self.assertEqual(res["min_points_basis"], "ONE_WAY")
        self.assertEqual(res["min_points_one_way"], 9000)
        self.assertTrue(res["is_one_way"])
        self.assertEqual(res["one_way_direction"], "INBOUND")
        self.assertIsNone(res["departure_date"])
        self.assertIsNone(res["trip_nights"])
        self.assertEqual(res["outbound_legs"], [])

    def test_one_direction_with_a_sold_out_row_on_the_other_side(self) -> None:
        # The return row exists but has no seat: the result is outbound-only
        res = self._allocate(
            _award(direction="OUTBOUND", economy_points=15000),
            _award(direction="INBOUND", economy_seats=0, economy_points=4000),
            "ONE_WAY_BONUS_ONE_WAY_CASH",
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["bonus_direction_coverage"], "OUTBOUND_ONLY")
        self.assertEqual(res["min_points_basis"], "ONE_WAY")
        self.assertEqual(res["min_points_per_bonus_ticket"], 15000)
        self.assertEqual(res["min_points_one_way"], 15000)
        self.assertTrue(res["is_one_way"])
        self.assertIsNone(res["return_date"])
        self.assertIsNone(res["trip_nights"])
        self.assertEqual(res["inbound_legs"], [])

    def test_one_direction_picks_cheapest_cabin_not_first_in_order(self) -> None:
        # Athens-like row where Economy is sold out, Premium is 18,000, Business is 16,000.
        out = _award(
            direction="OUTBOUND",
            airport="ATH",
            economy_seats=0,
            economy_points=None,
            premium_seats=2,
            premium_points=18000,
            business_seats=2,
            business_points=16000,
        )
        res = self._allocate(
            out,
            None,
            "ONE_WAY_BONUS_ONE_WAY_CASH",
            cabins=("ECONOMY", "PREMIUM", "BUSINESS"),
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["bonus_direction_coverage"], "OUTBOUND_ONLY")
        self.assertEqual(res["min_points_basis"], "ONE_WAY")
        self.assertEqual(res["min_points_per_bonus_ticket"], 16000)
        self.assertEqual(res["min_points_one_way"], 16000)

    def test_both_directions_disjoint_cabins_returns_cheapest_one_way_option(self) -> None:
        # Outbound has Premium only (20,000), inbound has Economy only (15,000): no common cabin.
        out = _award(
            direction="OUTBOUND",
            airport="MAD",
            economy_seats=0,
            economy_points=None,
            premium_seats=2,
            premium_points=20000,
        )
        inn = _award(
            direction="INBOUND",
            airport="MAD",
            economy_seats=2,
            economy_points=15000,
            premium_seats=0,
            premium_points=None,
        )
        res = self._allocate(
            out,
            inn,
            "SPLIT_CABIN_BONUS",
            cabins=("ECONOMY", "PREMIUM", "BUSINESS"),
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["fulfillment_strategy"], "SPLIT_CABIN_BONUS")
        self.assertEqual(res["bonus_direction_coverage"], "BOTH_DIRECTIONS")
        self.assertEqual(res["min_points_basis"], "ROUND_TRIP")
        self.assertEqual(res["min_points_per_bonus_ticket"], 35000)
        self.assertEqual(res["min_points_one_way"], 15000)

    def test_results_without_a_points_figure_have_no_one_way_figure(self) -> None:
        out, inn = _award(direction="OUTBOUND"), _award(direction="INBOUND")
        cash_and_points = self._allocate(out, inn, "CASH_AND_POINTS")
        self.assertIsNotNone(cash_and_points)
        self.assertEqual(cash_and_points["bonus_direction_coverage"], "BOTH_DIRECTIONS")
        self.assertIsNone(cash_and_points["min_points_per_bonus_ticket"])
        self.assertIsNone(cash_and_points["min_points_basis"])
        self.assertIsNone(cash_and_points["min_points_one_way"])

        commercial = self._allocate(out, inn, "COMMERCIAL_CASH_ONLY")
        self.assertIsNotNone(commercial)
        self.assertEqual(commercial["bonus_direction_coverage"], "NONE")
        self.assertIsNone(commercial["min_points_per_bonus_ticket"])
        self.assertIsNone(commercial["min_points_one_way"])


class TestMinPointsOneWaySearchAndFavorites(unittest.TestCase):
    SEARCH_BODY = {
        "date_selection_mode": "SPECIFIC_DATES",
        "specific_departure_date": DEP,
        "specific_return_date": RET,
        "airline_selection_mode": "EL_AL_ONLY",
        "destination_iatas": ["FCO"],
    }

    def _login(self, client: VacationPlannerTestClient, email: str) -> dict:
        with _EnvCtx({"VACATION_PLANNER_AUTH_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
            resp = client.post("/api/v1/auth/test-login", json={"email": email})
            self.assertEqual(resp.status_code, 200, resp.text)
            return client.get("/api/v1/auth/session").json()

    def _client(self, tmpdir: str, awards: list[ElAlBonusAvailability]) -> VacationPlannerTestClient:
        client = VacationPlannerTestClient(db_path=Path(tmpdir) / "one_way.db")
        client.router.repository.upsert_elal_bonus(awards)
        return client

    def test_search_and_favorites_live_proposal_carry_the_cheaper_direction(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            # Cross-season official EL AL FCO itinerary: 2027-03-24 (Winter: 16,000) + 2027-03-28 (Summer: 24,000) = 40,000 RT; min one-way = 16,000
            cross_dep = "2027-03-24"
            cross_ret = "2027-03-28"
            client = self._client(
                tmpdir,
                [
                    _award(direction="OUTBOUND", flight_date=cross_dep, economy_points=16000, live=True),
                    _award(direction="INBOUND", flight_date=cross_ret, economy_points=24000, live=True),
                ],
            )
            sess = self._login(client, "one.way.asym@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            cross_body = {
                **self.SEARCH_BODY,
                "specific_departure_date": cross_dep,
                "specific_return_date": cross_ret,
            }

            r_search = client.post("/api/v1/vacations/search", json=cross_body, headers=hdr)
            self.assertEqual(r_search.status_code, 200, r_search.text)
            proposals = r_search.json()["proposals"]
            self.assertGreater(len(proposals), 0)
            search_it = proposals[0]["itinerary"]
            self.assertEqual(search_it["bonus_direction_coverage"], "BOTH_DIRECTIONS")
            self.assertEqual(search_it["min_points_per_bonus_ticket"], 40000)
            self.assertEqual(search_it["min_points_basis"], "ROUND_TRIP")
            self.assertEqual(search_it["min_points_one_way"], 16000)
            self.assertIs(search_it["points_are_estimated"], False)

            r_save = client.post(
                "/api/v1/favorites", json={"proposal_snapshot": proposals[0]}, headers=hdr
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)
            saved = r_save.json()
            self.assertTrue(saved["is_bookable"])
            live_it = saved["live_proposal"]["itinerary"]
            self.assertEqual(set(live_it.keys()), set(search_it.keys()))
            self.assertEqual(live_it["min_points_per_bonus_ticket"], 40000)
            self.assertEqual(live_it["min_points_basis"], "ROUND_TRIP")
            self.assertEqual(live_it["min_points_one_way"], 16000)

            # The same value comes back from the favorites list
            r_list = client.get("/api/v1/favorites")
            self.assertEqual(r_list.status_code, 200, r_list.text)
            listed = r_list.json()["items"][0]["live_proposal"]["itinerary"]
            self.assertEqual(listed["min_points_one_way"], 16000)
            self.assertEqual(listed["min_points_per_bonus_ticket"], 40000)

    def test_search_with_live_rows_reports_the_one_way_price_of_the_same_rows(self) -> None:
        # Official EL AL award chart prices FCO April (Summer) at 24,000 each way (48,000 RT Matmid).
        # The one-way figure is read from the same official chart legs as the round-trip figure.
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            client = self._client(
                tmpdir,
                [
                    _award(direction="OUTBOUND", economy_points=15000),
                    _award(direction="INBOUND", economy_points=15000),
                ],
            )
            sess = self._login(client, "one.way.live@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            proposals = client.post(
                "/api/v1/vacations/search", json=self.SEARCH_BODY, headers=hdr
            ).json()["proposals"]
            self.assertGreater(len(proposals), 0)
            for prop in proposals:
                itin = prop["itinerary"]
                self.assertIn("min_points_one_way", itin)
                if itin["min_points_per_bonus_ticket"] is None:
                    self.assertIsNone(itin["min_points_one_way"])
                    continue
                self.assertEqual(itin["min_points_basis"], "ROUND_TRIP")
                self.assertEqual(itin["min_points_per_bonus_ticket"], 48000)
                self.assertEqual(itin["min_points_one_way"], 24000)
                self.assertIs(itin["points_are_estimated"], False)

            r_save = client.post(
                "/api/v1/favorites", json={"proposal_snapshot": proposals[0]}, headers=hdr
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)
            live_it = r_save.json()["live_proposal"]["itinerary"]
            self.assertEqual(live_it["min_points_per_bonus_ticket"], 48000)
            self.assertEqual(live_it["min_points_basis"], "ROUND_TRIP")
            self.assertEqual(live_it["min_points_one_way"], 24000)

    def test_favorite_that_loses_a_direction_follows_the_one_way_figure(self) -> None:
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            client = self._client(
                tmpdir,
                [
                    _award(direction="OUTBOUND", economy_points=7500),
                    _award(direction="INBOUND", economy_points=15000),
                ],
            )
            sess = self._login(client, "one.way.degrade@gmail.com")
            hdr = {"X-CSRF-Token": sess["csrf_token"]}
            proposals = client.post(
                "/api/v1/vacations/search", json=self.SEARCH_BODY, headers=hdr
            ).json()["proposals"]
            r_save = client.post(
                "/api/v1/favorites", json={"proposal_snapshot": proposals[0]}, headers=hdr
            )
            self.assertEqual(r_save.status_code, 201, r_save.text)

            # Outbound row sells out: only the 24,000 official FCO Summer return direction is left
            client.router.repository.upsert_elal_bonus(
                [_award(direction="OUTBOUND", economy_seats=0, economy_points=7500)]
            )
            item = client.get("/api/v1/favorites").json()["items"][0]
            live_it = item["live_proposal"]["itinerary"]
            self.assertTrue(item["is_bookable"])
            self.assertEqual(live_it["bonus_direction_coverage"], "INBOUND_ONLY")
            self.assertEqual(live_it["min_points_basis"], "ONE_WAY")
            self.assertEqual(live_it["min_points_per_bonus_ticket"], 24000)
            self.assertEqual(live_it["min_points_one_way"], 24000)

            # Both rows sell out: the unavailable favorite carries no points figure at all
            client.router.repository.upsert_elal_bonus(
                [_award(direction="INBOUND", economy_seats=0, economy_points=15000)]
            )
            gone = client.get("/api/v1/favorites").json()["items"][0]
            self.assertFalse(gone["is_bookable"])
            gone_it = gone["live_proposal"]["itinerary"]
            self.assertIn("min_points_one_way", gone_it)
            self.assertIsNone(gone_it["min_points_one_way"])
            self.assertIsNone(gone_it["min_points_per_bonus_ticket"])
            self.assertIsNone(gone_it["min_points_basis"])
            self.assertIsNone(gone_it.get("elal_award_pricing"))

    def _build_live(self, client: VacationPlannerTestClient, out, inn, **overrides):
        service = client.router.shortlist_service
        kwargs = dict(
            profile=build_clean_guest_profile(),
            origin_iata="TLV",
            dest_iata="FCO",
            return_origin_iata="FCO",
            dep_date=date.fromisoformat(DEP),
            ret_date=date.fromisoformat(RET),
            trip_nights=6,
            city_he="רומא",
            city_en="Rome",
            saved_cabin="ECONOMY",
            saved_strategy="FULL_BONUS_SAME_CABIN",
            pref_cabins=["ECONOMY"],
            out_award=out,
            in_award=inn,
            live_out_seats=2 if out is not None else 0,
            live_in_seats=2 if inn is not None else 0,
            out_two_plus=out is not None,
            in_two_plus=inn is not None,
            live_coverage=(
                "BOTH_DIRECTIONS"
                if (out is not None and inn is not None)
                else ("OUTBOUND_ONLY" if out is not None else "INBOUND_ONLY")
            ),
        )
        kwargs.update(overrides)
        return service, service._build_live_itinerary(**kwargs)

    def test_favorites_patched_figure_gets_a_one_way_figure(self) -> None:
        # A favorite saved as CASH_AND_POINTS: the engine result has no figure and the
        # favorites service patches one in from the live rows.
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            out = _award(direction="OUTBOUND", economy_points=7500)
            inn = _award(direction="INBOUND", economy_points=15000)
            client = self._client(tmpdir, [out, inn])
            _service, itin = self._build_live(
                client, out, inn, saved_strategy="CASH_AND_POINTS"
            )
            self.assertEqual(itin.fulfillment_strategy.value, "CASH_AND_POINTS")
            self.assertEqual(itin.min_points_per_bonus_ticket, 22500)
            self.assertEqual(itin.min_points_basis, "ROUND_TRIP")
            self.assertEqual(itin.min_points_one_way, 7500)
            self.assertEqual(itin.to_dict()["min_points_one_way"], 7500)

    def test_favorites_deterministic_fallback_gets_a_one_way_figure(self) -> None:
        # When no strategy can be allocated the service builds the itinerary itself
        with _EnvCtx({"ELAL_LIVE_FETCH_ENABLED": "0"}), tempfile.TemporaryDirectory() as tmpdir:
            out = _award(direction="OUTBOUND", economy_points=17500)
            inn = _award(direction="INBOUND", economy_points=14000)
            client = self._client(tmpdir, [out, inn])
            engine = client.router.shortlist_service.planner_service.wallet_engine
            with mock.patch.object(engine, "allocate_family_tickets", return_value=None):
                _service, both = self._build_live(client, out, inn)
                _service, only_out = self._build_live(client, out, None)
                _service, only_in = self._build_live(client, None, inn)

            self.assertEqual(both.min_points_per_bonus_ticket, 31500)
            self.assertEqual(both.min_points_basis, "ROUND_TRIP")
            self.assertEqual(both.min_points_one_way, 14000)

            self.assertEqual(only_out.min_points_per_bonus_ticket, 17500)
            self.assertEqual(only_out.min_points_basis, "ONE_WAY")
            self.assertEqual(only_out.min_points_one_way, 17500)

            self.assertEqual(only_in.min_points_per_bonus_ticket, 14000)
            self.assertEqual(only_in.min_points_basis, "ONE_WAY")
            self.assertEqual(only_in.min_points_one_way, 14000)


if __name__ == "__main__":
    unittest.main()

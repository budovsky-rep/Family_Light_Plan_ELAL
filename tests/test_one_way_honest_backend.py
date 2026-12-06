"""Comprehensive Milestone M1 unit & integration tests for honest one-way bonus representation,
truth-based CTOS scoring, single-day holiday/weather context, deduplication, schema parity,
legacy SQLite migrations, and INBOUND_ONLY alert schema foundation.

All tests run strictly against isolated temporary / in-memory SQLite DBs with zero live HTTP
traffic to `elal.com` and never touch `data/vacation_planner.db`.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
os.environ["ELAL_ALLOW_DIRECT_HTTP_EGRESS"] = "0"

from backend.app.calendar_engine.moe_calendar_service import (
    IsraeliWorkplaceCalendarService,
    MoECalendarService,
)
from backend.app.main import VacationPlannerTestClient
from backend.app.planner_synthesizer.bonus_planner_service import (
    BonusVacationPlannerService,
    MultiClubWalletAllocationEngine,
    _build_passenger_specs,
    build_elal_google_flights_url,
)
from backend.app.providers.commercial_flights import AllAirlinesSearchAdapter
from backend.app.providers.elal_rbd_client import ElAlRbdDataClientAdapter
from backend.app.schemas.domain import (
    ElAlBonusAvailability,
    FamilyProfile,
    FlightItinerary,
    FlightLeg,
    FulfillmentStrategy,
    VacationOptionProposal,
    _parse_optional_date,
)
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.vacation_optimizer.maximizer_engine import VacationMaximizerEngine

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_live_stack(rows: list[dict]) -> tuple[
    SQLiteRepository,
    MoECalendarService,
    ElAlRbdDataClientAdapter,
    BonusVacationPlannerService,
]:
    repo = SQLiteRepository(":memory:", auto_seed=False)
    cal = MoECalendarService(repo)
    maximizer = VacationMaximizerEngine(cal)
    adapter = ElAlRbdDataClientAdapter(repo)
    if rows:
        adapter.parse_and_import_external_rbd_payload(rows)
    planner = BonusVacationPlannerService(
        repository=repo,
        calendar_service=cal,
        maximizer=maximizer,
        elal_adapter=adapter,
        commercial_adapter=AllAirlinesSearchAdapter(repo),
    )
    return repo, cal, adapter, planner


def _couple_profile() -> FamilyProfile:
    return FamilyProfile.from_dict(
        {
            "id": "workplace-couple",
            "profile_name": "זוג בדיקה",
            "adults_count": 2,
            "matmid_points_balance": 0,
            "children": [],
        }
    )


def _family_profile() -> FamilyProfile:
    return FamilyProfile.from_dict(
        {
            "id": "moe-family",
            "profile_name": "משפחת בדיקה",
            "adults_count": 2,
            "matmid_points_balance": 0,
            "children": [
                {
                    "id": "c1",
                    "child_name": "ילד א",
                    "child_age_years": 8,
                    "framework_type": "ELEMENTARY_1_3",
                },
                {
                    "id": "c2",
                    "child_name": "ילד ב",
                    "child_age_years": 5,
                    "framework_type": "MUNICIPAL_GAN",
                },
            ],
        }
    )


# =============================================================================
# 1. Schema Parity & Legacy SQLite Migrations
# =============================================================================


class TestSchemaParityAndLegacyMigrations(unittest.TestCase):
    def test_schema_files_are_byte_identical_and_have_17_tables(self) -> None:
        db_schema = (REPO_ROOT / "backend" / "app" / "db" / "schema.sql").read_bytes()
        cache_schema = (
            REPO_ROOT / "backend" / "app" / "storage_cache" / "schema.sql"
        ).read_bytes()
        self.assertEqual(db_schema, cache_schema)

        repo = SQLiteRepository(":memory:", auto_seed=False)
        try:
            tables = repo.list_tables()
            self.assertEqual(len(tables), 18)
            self.assertIn("feedback_submissions", tables)
            self.assertIn("flight_itineraries", tables)
            self.assertIn("saved_proposals", tables)
            self.assertIn("saved_alerts", tables)
        finally:
            repo.close()

    def test_fresh_schema_allows_nullable_one_way_and_inbound_only_alert(self) -> None:
        repo = SQLiteRepository(":memory:", auto_seed=False)
        try:
            with repo.connection() as conn:
                conn.execute(
                    "INSERT INTO users (id, google_sub, email, notification_email) VALUES ('u1', 'sub1', 'u1@example.com', 'u1@example.com')"
                )
                conn.execute(
                    """
                    INSERT INTO family_profiles (id, profile_name, adults_count)
                    VALUES ('fp1', 'Test', 2)
                    """
                )
                conn.execute(
                    """
                    INSERT INTO flight_search_queries (
                        id, family_profile_id, date_selection_mode, airline_selection_mode, destination_iatas_json
                    )
                    VALUES ('q1', 'fp1', 'SPECIFIC_DATES', 'EL_AL_ONLY', '["BKK"]')
                    """
                )
                # flight_itineraries: NULL return_date & trip_nights (OUTBOUND_ONLY)
                conn.execute(
                    """
                    INSERT INTO flight_itineraries (
                        id, search_query_id, origin_iata, destination_iata, return_origin_iata,
                        destination_city_he, destination_city_en, departure_date, return_date,
                        trip_nights, primary_carrier_iata, is_elal_flight, utilizes_elal_bonus,
                        fulfillment_strategy, outbound_legs_json, inbound_legs_json,
                        total_out_of_pocket_cash_usd, full_cash_benchmark_usd, booking_deep_link_url
                    ) VALUES (
                        'it_out', 'q1', 'TLV', 'BKK', 'BKK', 'בנגקוק', 'Bangkok',
                        '2027-04-20', NULL, NULL, 'LY', 1, 1,
                        'ONE_WAY_BONUS_ONE_WAY_CASH', '[]', '[]', 0.0, 0.0, 'https://www.elal.com/'
                    )
                    """
                )
                # flight_itineraries: NULL departure_date & trip_nights (INBOUND_ONLY)
                conn.execute(
                    """
                    INSERT INTO flight_itineraries (
                        id, search_query_id, origin_iata, destination_iata, return_origin_iata,
                        destination_city_he, destination_city_en, departure_date, return_date,
                        trip_nights, primary_carrier_iata, is_elal_flight, utilizes_elal_bonus,
                        fulfillment_strategy, outbound_legs_json, inbound_legs_json,
                        total_out_of_pocket_cash_usd, full_cash_benchmark_usd, booking_deep_link_url
                    ) VALUES (
                        'it_in', 'q1', 'TLV', 'BKK', 'BKK', 'בנגקוק', 'Bangkok',
                        NULL, '2027-04-28', NULL, 'LY', 1, 1,
                        'ONE_WAY_BONUS_ONE_WAY_CASH', '[]', '[]', 0.0, 0.0, 'https://www.elal.com/'
                    )
                    """
                )
                # trip_nights = 0 MUST still fail CHECK constraint
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        """
                        INSERT INTO flight_itineraries (
                            id, search_query_id, origin_iata, destination_iata, return_origin_iata,
                            destination_city_he, destination_city_en, departure_date, return_date,
                            trip_nights, primary_carrier_iata, is_elal_flight, utilizes_elal_bonus,
                            fulfillment_strategy, outbound_legs_json, inbound_legs_json,
                            total_out_of_pocket_cash_usd, full_cash_benchmark_usd, booking_deep_link_url
                        ) VALUES (
                            'it_bad', 'q1', 'TLV', 'BKK', 'BKK', 'בנגקוק', 'Bangkok',
                            '2027-04-20', '2027-04-20', 0, 'LY', 1, 1,
                            'ONE_WAY_BONUS_ONE_WAY_CASH', '[]', '[]', 0.0, 0.0, 'https://www.elal.com/'
                        )
                        """
                    )

                # saved_proposals: NULL return_date & trip_nights accepted; trip_nights=0 rejected
                conn.execute(
                    """
                    INSERT INTO saved_proposals (
                        id, user_id, proposal_fingerprint, destination_iata,
                        destination_city_he, destination_city_en, departure_date, return_date,
                        trip_nights, bonus_direction_coverage, proposal_snapshot_json
                    ) VALUES (
                        'sp_ow', 'u1', 'fp_ow_1', 'BKK', 'בנגקוק', 'Bangkok',
                        '2027-04-20', NULL, NULL, 'OUTBOUND_ONLY', '{}'
                    )
                    """
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        """
                        INSERT INTO saved_proposals (
                            id, user_id, proposal_fingerprint, destination_iata,
                            destination_city_he, destination_city_en, departure_date, return_date,
                            trip_nights, bonus_direction_coverage, proposal_snapshot_json
                        ) VALUES (
                            'sp_bad', 'u1', 'fp_bad_1', 'BKK', 'בנגקוק', 'Bangkok',
                            '2027-04-20', '2027-04-20', 0, 'OUTBOUND_ONLY', '{}'
                        )
                        """
                    )

                # saved_alerts: INBOUND_ONLY accepted; invalid match_direction rejected
                tok1 = hashlib.sha256(b"tok1").hexdigest()
                tok2 = hashlib.sha256(b"tok2").hexdigest()
                conn.execute(
                    """
                    INSERT INTO saved_alerts (
                        id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                        date_selection_mode, window_start_date, window_end_date,
                        match_direction, unsubscribe_token_sha256
                    ) VALUES (
                        'sa_in', 'u1', '["BKK"]', '["BKK"]', 'SPECIFIC_DATES',
                        '2027-04-20', '2027-04-28', 'INBOUND_ONLY', ?
                    )
                    """,
                    (tok1,),
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        """
                        INSERT INTO saved_alerts (
                            id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                            date_selection_mode, window_start_date, window_end_date,
                            match_direction, unsubscribe_token_sha256
                        ) VALUES (
                            'sa_bad', 'u1', '["BKK"]', '["BKK"]', 'SPECIFIC_DATES',
                            '2027-04-20', '2027-04-28', 'INVALID_DIR', ?
                        )
                        """,
                        (tok2,),
                    )
        finally:
            repo.close()

    def test_legacy_pre_m1_db_rebuilds_idempotently_preserving_rows_and_child_fks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy_pre_m1.db"
            schema_sql = (REPO_ROOT / "backend" / "app" / "db" / "schema.sql").read_text(
                encoding="utf-8"
            )
            # Revert the 3 tables to pre-M1 constraints (NOT NULL dates/nights, 3-value match_direction)
            legacy_sql = (
                schema_sql.replace(
                    "departure_date TEXT,                          -- YYYY-MM-DD (NULL for INBOUND_ONLY one-way)\n"
                    "    return_date TEXT,                             -- YYYY-MM-DD (NULL for OUTBOUND_ONLY one-way)\n"
                    "    trip_nights INTEGER CHECK (trip_nights IS NULL OR trip_nights >= 1),",
                    "departure_date TEXT NOT NULL,\n"
                    "    return_date TEXT NOT NULL,\n"
                    "    trip_nights INTEGER NOT NULL CHECK (trip_nights >= 1),",
                )
                .replace(
                    "departure_date TEXT,                           -- YYYY-MM-DD (NULL for INBOUND_ONLY one-way)\n"
                    "    return_date TEXT,                              -- YYYY-MM-DD (NULL for OUTBOUND_ONLY one-way)\n"
                    "    trip_nights INTEGER CHECK (trip_nights IS NULL OR trip_nights >= 1),",
                    "departure_date TEXT NOT NULL,\n"
                    "    return_date TEXT NOT NULL,\n"
                    "    trip_nights INTEGER NOT NULL CHECK (trip_nights >= 1),",
                )
                .replace(
                    "'BOTH_DIRECTIONS', 'ANY_DIRECTION', 'OUTBOUND_ONLY', 'INBOUND_ONLY'",
                    "'BOTH_DIRECTIONS', 'ANY_DIRECTION', 'OUTBOUND_ONLY'",
                )
            )
            raw = sqlite3.connect(str(db_path))
            raw.execute("PRAGMA foreign_keys = ON;")
            raw.executescript(legacy_sql)
            raw.execute(
                "INSERT INTO users (id, google_sub, email, notification_email) VALUES ('u_leg', 'sub_leg', 'leg@example.com', 'leg@example.com')"
            )
            raw.execute(
                "INSERT INTO family_profiles (id, profile_name, adults_count) VALUES ('fp_leg', 'Legacy', 2)"
            )
            raw.execute(
                "INSERT INTO flight_search_queries (id, family_profile_id, date_selection_mode, airline_selection_mode, destination_iatas_json) VALUES ('q_leg', 'fp_leg', 'SPECIFIC_DATES', 'EL_AL_ONLY', '[\"FCO\"]')"
            )
            raw.execute(
                """
                INSERT INTO flight_itineraries (
                    id, search_query_id, origin_iata, destination_iata, return_origin_iata,
                    destination_city_he, destination_city_en, departure_date, return_date,
                    trip_nights, primary_carrier_iata, is_elal_flight, utilizes_elal_bonus,
                    fulfillment_strategy, outbound_legs_json, inbound_legs_json,
                    total_out_of_pocket_cash_usd, full_cash_benchmark_usd, booking_deep_link_url
                ) VALUES (
                    'it_leg', 'q_leg', 'TLV', 'FCO', 'FCO', 'רומא', 'Rome',
                    '2027-04-11', '2027-04-18', 7, 'LY', 1, 1,
                    'FULL_BONUS_SAME_CABIN', '[]', '[]', 0.0, 0.0, 'https://www.elal.com/'
                )
                """
            )
            raw.execute(
                """
                INSERT INTO vacation_option_proposals (
                    id, search_query_id, itinerary_id, associated_holiday_codes_json,
                    school_absence_penalty, childcare_coverage_gain, per_child_impact_json,
                    total_school_days_missed_across_children, max_single_child_school_days_missed,
                    holiday_alignment_score, flight_bonus_value_score, weather_suitability_score,
                    combined_trip_optimization_score, explanation_summary_he
                ) VALUES (
                    'prop_leg', 'q_leg', 'it_leg', '["PESACH"]',
                    0.0, 1.0, '[]', 0, 0, 90.0, 100.0, 80.0, 92.5, 'legacy'
                )
                """
            )
            raw.execute(
                """
                INSERT INTO saved_proposals (
                    id, user_id, proposal_fingerprint, destination_iata,
                    destination_city_he, destination_city_en, departure_date, return_date,
                    trip_nights, proposal_snapshot_json
                ) VALUES (
                    'sp_leg', 'u_leg', 'fp_leg_1', 'FCO', 'רומא', 'Rome',
                    '2027-04-11', '2027-04-18', 7, '{}'
                )
                """
            )
            tok_leg = hashlib.sha256(b"tok_leg").hexdigest()
            raw.execute(
                """
                INSERT INTO saved_alerts (
                    id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                    date_selection_mode, window_start_date, window_end_date,
                    match_direction, unsubscribe_token_sha256
                ) VALUES (
                    'sa_leg', 'u_leg', '["FCO"]', '["FCO"]', 'SPECIFIC_DATES',
                    '2027-04-11', '2027-04-18', 'OUTBOUND_ONLY', ?
                )
                """,
                (tok_leg,),
            )
            raw.execute(
                """
                INSERT INTO alert_deliveries (
                    id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status
                ) VALUES ('ad_leg', 'sa_leg', 'u_leg', 'mf1', '[]', 'TEST_OUTBOX')
                """
            )
            raw.commit()
            raw.close()

            # Upgrade via SQLiteRepository and re-run init_schema() to confirm idempotency
            repo = SQLiteRepository(db_path, auto_seed=False)
            try:
                repo.init_schema()
                self.assertEqual(len(repo.list_tables()), 18)
                with repo.connection() as conn:
                    fk_on = conn.execute("PRAGMA foreign_keys").fetchone()[0]
                    self.assertEqual(fk_on, 1)
                    fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
                    self.assertEqual(fk_violations, [])

                    # Existing parent & child rows preserved
                    self.assertEqual(
                        conn.execute("SELECT COUNT(*) FROM flight_itineraries WHERE id='it_leg'").fetchone()[0],
                        1,
                    )
                    self.assertEqual(
                        conn.execute("SELECT COUNT(*) FROM vacation_option_proposals WHERE id='prop_leg'").fetchone()[0],
                        1,
                    )
                    self.assertEqual(
                        conn.execute("SELECT COUNT(*) FROM saved_proposals WHERE id='sp_leg'").fetchone()[0],
                        1,
                    )
                    self.assertEqual(
                        conn.execute("SELECT COUNT(*) FROM saved_alerts WHERE id='sa_leg'").fetchone()[0],
                        1,
                    )
                    self.assertEqual(
                        conn.execute("SELECT COUNT(*) FROM alert_deliveries WHERE id='ad_leg'").fetchone()[0],
                        1,
                    )

                    # Indexes preserved
                    idx_names = set(repo.list_indexes())
                    self.assertIn("idx_saved_proposals_user_active", idx_names)
                    self.assertIn("idx_saved_proposals_dest_dates", idx_names)
                    self.assertIn("idx_saved_alerts_user_status", idx_names)
                    self.assertIn("idx_saved_alerts_active_window", idx_names)

                    # notify_email CHECK constraint preserved
                    tok_bad = hashlib.sha256(b"tok_bad").hexdigest()
                    with self.assertRaises(sqlite3.IntegrityError):
                        conn.execute(
                            """
                            INSERT INTO saved_alerts (
                                id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                                date_selection_mode, window_start_date, window_end_date,
                                match_direction, notify_email, unsubscribe_token_sha256
                            ) VALUES (
                                'sa_bad_ne', 'u_leg', '["FCO"]', '["FCO"]', 'SPECIFIC_DATES',
                                '2027-04-11', '2027-04-18', 'INBOUND_ONLY', 2, ?
                            )
                            """,
                            (tok_bad,),
                        )

                    # New nullable one-way rows & INBOUND_ONLY alert insert cleanly
                    conn.execute(
                        """
                        INSERT INTO flight_itineraries (
                            id, search_query_id, origin_iata, destination_iata, return_origin_iata,
                            destination_city_he, destination_city_en, departure_date, return_date,
                            trip_nights, primary_carrier_iata, is_elal_flight, utilizes_elal_bonus,
                            fulfillment_strategy, outbound_legs_json, inbound_legs_json,
                            total_out_of_pocket_cash_usd, full_cash_benchmark_usd, booking_deep_link_url
                        ) VALUES (
                            'it_new_ow', 'q_leg', 'TLV', 'FCO', 'FCO', 'רומא', 'Rome',
                            NULL, '2027-04-18', NULL, 'LY', 1, 1,
                            'ONE_WAY_BONUS_ONE_WAY_CASH', '[]', '[]', 0.0, 0.0, 'https://www.elal.com/'
                        )
                        """
                    )
                    conn.execute(
                        """
                        INSERT INTO saved_proposals (
                            id, user_id, proposal_fingerprint, destination_iata,
                            destination_city_he, destination_city_en, departure_date, return_date,
                            trip_nights, bonus_direction_coverage, proposal_snapshot_json
                        ) VALUES (
                            'sp_new_ow', 'u_leg', 'fp_new_ow', 'FCO', 'רומא', 'Rome',
                            NULL, '2027-04-18', NULL, 'INBOUND_ONLY', '{}'
                        )
                        """
                    )
                    tok_new = hashlib.sha256(b"tok_new").hexdigest()
                    conn.execute(
                        """
                        INSERT INTO saved_alerts (
                            id, user_id, destination_iatas_json, expanded_airport_iatas_json,
                            date_selection_mode, window_start_date, window_end_date,
                            match_direction, unsubscribe_token_sha256
                        ) VALUES (
                            'sa_new_in', 'u_leg', '["FCO"]', '["FCO"]', 'SPECIFIC_DATES',
                            '2027-04-11', '2027-04-18', 'INBOUND_ONLY', ?
                        )
                        """,
                        (tok_new,),
                    )
            finally:
                repo.close()


# =============================================================================
# 2. Honest One-Way Domain Models
# =============================================================================


class TestHonestOneWayDomainModels(unittest.TestCase):
    def test_flight_itinerary_validation_and_round_trip(self) -> None:
        # Both dates None -> ValueError
        with self.assertRaises(ValueError):
            FlightItinerary(departure_date=None, return_date=None)

        # Round-trip with trip_nights=0 -> ValueError
        with self.assertRaises(ValueError):
            FlightItinerary(
                departure_date=date(2027, 4, 11),
                return_date=date(2027, 4, 18),
                trip_nights=0,
            )

        # OUTBOUND_ONLY forces trip_nights=None even when default arg was not overridden
        it_out = FlightItinerary(
            destination_iata="BKK",
            return_origin_iata="BKK",
            departure_date=date(2027, 4, 20),
            return_date=None,
            bonus_direction_coverage="OUTBOUND_ONLY",
        )
        self.assertTrue(it_out.is_one_way)
        self.assertEqual(it_out.one_way_direction, "OUTBOUND")
        self.assertEqual(it_out.flight_date, date(2027, 4, 20))
        self.assertIsNone(it_out.trip_nights)

        d_out = it_out.to_dict()
        self.assertTrue(d_out["is_one_way"])
        self.assertEqual(d_out["one_way_direction"], "OUTBOUND")
        self.assertEqual(d_out["flight_date"], "2027-04-20")
        self.assertIsNone(d_out["return_date"])
        self.assertIsNone(d_out["trip_nights"])

        reloaded_out = FlightItinerary.from_dict(d_out)
        self.assertTrue(reloaded_out.is_one_way)
        self.assertEqual(reloaded_out.one_way_direction, "OUTBOUND")
        self.assertEqual(reloaded_out.flight_date, date(2027, 4, 20))
        self.assertIsNone(reloaded_out.trip_nights)

        # SQLite-reload coverage inference when bonus_direction_coverage is omitted
        d_in_sqlite = FlightItinerary(
            destination_iata="BKK",
            return_origin_iata="BKK",
            departure_date=None,
            return_date=date(2027, 4, 28),
            utilizes_elal_bonus=True,
        ).to_dict()
        d_in_sqlite.pop("bonus_direction_coverage", None)
        reloaded_in = FlightItinerary.from_dict(d_in_sqlite)
        self.assertTrue(reloaded_in.is_one_way)
        self.assertEqual(reloaded_in.one_way_direction, "INBOUND")
        self.assertEqual(reloaded_in.flight_date, date(2027, 4, 28))
        self.assertEqual(reloaded_in.bonus_direction_coverage, "INBOUND_ONLY")

    def test_vacation_option_proposal_one_way_nulls_and_rt_preserved(self) -> None:
        it_ow = FlightItinerary(
            destination_iata="BKK",
            return_origin_iata="BKK",
            departure_date=date(2027, 4, 22),
            return_date=None,
            bonus_direction_coverage="OUTBOUND_ONLY",
        )
        prop_ow = VacationOptionProposal(
            itinerary=it_ow,
            flight_bonus_value_score=50.0,
            weather_suitability_score=80.0,
            combined_trip_optimization_score=57.5,
            calendar_mode="WORKPLACE",
            associated_holiday_codes=["PESACH"],
            flight_date_holiday_he="פסח",
            flight_date_holiday_en="Passover",
        )
        self.assertTrue(prop_ow.is_one_way)
        self.assertEqual(prop_ow.one_way_direction, "OUTBOUND")
        self.assertEqual(prop_ow.flight_date, date(2027, 4, 22))
        self.assertEqual(prop_ow.flight_date_holiday_he, "פסח")
        self.assertEqual(prop_ow.flight_date_holiday_en, "Passover")
        for attr in (
            "workplace_vacation_days_cost",
            "regular_workdays_count",
            "chol_hamoed_workdays_count",
            "official_holiday_workdays_saved_count",
            "weekend_days_count",
            "holiday_or_weekend_days_count",
            "trip_calendar_days",
            "workdays_saved_count",
            "workday_efficiency_ratio",
            "workday_efficiency_score",
        ):
            self.assertIsNone(getattr(prop_ow, attr), f"{attr} must be None")
        self.assertFalse(prop_ow.is_zero_workday_trip)
        self.assertEqual(prop_ow.per_child_impact, [])
        self.assertEqual(prop_ow.total_school_days_missed_across_children, 0)
        self.assertEqual(prop_ow.max_single_child_school_days_missed, 0)
        self.assertEqual(prop_ow.holiday_alignment_score, 0.0)
        self.assertFalse(prop_ow.is_merged_multi_holiday)
        self.assertIsInstance(prop_ow.weather_suitability_score, float)

        round_tripped = VacationOptionProposal.from_dict(prop_ow.to_dict())
        self.assertTrue(round_tripped.is_one_way)
        self.assertEqual(round_tripped.one_way_direction, "OUTBOUND")
        self.assertEqual(round_tripped.flight_date, date(2027, 4, 22))
        self.assertEqual(round_tripped.flight_date_holiday_he, "פסח")
        self.assertEqual(round_tripped.flight_date_holiday_en, "Passover")
        self.assertIsNone(round_tripped.workplace_vacation_days_cost)
        self.assertIsNone(round_tripped.trip_calendar_days)

        # Round-trip proposal keeps is_one_way=False and computes full workday metrics
        it_rt = FlightItinerary(
            destination_iata="FCO",
            return_origin_iata="FCO",
            departure_date=date(2027, 4, 20),
            return_date=date(2027, 4, 27),
            trip_nights=7,
            bonus_direction_coverage="BOTH_DIRECTIONS",
        )
        prop_rt = VacationOptionProposal(
            itinerary=it_rt,
            flight_bonus_value_score=100.0,
            weather_suitability_score=85.0,
            combined_trip_optimization_score=90.0,
            calendar_mode="WORKPLACE",
        )
        self.assertFalse(prop_rt.is_one_way)
        self.assertIsNone(prop_rt.one_way_direction)
        self.assertIsNone(prop_rt.flight_date)
        self.assertEqual(prop_rt.trip_calendar_days, 8)
        self.assertIsNotNone(prop_rt.workplace_vacation_days_cost)


# =============================================================================
# 3. Honest One-Way Allocation & Search (Mainline, Sun d'Or 2U, Cash+Points)
# =============================================================================


class TestHonestOneWayAllocationAndSearch(unittest.TestCase):
    def test_live_outbound_only_bkk_has_no_fabricated_leg_or_forbidden_tokens(self) -> None:
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-04-20",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                }
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["BKK"],
                    "specific_departure_date": "2027-04-20",
                    "specific_return_date": "2027-04-28",
                    "flex_days_plus_minus": 0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(props), 1)
            p = props[0]
            it = p.itinerary
            assert it is not None
            self.assertEqual(it.bonus_direction_coverage, "OUTBOUND_ONLY")
            self.assertTrue(it.is_one_way)
            self.assertEqual(it.one_way_direction, "OUTBOUND")
            self.assertEqual(it.departure_date, date(2027, 4, 20))
            self.assertIsNone(it.return_date)
            self.assertIsNone(it.trip_nights)
            self.assertEqual(len(it.outbound_legs), 1)
            self.assertEqual(it.outbound_legs[0].flight_number, "LY081")
            self.assertEqual(it.inbound_legs, [])
            self.assertIsNotNone(it.outbound_bonus_id)
            self.assertIsNone(it.inbound_bonus_id)
            self.assertIsNone(it.inbound_bonus_seats)

            expl = p.explanation_summary_he
            self.assertIn("בונוס בכיוון אחד בלבד — הלוך", expl)
            self.assertIn("אורך חופשה גמיש", expl)
            for forbidden in ("LY_CASH", "טיסה רגילה", "לילות", "ימי חופש", "בי״ס", "בוגרים", "צייד", "ציד"):
                self.assertNotIn(forbidden, expl)
        finally:
            repo.close()

    def test_live_inbound_only_sundor_2u_carrier_preserved(self) -> None:
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "TBS",
                    "direction": "INBOUND",
                    "flight_number": "LY5108",
                    "operating_carrier": "2U",
                    "flight_date": "2027-04-27",
                    "economy_seats": 2,
                    "dep_time": "12:00",
                    "arr_time": "14:30",
                }
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["TBS"],
                    "specific_departure_date": "2027-04-20",
                    "specific_return_date": "2027-04-27",
                    "flex_days_plus_minus": 0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(props), 1)
            p = props[0]
            it = p.itinerary
            assert it is not None
            self.assertEqual(it.bonus_direction_coverage, "INBOUND_ONLY")
            self.assertTrue(it.is_one_way)
            self.assertEqual(it.one_way_direction, "INBOUND")
            self.assertIsNone(it.departure_date)
            self.assertEqual(it.return_date, date(2027, 4, 27))
            self.assertIsNone(it.trip_nights)
            self.assertEqual(it.outbound_legs, [])
            self.assertEqual(len(it.inbound_legs), 1)
            self.assertEqual(it.inbound_legs[0].flight_number, "LY5108")
            self.assertEqual(it.primary_carrier_iata, "2U")
            self.assertTrue(it.is_elal_flight)
            self.assertIsNone(it.outbound_bonus_id)
            self.assertIsNotNone(it.inbound_bonus_id)
            self.assertIn("בונוס בכיוון אחד בלבד — חזור", p.explanation_summary_he)
        finally:
            repo.close()

    def test_seeded_single_direction_cash_and_points_is_honest_one_way(self) -> None:
        repo = SQLiteRepository(":memory:", auto_seed=True)
        try:
            planner = BonusVacationPlannerService(repository=repo)
            prof = FamilyProfile.from_dict(
                {**_family_profile().to_dict(), "matmid_points_balance": 1}
            )
            props = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["ATH"],
                    "specific_departure_date": "2026-12-06",
                    "specific_return_date": "2026-12-12",
                    "flex_days_plus_minus": 0,
                },
                profile=prof,
                persist_results=False,
            )
            self.assertEqual(len(props), 1)
            it = props[0].itinerary
            assert it is not None
            self.assertEqual(it.fulfillment_strategy, FulfillmentStrategy.CASH_AND_POINTS)
            self.assertEqual(it.bonus_direction_coverage, "OUTBOUND_ONLY")
            self.assertTrue(it.is_one_way)
            self.assertEqual(it.inbound_legs, [])
            self.assertIsNone(it.return_date)
            self.assertIsNone(it.trip_nights)
            self.assertIsNone(it.min_points_basis)
            self.assertIsNone(it.inbound_bonus_id)
        finally:
            repo.close()


# =============================================================================
# 4. Missing-Side Shabbat & Yom Kippur Non-Rejection vs Existing-Side Blocking
# =============================================================================


class TestMissingSideShabbatAndYomKippur(unittest.TestCase):
    def test_missing_side_saturday_does_not_reject_valid_one_way(self) -> None:
        # Case A: OUTBOUND_ONLY Wed 2026-12-09 with Saturday 2026-12-12 return
        repo_a, _, _, planner_a = _make_live_stack(
            [
                {
                    "destination_iata": "LTN",
                    "direction": "OUTBOUND",
                    "flight_number": "LY311",
                    "flight_date": "2026-12-09",
                    "economy_seats": 2,
                    "dep_time": "05:30",
                    "arr_time": "09:05",
                }
            ]
        )
        try:
            props_a = planner_a.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["LTN"],
                    "specific_departure_date": "2026-12-09",
                    "specific_return_date": "2026-12-12",
                    "flex_days_plus_minus": 0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(props_a), 1)
            self.assertEqual(props_a[0].itinerary.bonus_direction_coverage, "OUTBOUND_ONLY")
            self.assertEqual(props_a[0].itinerary.inbound_legs, [])
        finally:
            repo_a.close()

        # Case B: INBOUND_ONLY Sun 2026-12-13 with Saturday 2026-12-12 departure
        repo_b, _, _, planner_b = _make_live_stack(
            [
                {
                    "destination_iata": "FCO",
                    "direction": "INBOUND",
                    "flight_number": "LY386",
                    "flight_date": "2026-12-13",
                    "economy_seats": 2,
                    "dep_time": "10:15",
                    "arr_time": "14:40",
                }
            ]
        )
        try:
            props_b = planner_b.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2026-12-12",
                    "specific_return_date": "2026-12-13",
                    "flex_days_plus_minus": 0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(props_b), 1)
            self.assertEqual(props_b[0].itinerary.bonus_direction_coverage, "INBOUND_ONLY")
            self.assertEqual(props_b[0].itinerary.outbound_legs, [])
        finally:
            repo_b.close()

    def test_opposite_endpoint_yom_kippur_does_not_suppress_open_one_way(self) -> None:
        # 2026-09-21 is Yom Kippur; 2026-09-17 is open (4 nights before YK).
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "FCO",
                    "direction": "OUTBOUND",
                    "flight_number": "LY385",
                    "flight_date": "2026-09-17",
                    "economy_seats": 2,
                    "dep_time": "06:00",
                    "arr_time": "08:45",
                }
            ]
        )
        try:
            # SPECIFIC_DATES with Yom Kippur return date
            spec_props = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2026-09-17",
                    "specific_return_date": "2026-09-21",
                    "flex_days_plus_minus": 0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(spec_props), 1)
            self.assertEqual(spec_props[0].itinerary.departure_date, date(2026, 9, 17))
            self.assertIsNone(spec_props[0].itinerary.return_date)

            # HOLIDAY_DIRECT_INTENT with min_trip_nights=4, max_trip_nights=4 (2026-09-17 + 4 = 2026-09-21 YK)
            hol_props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["FCO"],
                    "direct_holiday_code": "YOM_KIPPUR_SUKKOT_BRIDGE",
                    "direct_target_year": 2026,
                    "min_trip_nights": 4,
                    "max_trip_nights": 4,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(hol_props), 1)
            self.assertEqual(hol_props[0].itinerary.departure_date, date(2026, 9, 17))
            self.assertEqual(hol_props[0].itinerary.bonus_direction_coverage, "OUTBOUND_ONLY")
        finally:
            repo.close()

    def test_existing_leg_yom_kippur_and_overnight_arrival_strictly_blocked(self) -> None:
        # Null-safe direct helper checks
        self.assertFalse(
            IsraeliWorkplaceCalendarService.is_itinerary_blocked_by_tlv_yom_kippur(
                dep_date=date(2026, 9, 17), ret_date=None
            )
        )
        self.assertTrue(
            IsraeliWorkplaceCalendarService.is_itinerary_blocked_by_tlv_yom_kippur(
                dep_date=date(2026, 9, 21), ret_date=None
            )
        )
        self.assertFalse(
            IsraeliWorkplaceCalendarService.is_itinerary_blocked_by_tlv_yom_kippur(
                dep_date=None, ret_date=date(2026, 9, 23)
            )
        )
        # Overnight inbound flight departing 2029-09-17 22:00 arriving TLV 2029-09-18 (Erev YK) 15:30 -> BLOCKED
        overnight_leg = FlightLeg(
            flight_number="LY082",
            operating_carrier="LY",
            origin_iata="BKK",
            destination_iata="TLV",
            flight_date=date(2029, 9, 17),
            departure_time_local="22:00",
            arrival_time_local="15:30",
        )
        self.assertTrue(
            IsraeliWorkplaceCalendarService.is_itinerary_blocked_by_tlv_yom_kippur(
                dep_date=None,
                ret_date=date(2029, 9, 17),
                outbound_legs=[],
                inbound_legs=[overnight_leg],
            )
        )

        # End-to-end search rejects OUTBOUND_ONLY ON Yom Kippur (2026-09-21)
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "FCO",
                    "direction": "OUTBOUND",
                    "flight_number": "LY385",
                    "flight_date": "2026-09-21",
                    "economy_seats": 2,
                    "dep_time": "08:00",
                    "arr_time": "10:45",
                }
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2026-09-21",
                    "specific_return_date": "2026-09-26",
                    "flex_days_plus_minus": 0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(props, [])
        finally:
            repo.close()


# =============================================================================
# 5. Deduplication, Starvation Resistance, Paired Suppression & Open-Jaw
# =============================================================================


class TestDeduplicationPairedSuppressionAndOpenJaw(unittest.TestCase):
    def test_single_one_way_across_many_trip_lengths_appears_exactly_once(self) -> None:
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-04-20",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                }
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["BKK"],
                    "direct_holiday_code": "PESACH",
                    "direct_target_year": 2027,
                    "min_trip_nights": 3,
                    "max_trip_nights": 10,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(props), 1)
            self.assertEqual(props[0].itinerary.outbound_legs[0].flight_number, "LY081")
            self.assertEqual(props[0].itinerary.departure_date, date(2027, 4, 20))
        finally:
            repo.close()

    def test_fifteen_distinct_one_way_dates_no_window_cap_starvation(self) -> None:
        # 15 distinct one-way dates across FCO, ATH, LCA in Pesach 2027 window (Apr 16..Apr 28)
        dests = ["FCO", "ATH", "LCA"]
        rows = []
        base = date(2027, 4, 18)
        for idx in range(5):
            d = base + timedelta(days=idx)
            if d.weekday() == 5:
                d = d + timedelta(days=5)
            for j, dst in enumerate(dests):
                rows.append(
                    {
                        "destination_iata": dst,
                        "direction": "OUTBOUND",
                        "flight_number": f"LY{300 + idx * 10 + j}",
                        "flight_date": d.isoformat(),
                        "economy_seats": 2,
                        "dep_time": "07:00",
                        "arr_time": "10:00",
                    }
                )
        self.assertEqual(len(rows), 15)
        repo, _, _, planner = _make_live_stack(rows)
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": dests,
                    "direct_holiday_code": "PESACH",
                    "direct_target_year": 2027,
                    "min_trip_nights": 4,
                    "max_trip_nights": 10,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(props), 15)
            keys = {
                (p.itinerary.destination_iata, p.itinerary.departure_date.isoformat(), p.itinerary.outbound_legs[0].flight_number)
                for p in props
            }
            self.assertEqual(len(keys), 15)
        finally:
            repo.close()

    def test_paired_legs_suppression_keeps_unpaired_one_way_only(self) -> None:
        repo, _, _, planner = _make_live_stack(
            [
                # Paired round-trip: 2027-04-20 OUT + 2027-04-27 IN
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-04-20",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                },
                {
                    "destination_iata": "BKK",
                    "direction": "INBOUND",
                    "flight_number": "LY082",
                    "flight_date": "2027-04-27",
                    "economy_seats": 2,
                    "dep_time": "23:55",
                    "arr_time": "06:10",
                },
                # Unpaired outbound on 2027-04-22 (no matching inbound within 4..7 nights)
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-04-22",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                },
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["BKK"],
                    "direct_holiday_code": "PESACH",
                    "direct_target_year": 2027,
                    "min_trip_nights": 6,
                    "max_trip_nights": 8,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            both = [p for p in props if p.itinerary.bonus_direction_coverage == "BOTH_DIRECTIONS"]
            ow_out = [p for p in props if p.itinerary.bonus_direction_coverage == "OUTBOUND_ONLY"]
            ow_in = [p for p in props if p.itinerary.bonus_direction_coverage == "INBOUND_ONLY"]
            self.assertEqual(len(both), 1)
            self.assertEqual(len(ow_in), 0)
            # Only the unpaired 2027-04-22 outbound remains (paired 2027-04-20 is suppressed!)
            self.assertEqual(len(ow_out), 1)
            self.assertEqual(ow_out[0].itinerary.departure_date, date(2027, 4, 22))
        finally:
            repo.close()

    def test_open_jaw_case_a_preserved_and_suppresses_standalone_legs(self) -> None:
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "MXP",
                    "direction": "OUTBOUND",
                    "flight_number": "LY387",
                    "flight_date": "2027-04-20",
                    "economy_seats": 2,
                    "dep_time": "06:30",
                    "arr_time": "09:40",
                },
                {
                    "destination_iata": "FCO",
                    "direction": "INBOUND",
                    "flight_number": "LY384",
                    "flight_date": "2027-04-27",
                    "economy_seats": 2,
                    "dep_time": "10:15",
                    "arr_time": "14:40",
                },
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["MXP", "FCO"],
                    "specific_departure_date": "2027-04-20",
                    "specific_return_date": "2027-04-27",
                    "flex_days_plus_minus": 0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(props), 1)
            it = props[0].itinerary
            assert it is not None
            self.assertEqual(it.bonus_direction_coverage, "BOTH_DIRECTIONS")
            self.assertFalse(it.is_one_way)
            self.assertEqual(it.destination_iata, "MXP")
            self.assertEqual(it.return_origin_iata, "FCO")
            self.assertEqual(it.trip_nights, 7)
        finally:
            repo.close()


# =============================================================================
# 6. Truth-Based One-Way CTOS & Single-Date WSS
# =============================================================================


class TestOneWayTruthBasedCTOSAndWSS(unittest.TestCase):
    def test_one_way_ctos_all_three_modes(self) -> None:
        repo = SQLiteRepository(":memory:", auto_seed=False)
        try:
            planner = BonusVacationPlannerService(repository=repo)
            # Mode 1: ONE_WAY_NO_CLIMATE_DATA (1.00 * FBVS)
            bd_no = planner._build_ctos_breakdown(
                has_score=95.0,
                fbvs=50.0,
                wss=None,
                climate_data_available=False,
                is_one_way=True,
            )
            self.assertEqual(bd_no["mode"], "ONE_WAY_NO_CLIMATE_DATA")
            self.assertIsNone(bd_no["calendar_score"])
            self.assertEqual(bd_no["calendar_weight"], 0.0)
            self.assertEqual(bd_no["calendar_contribution"], 0.0)
            self.assertIsNone(bd_no["calendar_label_he"])
            self.assertIsNone(bd_no["calendar_label_en"])
            self.assertIsNone(bd_no["weather_score"])
            self.assertEqual(bd_no["total_score"], 50.0)

            # Mode 2: ONE_WAY_WITH_CLIMATE (0.75 * FBVS + 0.25 * WSS)
            bd_cl = planner._build_ctos_breakdown(
                has_score=95.0,
                fbvs=50.0,
                wss=80.0,
                has_weather_filter=False,
                climate_data_available=True,
                is_one_way=True,
            )
            self.assertEqual(bd_cl["mode"], "ONE_WAY_WITH_CLIMATE")
            self.assertEqual(bd_cl["calendar_weight"], 0.0)
            self.assertEqual(bd_cl["flight_weight"], 0.75)
            self.assertEqual(bd_cl["weather_weight"], 0.25)
            self.assertAlmostEqual(bd_cl["total_score"], 57.5, places=1)

            # Mode 3: ONE_WAY_STYLE_FILTERED (0.45 * FBVS + 0.55 * WSS - 0.50 * max(0, tau - WSS))
            bd_st_pass = planner._build_ctos_breakdown(
                has_score=95.0,
                fbvs=50.0,
                wss=90.0,
                has_weather_filter=True,
                min_weather_threshold=65.0,
                climate_data_available=True,
                is_one_way=True,
            )
            self.assertEqual(bd_st_pass["mode"], "ONE_WAY_STYLE_FILTERED")
            self.assertEqual(bd_st_pass["weather_penalty"], 0.0)
            self.assertAlmostEqual(bd_st_pass["total_score"], round(0.45 * 50.0 + 0.55 * 90.0, 1), places=1)

            bd_st_fail = planner._build_ctos_breakdown(
                has_score=95.0,
                fbvs=50.0,
                wss=20.0,
                has_weather_filter=True,
                min_weather_threshold=70.0,
                climate_data_available=True,
                is_one_way=True,
            )
            self.assertEqual(bd_st_fail["mode"], "ONE_WAY_STYLE_FILTERED")
            self.assertAlmostEqual(bd_st_fail["weather_penalty"], 25.0, places=1)
            expected_fail = round(max(0.0, 0.45 * 50.0 + 0.55 * 20.0 - 25.0), 1)
            self.assertAlmostEqual(bd_st_fail["total_score"], expected_fail, places=1)
        finally:
            repo.close()

    def test_search_one_way_end_to_end_no_climate_with_climate_and_style_filtered(self) -> None:
        # Unknown IATA ZZZ -> ONE_WAY_NO_CLIMATE_DATA (upsert directly with explicit points)
        repo_z, _, _, planner_z = _make_live_stack([])
        try:
            repo_z.upsert_elal_bonus(
                [
                    ElAlBonusAvailability(
                        id="zzz-out-1",
                        origin_iata="TLV",
                        destination_iata="ZZZ",
                        direction="OUTBOUND",
                        flight_number="LY999",
                        operating_carrier="LY",
                        flight_date=date(2027, 7, 14),
                        departure_time_local="08:00",
                        arrival_time_local="11:00",
                        economy_award_seats=2,
                        economy_points_per_pax=15000,
                        source_url="https://www.elal.com/rbddataclients/#live",
                    )
                ],
                ttl_seconds=14400,
            )
            props_z = planner_z.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["ZZZ"],
                    "specific_departure_date": "2027-07-14",
                    "specific_return_date": "2027-07-21",
                    "flex_days_plus_minus": 0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(props_z), 1)
            self.assertEqual(props_z[0].ctos_breakdown["mode"], "ONE_WAY_NO_CLIMATE_DATA")
            self.assertEqual(props_z[0].weather_suitability_score, 0.0)
            self.assertIsNone(props_z[0].ctos_breakdown["weather_score"])
            self.assertAlmostEqual(props_z[0].combined_trip_optimization_score, props_z[0].flight_bonus_value_score, places=1)
        finally:
            repo_z.close()

        # LCA July BEACH_AND_POOL (passing) vs VIE July SNOW_AND_SKI (failing penalty)
        repo_s, _, _, planner_s = _make_live_stack(
            [
                {
                    "destination_iata": "LCA",
                    "direction": "OUTBOUND",
                    "flight_number": "LY5131",
                    "flight_date": "2027-07-14",
                    "economy_seats": 2,
                    "dep_time": "06:30",
                    "arr_time": "07:40",
                },
                {
                    "destination_iata": "VIE",
                    "direction": "OUTBOUND",
                    "flight_number": "LY361",
                    "flight_date": "2027-07-14",
                    "economy_seats": 2,
                    "dep_time": "06:30",
                    "arr_time": "09:30",
                },
            ]
        )
        try:
            beach_props = planner_s.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["LCA"],
                    "specific_departure_date": "2027-07-14",
                    "specific_return_date": "2027-07-21",
                    "flex_days_plus_minus": 0,
                    "preferred_vacation_types": ["BEACH_AND_POOL"],
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(beach_props), 1)
            self.assertEqual(beach_props[0].ctos_breakdown["mode"], "ONE_WAY_STYLE_FILTERED")
            self.assertEqual(beach_props[0].ctos_breakdown["weather_penalty"], 0.0)

            ski_props = planner_s.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["VIE"],
                    "specific_departure_date": "2027-07-14",
                    "specific_return_date": "2027-07-21",
                    "flex_days_plus_minus": 0,
                    "preferred_vacation_types": ["SNOW_AND_SKI"],
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(ski_props), 1)
            self.assertEqual(ski_props[0].ctos_breakdown["mode"], "ONE_WAY_STYLE_FILTERED")
            self.assertGreater(ski_props[0].ctos_breakdown["weather_penalty"], 0.0)
            self.assertGreaterEqual(ski_props[0].combined_trip_optimization_score, 0.0)
            self.assertLessEqual(ski_props[0].combined_trip_optimization_score, 100.0)
        finally:
            repo_s.close()


# =============================================================================
# 7. Single-Day Holiday Context & Google Flights One-Way URLs
# =============================================================================


class TestSingleDayHolidayContextAndGoogleFlightsURLs(unittest.TestCase):
    def test_single_day_holiday_context_workplace_and_moe(self) -> None:
        repo = SQLiteRepository(":memory:", auto_seed=True)
        try:
            cal = MoECalendarService(repo)
            # WORKPLACE mode: Pesach 2027-04-22 vs regular weekday 2027-05-10
            wp_pesach = cal.get_single_date_holiday_context(date(2027, 4, 22), calendar_mode="WORKPLACE")
            self.assertIn("PESACH", wp_pesach["associated_holiday_codes"])
            self.assertEqual(wp_pesach["flight_date_holiday_he"], "פסח")
            self.assertEqual(wp_pesach["flight_date_holiday_en"], "Passover")

            wp_reg = cal.get_single_date_holiday_context(date(2027, 5, 10), calendar_mode="WORKPLACE")
            self.assertEqual(wp_reg["associated_holiday_codes"], [])
            self.assertIsNone(wp_reg["flight_date_holiday_he"])
            self.assertIsNone(wp_reg["flight_date_holiday_en"])

            # MOE mode: Hanukkah 2026-12-06 (and Saturday 2026-12-12) vs regular school day 2027-05-10
            fam = _family_profile()
            moe_han = cal.get_single_date_holiday_context(
                date(2026, 12, 6), calendar_mode="MOE", profile=fam
            )
            self.assertIn("HANUKKAH", moe_han["associated_holiday_codes"])
            self.assertEqual(moe_han["flight_date_holiday_he"], "חנוכה")
            self.assertEqual(moe_han["flight_date_holiday_en"], "Hanukkah")

            moe_sat = cal.get_single_date_holiday_context(
                date(2026, 12, 12), calendar_mode="MOE", profile=fam
            )
            self.assertIn("HANUKKAH", moe_sat["associated_holiday_codes"])
            self.assertEqual(moe_sat["flight_date_holiday_he"], "חנוכה")

            moe_reg = cal.get_single_date_holiday_context(
                date(2027, 5, 10), calendar_mode="MOE", profile=fam
            )
            self.assertEqual(moe_reg["associated_holiday_codes"], [])
            self.assertIsNone(moe_reg["flight_date_holiday_he"])
        finally:
            repo.close()

    def test_google_flights_urls_one_way_round_trip_and_open_jaw(self) -> None:
        pax = _build_passenger_specs(_family_profile())

        # OUTBOUND_ONLY (family + single adult + business)
        url_out = build_elal_google_flights_url(
            origin_iata="TLV",
            dest_iata="BKK",
            return_origin_iata="BKK",
            dep_date=date(2027, 4, 20),
            ret_date=None,
            passengers=pax,
            primary_cabin="BUSINESS",
        )
        q_out = parse_qs(urlparse(url_out).query)["q"][0]
        self.assertTrue(q_out.startswith("One way flights to Bangkok from Tel Aviv on 2027-04-20"))
        self.assertIn("2 adults and 2 children", q_out)
        self.assertIn("business class", q_out)
        self.assertNotIn("through", q_out)

        url_out_1a = build_elal_google_flights_url(
            origin_iata="TLV",
            dest_iata="BKK",
            return_origin_iata="BKK",
            dep_date=date(2027, 4, 20),
            ret_date=None,
            passengers=pax,
            primary_cabin="ECONOMY",
            single_adult_only=True,
        )
        q_out_1a = parse_qs(urlparse(url_out_1a).query)["q"][0]
        self.assertIn("with 1 adult nonstop", q_out_1a)

        # INBOUND_ONLY (reversed: to Tel Aviv from Bangkok)
        url_in = build_elal_google_flights_url(
            origin_iata="TLV",
            dest_iata="BKK",
            return_origin_iata="BKK",
            dep_date=None,
            ret_date=date(2027, 4, 28),
            passengers=pax,
            primary_cabin="PREMIUM",
        )
        q_in = parse_qs(urlparse(url_in).query)["q"][0]
        self.assertTrue(q_in.startswith("One way flights to Tel Aviv from Bangkok on 2027-04-28"))
        self.assertIn("premium economy", q_in)
        self.assertNotIn("through", q_in)

        # Round-trip unchanged
        url_rt = build_elal_google_flights_url(
            origin_iata="TLV",
            dest_iata="FCO",
            return_origin_iata="FCO",
            dep_date=date(2027, 4, 20),
            ret_date=date(2027, 4, 27),
            passengers=pax,
            primary_cabin="ECONOMY",
        )
        q_rt = parse_qs(urlparse(url_rt).query)["q"][0]
        self.assertTrue(
            q_rt.startswith("Flights to Rome from Tel Aviv on 2027-04-20 through 2027-04-27")
        )

        # Open-Jaw unchanged
        url_oj = build_elal_google_flights_url(
            origin_iata="TLV",
            dest_iata="MXP",
            return_origin_iata="FCO",
            dep_date=date(2027, 4, 20),
            ret_date=date(2027, 4, 27),
            passengers=pax,
            primary_cabin="ECONOMY",
        )
        q_oj = parse_qs(urlparse(url_oj).query)["q"][0]
        self.assertTrue(q_oj.startswith("One way flights to Milan from Tel Aviv on 2027-04-20"))


# =============================================================================
# 8. Persistence, max_workdays_off Filter & HTTP Endpoint Telemetry
# =============================================================================


class TestPersistenceFilterAndEndpoints(unittest.TestCase):
    def test_max_workdays_off_keeps_flexible_one_way_and_filters_overbudget_rt(self) -> None:
        # 2027-05-09 (Sun) -> 2027-05-16 (Sun) = 5 regular workdays (exceeds max_workdays_off=2.0 & 0.0)
        # Part A: Over-budget RT pair (FCO OUT + FCO IN) -> rejected and NEVER shattered into fake one-ways
        repo_rt, _, _, planner_rt = _make_live_stack(
            [
                {
                    "destination_iata": "FCO",
                    "direction": "OUTBOUND",
                    "flight_number": "LY381",
                    "flight_date": "2027-05-09",
                    "economy_seats": 2,
                    "dep_time": "06:30",
                    "arr_time": "09:15",
                },
                {
                    "destination_iata": "FCO",
                    "direction": "INBOUND",
                    "flight_number": "LY382",
                    "flight_date": "2027-05-16",
                    "economy_seats": 2,
                    "dep_time": "11:00",
                    "arr_time": "15:25",
                },
            ]
        )
        try:
            for budget in (2.0, 0.0):
                res_empty = planner_rt.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["FCO"],
                        "specific_departure_date": "2027-05-09",
                        "specific_return_date": "2027-05-16",
                        "flex_days_plus_minus": 0,
                        "max_workdays_off": budget,
                    },
                    profile=_couple_profile(),
                    persist_results=False,
                )
                self.assertEqual(res_empty, [], f"Over-budget RT must not shatter for max_workdays_off={budget}")
                self.assertTrue(planner_rt.last_workdays_budget_exceeded)
        finally:
            repo_rt.close()

        # Part B: Flexible unpaired one-way (BKK OUTBOUND_ONLY) -> survives max_workdays_off=2.0 & 0.0
        repo_ow, _, _, planner_ow = _make_live_stack(
            [
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-05-09",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                }
            ]
        )
        try:
            for budget in (2.0, 0.0):
                res_ow = planner_ow.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["BKK"],
                        "specific_departure_date": "2027-05-09",
                        "specific_return_date": "2027-05-16",
                        "flex_days_plus_minus": 0,
                        "max_workdays_off": budget,
                    },
                    profile=_couple_profile(),
                    persist_results=False,
                )
                self.assertEqual(len(res_ow), 1)
                self.assertTrue(res_ow[0].is_one_way)
                self.assertEqual(res_ow[0].one_way_direction, "OUTBOUND")
                self.assertIsNotNone(res_ow[0].itinerary)
                assert res_ow[0].itinerary is not None
                self.assertEqual(res_ow[0].itinerary.outbound_legs[0].flight_number, "LY081")
                self.assertIsNone(res_ow[0].workplace_vacation_days_cost)
                self.assertFalse(planner_ow.last_workdays_budget_exceeded)
        finally:
            repo_ow.close()

        # Part C: Combined over-budget RT (FCO) + unpaired one-way (BKK) under max_workdays_off=0.0
        # -> FCO RT rejected & not shattered, BKK flexible one-way survives!
        repo_mix, _, _, planner_mix = _make_live_stack(
            [
                {
                    "destination_iata": "FCO",
                    "direction": "OUTBOUND",
                    "flight_number": "LY381",
                    "flight_date": "2027-05-09",
                    "economy_seats": 2,
                    "dep_time": "06:30",
                    "arr_time": "09:15",
                },
                {
                    "destination_iata": "FCO",
                    "direction": "INBOUND",
                    "flight_number": "LY382",
                    "flight_date": "2027-05-16",
                    "economy_seats": 2,
                    "dep_time": "11:00",
                    "arr_time": "15:25",
                },
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-05-09",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                },
            ]
        )
        try:
            res_mix = planner_mix.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["FCO", "BKK"],
                    "specific_departure_date": "2027-05-09",
                    "specific_return_date": "2027-05-16",
                    "flex_days_plus_minus": 0,
                    "max_workdays_off": 0.0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(res_mix), 1)
            self.assertTrue(res_mix[0].is_one_way)
            assert res_mix[0].itinerary is not None
            self.assertEqual(res_mix[0].itinerary.destination_iata, "BKK")
            self.assertEqual(res_mix[0].itinerary.outbound_legs[0].flight_number, "LY081")
            self.assertIsNone(res_mix[0].workplace_vacation_days_cost)
            self.assertFalse(planner_mix.last_workdays_budget_exceeded)
        finally:
            repo_mix.close()

        # Part D: Pesach holiday mode with max_workdays_off=2.0 keeps flexible one-way
        repo2, _, _, planner2 = _make_live_stack(
            [
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-04-22",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                }
            ]
        )
        try:
            res_ok = planner2.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["BKK"],
                    "direct_holiday_code": "PESACH",
                    "direct_target_year": 2027,
                    "max_workdays_off": 2.0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(res_ok), 1)
            self.assertTrue(res_ok[0].is_one_way)
            self.assertIsNone(res_ok[0].workplace_vacation_days_cost)
            self.assertFalse(planner2.last_workdays_budget_exceeded)
        finally:
            repo2.close()

    def test_persist_results_round_trips_both_one_way_directions_in_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "persist_ow.db"
            repo = SQLiteRepository(db_path, auto_seed=False)
            try:
                cal = MoECalendarService(repo)
                adapter = ElAlRbdDataClientAdapter(repo)
                adapter.parse_and_import_external_rbd_payload(
                    [
                        {
                            "destination_iata": "BKK",
                            "direction": "OUTBOUND",
                            "flight_number": "LY081",
                            "flight_date": "2027-04-22",
                            "economy_seats": 2,
                            "dep_time": "22:55",
                            "arr_time": "13:50",
                        },
                        {
                            "destination_iata": "FCO",
                            "direction": "INBOUND",
                            "flight_number": "LY386",
                            "flight_date": "2027-04-27",
                            "economy_seats": 2,
                            "dep_time": "10:15",
                            "arr_time": "14:40",
                        },
                    ]
                )
                planner = BonusVacationPlannerService(
                    repository=repo,
                    calendar_service=cal,
                    maximizer=VacationMaximizerEngine(cal),
                    elal_adapter=adapter,
                    commercial_adapter=AllAirlinesSearchAdapter(repo),
                )
                prof = _couple_profile()
                repo.save_profile(prof)
                saved = planner.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["BKK", "FCO"],
                        "specific_departure_date": "2027-04-22",
                        "specific_return_date": "2027-04-27",
                        "flex_days_plus_minus": 0,
                    },
                    profile=prof,
                    persist_results=True,
                )
                self.assertEqual(len(saved), 2)
                by_cov = {p.itinerary.bonus_direction_coverage: p for p in saved}
                self.assertIn("OUTBOUND_ONLY", by_cov)
                self.assertIn("INBOUND_ONLY", by_cov)

                # Reload via get_proposal_by_id & get_cached_itineraries
                reloaded_out = repo.get_proposal_by_id(by_cov["OUTBOUND_ONLY"].id)
                reloaded_in = repo.get_proposal_by_id(by_cov["INBOUND_ONLY"].id)
                assert reloaded_out is not None and reloaded_in is not None
                self.assertTrue(reloaded_out.is_one_way)
                self.assertEqual(reloaded_out.one_way_direction, "OUTBOUND")
                self.assertEqual(reloaded_out.flight_date, date(2027, 4, 22))
                self.assertEqual(reloaded_out.flight_date_holiday_he, "פסח")
                self.assertEqual(reloaded_out.flight_date_holiday_en, "Passover")
                self.assertIsNone(reloaded_out.workplace_vacation_days_cost)

                self.assertTrue(reloaded_in.is_one_way)
                self.assertEqual(reloaded_in.one_way_direction, "INBOUND")
                self.assertEqual(reloaded_in.flight_date, date(2027, 4, 27))
                self.assertEqual(reloaded_in.itinerary.bonus_direction_coverage, "INBOUND_ONLY")
                self.assertIsNone(reloaded_in.itinerary.departure_date)
                self.assertIsNone(reloaded_in.itinerary.trip_nights)

                cached_itins = repo.get_cached_itineraries(include_expired=True)
                self.assertEqual(len(cached_itins), 2)
                # Chronological COALESCE(departure_date, return_date) ordering: 2027-04-22 before 2027-04-27
                self.assertEqual(cached_itins[0].flight_date, date(2027, 4, 22))
                self.assertEqual(cached_itins[1].flight_date, date(2027, 4, 27))
            finally:
                repo.close()

    def test_http_search_inbound_only_returns_contract_1_and_records_travel_month(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "http_ow.db"
            client = VacationPlannerTestClient(db_path=str(db_path))
            try:
                # Replace seeded rows with single live INBOUND_ONLY flight
                with client.router.repository.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability")
                client.router.elal_adapter.parse_and_import_external_rbd_payload(
                    [
                        {
                            "destination_iata": "BKK",
                            "direction": "INBOUND",
                            "flight_number": "LY082",
                            "flight_date": "2027-04-28",
                            "economy_seats": 2,
                            "dep_time": "23:55",
                            "arr_time": "06:10",
                        }
                    ]
                )
                resp = client.post(
                    "/api/v1/vacations/search",
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
                        ),
                        "Accept-Language": "he-IL,he;q=0.9",
                    },
                    json={
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["BKK"],
                        "specific_departure_date": "2027-04-20",
                        "specific_return_date": "2027-04-28",
                        "flex_days_plus_minus": 0,
                    },
                )
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertEqual(body["count"], 1)
                prop = body["proposals"][0]
                it = prop["itinerary"]

                # Contract 1 JSON checks
                self.assertTrue(prop["is_one_way"])
                self.assertEqual(prop["one_way_direction"], "INBOUND")
                self.assertEqual(prop["flight_date"], "2027-04-28")
                self.assertIsNone(prop["trip_calendar_days"])
                self.assertIsNone(prop["workplace_vacation_days_cost"])
                self.assertFalse(prop["is_zero_workday_trip"])
                self.assertEqual(prop["ctos_breakdown"]["mode"], "ONE_WAY_WITH_CLIMATE")
                self.assertEqual(prop["ctos_breakdown"]["calendar_weight"], 0.0)
                self.assertIsNone(prop["ctos_breakdown"]["calendar_score"])

                self.assertTrue(it["is_one_way"])
                self.assertEqual(it["one_way_direction"], "INBOUND")
                self.assertEqual(it["flight_date"], "2027-04-28")
                self.assertEqual(it["bonus_direction_coverage"], "INBOUND_ONLY")
                self.assertIsNone(it["departure_date"])
                self.assertEqual(it["return_date"], "2027-04-28")
                self.assertIsNone(it["trip_nights"])
                self.assertEqual(it["outbound_legs"], [])
                self.assertEqual(len(it["inbound_legs"]), 1)
                self.assertEqual(it["inbound_legs"][0]["flight_number"], "LY082")
                self.assertIn("One+way+flights+to+Tel+Aviv+from+Bangkok", it["elal_google_flights_url"])

                # usage_events recorded derived_travel_month == "2027-04"
                with client.router.repository.connection() as conn:
                    row = conn.execute(
                        "SELECT travel_month, bonus_results_count FROM usage_events WHERE event_type = 'search_executed' ORDER BY id DESC LIMIT 1"
                    ).fetchone()
                    self.assertIsNotNone(row)
                    self.assertEqual(row["travel_month"], "2027-04")
                    self.assertEqual(row["bonus_results_count"], 1)
            finally:
                client.router.repository.close()


# =============================================================================
# 9. Iteration 2 Remediation Regression Tests (Challenger Bugs 1–5)
# =============================================================================


class TestIteration2RemediationRegressions(unittest.TestCase):
    def test_bug1_multi_holiday_and_full_year_holiday_direct_intent_exclude_non_holiday_dates(
        self,
    ) -> None:
        # Seed Hanukkah (2026-12-08), non-holiday (2027-02-15), Pesach (2027-04-22),
        # and pre-Yom-Kippur (2026-09-17, 4 nights before YK 2026-09-21).
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2026-09-17",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                },
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2026-12-08",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                },
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-02-15",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                },
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-04-22",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                },
            ]
        )
        try:
            # Multi-holiday: HANUKKAH + PESACH (direct_holiday_code=None)
            multi_props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["BKK"],
                    "direct_holiday_code": None,
                    "target_holiday_codes": ["HANUKKAH", "PESACH"],
                    "school_year": "2026-2027",
                },
                profile=_family_profile(),
                persist_results=False,
            )
            multi_dates = sorted(
                p.itinerary.flight_date for p in multi_props if p.itinerary is not None
            )
            self.assertEqual(
                multi_dates,
                [date(2026, 12, 8), date(2027, 4, 22)],
                f"Non-holiday or out-of-scope date leaked into multi-holiday query: {multi_dates}",
            )

            # Full school year: target_holiday_codes=[] (direct_holiday_code=None)
            full_props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["BKK"],
                    "direct_holiday_code": None,
                    "target_holiday_codes": [],
                    "school_year": "2026-2027",
                },
                profile=_family_profile(),
                persist_results=False,
            )
            full_dates = {
                p.itinerary.flight_date for p in full_props if p.itinerary is not None
            }
            self.assertIn(date(2026, 12, 8), full_dates)
            self.assertIn(date(2027, 4, 22), full_dates)
            self.assertNotIn(date(2027, 2, 15), full_dates)

            # Single-holiday YOM_KIPPUR_SUKKOT (min=4, max=4) MUST still rescue 2026-09-17
            yk_props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["BKK"],
                    "direct_holiday_code": "YOM_KIPPUR_SUKKOT",
                    "direct_target_year": 2026,
                    "min_trip_nights": 4,
                    "max_trip_nights": 4,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            yk_dates = [
                p.itinerary.flight_date for p in yk_props if p.itinerary is not None
            ]
            self.assertEqual(yk_dates, [date(2026, 9, 17)])
        finally:
            repo.close()

    def test_bug2_hard_threshold_preserves_passing_one_way_when_open_jaw_parent_fails(
        self,
    ) -> None:
        # MXP (ski WSS ~81.5) + FCO (ski WSS 0.0) form Open-Jaw MXP->FCO (averaged WSS ~40.8 < 70).
        # ZRH, GVA, MUC also pass ski WSS >= 70.0.
        # MXP OUTBOUND_ONLY MUST survive when HARD_THRESHOLD drops failing Open-Jaw MXP->FCO.
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "MXP",
                    "direction": "OUTBOUND",
                    "flight_number": "LY387",
                    "flight_date": "2027-01-14",
                    "economy_seats": 2,
                    "dep_time": "06:30",
                    "arr_time": "09:40",
                },
                {
                    "destination_iata": "FCO",
                    "direction": "INBOUND",
                    "flight_number": "LY384",
                    "flight_date": "2027-01-21",
                    "economy_seats": 2,
                    "dep_time": "10:15",
                    "arr_time": "14:40",
                },
                {
                    "destination_iata": "ZRH",
                    "direction": "OUTBOUND",
                    "flight_number": "LY347",
                    "flight_date": "2027-01-14",
                    "economy_seats": 2,
                    "dep_time": "07:00",
                    "arr_time": "10:20",
                },
                {
                    "destination_iata": "GVA",
                    "direction": "OUTBOUND",
                    "flight_number": "LY345",
                    "flight_date": "2027-01-14",
                    "economy_seats": 2,
                    "dep_time": "07:15",
                    "arr_time": "10:45",
                },
                {
                    "destination_iata": "MUC",
                    "direction": "OUTBOUND",
                    "flight_number": "LY353",
                    "flight_date": "2027-01-14",
                    "economy_seats": 2,
                    "dep_time": "06:45",
                    "arr_time": "09:50",
                },
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["MXP", "FCO", "ZRH", "GVA", "MUC"],
                    "specific_departure_date": "2027-01-14",
                    "specific_return_date": "2027-01-21",
                    "flex_days_plus_minus": 0,
                    "preferred_vacation_types": ["SNOW_AND_SKI"],
                    "weather_filter_mode": "HARD_THRESHOLD",
                    "min_weather_suitability_score": 70.0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            dests = {p.itinerary.destination_iata for p in props if p.itinerary is not None}
            self.assertEqual(dests, {"MXP", "ZRH", "GVA", "MUC"})
            mxp_props = [p for p in props if p.itinerary and p.itinerary.destination_iata == "MXP"]
            self.assertEqual(len(mxp_props), 1)
            self.assertTrue(mxp_props[0].is_one_way)
            self.assertEqual(mxp_props[0].itinerary.bonus_direction_coverage, "OUTBOUND_ONLY")
            self.assertGreaterEqual(mxp_props[0].weather_suitability_score, 70.0)
            # Failing FCO and Open-Jaw MXP->FCO are dropped
            self.assertNotIn("FCO", dests)
        finally:
            repo.close()

        # Passing RT + its suppressed one-way legs must count as 1 option (not 3) toward >= 3
        repo2, _, _, planner2 = _make_live_stack(
            [
                {
                    "destination_iata": "ZRH",
                    "direction": "OUTBOUND",
                    "flight_number": "LY347",
                    "flight_date": "2027-01-14",
                    "economy_seats": 2,
                    "dep_time": "07:00",
                    "arr_time": "10:20",
                },
                {
                    "destination_iata": "ZRH",
                    "direction": "INBOUND",
                    "flight_number": "LY348",
                    "flight_date": "2027-01-21",
                    "economy_seats": 2,
                    "dep_time": "11:30",
                    "arr_time": "16:30",
                },
                {
                    "destination_iata": "FCO",
                    "direction": "OUTBOUND",
                    "flight_number": "LY385",
                    "flight_date": "2027-01-14",
                    "economy_seats": 2,
                    "dep_time": "06:00",
                    "arr_time": "08:45",
                },
                {
                    "destination_iata": "FCO",
                    "direction": "INBOUND",
                    "flight_number": "LY386",
                    "flight_date": "2027-01-21",
                    "economy_seats": 2,
                    "dep_time": "10:15",
                    "arr_time": "14:40",
                },
            ]
        )
        try:
            props2 = planner2.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["ZRH", "FCO"],
                    "specific_departure_date": "2027-01-14",
                    "specific_return_date": "2027-01-21",
                    "flex_days_plus_minus": 0,
                    "preferred_vacation_types": ["SNOW_AND_SKI"],
                    "weather_filter_mode": "HARD_THRESHOLD",
                    "min_weather_suitability_score": 70.0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            # Only 1 passing RT (< 3), so graceful fallback activates and suppresses paired OW legs
            self.assertIsNotNone(planner2.last_weather_fallback_message_en)
            self.assertEqual(len(props2), 2)
            self.assertTrue(all(not p.is_one_way for p in props2))
        finally:
            repo2.close()

    def test_bug3_multi_flight_same_day_prefers_preferred_cabin_over_higher_total_seats(
        self,
    ) -> None:
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "LHR",
                    "direction": "OUTBOUND",
                    "flight_number": "LY315",
                    "flight_date": "2027-04-22",
                    "economy_seats": 0,
                    "premium_seats": 0,
                    "business_seats": 4,
                    "dep_time": "09:05",
                    "arr_time": "12:15",
                },
                {
                    "destination_iata": "LHR",
                    "direction": "OUTBOUND",
                    "flight_number": "LY317",
                    "flight_date": "2027-04-22",
                    "economy_seats": 2,
                    "premium_seats": 0,
                    "business_seats": 0,
                    "dep_time": "16:30",
                    "arr_time": "19:45",
                },
            ]
        )
        try:
            econ_props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["LHR"],
                    "direct_holiday_code": "PESACH",
                    "direct_target_year": 2027,
                    "preferred_cabins": ["ECONOMY"],
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(econ_props), 1)
            it_e = econ_props[0].itinerary
            assert it_e is not None
            self.assertTrue(it_e.is_one_way)
            self.assertEqual(it_e.bonus_direction_coverage, "OUTBOUND_ONLY")
            self.assertEqual(it_e.outbound_legs[0].flight_number, "LY317")
            self.assertEqual(it_e.primary_cabin, "ECONOMY")

            biz_props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["LHR"],
                    "direct_holiday_code": "PESACH",
                    "direct_target_year": 2027,
                    "preferred_cabins": ["BUSINESS"],
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(biz_props), 1)
            it_b = biz_props[0].itinerary
            assert it_b is not None
            self.assertEqual(it_b.outbound_legs[0].flight_number, "LY315")
            self.assertEqual(it_b.primary_cabin, "BUSINESS")
        finally:
            repo.close()

    def test_bug4_sqlite_reload_preserves_merged_holidays_for_workplace_and_moe_one_way(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "bug4_reload.db"
            repo = SQLiteRepository(db_path, auto_seed=False)
            try:
                cal = MoECalendarService(repo)
                adapter = ElAlRbdDataClientAdapter(repo)
                adapter.parse_and_import_external_rbd_payload(
                    [
                        {
                            "destination_iata": "BKK",
                            "direction": "OUTBOUND",
                            "flight_number": "LY081",
                            "flight_date": "2027-04-22",
                            "economy_seats": 2,
                            "dep_time": "22:55",
                            "arr_time": "13:50",
                        },
                        {
                            "destination_iata": "ATH",
                            "direction": "OUTBOUND",
                            "flight_number": "LY541",
                            "flight_date": "2026-12-08",
                            "economy_seats": 4,
                            "dep_time": "07:00",
                            "arr_time": "09:15",
                        },
                    ]
                )
                planner = BonusVacationPlannerService(
                    repository=repo,
                    calendar_service=cal,
                    maximizer=VacationMaximizerEngine(cal),
                    elal_adapter=adapter,
                    commercial_adapter=AllAirlinesSearchAdapter(repo),
                )
                wp_prof = _couple_profile()
                moe_prof = _family_profile()
                repo.save_profile(wp_prof)
                repo.save_profile(moe_prof)

                # WORKPLACE Pesach (2027-04-22)
                wp_saved = planner.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["BKK"],
                        "specific_departure_date": "2027-04-22",
                        "specific_return_date": "2027-04-27",
                        "flex_days_plus_minus": 0,
                    },
                    profile=wp_prof,
                    persist_results=True,
                )
                self.assertEqual(len(wp_saved), 1)
                reloaded_wp = repo.get_proposal_by_id(wp_saved[0].id)
                assert reloaded_wp is not None
                self.assertTrue(reloaded_wp.is_one_way)
                self.assertEqual(reloaded_wp.flight_date, date(2027, 4, 22))
                self.assertEqual(len(reloaded_wp.merged_holidays), 1)
                self.assertEqual(reloaded_wp.merged_holidays[0]["code"], "PESACH")
                self.assertEqual(reloaded_wp.flight_date_holiday_he, "פסח")
                self.assertEqual(reloaded_wp.flight_date_holiday_en, "Passover")
                # ctos_breakdown keys strictly match Contract 1 (no extra injected keys)
                self.assertEqual(
                    set(reloaded_wp.ctos_breakdown.keys()),
                    set(wp_saved[0].ctos_breakdown.keys()),
                )

                # MOE Hanukkah (2026-12-08 — MoE-only holiday not in workplace statutory list)
                moe_saved = planner.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["ATH"],
                        "specific_departure_date": "2026-12-08",
                        "specific_return_date": "2026-12-13",
                        "flex_days_plus_minus": 0,
                    },
                    profile=moe_prof,
                    persist_results=True,
                )
                self.assertEqual(len(moe_saved), 1)
                reloaded_moe = repo.get_proposal_by_id(moe_saved[0].id)
                assert reloaded_moe is not None
                self.assertTrue(reloaded_moe.is_one_way)
                self.assertEqual(reloaded_moe.flight_date, date(2026, 12, 8))
                self.assertEqual(len(reloaded_moe.merged_holidays), 1)
                self.assertEqual(reloaded_moe.merged_holidays[0]["code"], "HANUKKAH")
                self.assertEqual(reloaded_moe.merged_holidays[0]["short_name_he"], "חנוכה")
                self.assertEqual(reloaded_moe.merged_holidays[0]["short_name_en"], "Hanukkah")
                self.assertEqual(reloaded_moe.flight_date_holiday_he, "חנוכה")
                self.assertEqual(reloaded_moe.flight_date_holiday_en, "Hanukkah")
            finally:
                repo.close()

    def test_bug5_parse_optional_date_handles_whitespace_only_strings(self) -> None:
        self.assertIsNone(_parse_optional_date(None))
        self.assertIsNone(_parse_optional_date(""))
        self.assertIsNone(_parse_optional_date("   "))
        self.assertIsNone(_parse_optional_date("\t\n "))
        self.assertEqual(_parse_optional_date(" 2027-04-22 "), date(2027, 4, 22))

        it = FlightItinerary.from_dict(
            {
                "destination_iata": "BKK",
                "return_origin_iata": "BKK",
                "departure_date": "   ",
                "return_date": "2027-04-28",
                "bonus_direction_coverage": "INBOUND_ONLY",
            }
        )
        self.assertTrue(it.is_one_way)
        self.assertIsNone(it.departure_date)
        self.assertEqual(it.return_date, date(2027, 4, 28))
        self.assertIsNone(it.trip_nights)


# =============================================================================
# 11. M4.2 Regressions: max_workdays_off=0, Multi-Flight Same Date & Live Import
# =============================================================================


class TestM42WorkdaysZeroMultiFlightAndLiveImportRegressions(unittest.TestCase):
    def test_max_workdays_off_zero_preserves_genuine_zero_workday_rt_and_unpaired_one_way(
        self,
    ) -> None:
        # PESACH 2027 (min_trip_nights=2..10, max_workdays_off=0.0):
        # - FCO 2027-04-22..2027-04-24 = genuine 0-workday RT -> survives
        # - MAD 2027-04-20..2027-04-27 = over-budget RT -> rejected & NOT shattered
        # - BKK 2027-04-26 OUTBOUND_ONLY = unpaired flexible one-way -> survives
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "FCO",
                    "direction": "OUTBOUND",
                    "flight_number": "LY381",
                    "flight_date": "2027-04-22",
                    "economy_seats": 2,
                    "dep_time": "06:30",
                    "arr_time": "09:15",
                },
                {
                    "destination_iata": "FCO",
                    "direction": "INBOUND",
                    "flight_number": "LY382",
                    "flight_date": "2027-04-24",
                    "economy_seats": 2,
                    "dep_time": "21:45",
                    "arr_time": "01:15",
                },
                {
                    "destination_iata": "MAD",
                    "direction": "OUTBOUND",
                    "flight_number": "LY395",
                    "flight_date": "2027-04-20",
                    "economy_seats": 2,
                    "dep_time": "06:30",
                    "arr_time": "10:45",
                },
                {
                    "destination_iata": "MAD",
                    "direction": "INBOUND",
                    "flight_number": "LY396",
                    "flight_date": "2027-04-27",
                    "economy_seats": 2,
                    "dep_time": "12:15",
                    "arr_time": "18:05",
                },
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-04-26",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                },
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["FCO", "MAD", "BKK"],
                    "direct_holiday_code": "PESACH",
                    "direct_target_year": 2027,
                    "min_trip_nights": 2,
                    "max_trip_nights": 10,
                    "max_workdays_off": 0.0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            dests = [p.itinerary.destination_iata for p in props if p.itinerary is not None]
            self.assertNotIn("MAD", dests, "Over-budget MAD RT must be rejected and not shattered")
            self.assertIn("FCO", dests, "Genuine 0-workday FCO RT must survive")
            self.assertIn("BKK", dests, "Unpaired flexible BKK one-way must survive")
            fco_props = [p for p in props if p.itinerary and p.itinerary.destination_iata == "FCO"]
            bkk_props = [p for p in props if p.itinerary and p.itinerary.destination_iata == "BKK"]
            self.assertEqual(len(fco_props), 1)
            self.assertFalse(fco_props[0].is_one_way)
            self.assertEqual(float(fco_props[0].workplace_vacation_days_cost or 0.0), 0.0)
            self.assertEqual(len(bkk_props), 1)
            self.assertTrue(bkk_props[0].is_one_way)
            self.assertIsNone(bkk_props[0].workplace_vacation_days_cost)
            self.assertFalse(planner.last_workdays_budget_exceeded)
        finally:
            repo.close()

    def test_two_and_three_distinct_one_way_flights_same_date_all_preserved_without_trip_length_dup(
        self,
    ) -> None:
        # Three distinct BKK INBOUND flights on 2027-10-19 (Sukkot 2027)
        base_rows = [
            {
                "destination_iata": "BKK",
                "direction": "INBOUND",
                "flight_number": "LY082",
                "flight_date": "2027-10-19",
                "economy_seats": 2,
                "dep_time": "00:30",
                "arr_time": "07:10",
            },
            {
                "destination_iata": "BKK",
                "direction": "INBOUND",
                "flight_number": "LY084",
                "flight_date": "2027-10-19",
                "economy_seats": 2,
                "dep_time": "14:20",
                "arr_time": "21:00",
            },
            {
                "destination_iata": "BKK",
                "direction": "INBOUND",
                "flight_number": "LY086",
                "flight_date": "2027-10-19",
                "economy_seats": 2,
                "dep_time": "23:15",
                "arr_time": "05:55",
            },
        ]
        for subset_size, expected_nums in (
            (2, ["LY082", "LY084"]),
            (3, ["LY082", "LY084", "LY086"]),
        ):
            repo, _, _, planner = _make_live_stack(base_rows[:subset_size])
            try:
                # 1. Holiday mode across multiple trip lengths (3..12 nights) -> exact count, 0 trip-length dups
                res_hol = planner.search_vacations(
                    {
                        "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["BKK"],
                        "direct_holiday_code": "SUKKOT",
                        "direct_target_year": 2027,
                        "min_trip_nights": 3,
                        "max_trip_nights": 12,
                    },
                    profile=_couple_profile(),
                    persist_results=False,
                )
                hol_nums = sorted(
                    p.itinerary.inbound_legs[0].flight_number
                    for p in res_hol
                    if p.itinerary is not None and p.itinerary.inbound_legs
                )
                self.assertEqual(hol_nums, expected_nums)
                self.assertEqual(len(res_hol), subset_size)

                # 2. SPECIFIC_DATES mode (default budget)
                res_spec = planner.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["BKK"],
                        "specific_departure_date": "2027-10-14",
                        "specific_return_date": "2027-10-19",
                        "flex_days_plus_minus": 0,
                    },
                    profile=_couple_profile(),
                    persist_results=False,
                )
                spec_nums = sorted(
                    p.itinerary.inbound_legs[0].flight_number
                    for p in res_spec
                    if p.itinerary is not None and p.itinerary.inbound_legs
                )
                self.assertEqual(spec_nums, expected_nums)
                self.assertEqual(len(res_spec), subset_size)

                # 3. Under max_workdays_off=0.0 (Layer 2 only anchor path)
                res_zero = planner.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["BKK"],
                        "specific_departure_date": "2027-10-14",
                        "specific_return_date": "2027-10-19",
                        "flex_days_plus_minus": 0,
                        "max_workdays_off": 0.0,
                    },
                    profile=_couple_profile(),
                    persist_results=False,
                )
                zero_nums = sorted(
                    p.itinerary.inbound_legs[0].flight_number
                    for p in res_zero
                    if p.itinerary is not None and p.itinerary.inbound_legs
                )
                self.assertEqual(zero_nums, expected_nums)
                self.assertEqual(len(res_zero), subset_size)
                self.assertFalse(planner.last_workdays_budget_exceeded)
            finally:
                repo.close()

    def test_same_flight_number_multi_cabin_and_duplicate_rows_dedup_respecting_cabin_preference(
        self,
    ) -> None:
        # Part A: Single flight row with Economy + Premium + Business -> 1 card per preferred cabin filter
        repo_a, _, _, planner_a = _make_live_stack(
            [
                {
                    "destination_iata": "BKK",
                    "direction": "INBOUND",
                    "flight_number": "LY084",
                    "flight_date": "2027-10-19",
                    "economy_seats": 2,
                    "premium_seats": 2,
                    "business_seats": 2,
                    "dep_time": "14:20",
                    "arr_time": "21:00",
                }
            ]
        )
        try:
            for pref_cabs, expected_cab in (
                (["ECONOMY", "PREMIUM", "BUSINESS"], "ECONOMY"),
                (["BUSINESS"], "BUSINESS"),
            ):
                props = planner_a.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["BKK"],
                        "specific_departure_date": "2027-10-14",
                        "specific_return_date": "2027-10-19",
                        "flex_days_plus_minus": 0,
                        "preferred_cabins": pref_cabs,
                    },
                    profile=_couple_profile(),
                    persist_results=False,
                )
                self.assertEqual(len(props), 1)
                assert props[0].itinerary is not None
                self.assertEqual(props[0].itinerary.inbound_legs[0].flight_number, "LY084")
                self.assertEqual(props[0].itinerary.primary_cabin, expected_cab)
        finally:
            repo_a.close()

        # Part B: Two duplicate SQLite rows for the SAME flight number (one Economy, one Business)
        # -> deduplicates to 1 card and honors preferred_cabins!
        repo_b, _, _, planner_b = _make_live_stack([])
        try:
            row_econ = ElAlBonusAvailability(
                id="LY084_2027-10-19_econ",
                origin_iata="BKK",
                destination_iata="TLV",
                flight_date=date(2027, 10, 19),
                direction="INBOUND",
                flight_number="LY084",
                operating_carrier="LY",
                departure_time_local="14:20",
                arrival_time_local="21:00",
                economy_award_seats=2,
                economy_seats_is_two_plus=True,
                premium_award_seats=0,
                business_award_seats=0,
                economy_points_per_pax=35000,
                premium_points_per_pax=None,
                business_points_per_pax=None,
                taxes_usd_per_pax=95.0,
                source_url="https://www.elal.com/rbd#live",
                fetched_at="2026-12-02T00:00:00Z",
                expires_at="2028-12-02T00:00:00Z",
            )
            row_biz = ElAlBonusAvailability(
                id="LY084_2027-10-19_biz",
                origin_iata="BKK",
                destination_iata="TLV",
                flight_date=date(2027, 10, 19),
                direction="INBOUND",
                flight_number="LY084",
                operating_carrier="LY",
                departure_time_local="14:20",
                arrival_time_local="21:00",
                economy_award_seats=0,
                premium_award_seats=0,
                business_award_seats=2,
                business_seats_is_two_plus=True,
                economy_points_per_pax=0,
                premium_points_per_pax=None,
                business_points_per_pax=90000,
                taxes_usd_per_pax=95.0,
                source_url="https://www.elal.com/rbd#live",
                fetched_at="2026-12-02T00:00:00Z",
                expires_at="2028-12-02T00:00:00Z",
            )
            repo_b.upsert_elal_bonus([row_econ, row_biz], ttl_seconds=86400 * 365)

            for pref_cabs, expected_cab in (
                (["ECONOMY"], "ECONOMY"),
                (["BUSINESS"], "BUSINESS"),
            ):
                props = planner_b.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["BKK"],
                        "specific_departure_date": "2027-10-14",
                        "specific_return_date": "2027-10-19",
                        "flex_days_plus_minus": 0,
                        "preferred_cabins": pref_cabs,
                    },
                    profile=_couple_profile(),
                    persist_results=False,
                )
                self.assertEqual(len(props), 1)
                assert props[0].itinerary is not None
                self.assertEqual(props[0].itinerary.inbound_legs[0].flight_number, "LY084")
                self.assertEqual(props[0].itinerary.primary_cabin, expected_cab)
        finally:
            repo_b.close()

    def test_partial_paired_ids_suppresses_paired_flight_while_preserving_second_same_date_flight(
        self,
    ) -> None:
        # LY081 (OUT 2027-10-14) + LY082 (IN 2027-10-19) -> RT BOTH_DIRECTIONS
        # LY084 (IN 2027-10-19) -> second distinct flight on same date -> preserved as INBOUND_ONLY!
        # LY082 must NOT leak as INBOUND_ONLY.
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "BKK",
                    "direction": "OUTBOUND",
                    "flight_number": "LY081",
                    "flight_date": "2027-10-14",
                    "economy_seats": 2,
                    "dep_time": "22:55",
                    "arr_time": "13:50",
                },
                {
                    "destination_iata": "BKK",
                    "direction": "INBOUND",
                    "flight_number": "LY082",
                    "flight_date": "2027-10-19",
                    "economy_seats": 2,
                    "dep_time": "00:30",
                    "arr_time": "07:10",
                },
                {
                    "destination_iata": "BKK",
                    "direction": "INBOUND",
                    "flight_number": "LY084",
                    "flight_date": "2027-10-19",
                    "economy_seats": 2,
                    "dep_time": "14:20",
                    "arr_time": "21:00",
                },
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["BKK"],
                    "specific_departure_date": "2027-10-14",
                    "specific_return_date": "2027-10-19",
                    "flex_days_plus_minus": 0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            rt_props = [
                p
                for p in props
                if p.itinerary is not None
                and p.itinerary.bonus_direction_coverage == "BOTH_DIRECTIONS"
            ]
            ow_in_props = [
                p
                for p in props
                if p.itinerary is not None
                and p.itinerary.bonus_direction_coverage == "INBOUND_ONLY"
            ]
            self.assertEqual(len(rt_props), 1)
            assert rt_props[0].itinerary is not None
            self.assertEqual(rt_props[0].itinerary.outbound_legs[0].flight_number, "LY081")
            self.assertEqual(rt_props[0].itinerary.inbound_legs[0].flight_number, "LY082")

            self.assertEqual(len(ow_in_props), 1)
            assert ow_in_props[0].itinerary is not None
            self.assertEqual(ow_in_props[0].itinerary.inbound_legs[0].flight_number, "LY084")
        finally:
            repo.close()

    def test_max_workdays_off_zero_with_yom_kippur_opposite_endpoint_still_rescues_open_one_way(
        self,
    ) -> None:
        # 2027-10-11 is Yom Kippur (TLV closed); 2027-10-14 is open.
        # Even with max_workdays_off=0.0, FCO INBOUND on 2027-10-14 must still be rescued!
        repo, _, _, planner = _make_live_stack(
            [
                {
                    "destination_iata": "FCO",
                    "direction": "INBOUND",
                    "flight_number": "LY382",
                    "flight_date": "2027-10-14",
                    "economy_seats": 2,
                    "dep_time": "11:00",
                    "arr_time": "15:25",
                }
            ]
        )
        try:
            props = planner.search_vacations(
                {
                    "date_selection_mode": "SPECIFIC_DATES",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-10-11",
                    "specific_return_date": "2027-10-14",
                    "flex_days_plus_minus": 0,
                    "max_workdays_off": 0.0,
                },
                profile=_couple_profile(),
                persist_results=False,
            )
            self.assertEqual(len(props), 1)
            self.assertTrue(props[0].is_one_way)
            self.assertEqual(props[0].one_way_direction, "INBOUND")
            assert props[0].itinerary is not None
            self.assertEqual(props[0].itinerary.return_date, date(2027, 10, 14))
            self.assertEqual(props[0].itinerary.inbound_legs[0].flight_number, "LY382")
            self.assertIsNone(props[0].workplace_vacation_days_cost)
            self.assertFalse(planner.last_workdays_budget_exceeded)
        finally:
            repo.close()

    def test_live_rbd_import_preserves_saturday_daytime_and_blocks_shabbat_inbound_alert(
        self,
    ) -> None:
        # 2027-05-08 is Saturday; importing an explicit 12:00-16:30 INBOUND flight via live RBD
        # must preserve 12:00 (not shift to 21:45 Motzei Shabbat) so avoid_shabbat_and_yom_kippur=True
        # genuinely blocks it on an INBOUND_ONLY alert!
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "shabbat_live_import.db"
            client = VacationPlannerTestClient(db_path=str(db_path))
            prev_test_mode = os.environ.get("VACATION_PLANNER_AUTH_TEST_MODE")
            try:
                os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = "1"
                r_login = client.post(
                    "/api/v1/auth/test-login",
                    json={"email": "shabbat.check@gmail.com"},
                )
                self.assertEqual(r_login.status_code, 200, r_login.text)
                sess = client.get("/api/v1/auth/session").json()
                hdr = {"X-CSRF-Token": sess.get("csrf_token", "")}

                # Clear seeded rows and import Saturday 12:00 INBOUND flight via ElAlRbdDataClientAdapter
                with client.router.repository.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability")
                imported = client.router.elal_adapter.parse_and_import_external_rbd_payload(
                    [
                        {
                            "destination_iata": "FCO",
                            "direction": "INBOUND",
                            "flight_number": "LY382",
                            "flight_date": "2027-05-08",
                            "economy_seats": 2,
                            "dep_time": "12:00",
                            "arr_time": "16:30",
                        }
                    ]
                )
                self.assertEqual(len(imported), 1)
                self.assertEqual(imported[0].departure_time_local, "12:00")
                self.assertEqual(imported[0].arrival_time_local, "16:30")

                # Create INBOUND_ONLY alert with avoid_shabbat_and_yom_kippur=True -> 0 matches
                r_alert_block = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["FCO"],
                        "window_start_date": "2027-05-08",
                        "window_end_date": "2027-05-08",
                        "match_direction": "INBOUND_ONLY",
                        "preferred_cabins": ["ECONOMY"],
                        "min_seats_required": 1,
                        "avoid_shabbat_and_yom_kippur": True,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_alert_block.status_code, 201, r_alert_block.text)
                body_block = r_alert_block.json()
                alert_block = body_block.get("alert", body_block)
                self.assertEqual(int(alert_block.get("live_matches_count") or 0), 0)

                # Remove first alert so duplicate-alert guard allows creating the non-Shabbat-filtered variant
                r_del = client.delete(f"/api/v1/alerts/{alert_block['id']}", headers=hdr)
                self.assertIn(r_del.status_code, (200, 204), r_del.text)

                # Create INBOUND_ONLY alert with avoid_shabbat_and_yom_kippur=False -> 1 match at 12:00
                r_alert_allow = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["FCO"],
                        "window_start_date": "2027-05-08",
                        "window_end_date": "2027-05-08",
                        "match_direction": "INBOUND_ONLY",
                        "preferred_cabins": ["ECONOMY"],
                        "min_seats_required": 1,
                        "avoid_shabbat_and_yom_kippur": False,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_alert_allow.status_code, 201, r_alert_allow.text)
                body_allow = r_alert_allow.json()
                alert_allow = body_allow.get("alert", body_allow)
                self.assertEqual(int(alert_allow.get("live_matches_count") or 0), 1)
                live_matches = alert_allow.get("live_matches") or []
                self.assertEqual(live_matches[0]["inbound_flight"]["departure_time_local"], "12:00")
                self.assertEqual(live_matches[0]["inbound_flight"]["arrival_time_local"], "16:30")
            finally:
                if prev_test_mode is None:
                    os.environ.pop("VACATION_PLANNER_AUTH_TEST_MODE", None)
                else:
                    os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = prev_test_mode
                client.router.repository.close()

    def test_best_year_maximizer_and_multi_holiday_do_not_shatter_over_budget_rt_and_preserve_unpaired_one_way(
        self,
    ) -> None:
        # ATH 2027-04-25..2027-04-29 (Pesach 2027, 4 nights) costs 2.5 workdays (> 0.0).
        # Even when maximizer_engine truncates candidate windows to [:12]/[:45] in
        # BEST_YEAR_MAXIMIZER and multi-holiday HOLIDAY_DIRECT_INTENT, this over-budget RT
        # must NEVER shatter into fake OUTBOUND_ONLY/INBOUND_ONLY cards and must set
        # last_workdays_budget_exceeded=True when no other results exist.
        ath_rt_rows = [
            {
                "destination_iata": "ATH",
                "direction": "OUTBOUND",
                "flight_number": "LY541",
                "flight_date": "2027-04-25",
                "economy_seats": 2,
                "dep_time": "08:00",
                "arr_time": "10:15",
            },
            {
                "destination_iata": "ATH",
                "direction": "INBOUND",
                "flight_number": "LY544",
                "flight_date": "2027-04-29",
                "economy_seats": 2,
                "dep_time": "20:30",
                "arr_time": "22:35",
            },
        ]
        fco_unpaired_row = {
            "destination_iata": "FCO",
            "direction": "INBOUND",
            "flight_number": "LY382",
            "flight_date": "2027-04-22",
            "economy_seats": 2,
            "dep_time": "11:00",
            "arr_time": "15:25",
        }

        queries = [
            (
                "BEST_YEAR_MAXIMIZER",
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["ATH"],
                    "direct_holiday_code": "BEST_YEAR_MAXIMIZER",
                    "min_trip_nights": 2,
                    "max_trip_nights": 7,
                    "max_workdays_off": 0.0,
                    "as_of_date": "2027-01-15",
                },
            ),
            (
                "MULTI_HOLIDAY_NONE",
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["ATH"],
                    "direct_holiday_code": None,
                    "school_year": "2026-2027",
                    "target_holiday_codes": ["PESACH", "SUKKOT", "HANUKKAH"],
                    "min_trip_nights": 2,
                    "max_trip_nights": 7,
                    "max_workdays_off": 0.0,
                    "as_of_date": "2027-01-15",
                },
            ),
            (
                "SINGLE_HOLIDAY_PESACH",
                {
                    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                    "airline_selection_mode": "EL_AL_ONLY",
                    "destination_iatas": ["ATH"],
                    "direct_holiday_code": "PESACH",
                    "direct_target_year": 2027,
                    "min_trip_nights": 2,
                    "max_trip_nights": 7,
                    "max_workdays_off": 0.0,
                    "as_of_date": "2027-01-15",
                },
            ),
        ]

        # Part A: Over-budget ATH RT alone -> [] and last_workdays_budget_exceeded=True
        repo_a, _, _, planner_a = _make_live_stack(ath_rt_rows)
        try:
            for label, q_dict in queries:
                res = planner_a.search_vacations(
                    q_dict,
                    profile=_couple_profile(),
                    persist_results=False,
                )
                self.assertEqual(res, [], f"{label} shattered over-budget ATH RT: {res}")
                self.assertTrue(
                    planner_a.last_workdays_budget_exceeded,
                    f"{label} should report last_workdays_budget_exceeded=True",
                )
        finally:
            repo_a.close()

        # Part B: Over-budget ATH RT + unpaired FCO INBOUND -> ATH stays suppressed, FCO survives!
        repo_b, _, _, planner_b = _make_live_stack(ath_rt_rows + [fco_unpaired_row])
        try:
            for label, q_dict in queries[:2]:
                q_mixed = {**q_dict, "destination_iatas": ["ATH", "FCO"]}
                res = planner_b.search_vacations(
                    q_mixed,
                    profile=_couple_profile(),
                    persist_results=False,
                )
                dests = [
                    (p.itinerary.destination_iata, p.itinerary.bonus_direction_coverage)
                    for p in res
                    if p.itinerary is not None
                ]
                self.assertEqual(
                    dests,
                    [("FCO", "INBOUND_ONLY")],
                    f"{label} mixed query mismatch: {dests}",
                )
                self.assertIsNone(res[0].workplace_vacation_days_cost)
                self.assertFalse(planner_b.last_workdays_budget_exceeded)
        finally:
            repo_b.close()

    def test_friday_arrival_at_or_after_1400_blocked_in_both_search_and_alerts_while_morning_allowed(
        self,
    ) -> None:
        # 2027-04-30 is Friday:
        # - FCO LY382 13:00-14:00 (boundary arrival == 14:00) -> BLOCKED in search & alerts
        # - BKK LY088 11:00-17:50 (arrival deep in Shabbat)   -> BLOCKED in search & alerts
        # - ATH LY544 08:30-10:35 (Friday morning)            -> ALLOWED in search & alerts
        # - BKK LY084 06:15-13:05 (Friday morning)            -> ALLOWED in search & alerts
        friday_rows = [
            {
                "destination_iata": "FCO",
                "direction": "INBOUND",
                "flight_number": "LY382",
                "flight_date": "2027-04-30",
                "economy_seats": 2,
                "dep_time": "13:00",
                "arr_time": "14:00",
            },
            {
                "destination_iata": "BKK",
                "direction": "INBOUND",
                "flight_number": "LY088",
                "flight_date": "2027-04-30",
                "economy_seats": 2,
                "dep_time": "11:00",
                "arr_time": "17:50",
            },
            {
                "destination_iata": "ATH",
                "direction": "INBOUND",
                "flight_number": "LY544",
                "flight_date": "2027-04-30",
                "economy_seats": 2,
                "dep_time": "08:30",
                "arr_time": "10:35",
            },
            {
                "destination_iata": "BKK",
                "direction": "INBOUND",
                "flight_number": "LY084",
                "flight_date": "2027-04-30",
                "economy_seats": 2,
                "dep_time": "06:15",
                "arr_time": "13:05",
            },
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "friday_shabbat_parity.db"
            client = VacationPlannerTestClient(db_path=str(db_path))
            prev_test_mode = os.environ.get("VACATION_PLANNER_AUTH_TEST_MODE")
            try:
                os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = "1"
                r_login = client.post(
                    "/api/v1/auth/test-login",
                    json={"email": "friday.shabbat@gmail.com"},
                )
                self.assertEqual(r_login.status_code, 200, r_login.text)
                sess = client.get("/api/v1/auth/session").json()
                hdr = {"X-CSRF-Token": sess.get("csrf_token", "")}

                with client.router.repository.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability")
                client.router.elal_adapter.parse_and_import_external_rbd_payload(friday_rows)

                # 1. Verify search_vacations blocks LY382 & LY088, allows LY544 & LY084
                props = client.router.planner_service.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["ANYWHERE"],
                        "specific_departure_date": "2027-04-27",
                        "specific_return_date": "2027-04-30",
                        "flex_days_plus_minus": 0,
                        "min_trip_nights": 2,
                        "max_trip_nights": 5,
                    },
                    profile=_couple_profile(),
                    persist_results=False,
                )
                search_nums = sorted(
                    leg.flight_number
                    for p in props
                    if p.itinerary is not None
                    for leg in p.itinerary.inbound_legs
                )
                self.assertNotIn("LY382", search_nums)
                self.assertNotIn("LY088", search_nums)
                self.assertEqual(search_nums, ["LY084", "LY544"])

                # 2. Verify AlertService (INBOUND_ONLY, avoid_shabbat_and_yom_kippur=True) matches exact same set
                r_alert = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["FCO", "BKK", "ATH"],
                        "window_start_date": "2027-04-30",
                        "window_end_date": "2027-04-30",
                        "match_direction": "INBOUND_ONLY",
                        "preferred_cabins": ["ECONOMY"],
                        "min_seats_required": 1,
                        "avoid_shabbat_and_yom_kippur": True,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_alert.status_code, 201, r_alert.text)
                body = r_alert.json()
                alert_obj = body.get("alert", body)
                alert_nums = sorted(
                    m["inbound_flight"]["flight_number"]
                    for m in (alert_obj.get("live_matches") or [])
                    if m.get("inbound_flight")
                )
                self.assertNotIn("LY382", alert_nums)
                self.assertNotIn("LY088", alert_nums)
                self.assertEqual(alert_nums, ["LY084", "LY544"])
            finally:
                if prev_test_mode is None:
                    os.environ.pop("VACATION_PLANNER_AUTH_TEST_MODE", None)
                else:
                    os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = prev_test_mode
                client.router.repository.close()

    def test_live_rbd_arr_time_only_on_friday_preserves_arrival_time_and_respects_shabbat_filter(
        self,
    ) -> None:
        from backend.app.storage_cache.seed_data import _make_bonus_row

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "arr_time_only_friday.db"
            client = VacationPlannerTestClient(db_path=str(db_path))
            prev_test_mode = os.environ.get("VACATION_PLANNER_AUTH_TEST_MODE")
            try:
                os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = "1"
                r_login = client.post(
                    "/api/v1/auth/test-login",
                    json={"email": "arr.only@gmail.com"},
                )
                self.assertEqual(r_login.status_code, 200, r_login.text)
                sess = client.get("/api/v1/auth/session").json()
                hdr = {"X-CSRF-Token": sess.get("csrf_token", "")}

                with client.router.repository.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability")
                imported = client.router.elal_adapter.parse_and_import_external_rbd_payload(
                    [
                        {
                            "destination_iata": "ATH",
                            "direction": "INBOUND",
                            "flight_number": "LY549",
                            "flight_date": "2027-04-30",
                            "arr_time": "15:00",
                            "economy_seats": "2+",
                        }
                    ]
                )
                self.assertEqual(len(imported), 1)
                self.assertEqual(imported[0].arrival_time_local, "15:00")

                # Verify persisted verbatim in SQLite
                conn_check = sqlite3.connect(db_path)
                try:
                    row = conn_check.execute(
                        "SELECT departure_time_local, arrival_time_local FROM elal_bonus_availability WHERE id = ?",
                        ("LY549_2027-04-30",),
                    ).fetchone()
                finally:
                    conn_check.close()
                self.assertIsNotNone(row)
                assert row is not None
                self.assertRegex(row[0], r"^\d{2}:\d{2}$")
                self.assertEqual(row[1], "15:00")

                # Blocked in search_vacations
                props = client.router.planner_service.search_vacations(
                    {
                        "date_selection_mode": "SPECIFIC_DATES",
                        "airline_selection_mode": "EL_AL_ONLY",
                        "destination_iatas": ["ATH"],
                        "specific_departure_date": "2027-04-27",
                        "specific_return_date": "2027-04-30",
                        "flex_days_plus_minus": 0,
                    },
                    profile=_couple_profile(),
                    persist_results=False,
                )
                self.assertEqual(props, [])

                # Blocked in AlertService (avoid_shabbat_and_yom_kippur=True)
                r_alert = client.post(
                    "/api/v1/alerts",
                    json={
                        "destination_iatas": ["ATH"],
                        "window_start_date": "2027-04-30",
                        "window_end_date": "2027-04-30",
                        "match_direction": "INBOUND_ONLY",
                        "preferred_cabins": ["ECONOMY"],
                        "min_seats_required": 1,
                        "avoid_shabbat_and_yom_kippur": True,
                        "notify_email": False,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_alert.status_code, 201, r_alert.text)
                alert_obj = r_alert.json().get("alert", r_alert.json())
                self.assertEqual(int(alert_obj.get("live_matches_count") or 0), 0)

                # Synthetic default (preserve_custom_times=False) stays 100% unchanged
                synth = _make_bonus_row(
                    dest_iata="ATH",
                    flight_date=date(2027, 4, 30),
                    direction="INBOUND",
                    econ_seats=2,
                    prem_seats=0,
                    biz_seats=0,
                    custom_arr_time="15:00",
                    preserve_custom_times=False,
                )
                self.assertEqual(synth.departure_time_local, "06:30")
                self.assertEqual(synth.arrival_time_local, "11:15")
            finally:
                if prev_test_mode is None:
                    os.environ.pop("VACATION_PLANNER_AUTH_TEST_MODE", None)
                else:
                    os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = prev_test_mode
                client.router.repository.close()


if __name__ == "__main__":
    unittest.main()

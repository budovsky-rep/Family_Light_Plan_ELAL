"""SQLite 3.53 WAL repository and two-tier TTL cache for family_vacation_planner.

Enforces `PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON;` on every
connection, initializes all 11 normalized tables and indexes from
`schema.sql`, runs idempotent M5/M6 schema migrations, and seeds
MoE vacation calendars (`2025-2028`) and El Al `rbddataclients` Classic Award
inventory (`2025-2028`).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Optional

from backend.app.config_manager.settings import (
    resolve_db_path,
    resolve_inventory_stale_threshold_hours,
)
from backend.app.schemas.domain import (
    ChildFramework,
    ElAlBonusAvailability,
    FamilyProfile,
    FlightItinerary,
    FlightSearchQuery,
    MoEFrameworkType,
    MoEVacationWindow,
    PassengerLoyaltyWallet,
    VacationOptionProposal,
)
from backend.app.storage_cache.seed_data import (
    DESTINATION_CATALOG,
    build_clean_guest_profile,
    build_seeded_elal_bonus_availability,
    generate_commercial_flights_for_route,
    load_bundled_moe_windows,
)

SCHEMA_SQL_PATH = Path(__file__).resolve().parent / "schema.sql"


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso_utc(ts_str: Optional[str]) -> Optional[datetime]:
    if not ts_str:
        return None
    s = str(ts_str).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    elif " " in s and "T" not in s:
        s = s.replace(" ", "T") + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        return None


def _is_timestamp_fresh(
    ts_str: Optional[str],
    ttl_seconds: int,
    now_dt: Optional[datetime] = None,
) -> bool:
    if ttl_seconds <= 0:
        return False
    created_dt = _parse_iso_utc(ts_str)
    if created_dt is None:
        return False
    ref_now = now_dt or datetime.now(UTC).replace(microsecond=0)
    return (created_dt + timedelta(seconds=ttl_seconds)) > ref_now


def _to_date_str(val: Optional[date | datetime | str]) -> Optional[str]:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    return str(val)[:10]


class SQLiteRepository:
    """Relational storage and two-tier TTL cache backed by SQLite 3.53 WAL mode."""

    def __init__(
        self,
        db_path: Optional[str | Path] = None,
        auto_seed: bool = True,
    ) -> None:
        self.db_path: str = resolve_db_path(db_path)
        self._is_memory: bool = self.db_path == ":memory:"
        self._memory_conn: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()

        if not self._is_memory:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self.init_schema()
        if auto_seed:
            self.seed_initial_data()

    def _configure_connection(self, conn: sqlite3.Connection) -> sqlite3.Connection:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _open_raw_connection(self) -> sqlite3.Connection:
        if self._is_memory:
            if self._memory_conn is None:
                self._memory_conn = sqlite3.connect(
                    ":memory:", check_same_thread=False
                )
            return self._configure_connection(self._memory_conn)
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        return self._configure_connection(conn)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured SQLite connection with WAL and foreign_keys ON."""
        with self._lock:
            conn = self._open_raw_connection()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                if not self._is_memory:
                    conn.close()

    def _get_connection(self) -> sqlite3.Connection:
        """Return a configured connection (caller manages commit/close if file-backed)."""
        with self._lock:
            return self._open_raw_connection()

    def close(self) -> None:
        with self._lock:
            if self._memory_conn is not None:
                self._memory_conn.close()
                self._memory_conn = None

    def _initialize_database(self) -> None:
        """Execute the 11-table DDL, indexes, and idempotent migrations for existing SQLite DBs."""
        ddl = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
        with self.connection() as conn:
            existing_tables = {
                str(r["name"])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            if "family_profiles" in existing_tables:
                fp_cols = {
                    str(r["name"])
                    for r in conn.execute("PRAGMA table_info(family_profiles)").fetchall()
                }
                if "user_id" not in fp_cols:
                    conn.execute(
                        "ALTER TABLE family_profiles ADD COLUMN user_id TEXT REFERENCES users(id) ON DELETE CASCADE"
                    )
                if "is_legacy_quarantined" not in fp_cols:
                    conn.execute(
                        "ALTER TABLE family_profiles ADD COLUMN is_legacy_quarantined INTEGER NOT NULL DEFAULT 0 CHECK (is_legacy_quarantined IN (0, 1))"
                    )

            expected_tables = {
                "users",
                "auth_sessions",
                "oauth_login_states",
                "family_profiles",
                "passenger_loyalty_wallets",
                "child_frameworks",
                "moe_vacation_windows",
                "flight_search_queries",
                "elal_bonus_availability",
                "flight_itineraries",
                "vacation_option_proposals",
                "daily_visitor_salts",
                "usage_events",
                "saved_proposals",
                "saved_alerts",
                "alert_deliveries",
                "elal_tuesday_deals",
                "feedback_submissions",
                "elal_award_chart_snapshots",
                "elal_award_chart_expiry_notifications",
                "app_admin_settings",
                "email_campaigns",
                "email_deliveries",
                "user_onboarding_state",
            }
            existing_indexes = {
                str(r["name"])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            expected_indexes = {
                "idx_users_email",
                "idx_auth_sessions_user_id",
                "idx_auth_sessions_expires",
                "idx_family_profiles_user_id",
                "idx_usage_events_type_date",
                "idx_usage_events_visitor_date",
                "idx_usage_events_search_dims",
                "idx_usage_events_zero_results",
                "idx_usage_events_travel_month",
                "idx_usage_events_user_id",
                "idx_usage_events_outbound_date",
                "idx_saved_proposals_user_active",
                "idx_saved_proposals_dest_dates",
                "idx_saved_alerts_user_status",
                "idx_saved_alerts_active_window",
                "idx_alert_deliveries_alert_time",
                "idx_alert_deliveries_retry",
                "idx_alert_deliveries_status_sent",
                "idx_elal_tuesday_deals_scanned",
                "idx_feedback_submissions_created",
                "idx_elal_award_chart_snapshots_synced",
                "idx_email_campaigns_type_created",
                "idx_email_campaigns_status_created",
                "idx_email_deliveries_user_sent",
                "idx_email_deliveries_status_sent",
                "idx_user_onboarding_active",
            }
            if not expected_tables.issubset(existing_tables) or not expected_indexes.issubset(
                existing_indexes
            ):
                conn.executescript(ddl)

            # Ensure columns & partial index exist on family_profiles and quarantine pre-existing unowned rows
            fp_cols_after = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(family_profiles)").fetchall()
            }
            if "user_id" not in fp_cols_after:
                conn.execute(
                    "ALTER TABLE family_profiles ADD COLUMN user_id TEXT REFERENCES users(id) ON DELETE CASCADE"
                )
            if "is_legacy_quarantined" not in fp_cols_after:
                conn.execute(
                    "ALTER TABLE family_profiles ADD COLUMN is_legacy_quarantined INTEGER NOT NULL DEFAULT 0 CHECK (is_legacy_quarantined IN (0, 1))"
                )
            if "idx_family_profiles_user_id" not in existing_indexes:
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_family_profiles_user_id ON family_profiles(user_id) WHERE user_id IS NOT NULL;"
                )
            has_unquarantined_unowned = conn.execute(
                "SELECT 1 FROM family_profiles WHERE user_id IS NULL AND is_legacy_quarantined = 0 LIMIT 1"
            ).fetchone()
            if has_unquarantined_unowned is not None:
                conn.execute(
                    "UPDATE family_profiles SET is_legacy_quarantined = 1 WHERE user_id IS NULL AND is_legacy_quarantined = 0"
                )

            # Drop removed R2 parent PTO / workweek columns from family_profiles & moe_vacation_windows
            fp_cols_cur = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(family_profiles)").fetchall()
            }
            for legacy_fp_col in (
                "workweek_type",
                "erev_chag_pto_weight",
                "chol_hamoed_pto_weight",
                "annual_pto_budget",
                "max_pto_per_trip",
            ):
                if legacy_fp_col in fp_cols_cur:
                    conn.execute(
                        f"ALTER TABLE family_profiles DROP COLUMN {legacy_fp_col}"
                    )

            moe_cols_cur = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(moe_vacation_windows)").fetchall()
            }
            if "parent_workday_status" in moe_cols_cur:
                conn.execute(
                    "ALTER TABLE moe_vacation_windows DROP COLUMN parent_workday_status"
                )

            # Idempotent column & CHECK enum migration for flight_search_queries
            q_info = conn.execute("PRAGMA table_info(flight_search_queries)").fetchall()
            q_cols = {str(r["name"]) for r in q_info}
            if "preferred_vacation_types_json" not in q_cols:
                conn.execute(
                    "ALTER TABLE flight_search_queries ADD COLUMN preferred_vacation_types_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "weather_filter_mode" not in q_cols:
                conn.execute(
                    "ALTER TABLE flight_search_queries ADD COLUMN weather_filter_mode TEXT NOT NULL DEFAULT 'SOFT_PRIORITIZE'"
                )
            if "min_weather_suitability_score" not in q_cols:
                conn.execute(
                    "ALTER TABLE flight_search_queries ADD COLUMN min_weather_suitability_score REAL"
                )

            q_info_refreshed = conn.execute("PRAGMA table_info(flight_search_queries)").fetchall()
            fp_fk_notnull = any(
                str(r["name"]) == "family_profile_id" and int(r["notnull"]) == 1
                for r in q_info_refreshed
            )
            fsq_master_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'flight_search_queries'"
            ).fetchone()
            fsq_sql = str(fsq_master_row["sql"] or "") if fsq_master_row is not None else ""
            if (
                fp_fk_notnull
                or "MOE_VACATION_MAXIMIZATION" in fsq_sql
                or "MAXIMIZE_EFFICIENCY_SCORE" in fsq_sql
            ):
                conn.commit()
                conn.execute("PRAGMA foreign_keys = OFF;")
                conn.executescript(
                    """
                    DROP TABLE IF EXISTS flight_search_queries__m6_mig;
                    CREATE TABLE flight_search_queries__m6_mig (
                        id TEXT PRIMARY KEY,
                        family_profile_id TEXT REFERENCES family_profiles(id) ON DELETE CASCADE,
                        date_selection_mode TEXT NOT NULL CHECK (date_selection_mode IN (
                            'SPECIFIC_DATES',
                            'HOLIDAY_DIRECT_INTENT'
                        )),
                        airline_selection_mode TEXT NOT NULL CHECK (airline_selection_mode IN (
                            'EL_AL_ONLY',
                            'ALL_AIRLINES'
                        )),
                        search_elal_bonus_tickets INTEGER NOT NULL DEFAULT 1 CHECK (search_elal_bonus_tickets IN (0, 1)),
                        include_sundor_flights INTEGER NOT NULL DEFAULT 1 CHECK (include_sundor_flights IN (0, 1)),
                        origin_iata TEXT NOT NULL DEFAULT 'TLV',
                        destination_iatas_json TEXT NOT NULL,
                        specific_departure_date TEXT,
                        specific_return_date TEXT,
                        flex_days_plus_minus INTEGER NOT NULL DEFAULT 0 CHECK (flex_days_plus_minus BETWEEN 0 AND 7),
                        school_year TEXT,
                        target_holiday_codes_json TEXT,
                        direct_holiday_code TEXT,
                        direct_target_year INTEGER CHECK (direct_target_year IS NULL OR direct_target_year BETWEEN 2025 AND 2035),
                        min_trip_nights INTEGER NOT NULL DEFAULT 4 CHECK (min_trip_nights >= 1),
                        max_trip_nights INTEGER NOT NULL DEFAULT 10 CHECK (max_trip_nights >= min_trip_nights),
                        max_bridge_days_shift INTEGER NOT NULL DEFAULT 3 CHECK (max_bridge_days_shift BETWEEN 0 AND 5),
                        overlap_policy TEXT NOT NULL DEFAULT 'CAMP_ADJUSTED_INTERSECTION' CHECK (overlap_policy IN (
                            'STRICT_ALL_CHILDREN_OFF',
                            'CAMP_ADJUSTED_INTERSECTION'
                        )),
                        preferred_cabins_json TEXT NOT NULL DEFAULT '["ECONOMY","PREMIUM","BUSINESS"]',
                        enabled_loyalty_programs_json TEXT NOT NULL DEFAULT '["ELAL_MATMID"]',
                        preferred_vacation_types_json TEXT NOT NULL DEFAULT '[]',
                        weather_filter_mode TEXT NOT NULL DEFAULT 'SOFT_PRIORITIZE' CHECK (weather_filter_mode IN ('SOFT_PRIORITIZE', 'HARD_THRESHOLD')),
                        min_weather_suitability_score REAL CHECK (min_weather_suitability_score IS NULL OR (min_weather_suitability_score BETWEEN 0.0 AND 100.0)),
                        allow_hybrid_bonus_cash INTEGER NOT NULL DEFAULT 1 CHECK (allow_hybrid_bonus_cash IN (0, 1)),
                        direct_flights_only INTEGER NOT NULL DEFAULT 1 CHECK (direct_flights_only IN (0, 1)),
                        created_at TEXT NOT NULL DEFAULT (datetime('now'))
                    );
                    INSERT INTO flight_search_queries__m6_mig (
                        id, family_profile_id, date_selection_mode, airline_selection_mode,
                        search_elal_bonus_tickets, include_sundor_flights, origin_iata,
                        destination_iatas_json, specific_departure_date, specific_return_date,
                        flex_days_plus_minus, school_year, target_holiday_codes_json,
                        direct_holiday_code, direct_target_year, min_trip_nights,
                        max_trip_nights, max_bridge_days_shift, overlap_policy,
                        preferred_cabins_json, enabled_loyalty_programs_json,
                        preferred_vacation_types_json, weather_filter_mode,
                        min_weather_suitability_score, allow_hybrid_bonus_cash,
                        direct_flights_only, created_at
                    )
                    SELECT
                        id,
                        family_profile_id,
                        CASE WHEN date_selection_mode = 'SPECIFIC_DATES' THEN 'SPECIFIC_DATES' ELSE 'HOLIDAY_DIRECT_INTENT' END,
                        airline_selection_mode,
                        search_elal_bonus_tickets, include_sundor_flights, origin_iata,
                        destination_iatas_json, specific_departure_date, specific_return_date,
                        flex_days_plus_minus, school_year, target_holiday_codes_json,
                        direct_holiday_code, direct_target_year, min_trip_nights,
                        max_trip_nights, max_bridge_days_shift,
                        CASE WHEN overlap_policy = 'STRICT_ALL_CHILDREN_OFF' THEN 'STRICT_ALL_CHILDREN_OFF' ELSE 'CAMP_ADJUSTED_INTERSECTION' END,
                        preferred_cabins_json, enabled_loyalty_programs_json,
                        preferred_vacation_types_json, weather_filter_mode,
                        min_weather_suitability_score, allow_hybrid_bonus_cash,
                        direct_flights_only, created_at
                    FROM flight_search_queries;
                    DROP TABLE flight_search_queries;
                    ALTER TABLE flight_search_queries__m6_mig RENAME TO flight_search_queries;
                    """
                )
                conn.execute("PRAGMA foreign_keys = ON;")

            # R1 migration on flight_itineraries: add aggregate household columns, backfill, drop per-passenger JSON
            i_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(flight_itineraries)").fetchall()
            }
            if "seated_passengers_count" not in i_cols:
                conn.execute(
                    "ALTER TABLE flight_itineraries ADD COLUMN seated_passengers_count INTEGER NOT NULL DEFAULT 1 CHECK (seated_passengers_count >= 1)"
                )
            if "bonus_tickets_count" not in i_cols:
                conn.execute(
                    "ALTER TABLE flight_itineraries ADD COLUMN bonus_tickets_count INTEGER NOT NULL DEFAULT 0 CHECK (bonus_tickets_count >= 0)"
                )
            if "cash_tickets_count" not in i_cols:
                conn.execute(
                    "ALTER TABLE flight_itineraries ADD COLUMN cash_tickets_count INTEGER NOT NULL DEFAULT 0 CHECK (cash_tickets_count >= 0)"
                )
            if "primary_cabin" not in i_cols:
                conn.execute(
                    "ALTER TABLE flight_itineraries ADD COLUMN primary_cabin TEXT NOT NULL DEFAULT 'ECONOMY' CHECK (primary_cabin IN ('ECONOMY', 'PREMIUM', 'BUSINESS'))"
                )
            if "family_ticket_allocation_json" in i_cols:
                legacy_i_rows = conn.execute(
                    "SELECT id, family_ticket_allocation_json FROM flight_itineraries"
                ).fetchall()
                for i_row in legacy_i_rows:
                    raw_alloc_json = i_row["family_ticket_allocation_json"]
                    try:
                        alloc_items = json.loads(raw_alloc_json) if raw_alloc_json else []
                    except Exception:
                        alloc_items = []
                    if not isinstance(alloc_items, list):
                        alloc_items = []
                    seated_items = [
                        a
                        for a in alloc_items
                        if isinstance(a, dict)
                        and str(a.get("rbd_code") or "").upper() != "INF"
                    ]
                    seated_cnt = max(1, len(seated_items))
                    bonus_cnt = sum(
                        1
                        for a in seated_items
                        if "BONUS" in str(a.get("ticket_mode") or "").upper()
                        or "POINTS" in str(a.get("ticket_mode") or "").upper()
                        or int(a.get("points_used") or 0) > 0
                    )
                    cash_cnt = max(0, seated_cnt - bonus_cnt)
                    cabins_set = {
                        str(a.get("cabin_class") or "ECONOMY").upper()
                        for a in seated_items
                        if str(a.get("cabin_class") or "ECONOMY").upper()
                        in ("ECONOMY", "PREMIUM", "BUSINESS")
                    }
                    prim_cabin = (
                        next(iter(cabins_set)) if len(cabins_set) == 1 else "ECONOMY"
                    )
                    conn.execute(
                        "UPDATE flight_itineraries SET seated_passengers_count = ?, bonus_tickets_count = ?, cash_tickets_count = ?, primary_cabin = ? WHERE id = ?",
                        (seated_cnt, bonus_cnt, cash_cnt, prim_cabin, str(i_row["id"])),
                    )
                conn.execute(
                    "ALTER TABLE flight_itineraries DROP COLUMN family_ticket_allocation_json"
                )

            # One-way honest representation migration: make departure_date, return_date,
            # and trip_nights nullable on flight_itineraries for OUTBOUND_ONLY / INBOUND_ONLY.
            fi_info = conn.execute("PRAGMA table_info(flight_itineraries)").fetchall()
            fi_needs_nullable = any(
                str(r["name"]) in ("departure_date", "return_date", "trip_nights")
                and int(r["notnull"]) == 1
                for r in fi_info
            )
            if fi_needs_nullable:
                conn.commit()
                conn.execute("PRAGMA foreign_keys = OFF;")
                conn.executescript(
                    """
                    DROP TABLE IF EXISTS flight_itineraries__ow_mig;
                    CREATE TABLE flight_itineraries__ow_mig (
                        id TEXT PRIMARY KEY,
                        search_query_id TEXT NOT NULL REFERENCES flight_search_queries(id) ON DELETE CASCADE,
                        origin_iata TEXT NOT NULL,
                        destination_iata TEXT NOT NULL,
                        return_origin_iata TEXT NOT NULL,
                        destination_city_he TEXT NOT NULL,
                        destination_city_en TEXT NOT NULL,
                        departure_date TEXT,
                        return_date TEXT,
                        trip_nights INTEGER CHECK (trip_nights IS NULL OR trip_nights >= 1),
                        primary_carrier_iata TEXT NOT NULL,
                        is_elal_flight INTEGER NOT NULL CHECK (is_elal_flight IN (0, 1)),
                        utilizes_elal_bonus INTEGER NOT NULL CHECK (utilizes_elal_bonus IN (0, 1)),
                        fulfillment_strategy TEXT NOT NULL CHECK (fulfillment_strategy IN (
                            'FULL_BONUS_SAME_CABIN',
                            'SPLIT_CABIN_BONUS',
                            'HYBRID_BONUS_PLUS_CASH',
                            'ONE_WAY_BONUS_ONE_WAY_CASH',
                            'CASH_AND_POINTS',
                            'MULTI_CLUB_PER_PASSENGER_SPLIT',
                            'COMMERCIAL_CASH_ONLY'
                        )),
                        outbound_legs_json TEXT NOT NULL,
                        inbound_legs_json TEXT NOT NULL,
                        outbound_bonus_id TEXT REFERENCES elal_bonus_availability(id),
                        inbound_bonus_id TEXT REFERENCES elal_bonus_availability(id),
                        seated_passengers_count INTEGER NOT NULL DEFAULT 1 CHECK (seated_passengers_count >= 1),
                        bonus_tickets_count INTEGER NOT NULL DEFAULT 0 CHECK (bonus_tickets_count >= 0),
                        cash_tickets_count INTEGER NOT NULL DEFAULT 0 CHECK (cash_tickets_count >= 0),
                        primary_cabin TEXT NOT NULL DEFAULT 'ECONOMY' CHECK (primary_cabin IN ('ECONOMY', 'PREMIUM', 'BUSINESS')),
                        points_used_by_wallet_json TEXT NOT NULL DEFAULT '{}',
                        requires_two_plus_seat_verification INTEGER NOT NULL DEFAULT 0 CHECK (requires_two_plus_seat_verification IN (0, 1)),
                        total_matmid_points INTEGER NOT NULL DEFAULT 0 CHECK (total_matmid_points >= 0),
                        total_taxes_and_fees_usd REAL NOT NULL DEFAULT 0.0 CHECK (total_taxes_and_fees_usd >= 0.0),
                        total_supplemental_cash_fares_usd REAL NOT NULL DEFAULT 0.0 CHECK (total_supplemental_cash_fares_usd >= 0.0),
                        total_baggage_fees_usd REAL NOT NULL DEFAULT 0.0 CHECK (total_baggage_fees_usd >= 0.0),
                        total_out_of_pocket_cash_usd REAL NOT NULL CHECK (total_out_of_pocket_cash_usd >= 0.0),
                        full_cash_benchmark_usd REAL NOT NULL CHECK (full_cash_benchmark_usd >= 0.0),
                        net_cash_saved_usd REAL NOT NULL DEFAULT 0.0,
                        cents_per_point_value REAL,
                        rbddataclients_verify_url TEXT,
                        booking_deep_link_url TEXT NOT NULL
                    );
                    INSERT INTO flight_itineraries__ow_mig (
                        id, search_query_id, origin_iata, destination_iata, return_origin_iata,
                        destination_city_he, destination_city_en, departure_date, return_date,
                        trip_nights, primary_carrier_iata, is_elal_flight, utilizes_elal_bonus,
                        fulfillment_strategy, outbound_legs_json, inbound_legs_json,
                        outbound_bonus_id, inbound_bonus_id, seated_passengers_count,
                        bonus_tickets_count, cash_tickets_count, primary_cabin,
                        points_used_by_wallet_json, requires_two_plus_seat_verification,
                        total_matmid_points, total_taxes_and_fees_usd,
                        total_supplemental_cash_fares_usd, total_baggage_fees_usd,
                        total_out_of_pocket_cash_usd, full_cash_benchmark_usd,
                        net_cash_saved_usd, cents_per_point_value,
                        rbddataclients_verify_url, booking_deep_link_url
                    )
                    SELECT
                        id, search_query_id, origin_iata, destination_iata, return_origin_iata,
                        destination_city_he, destination_city_en, departure_date, return_date,
                        trip_nights, primary_carrier_iata, is_elal_flight, utilizes_elal_bonus,
                        fulfillment_strategy, outbound_legs_json, inbound_legs_json,
                        outbound_bonus_id, inbound_bonus_id, seated_passengers_count,
                        bonus_tickets_count, cash_tickets_count, primary_cabin,
                        points_used_by_wallet_json, requires_two_plus_seat_verification,
                        total_matmid_points, total_taxes_and_fees_usd,
                        total_supplemental_cash_fares_usd, total_baggage_fees_usd,
                        total_out_of_pocket_cash_usd, full_cash_benchmark_usd,
                        net_cash_saved_usd, cents_per_point_value,
                        rbddataclients_verify_url, booking_deep_link_url
                    FROM flight_itineraries;
                    DROP TABLE flight_itineraries;
                    ALTER TABLE flight_itineraries__ow_mig RENAME TO flight_itineraries;
                    """
                )
                conn.execute("PRAGMA foreign_keys = ON;")

            # R2 + weather migration on vacation_option_proposals
            p_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(vacation_option_proposals)").fetchall()
            }
            if "weather_suitability_score" not in p_cols:
                conn.execute(
                    "ALTER TABLE vacation_option_proposals ADD COLUMN weather_suitability_score REAL NOT NULL DEFAULT 0.0"
                )
            if "vacation_type_scores_json" not in p_cols:
                conn.execute(
                    "ALTER TABLE vacation_option_proposals ADD COLUMN vacation_type_scores_json TEXT NOT NULL DEFAULT '{}'"
                )
            if "weather_metrics_json" not in p_cols:
                conn.execute(
                    "ALTER TABLE vacation_option_proposals ADD COLUMN weather_metrics_json TEXT"
                )
            if "alternative_strategies_json" not in p_cols:
                conn.execute(
                    "ALTER TABLE vacation_option_proposals ADD COLUMN alternative_strategies_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "ctos_breakdown_json" not in p_cols:
                conn.execute(
                    "ALTER TABLE vacation_option_proposals ADD COLUMN ctos_breakdown_json TEXT"
                )
            if "holiday_alignment_score" not in p_cols:
                conn.execute(
                    "ALTER TABLE vacation_option_proposals ADD COLUMN holiday_alignment_score REAL NOT NULL DEFAULT 0.0 CHECK (holiday_alignment_score >= 0.0 AND holiday_alignment_score <= 100.0)"
                )
            if "vacation_utilization_score" in p_cols:
                conn.execute(
                    "UPDATE vacation_option_proposals SET holiday_alignment_score = MIN(100.0, MAX(0.0, COALESCE(vacation_utilization_score, 0.0)))"
                )
            for legacy_p_col in (
                "total_vacation_days",
                "parent_pto_days_used",
                "pto_efficiency_ratio",
                "vacation_utilization_score",
            ):
                if legacy_p_col in p_cols:
                    conn.execute(
                        f"ALTER TABLE vacation_option_proposals DROP COLUMN {legacy_p_col}"
                    )

            # M1 Insights rollback: drop removed bonus_inventory_snapshots table (and its indexes)
            conn.execute("DROP TABLE IF EXISTS bonus_inventory_snapshots;")

            # M3 R2: drop removed proposal_share_links table (and its indexes)
            conn.execute("DROP TABLE IF EXISTS proposal_share_links;")

            # M1 additive columns on saved_proposals (for R2 live full-card rehydration)
            sp_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(saved_proposals)").fetchall()
            }
            for col_name, col_ddl in (
                ("return_origin_iata", "TEXT NOT NULL DEFAULT ''"),
                ("outbound_bonus_id", "TEXT"),
                ("inbound_bonus_id", "TEXT"),
                ("saved_min_points_per_bonus_ticket", "INTEGER"),
                ("saved_outbound_seats", "INTEGER"),
                ("saved_inbound_seats", "INTEGER"),
            ):
                if col_name not in sp_cols:
                    conn.execute(
                        f"ALTER TABLE saved_proposals ADD COLUMN {col_name} {col_ddl}"
                    )

            # M3 + One-Way idempotent table-rebuild migration: widen saved_proposals.live_availability_status CHECK
            # to include 'PARTIAL_AVAILABLE' and 'UNAVAILABLE' and make departure_date, return_date, trip_nights nullable.
            sp_master_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'saved_proposals'"
            ).fetchone()
            sp_sql = str(sp_master_row["sql"] or "") if sp_master_row is not None else ""
            sp_info = conn.execute("PRAGMA table_info(saved_proposals)").fetchall()
            sp_needs_nullable = any(
                str(r["name"]) in ("departure_date", "return_date", "trip_nights")
                and int(r["notnull"]) == 1
                for r in sp_info
            )
            if sp_sql and ("PARTIAL_AVAILABLE" not in sp_sql or "UNAVAILABLE" not in sp_sql or sp_needs_nullable):
                conn.commit()
                conn.execute("PRAGMA foreign_keys = OFF;")
                conn.executescript(
                    """
                    DROP TABLE IF EXISTS saved_proposals__m3_mig;
                    CREATE TABLE saved_proposals__m3_mig (
                        id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        proposal_fingerprint TEXT NOT NULL,
                        source_proposal_id TEXT,
                        origin_iata TEXT NOT NULL DEFAULT 'TLV',
                        destination_iata TEXT NOT NULL,
                        destination_city_he TEXT NOT NULL,
                        destination_city_en TEXT NOT NULL,
                        departure_date TEXT,
                        return_date TEXT,
                        trip_nights INTEGER CHECK (trip_nights IS NULL OR trip_nights >= 1),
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
                        combined_trip_optimization_score REAL NOT NULL DEFAULT 0.0 CHECK (combined_trip_optimization_score BETWEEN 0.0 AND 100.0),
                        user_note TEXT NOT NULL DEFAULT '' CHECK (length(user_note) <= 300),
                        proposal_snapshot_json TEXT NOT NULL,
                        live_availability_status TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (live_availability_status IN (
                            'AVAILABLE', 'PARTIAL_AVAILABLE', 'LOW_SEATS', 'SOLD_OUT', 'DATE_PASSED', 'UNAVAILABLE', 'UNKNOWN'
                        )),
                        live_outbound_seats INTEGER CHECK (live_outbound_seats IS NULL OR live_outbound_seats BETWEEN 0 AND 9),
                        live_inbound_seats INTEGER CHECK (live_inbound_seats IS NULL OR live_inbound_seats BETWEEN 0 AND 9),
                        last_rechecked_at TEXT,
                        is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
                        return_origin_iata TEXT NOT NULL DEFAULT '',
                        outbound_bonus_id TEXT,
                        inbound_bonus_id TEXT,
                        saved_min_points_per_bonus_ticket INTEGER,
                        saved_outbound_seats INTEGER,
                        saved_inbound_seats INTEGER,
                        created_at TEXT NOT NULL DEFAULT (datetime('now')),
                        updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                        UNIQUE(user_id, proposal_fingerprint)
                    );
                    INSERT INTO saved_proposals__m3_mig (
                        id, user_id, proposal_fingerprint, source_proposal_id,
                        origin_iata, destination_iata, destination_city_he, destination_city_en,
                        departure_date, return_date, trip_nights, holiday_code,
                        outbound_flight_number, inbound_flight_number, primary_cabin,
                        bonus_direction_coverage, seated_passengers_count, min_points_per_ticket,
                        total_matmid_points, workdays_off_required, combined_trip_optimization_score,
                        user_note, proposal_snapshot_json, live_availability_status,
                        live_outbound_seats, live_inbound_seats, last_rechecked_at, is_archived,
                        return_origin_iata, outbound_bonus_id, inbound_bonus_id,
                        saved_min_points_per_bonus_ticket, saved_outbound_seats, saved_inbound_seats,
                        created_at, updated_at
                    )
                    SELECT
                        id, user_id, proposal_fingerprint, source_proposal_id,
                        origin_iata, destination_iata, destination_city_he, destination_city_en,
                        departure_date, return_date, trip_nights, holiday_code,
                        outbound_flight_number, inbound_flight_number, primary_cabin,
                        bonus_direction_coverage, seated_passengers_count, min_points_per_ticket,
                        total_matmid_points, workdays_off_required, combined_trip_optimization_score,
                        user_note, proposal_snapshot_json, live_availability_status,
                        live_outbound_seats, live_inbound_seats, last_rechecked_at, is_archived,
                        return_origin_iata, outbound_bonus_id, inbound_bonus_id,
                        saved_min_points_per_bonus_ticket, saved_outbound_seats, saved_inbound_seats,
                        created_at, updated_at
                    FROM saved_proposals;
                    DROP TABLE saved_proposals;
                    ALTER TABLE saved_proposals__m3_mig RENAME TO saved_proposals;
                    CREATE INDEX IF NOT EXISTS idx_saved_proposals_user_active ON saved_proposals(user_id, is_archived, updated_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_saved_proposals_dest_dates ON saved_proposals(destination_iata, departure_date, return_date);
                    """
                )
                conn.execute("PRAGMA foreign_keys = ON;")

            # M1 additive columns on saved_alerts (for R3 Bonus-Seat Hunter)
            sa_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(saved_alerts)").fetchall()
            }
            for col_name, col_ddl in (
                ("notify_email", "INTEGER NOT NULL DEFAULT 1 CHECK (notify_email IN (0, 1))"),
                ("last_seen_match_fingerprint", "TEXT"),
                ("baseline_match_tokens_json", "TEXT"),
                ("live_matches_count", "INTEGER NOT NULL DEFAULT 0"),
                ("last_matched_at", "TEXT"),
            ):
                if col_name not in sa_cols:
                    conn.execute(
                        f"ALTER TABLE saved_alerts ADD COLUMN {col_name} {col_ddl}"
                    )

            # One-way alert migration: widen saved_alerts.match_direction CHECK to include 'INBOUND_ONLY'.
            sa_master_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'saved_alerts'"
            ).fetchone()
            sa_sql = str(sa_master_row["sql"] or "") if sa_master_row is not None else ""
            if sa_sql and "INBOUND_ONLY" not in sa_sql:
                conn.commit()
                conn.execute("PRAGMA foreign_keys = OFF;")
                conn.executescript(
                    """
                    DROP TABLE IF EXISTS saved_alerts__ow_mig;
                    CREATE TABLE saved_alerts__ow_mig (
                        id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        alert_name TEXT NOT NULL DEFAULT '' CHECK (length(alert_name) <= 120),
                        origin_iata TEXT NOT NULL DEFAULT 'TLV',
                        destination_iatas_json TEXT NOT NULL CHECK (json_valid(destination_iatas_json)),
                        expanded_airport_iatas_json TEXT NOT NULL CHECK (json_valid(expanded_airport_iatas_json)),
                        date_selection_mode TEXT NOT NULL CHECK (date_selection_mode IN ('SPECIFIC_DATES', 'HOLIDAY_DIRECT_INTENT')),
                        holiday_code TEXT,
                        target_year INTEGER CHECK (target_year IS NULL OR target_year BETWEEN 2025 AND 2035),
                        window_start_date TEXT NOT NULL,
                        window_end_date TEXT NOT NULL,
                        min_trip_nights INTEGER NOT NULL DEFAULT 4 CHECK (min_trip_nights >= 1),
                        max_trip_nights INTEGER NOT NULL DEFAULT 10 CHECK (max_trip_nights >= min_trip_nights),
                        required_seats INTEGER NOT NULL DEFAULT 2 CHECK (required_seats BETWEEN 1 AND 8),
                        match_direction TEXT NOT NULL DEFAULT 'BOTH_DIRECTIONS' CHECK (match_direction IN (
                            'BOTH_DIRECTIONS', 'ANY_DIRECTION', 'OUTBOUND_ONLY', 'INBOUND_ONLY'
                        )),
                        preferred_cabins_json TEXT NOT NULL DEFAULT '["ECONOMY"]',
                        allow_split_cabin INTEGER NOT NULL DEFAULT 1 CHECK (allow_split_cabin IN (0, 1)),
                        include_sundor_flights INTEGER NOT NULL DEFAULT 1 CHECK (include_sundor_flights IN (0, 1)),
                        avoid_shabbat_and_yom_kippur INTEGER NOT NULL DEFAULT 0 CHECK (avoid_shabbat_and_yom_kippur IN (0, 1)),
                        max_points_per_ticket INTEGER CHECK (max_points_per_ticket IS NULL OR max_points_per_ticket > 0),
                        created_from_zero_bonus INTEGER NOT NULL DEFAULT 0 CHECK (created_from_zero_bonus IN (0, 1)),
                        status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'PAUSED', 'TRIGGERED', 'EXPIRED')),
                        cooldown_hours INTEGER NOT NULL DEFAULT 24 CHECK (cooldown_hours BETWEEN 1 AND 168),
                        last_checked_at TEXT,
                        last_matched_fingerprint TEXT,
                        last_notified_at TEXT,
                        notification_count INTEGER NOT NULL DEFAULT 0 CHECK (notification_count >= 0),
                        unsubscribe_token_sha256 TEXT NOT NULL UNIQUE CHECK (length(unsubscribe_token_sha256) = 64),
                        notify_email INTEGER NOT NULL DEFAULT 1 CHECK (notify_email IN (0, 1)),
                        last_seen_match_fingerprint TEXT,
                        baseline_match_tokens_json TEXT,
                        live_matches_count INTEGER NOT NULL DEFAULT 0,
                        last_matched_at TEXT,
                        created_at TEXT NOT NULL DEFAULT (datetime('now')),
                        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                    );
                    INSERT INTO saved_alerts__ow_mig (
                        id, user_id, alert_name, origin_iata, destination_iatas_json,
                        expanded_airport_iatas_json, date_selection_mode, holiday_code,
                        target_year, window_start_date, window_end_date, min_trip_nights,
                        max_trip_nights, required_seats, match_direction, preferred_cabins_json,
                        allow_split_cabin, include_sundor_flights, avoid_shabbat_and_yom_kippur,
                        max_points_per_ticket, created_from_zero_bonus, status, cooldown_hours,
                        last_checked_at, last_matched_fingerprint, last_notified_at,
                        notification_count, unsubscribe_token_sha256, notify_email,
                        last_seen_match_fingerprint, baseline_match_tokens_json,
                        live_matches_count, last_matched_at,
                        created_at, updated_at
                    )
                    SELECT
                        id, user_id, alert_name, origin_iata, destination_iatas_json,
                        expanded_airport_iatas_json, date_selection_mode, holiday_code,
                        target_year, window_start_date, window_end_date, min_trip_nights,
                        max_trip_nights, required_seats, match_direction, preferred_cabins_json,
                        allow_split_cabin, include_sundor_flights, avoid_shabbat_and_yom_kippur,
                        max_points_per_ticket, created_from_zero_bonus, status, cooldown_hours,
                        last_checked_at, last_matched_fingerprint, last_notified_at,
                        notification_count, unsubscribe_token_sha256, notify_email,
                        last_seen_match_fingerprint, baseline_match_tokens_json,
                        live_matches_count, last_matched_at,
                        created_at, updated_at
                    FROM saved_alerts;
                    DROP TABLE saved_alerts;
                    ALTER TABLE saved_alerts__ow_mig RENAME TO saved_alerts;
                    CREATE INDEX IF NOT EXISTS idx_saved_alerts_user_status ON saved_alerts(user_id, status, updated_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_saved_alerts_active_window ON saved_alerts(status, window_start_date, window_end_date)
                        WHERE status IN ('ACTIVE', 'TRIGGERED');
                    """
                )
                conn.execute("PRAGMA foreign_keys = ON;")

            # M4 idempotent partial-index migration: idx_saved_alerts_active_window must cover ACTIVE and TRIGGERED
            sa_idx_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_saved_alerts_active_window'"
            ).fetchone()
            sa_idx_sql = str(sa_idx_row["sql"] or "") if sa_idx_row is not None else ""
            if "TRIGGERED" not in sa_idx_sql.upper():
                conn.execute("DROP INDEX IF EXISTS idx_saved_alerts_active_window;")
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_saved_alerts_active_window
                        ON saved_alerts(status, window_start_date, window_end_date)
                        WHERE status IN ('ACTIVE', 'TRIGGERED');
                    """
                )

            # Analytics expansion idempotent table-rebuild migration for usage_events:
            # add 'alert_opened' to event_type CHECK, add nullable referrer_host & ua_family columns,
            # preserve 100% of rows/IDs/sqlite_sequence, and recreate all 7 indexes atomically.
            ue_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(usage_events)").fetchall()
            }
            ue_master_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'usage_events'"
            ).fetchone()
            ue_sql = str(ue_master_row["sql"] or "") if ue_master_row is not None else ""
            if ue_sql and (
                "alert_opened" not in ue_sql
                or "referrer_host" not in ue_cols
                or "ua_family" not in ue_cols
            ):
                ref_host_expr = "referrer_host" if "referrer_host" in ue_cols else "NULL"
                ua_family_expr = "ua_family" if "ua_family" in ue_cols else "NULL"
                prev_seq = 0
                has_seq_tbl = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
                ).fetchone()
                if has_seq_tbl is not None:
                    seq_row = conn.execute(
                        "SELECT seq FROM sqlite_sequence WHERE name = 'usage_events'"
                    ).fetchone()
                    if seq_row is not None and seq_row["seq"] is not None:
                        prev_seq = int(seq_row["seq"])
                seq_restore_sql = (
                    f"""
                    DELETE FROM sqlite_sequence WHERE name = 'usage_events';
                    INSERT INTO sqlite_sequence (name, seq)
                    VALUES ('usage_events', MAX({prev_seq}, COALESCE((SELECT MAX(id) FROM usage_events), 0)));
                    """
                    if prev_seq > 0
                    else ""
                )
                conn.commit()
                conn.execute("PRAGMA foreign_keys = OFF;")
                try:
                    conn.executescript(
                        f"""
                        BEGIN;
                        DROP TABLE IF EXISTS usage_events__an_mig;
                        CREATE TABLE usage_events__an_mig (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            event_type TEXT NOT NULL CHECK (event_type IN (
                                'page_visit',
                                'search_executed',
                                'open_proposal',
                                'gmail_signin',
                                'outbound_booking_click',
                                'proposal_saved',
                                'proposal_shared',
                                'proposal_emailed',
                                'alert_created',
                                'alert_triggered',
                                'alert_opened'
                            )),
                            event_date TEXT NOT NULL,
                            visitor_day_hash TEXT NOT NULL CHECK (length(visitor_day_hash) = 32),
                            funnel_session_key TEXT,
                            user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
                            is_authenticated INTEGER NOT NULL DEFAULT 0 CHECK (is_authenticated IN (0, 1)),
                            calendar_mode TEXT CHECK (calendar_mode IS NULL OR calendar_mode IN ('MOE', 'WORKPLACE')),
                            date_selection_mode TEXT CHECK (date_selection_mode IS NULL OR date_selection_mode IN ('SPECIFIC_DATES', 'HOLIDAY_DIRECT_INTENT')),
                            airline_selection_mode TEXT CHECK (airline_selection_mode IS NULL OR airline_selection_mode IN ('EL_AL_ONLY', 'ALL_AIRLINES')),
                            holiday_code TEXT,
                            target_year INTEGER CHECK (target_year IS NULL OR target_year BETWEEN 2025 AND 2035),
                            travel_month TEXT,
                            destination_iata TEXT,
                            destinations_json TEXT,
                            seated_passengers_count INTEGER CHECK (seated_passengers_count IS NULL OR seated_passengers_count BETWEEN 1 AND 12),
                            results_count INTEGER CHECK (results_count IS NULL OR results_count >= 0),
                            bonus_results_count INTEGER CHECK (bonus_results_count IS NULL OR bonus_results_count >= 0),
                            is_zero_result INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_result IN (0, 1)),
                            is_zero_bonus_seats INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_bonus_seats IN (0, 1)),
                            proposal_id TEXT,
                            outbound_target TEXT CHECK (outbound_target IS NULL OR outbound_target IN (
                                'ELAL_BOOKING',
                                'ELAL_RBD_VERIFY',
                                'GOOGLE_FLIGHTS'
                            )),
                            locale TEXT NOT NULL DEFAULT 'he' CHECK (locale IN ('he', 'en')),
                            viewport_bucket TEXT CHECK (viewport_bucket IS NULL OR viewport_bucket IN ('mobile', 'tablet', 'desktop')),
                            referrer_host TEXT,
                            ua_family TEXT CHECK (ua_family IS NULL OR ua_family IN (
                                'chrome', 'safari', 'firefox', 'edge', 'mobile_app', 'other'
                            )),
                            metadata_json TEXT NOT NULL DEFAULT '{{}}',
                            created_at TEXT NOT NULL DEFAULT (datetime('now'))
                        );
                        INSERT INTO usage_events__an_mig (
                            id, event_type, event_date, visitor_day_hash, funnel_session_key,
                            user_id, is_authenticated, calendar_mode, date_selection_mode,
                            airline_selection_mode, holiday_code, target_year, travel_month,
                            destination_iata, destinations_json, seated_passengers_count,
                            results_count, bonus_results_count, is_zero_result,
                            is_zero_bonus_seats, proposal_id, outbound_target, locale,
                            viewport_bucket, referrer_host, ua_family, metadata_json, created_at
                        )
                        SELECT
                            id, event_type, event_date, visitor_day_hash, funnel_session_key,
                            user_id, is_authenticated, calendar_mode, date_selection_mode,
                            airline_selection_mode, holiday_code, target_year, travel_month,
                            destination_iata, destinations_json, seated_passengers_count,
                            results_count, bonus_results_count, is_zero_result,
                            is_zero_bonus_seats, proposal_id, outbound_target, locale,
                            viewport_bucket, {ref_host_expr}, {ua_family_expr}, metadata_json, created_at
                        FROM usage_events;
                        DROP TABLE usage_events;
                        ALTER TABLE usage_events__an_mig RENAME TO usage_events;
                        {seq_restore_sql}
                        CREATE INDEX IF NOT EXISTS idx_usage_events_type_date ON usage_events(event_type, event_date);
                        CREATE INDEX IF NOT EXISTS idx_usage_events_visitor_date ON usage_events(visitor_day_hash, event_date, event_type, created_at);
                        CREATE INDEX IF NOT EXISTS idx_usage_events_search_dims ON usage_events(event_date, airline_selection_mode, holiday_code, destination_iata)
                            WHERE event_type = 'search_executed';
                        CREATE INDEX IF NOT EXISTS idx_usage_events_zero_results ON usage_events(event_date, destination_iata, holiday_code, travel_month)
                            WHERE event_type = 'search_executed' AND (is_zero_result = 1 OR is_zero_bonus_seats = 1);
                        CREATE INDEX IF NOT EXISTS idx_usage_events_travel_month ON usage_events(travel_month, destination_iata, holiday_code)
                            WHERE event_type = 'search_executed' AND travel_month IS NOT NULL;
                        CREATE INDEX IF NOT EXISTS idx_usage_events_user_id ON usage_events(user_id)
                            WHERE user_id IS NOT NULL;
                        CREATE INDEX IF NOT EXISTS idx_usage_events_outbound_date ON usage_events(event_date, outbound_target)
                            WHERE event_type = 'outbound_booking_click';
                        COMMIT;
                        """
                    )
                except Exception:
                    if conn.in_transaction:
                        conn.rollback()
                    raise
                finally:
                    conn.execute("PRAGMA foreign_keys = ON;")

            # Ensure analytics expansion indexes exist idempotently on every startup
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_usage_events_outbound_date
                    ON usage_events(event_date, outbound_target)
                    WHERE event_type = 'outbound_booking_click';
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_alert_deliveries_status_sent
                    ON alert_deliveries(delivery_status, sent_at);
                """
            )

            # Seed baseline bonus sync completion timestamp once on existing live DBs
            # so partial window uploads during the next sync do not prematurely advance
            # the dashboard's "last synced" timestamp before the full run completes.
            existing_comp = conn.execute(
                "SELECT 1 FROM elal_tuesday_deals WHERE deal_date = ?",
                (self.BONUS_SYNC_COMPLETION_KEY,),
            ).fetchone()
            if existing_comp is None:
                live_max_row = conn.execute(
                    """
                    SELECT MAX(fetched_at) AS max_fetched
                    FROM elal_bonus_availability
                    WHERE source_url LIKE '%#live%'
                    """
                ).fetchone()
                raw_max = (
                    str(live_max_row["max_fetched"] or "").strip()
                    if live_max_row is not None
                    else ""
                )
                max_dt = _parse_iso_utc(raw_max) if raw_max else None
                if max_dt is not None:
                    norm_max = (
                        max_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
                    )
                    baseline_json = json.dumps(
                        {
                            "completed_at": norm_max,
                            "sync_mode": "all",
                            "sync_source": "migration_baseline",
                            "windows_total": 0,
                            "windows_synced": 0,
                            "records_synced": 0,
                        },
                        ensure_ascii=False,
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO elal_tuesday_deals (
                            deal_date, discount_pct, headline_he, subtitle_he,
                            periods_json, source_url, ingestion_method,
                            raw_text_sha256, scanned_at, updated_at
                        ) VALUES (?, 50, '', '', ?, 'https://www.elal.com/rbddataclients/', 'manual_api', NULL, ?, ?)
                        """,
                        (self.BONUS_SYNC_COMPLETION_KEY, baseline_json, norm_max, norm_max),
                    )

            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA foreign_keys = ON;")

    def init_schema(self) -> None:
        """Initialize the 11-table schema and run idempotent migrations."""
        self._initialize_database()

    def list_tables(self) -> list[str]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        return [str(r["name"]) for r in rows]

    def list_indexes(self) -> list[str]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        return [str(r["name"]) for r in rows]

    def get_health_status(self) -> dict[str, Any]:
        """Return SQLite version, WAL mode status, and table count."""
        with self.connection() as conn:
            ver_row = conn.execute("SELECT sqlite_version() AS v").fetchone()
            mode_row = conn.execute("PRAGMA journal_mode;").fetchone()
            fk_row = conn.execute("PRAGMA foreign_keys;").fetchone()
            tables = conn.execute(
                "SELECT COUNT(*) AS cnt FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone()
        mode_val = str(mode_row[0]).lower() if mode_row else ""
        return {
            "status": "ok",
            "sqlite_version": str(ver_row["v"]) if ver_row else sqlite3.sqlite_version,
            "wal_mode": mode_val in ("wal", "memory"),
            "journal_mode": mode_val,
            "foreign_keys": bool(fk_row[0]) if fk_row else True,
            "tables_count": int(tables["cnt"]) if tables else 0,
        }

    @staticmethod
    def is_live_fetch_mode() -> bool:
        """Return True when running in production live-fetch mode (`ELAL_LIVE_FETCH_ENABLED=1`),
        where synthetic/seeded flight inventory must NEVER be fabricated.
        """
        return os.environ.get("ELAL_LIVE_FETCH_ENABLED", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )

    def seed_initial_data(self) -> None:
        """Idempotently seed MoE calendars and (only in offline/test mode) El Al award inventory.

        Never seeds any personal `family_profiles` rows (zero shared profile exposure).
        """
        live_mode = self.is_live_fetch_mode()
        with self.connection() as conn:
            moe_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM moe_vacation_windows"
            ).fetchone()
            has_moe_windows = bool(moe_row and int(moe_row["cnt"]) > 0)

            if live_mode:
                # Purge any pre-seeded fictitious rows (which lack `#live` in source_url)
                # First remove dependent proposals & itineraries referencing non-live bonus rows
                conn.execute(
                    """
                    DELETE FROM vacation_option_proposals
                    WHERE itinerary_id IN (
                        SELECT id FROM flight_itineraries
                        WHERE outbound_bonus_id IN (
                            SELECT id FROM elal_bonus_availability WHERE source_url NOT LIKE '%#live%'
                        )
                        OR inbound_bonus_id IN (
                            SELECT id FROM elal_bonus_availability WHERE source_url NOT LIKE '%#live%'
                        )
                    )
                    """
                )
                conn.execute(
                    """
                    DELETE FROM flight_itineraries
                    WHERE outbound_bonus_id IN (
                        SELECT id FROM elal_bonus_availability WHERE source_url NOT LIKE '%#live%'
                    )
                    OR inbound_bonus_id IN (
                        SELECT id FROM elal_bonus_availability WHERE source_url NOT LIKE '%#live%'
                    )
                    """
                )
                conn.execute(
                    "DELETE FROM elal_bonus_availability WHERE source_url NOT LIKE '%#live%'"
                )
                has_bonus_rows = True
            else:
                bonus_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM elal_bonus_availability"
                ).fetchone()
                has_bonus_rows = bool(bonus_row and int(bonus_row["cnt"]) > 0)

        if not has_moe_windows:
            self.upsert_moe_windows(load_bundled_moe_windows())

        if not has_bonus_rows and not live_mode:
            self.upsert_elal_bonus(build_seeded_elal_bonus_availability())

    def get_profile(
        self, profile_id: Optional[str] = None
    ) -> Optional[FamilyProfile]:
        """Load a non-quarantined `FamilyProfile` by explicit ID (never falls back to arbitrary user rows)."""
        target_id = profile_id if profile_id is not None else "default-family-profile"
        if not target_id:
            return None
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM family_profiles WHERE id = ? AND is_legacy_quarantined = 0",
                (target_id,),
            ).fetchone()
            if row is None:
                return None

            pid = str(row["id"])
            child_rows = conn.execute(
                "SELECT * FROM child_frameworks WHERE family_profile_id = ? ORDER BY child_age_years ASC, id ASC",
                (pid,),
            ).fetchall()
            wallet_rows = conn.execute(
                "SELECT * FROM passenger_loyalty_wallets WHERE family_profile_id = ? ORDER BY passenger_id ASC, program_code ASC",
                (pid,),
            ).fetchall()

        children = [ChildFramework.from_dict(dict(r)) for r in child_rows]
        wallets = [PassengerLoyaltyWallet.from_dict(dict(r)) for r in wallet_rows]
        prof_dict = dict(row)
        prof_dict["children"] = children
        prof_dict["passenger_loyalty_wallets"] = wallets
        return FamilyProfile.from_dict(prof_dict)

    def get_profile_for_user(self, user_id: str) -> Optional[FamilyProfile]:
        """Load the non-quarantined `FamilyProfile` owned strictly by `user_id`."""
        if not user_id or not str(user_id).strip():
            return None
        with self.connection() as conn:
            row = conn.execute(
                "SELECT id FROM family_profiles WHERE user_id = ? AND is_legacy_quarantined = 0 LIMIT 1",
                (str(user_id).strip(),),
            ).fetchone()
        if row is None:
            return None
        return self.get_profile(str(row["id"]))

    def save_profile_for_user(
        self, user_id: str, profile: FamilyProfile | dict[str, Any]
    ) -> FamilyProfile:
        """Atomically save a `FamilyProfile` scoped strictly to `user_id` with namespaced child/wallet PKs."""
        clean_uid = str(user_id or "").strip()
        if not clean_uid:
            raise ValueError("user_id is required to save a user profile")
        prof_id = f"user-profile-{clean_uid}"
        if isinstance(profile, FamilyProfile):
            raw_dict = profile.to_dict()
        else:
            raw_dict = dict(profile)
        raw_dict["id"] = prof_id
        prof = FamilyProfile.from_dict(raw_dict)
        prof.id = prof_id
        for idx, child in enumerate(prof.children, start=1):
            child.id = f"{prof_id}:child:{idx}"
            child.family_profile_id = prof_id
            if not child.child_name or not child.child_name.strip():
                child.child_name = "ילד/ה"
        for idx, wallet in enumerate(prof.passenger_loyalty_wallets, start=1):
            wallet.id = f"{prof_id}:wallet:{idx}"
            wallet.family_profile_id = prof_id
        return self._persist_profile_row(prof, user_id=clean_uid, namespace_all=True)

    def save_profile(
        self,
        profile: FamilyProfile | dict[str, Any],
        user_id: Optional[str] = None,
    ) -> FamilyProfile:
        """Atomically validate and upsert `family_profiles`, `child_frameworks`, and `passenger_loyalty_wallets`."""
        if user_id is not None:
            return self.save_profile_for_user(user_id, profile)
        prof = (
            profile
            if isinstance(profile, FamilyProfile)
            else FamilyProfile.from_dict(profile)
        )
        return self._persist_profile_row(prof, user_id=None, namespace_all=False)

    def _persist_profile_row(
        self,
        prof: FamilyProfile,
        user_id: Optional[str],
        namespace_all: bool,
    ) -> FamilyProfile:
        now = _now_iso()
        prof.updated_at = now
        if not prof.created_at:
            prof.created_at = now

        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO family_profiles (
                    id, user_id, is_legacy_quarantined, profile_name, adults_count,
                    matmid_points_balance, has_flycard, flycard_tier,
                    flycard_companion_vouchers, point_valuation_usd,
                    preferred_currency, created_at, updated_at
                ) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    user_id = COALESCE(excluded.user_id, family_profiles.user_id),
                    is_legacy_quarantined = 0,
                    profile_name = excluded.profile_name,
                    adults_count = excluded.adults_count,
                    matmid_points_balance = excluded.matmid_points_balance,
                    has_flycard = excluded.has_flycard,
                    flycard_tier = excluded.flycard_tier,
                    flycard_companion_vouchers = excluded.flycard_companion_vouchers,
                    point_valuation_usd = excluded.point_valuation_usd,
                    preferred_currency = excluded.preferred_currency,
                    updated_at = excluded.updated_at
                """,
                (
                    prof.id,
                    user_id,
                    prof.profile_name,
                    prof.adults_count,
                    prof.matmid_points_balance,
                    1 if prof.has_flycard else 0,
                    prof.flycard_tier,
                    prof.flycard_companion_vouchers,
                    prof.point_valuation_usd,
                    prof.preferred_currency,
                    prof.created_at,
                    prof.updated_at,
                ),
            )

            conn.execute(
                "DELETE FROM child_frameworks WHERE family_profile_id = ?",
                (prof.id,),
            )
            seen_child_ids: set[str] = set()
            for idx, child in enumerate(prof.children, start=1):
                cid = f"{prof.id}:child:{idx}" if namespace_all else (child.id or f"{prof.id}:child:{idx}")
                if not namespace_all:
                    existing_c = conn.execute(
                        "SELECT family_profile_id FROM child_frameworks WHERE id = ?",
                        (cid,),
                    ).fetchone()
                    if existing_c is not None or cid in seen_child_ids:
                        cid = f"{prof.id}:child:{idx}"
                seen_child_ids.add(cid)
                child.id = cid
                child.family_profile_id = prof.id
                child_dict = child.to_dict()
                conn.execute(
                    """
                    INSERT INTO child_frameworks (
                        id, family_profile_id, child_name, child_age_years,
                        birth_date, passenger_Current_type, framework_type,
                        education_stream, school_week_days, holiday_extension_mode,
                        treat_camp_as_vacation, max_school_days_missed,
                        absence_penalty_weight, bagrut_blackout_dates_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        prof.id,
                        child.child_name,
                        child.child_age_years,
                        child_dict["birth_date"],
                        child.passenger_Current_type,
                        child_dict["framework_type"],
                        child.education_stream,
                        child.school_week_days,
                        child_dict["holiday_extension_mode"],
                        1 if child.treat_camp_as_vacation else 0,
                        child.max_school_days_missed,
                        child.absence_penalty_weight,
                        child_dict["bagrut_blackout_dates_json"],
                    ),
                )

            conn.execute(
                "DELETE FROM passenger_loyalty_wallets WHERE family_profile_id = ?",
                (prof.id,),
            )
            seen_wallet_ids: set[str] = set()
            for idx, wallet in enumerate(prof.passenger_loyalty_wallets, start=1):
                wid = f"{prof.id}:wallet:{idx}" if namespace_all else (wallet.id or f"{prof.id}:wallet:{idx}")
                if not namespace_all:
                    existing_w = conn.execute(
                        "SELECT family_profile_id FROM passenger_loyalty_wallets WHERE id = ?",
                        (wid,),
                    ).fetchone()
                    if existing_w is not None or wid in seen_wallet_ids:
                        wid = f"{prof.id}:wallet:{idx}"
                seen_wallet_ids.add(wid)
                wallet.id = wid
                wallet.family_profile_id = prof.id
                wallet_dict = wallet.to_dict()
                conn.execute(
                    """
                    INSERT INTO passenger_loyalty_wallets (
                        id, family_profile_id, passenger_id, passenger_name,
                        program_code, available_points, can_pool_with_family,
                        pool_group_id, transfer_ratio_to_airline,
                        has_club_credit_card, companion_vouchers_count,
                        point_valuation_cents, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        wid,
                        prof.id,
                        wallet.passenger_id,
                        wallet.passenger_name,
                        wallet_dict["program_code"],
                        wallet.available_points,
                        1 if wallet.can_pool_with_family else 0,
                        wallet.pool_group_id,
                        wallet.transfer_ratio_to_airline,
                        1 if wallet.has_club_credit_card else 0,
                        wallet.companion_vouchers_count,
                        wallet.point_valuation_cents,
                        wallet_dict["updated_at"],
                    ),
                )

        reloaded = (
            self.get_profile_for_user(user_id)
            if user_id is not None
            else self.get_profile(prof.id)
        )
        if reloaded is None:
            raise RuntimeError(f"Failed to reload saved profile {prof.id}")
        return reloaded

    def delete_profile(self, profile_id: str) -> bool:
        """Delete a family profile (cascading to children, wallets, and queries)."""
        with self.connection() as conn:
            cur = conn.execute(
                "DELETE FROM family_profiles WHERE id = ?", (profile_id,)
            )
            return cur.rowcount > 0

    def delete_profile_for_user(self, user_id: str) -> bool:
        """Delete only the family profile owned by `user_id`."""
        if not user_id or not str(user_id).strip():
            return False
        with self.connection() as conn:
            cur = conn.execute(
                "DELETE FROM family_profiles WHERE user_id = ?",
                (str(user_id).strip(),),
            )
            return cur.rowcount > 0

    def get_moe_windows(
        self, school_year: str, framework_type: Optional[str] = None
    ) -> list[MoEVacationWindow]:
        """Query `moe_vacation_windows` for a school year and optional framework."""
        with self.connection() as conn:
            if framework_type:
                fw_val = (
                    framework_type.value
                    if isinstance(framework_type, MoEFrameworkType)
                    else str(framework_type)
                )
                rows = conn.execute(
                    """
                    SELECT * FROM moe_vacation_windows
                    WHERE school_year = ? AND framework_type = ?
                    ORDER BY start_date ASC, holiday_code ASC
                    """,
                    (school_year, fw_val),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM moe_vacation_windows
                    WHERE school_year = ?
                    ORDER BY start_date ASC, framework_type ASC
                    """,
                    (school_year,),
                ).fetchall()
        return [MoEVacationWindow.from_dict(dict(r)) for r in rows]

    def upsert_moe_windows(
        self, windows: list[MoEVacationWindow | dict[str, Any]]
    ) -> int:
        """Atomically insert or replace `moe_vacation_windows` rows."""
        parsed = [
            w if isinstance(w, MoEVacationWindow) else MoEVacationWindow.from_dict(w)
            for w in windows
        ]
        if not parsed:
            return 0
        with self.connection() as conn:
            for w in parsed:
                wd = w.to_dict()
                conn.execute(
                    """
                    INSERT OR REPLACE INTO moe_vacation_windows (
                        id, school_year, circular_id, holiday_code,
                        holiday_name_he, holiday_name_en, framework_type,
                        start_date, end_date, resumes_on_date,
                        is_covered_by_nitzanim, nitzanim_start_date, nitzanim_end_date,
                        tlv_airport_closed,
                        calendar_sync_source, last_synced_at, source_reference
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        wd["id"],
                        wd["school_year"],
                        wd["circular_id"],
                        wd["holiday_code"],
                        wd["holiday_name_he"],
                        wd["holiday_name_en"],
                        wd["framework_type"],
                        wd["start_date"],
                        wd["end_date"],
                        wd["resumes_on_date"],
                        1 if w.is_covered_by_nitzanim else 0,
                        wd["nitzanim_start_date"],
                        wd["nitzanim_end_date"],
                        1 if w.tlv_airport_closed else 0,
                        wd["calendar_sync_source"],
                        wd["last_synced_at"],
                        wd["source_reference"],
                    ),
                )
        return len(parsed)

    def get_cached_elal_bonus(
        self,
        destinations: Optional[list[str]] = None,
        start_date: Optional[date | str] = None,
        end_date: Optional[date | str] = None,
        origin: str = "TLV",
        direction: Optional[str] = None,
        include_expired: bool = True,
    ) -> list[ElAlBonusAvailability]:
        """Query `elal_bonus_availability` matching route and date range."""
        clauses: list[str] = []
        params: list[Any] = []

        orig = origin.upper()
        norm_dests = (
            [d.upper() for d in destinations if d and d.upper() != "ANYWHERE"]
            if destinations
            else []
        )
        if norm_dests:
            placeholders = ",".join("?" for _ in norm_dests)
            clauses.append(
                f"((origin_iata = ? AND destination_iata IN ({placeholders})) "
                f"OR (origin_iata IN ({placeholders}) AND destination_iata = ?))"
            )
            params.extend([orig, *norm_dests, *norm_dests, orig])

        if direction:
            clauses.append("direction = ?")
            params.append(direction.upper())

        s_str = _to_date_str(start_date)
        e_str = _to_date_str(end_date)
        if s_str:
            clauses.append("flight_date >= ?")
            params.append(s_str)
        if e_str:
            clauses.append("flight_date <= ?")
            params.append(e_str)
        if not include_expired:
            clauses.append("expires_at > ?")
            params.append(_now_iso())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM elal_bonus_availability {where_sql} ORDER BY flight_date ASC, flight_number ASC"
        with self.connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [ElAlBonusAvailability.from_dict(dict(r)) for r in rows]

    def is_elal_bonus_cache_fresh(
        self,
        destinations: list[str],
        start_date: date | str,
        end_date: date | str,
        origin: str = "TLV",
    ) -> bool:
        """Check whether non-expired Tier-1 cache records exist for the route/dates."""
        fresh_rows = self.get_cached_elal_bonus(
            destinations=destinations,
            start_date=start_date,
            end_date=end_date,
            origin=origin,
            include_expired=False,
        )
        return len(fresh_rows) > 0

    def upsert_elal_bonus(
        self,
        records: list[ElAlBonusAvailability | dict[str, Any]],
        ttl_seconds: int = 14400,
    ) -> int:
        """Insert or replace `elal_bonus_availability` rows with a 4-hour default TTL."""
        now_dt = datetime.now(UTC).replace(microsecond=0)
        fetched_iso = now_dt.isoformat().replace("+00:00", "Z")
        expires_iso = (
            (now_dt + timedelta(seconds=ttl_seconds)).isoformat().replace("+00:00", "Z")
        )

        parsed = [
            r
            if isinstance(r, ElAlBonusAvailability)
            else ElAlBonusAvailability.from_dict(r)
            for r in records
        ]
        if not parsed:
            return 0

        with self.connection() as conn:
            for rec in parsed:
                rd = rec.to_dict()
                f_at = rd.get("fetched_at") or fetched_iso
                raw_exp = str(rd.get("expires_at") or "").strip()
                if not raw_exp or raw_exp == f_at or ttl_seconds != 14400:
                    e_at = expires_iso
                else:
                    e_at = raw_exp
                rec.fetched_at = f_at
                rec.expires_at = e_at
                conn.execute(
                    """
                    INSERT OR REPLACE INTO elal_bonus_availability (
                        id, origin_iata, destination_iata, direction,
                        flight_number, operating_carrier, flight_date,
                        departure_time_local, arrival_time_local, aircraft_type,
                        economy_award_seats, economy_seats_is_two_plus, economy_rbd_code,
                        premium_award_seats, premium_seats_is_two_plus, premium_rbd_code,
                        business_award_seats, business_seats_is_two_plus, business_rbd_code,
                        award_zone, economy_points_per_pax, premium_points_per_pax,
                        business_points_per_pax, flycard_promo_active,
                        taxes_usd_per_pax, source_url, fetched_at, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rd["id"],
                        rd["origin_iata"],
                        rd["destination_iata"],
                        rd["direction"],
                        rd["flight_number"],
                        rd["operating_carrier"],
                        rd["flight_date"],
                        rd["departure_time_local"],
                        rd["arrival_time_local"],
                        rd["aircraft_type"],
                        rec.economy_award_seats,
                        1 if rec.economy_seats_is_two_plus else 0,
                        rd["economy_rbd_code"],
                        rec.premium_award_seats,
                        1 if rec.premium_seats_is_two_plus else 0,
                        rd["premium_rbd_code"],
                        rec.business_award_seats,
                        1 if rec.business_seats_is_two_plus else 0,
                        rd["business_rbd_code"],
                        rd["award_zone"],
                        rec.economy_points_per_pax,
                        rec.premium_points_per_pax,
                        rec.business_points_per_pax,
                        1 if rec.flycard_promo_active else 0,
                        rec.taxes_usd_per_pax,
                        rd["source_url"],
                        f_at,
                        e_at,
                    ),
                )
        return len(parsed)

    def reconcile_live_bonus_slices(
        self,
        slices: list[dict[str, Any]],
    ) -> int:
        """Zero out or delete stale `#live` bonus rows within verified scanned slices before re-importing.

        Each slice in `slices` contains:
        - `destinations`: list of 3-letter airport IATA codes actually scanned in this batch
        - `start_date`: `date` or `'YYYY-MM-DD'` inclusive start of scanned window
        - `end_date`: `date` or `'YYYY-MM-DD'` inclusive end of scanned window
        - `cabins`: list of queried RBD cabin buckets (`'E'`, `'A'`, `'I'`)
        """
        if not slices:
            return 0

        reconciled_total = 0
        with self.connection() as conn:
            for sl in slices:
                dests = [
                    str(d).strip().upper()
                    for d in (sl.get("destinations") or [])
                    if str(d).strip()
                ]
                if not dests:
                    continue
                s_raw = sl.get("start_date")
                e_raw = sl.get("end_date")
                start_iso = (
                    s_raw.isoformat()
                    if isinstance(s_raw, date)
                    else str(s_raw)[:10]
                )
                end_iso = (
                    e_raw.isoformat()
                    if isinstance(e_raw, date)
                    else str(e_raw)[:10]
                )
                cabins = {
                    str(c).strip().upper()
                    for c in (sl.get("cabins") or ["E", "A"])
                    if str(c).strip()
                }
                if not cabins:
                    continue

                placeholders = ",".join("?" for _ in dests)
                params: list[Any] = [start_iso, end_iso, *dests, *dests]
                rows = conn.execute(
                    f"""
                    SELECT id,
                           origin_iata, destination_iata, direction, flight_date,
                           economy_award_seats, economy_seats_is_two_plus,
                           premium_award_seats, premium_seats_is_two_plus,
                           business_award_seats, business_seats_is_two_plus
                    FROM elal_bonus_availability
                    WHERE source_url LIKE '%#live%'
                      AND flight_date >= ?
                      AND flight_date <= ?
                      AND (
                          (direction = 'OUTBOUND' AND destination_iata IN ({placeholders}))
                          OR (direction = 'INBOUND' AND origin_iata IN ({placeholders}))
                      )
                    """,
                    params,
                ).fetchall()

                if not rows:
                    continue

                delete_ids: list[str] = []
                updates: list[tuple[int, int, int, int, int, int, str]] = []
                touched_ids: list[str] = []

                for r in rows:
                    rid = str(r["id"])
                    prev_e = int(r["economy_award_seats"] or 0)
                    prev_p = int(r["premium_award_seats"] or 0)
                    prev_b = int(r["business_award_seats"] or 0)
                    e_seats = 0 if "E" in cabins else prev_e
                    e_two = 0 if "E" in cabins else int(r["economy_seats_is_two_plus"] or 0)
                    p_seats = 0 if "A" in cabins else prev_p
                    p_two = 0 if "A" in cabins else int(r["premium_seats_is_two_plus"] or 0)
                    b_seats = 0 if "I" in cabins else prev_b
                    b_two = 0 if "I" in cabins else int(r["business_seats_is_two_plus"] or 0)

                    touched_ids.append(rid)
                    if e_seats <= 0 and p_seats <= 0 and b_seats <= 0:
                        delete_ids.append(rid)
                    else:
                        updates.append((e_seats, e_two, p_seats, p_two, b_seats, b_two, rid))

                # Remove any cached itineraries/proposals referencing modified/sold-out bonus rows
                for chunk_start in range(0, len(touched_ids), 400):
                    id_chunk = touched_ids[chunk_start : chunk_start + 400]
                    id_ph = ",".join("?" for _ in id_chunk)
                    conn.execute(
                        f"""
                        DELETE FROM vacation_option_proposals
                        WHERE itinerary_id IN (
                            SELECT id FROM flight_itineraries
                            WHERE outbound_bonus_id IN ({id_ph})
                               OR inbound_bonus_id IN ({id_ph})
                        )
                        """,
                        [*id_chunk, *id_chunk],
                    )
                    conn.execute(
                        f"""
                        DELETE FROM flight_itineraries
                        WHERE outbound_bonus_id IN ({id_ph})
                           OR inbound_bonus_id IN ({id_ph})
                        """,
                        [*id_chunk, *id_chunk],
                    )

                for upd in updates:
                    conn.execute(
                        """
                        UPDATE elal_bonus_availability
                        SET economy_award_seats = ?,
                            economy_seats_is_two_plus = ?,
                            premium_award_seats = ?,
                            premium_seats_is_two_plus = ?,
                            business_award_seats = ?,
                            business_seats_is_two_plus = ?
                        WHERE id = ?
                        """,
                        upd,
                    )

                for chunk_start in range(0, len(delete_ids), 400):
                    del_chunk = delete_ids[chunk_start : chunk_start + 400]
                    del_ph = ",".join("?" for _ in del_chunk)
                    conn.execute(
                        f"DELETE FROM elal_bonus_availability WHERE id IN ({del_ph})",
                        del_chunk,
                    )

                reconciled_total += len(touched_ids)

        return reconciled_total

    def get_commercial_flights(
        self,
        origin: str,
        destinations: list[str],
        departure_date: date | str,
        return_date: date | str,
        airline_selection_mode: str = "ALL_AIRLINES",
        include_sundor: bool = True,
        direct_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Return commercial flight offerings for a route and date pair."""
        if self.is_live_fetch_mode():
            return []
        dep = (
            departure_date
            if isinstance(departure_date, date)
            else date.fromisoformat(str(departure_date)[:10])
        )
        ret = (
            return_date
            if isinstance(return_date, date)
            else date.fromisoformat(str(return_date)[:10])
        )
        return generate_commercial_flights_for_route(
            origin=origin,
            destinations=destinations,
            departure_date=dep,
            return_date=ret,
            airline_selection_mode=airline_selection_mode,
            include_sundor=include_sundor,
            direct_only=direct_only,
        )

    @staticmethod
    def _write_search_query_on_conn(
        conn: sqlite3.Connection,
        query: FlightSearchQuery | dict[str, Any],
    ) -> FlightSearchQuery:
        explicit_null_profile = (
            isinstance(query, dict)
            and "family_profile_id" in query
            and query["family_profile_id"] is None
        )
        q = (
            query
            if isinstance(query, FlightSearchQuery)
            else FlightSearchQuery.from_dict(query)
        )
        if explicit_null_profile:
            q.family_profile_id = None  # type: ignore[assignment]
        qd = q.to_dict()
        conn.execute(
            """
            INSERT OR REPLACE INTO flight_search_queries (
                id, family_profile_id, date_selection_mode, airline_selection_mode,
                search_elal_bonus_tickets, include_sundor_flights, origin_iata,
                destination_iatas_json, specific_departure_date, specific_return_date,
                flex_days_plus_minus, school_year, target_holiday_codes_json,
                direct_holiday_code, direct_target_year, min_trip_nights,
                max_trip_nights, max_bridge_days_shift, overlap_policy,
                preferred_cabins_json, enabled_loyalty_programs_json,
                preferred_vacation_types_json, weather_filter_mode,
                min_weather_suitability_score,
                allow_hybrid_bonus_cash, direct_flights_only, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                qd["id"],
                qd["family_profile_id"],
                qd["date_selection_mode"],
                qd["airline_selection_mode"],
                1 if q.search_elal_bonus_tickets else 0,
                1 if q.include_sundor_flights else 0,
                qd["origin_iata"],
                qd["destination_iatas_json"],
                qd["specific_departure_date"],
                qd["specific_return_date"],
                q.flex_days_plus_minus,
                qd["school_year"],
                qd["target_holiday_codes_json"],
                qd["direct_holiday_code"],
                qd["direct_target_year"],
                q.min_trip_nights,
                q.max_trip_nights,
                q.max_bridge_days_shift,
                qd["overlap_policy"],
                qd["preferred_cabins_json"],
                qd["enabled_loyalty_programs_json"],
                qd["preferred_vacation_types_json"],
                qd["weather_filter_mode"],
                qd["min_weather_suitability_score"],
                1 if q.allow_hybrid_bonus_cash else 0,
                1 if q.direct_flights_only else 0,
                qd["created_at"],
            ),
        )
        return q

    def save_search_query(
        self, query: FlightSearchQuery | dict[str, Any]
    ) -> FlightSearchQuery:
        """Persist a `FlightSearchQuery` row in `flight_search_queries`."""
        with self.connection() as conn:
            return self._write_search_query_on_conn(conn, query)

    @staticmethod
    def _write_itinerary_on_conn(
        conn: sqlite3.Connection,
        itinerary: FlightItinerary | dict[str, Any],
    ) -> FlightItinerary:
        itin = (
            itinerary
            if isinstance(itinerary, FlightItinerary)
            else FlightItinerary.from_dict(itinerary)
        )
        it_dict = itin.to_dict()
        conn.execute(
            """
            INSERT OR REPLACE INTO flight_itineraries (
                id, search_query_id, origin_iata, destination_iata, return_origin_iata,
                destination_city_he, destination_city_en, departure_date, return_date,
                trip_nights, primary_carrier_iata, is_elal_flight, utilizes_elal_bonus,
                fulfillment_strategy, outbound_legs_json, inbound_legs_json,
                outbound_bonus_id, inbound_bonus_id,
                seated_passengers_count, bonus_tickets_count, cash_tickets_count, primary_cabin,
                points_used_by_wallet_json, requires_two_plus_seat_verification,
                total_matmid_points, total_taxes_and_fees_usd,
                total_supplemental_cash_fares_usd, total_baggage_fees_usd,
                total_out_of_pocket_cash_usd, full_cash_benchmark_usd,
                net_cash_saved_usd, cents_per_point_value,
                rbddataclients_verify_url, booking_deep_link_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                it_dict["id"],
                it_dict["search_query_id"],
                it_dict["origin_iata"],
                it_dict["destination_iata"],
                it_dict["return_origin_iata"],
                it_dict["destination_city_he"],
                it_dict["destination_city_en"],
                it_dict["departure_date"],
                it_dict["return_date"],
                itin.trip_nights,
                it_dict["primary_carrier_iata"],
                1 if itin.is_elal_flight else 0,
                1 if itin.utilizes_elal_bonus else 0,
                it_dict["fulfillment_strategy"],
                it_dict["outbound_legs_json"],
                it_dict["inbound_legs_json"],
                it_dict["outbound_bonus_id"],
                it_dict["inbound_bonus_id"],
                itin.seated_passengers_count,
                itin.bonus_tickets_count,
                itin.cash_tickets_count,
                itin.primary_cabin,
                json.dumps(itin.points_used_by_wallet),
                1 if itin.requires_two_plus_seat_verification else 0,
                itin.total_matmid_points,
                itin.total_taxes_and_fees_usd,
                itin.total_supplemental_cash_fares_usd,
                itin.total_baggage_fees_usd,
                itin.total_out_of_pocket_cash_usd,
                itin.full_cash_benchmark_usd,
                itin.net_cash_saved_usd,
                itin.cents_per_point_value,
                it_dict["rbddataclients_verify_url"],
                it_dict["booking_deep_link_url"],
            ),
        )
        return itin

    def save_itinerary(
        self, itinerary: FlightItinerary | dict[str, Any]
    ) -> FlightItinerary:
        """Persist a `FlightItinerary` row in `flight_itineraries`."""
        with self.connection() as conn:
            return self._write_itinerary_on_conn(conn, itinerary)

    def _write_proposal_on_conn(
        self,
        conn: sqlite3.Connection,
        proposal: VacationOptionProposal | dict[str, Any],
    ) -> VacationOptionProposal:
        prop = (
            proposal
            if isinstance(proposal, VacationOptionProposal)
            else VacationOptionProposal.from_dict(proposal)
        )
        if prop.itinerary is not None:
            if not prop.itinerary.search_query_id and prop.search_query_id:
                prop.itinerary.search_query_id = prop.search_query_id
            self._write_itinerary_on_conn(conn, prop.itinerary)
            prop.itinerary_id = prop.itinerary.id

        pd = prop.to_dict()
        conn.execute(
            """
            INSERT OR REPLACE INTO vacation_option_proposals (
                id, search_query_id, itinerary_id, associated_holiday_codes_json,
                window_set_type, school_absence_penalty, childcare_coverage_gain,
                per_child_impact_json, total_school_days_missed_across_children,
                max_single_child_school_days_missed, holiday_alignment_score,
                flight_bonus_value_score, weather_suitability_score,
                vacation_type_scores_json, weather_metrics_json,
                alternative_strategies_json, ctos_breakdown_json,
                combined_trip_optimization_score,
                explanation_summary_he, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pd["id"],
                pd["search_query_id"],
                pd["itinerary_id"],
                pd["associated_holiday_codes_json"],
                pd["window_set_type"],
                prop.school_absence_penalty,
                prop.childcare_coverage_gain,
                pd["per_child_impact_json"],
                prop.total_school_days_missed_across_children,
                prop.max_single_child_school_days_missed,
                prop.holiday_alignment_score,
                prop.flight_bonus_value_score,
                float(prop.weather_suitability_score) if prop.weather_suitability_score is not None else 0.0,
                pd["vacation_type_scores_json"],
                pd["weather_metrics_json"],
                pd["alternative_strategies_json"],
                pd["ctos_breakdown_json"],
                prop.combined_trip_optimization_score,
                pd["explanation_summary_he"],
                pd["created_at"],
            ),
        )
        return prop

    def save_proposal(
        self, proposal: VacationOptionProposal | dict[str, Any]
    ) -> VacationOptionProposal:
        """Persist a `VacationOptionProposal` (and its embedded `itinerary` if present)."""
        with self.connection() as conn:
            return self._write_proposal_on_conn(conn, proposal)

    def save_search_results(
        self,
        query: FlightSearchQuery | dict[str, Any],
        proposals: list[VacationOptionProposal],
    ) -> list[VacationOptionProposal]:
        """Atomically persist `flight_search_queries`, `flight_itineraries`, and `vacation_option_proposals` in one transaction."""
        with self.connection() as conn:
            q = self._write_search_query_on_conn(conn, query)
            saved: list[VacationOptionProposal] = []
            for prop in proposals:
                prop.search_query_id = q.id
                if prop.itinerary is not None:
                    prop.itinerary.search_query_id = q.id
                saved.append(self._write_proposal_on_conn(conn, prop))
            return saved

    def get_proposal_by_id(
        self, proposal_id: str
    ) -> Optional[VacationOptionProposal]:
        """Load a single `VacationOptionProposal` joined with its `FlightItinerary`."""
        with self.connection() as conn:
            p_row = conn.execute(
                "SELECT * FROM vacation_option_proposals WHERE id = ?",
                (proposal_id,),
            ).fetchone()
            if p_row is None:
                return None
            i_row = conn.execute(
                "SELECT * FROM flight_itineraries WHERE id = ?",
                (p_row["itinerary_id"],),
            ).fetchone()

        p_dict = dict(p_row)
        if i_row is not None:
            p_dict["itinerary"] = FlightItinerary.from_dict(dict(i_row))
        return VacationOptionProposal.from_dict(p_dict)

    def get_proposals_by_ids(
        self, proposal_ids: list[str]
    ) -> list[VacationOptionProposal]:
        """Load multiple `VacationOptionProposal` records by ID."""
        if not proposal_ids:
            return []
        result: list[VacationOptionProposal] = []
        for pid in proposal_ids:
            prop = self.get_proposal_by_id(pid)
            if prop is not None:
                result.append(prop)
        return result

    def get_cached_itineraries(
        self,
        search_query_id: Optional[str] = None,
        origin: Optional[str] = None,
        destination: Optional[str] = None,
        departure_date: Optional[date | str] = None,
        return_date: Optional[date | str] = None,
        ttl_seconds: int = 21600,
        include_expired: bool = False,
    ) -> list[FlightItinerary]:
        """Query Tier-2 cached `flight_itineraries` with 6-hour (`21,600s`) default TTL."""
        clauses: list[str] = []
        params: list[Any] = []
        if search_query_id:
            clauses.append("i.search_query_id = ?")
            params.append(search_query_id)
        if origin:
            clauses.append("i.origin_iata = ?")
            params.append(origin.upper())
        if destination:
            clauses.append("i.destination_iata = ?")
            params.append(destination.upper())
        dep_str = _to_date_str(departure_date)
        ret_str = _to_date_str(return_date)
        if dep_str:
            clauses.append("i.departure_date = ?")
            params.append(dep_str)
        if ret_str:
            clauses.append("i.return_date = ?")
            params.append(ret_str)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT i.*, q.created_at AS query_created_at
            FROM flight_itineraries i
            LEFT JOIN flight_search_queries q ON i.search_query_id = q.id
            {where_sql}
            ORDER BY COALESCE(i.departure_date, i.return_date) ASC, i.id ASC
        """
        now_dt = datetime.now(UTC).replace(microsecond=0)
        with self.connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()

        results: list[FlightItinerary] = []
        for r in rows:
            row_dict = dict(r)
            q_created = row_dict.pop("query_created_at", None)
            if not include_expired and not _is_timestamp_fresh(
                q_created, ttl_seconds, now_dt=now_dt
            ):
                continue
            results.append(FlightItinerary.from_dict(row_dict))
        return results

    def is_itinerary_cache_fresh(
        self,
        search_query_id: Optional[str] = None,
        origin: Optional[str] = None,
        destination: Optional[str] = None,
        departure_date: Optional[date | str] = None,
        return_date: Optional[date | str] = None,
        ttl_seconds: int = 21600,
    ) -> bool:
        """Check whether non-expired Tier-2 (6-hour default TTL) cached itineraries exist."""
        fresh = self.get_cached_itineraries(
            search_query_id=search_query_id,
            origin=origin,
            destination=destination,
            departure_date=departure_date,
            return_date=return_date,
            ttl_seconds=ttl_seconds,
            include_expired=False,
        )
        return len(fresh) > 0

    def get_cached_proposals_for_query(
        self,
        search_query_id: str,
        ttl_seconds: int = 21600,
        include_expired: bool = False,
    ) -> list[VacationOptionProposal]:
        """Load cached `VacationOptionProposal` records for a search query within the 6h Tier-2 TTL."""
        now_dt = datetime.now(UTC).replace(microsecond=0)
        with self.connection() as conn:
            p_rows = conn.execute(
                """
                SELECT p.*, q.created_at AS query_created_at
                FROM vacation_option_proposals p
                LEFT JOIN flight_search_queries q ON p.search_query_id = q.id
                WHERE p.search_query_id = ?
                ORDER BY p.combined_trip_optimization_score DESC, p.id ASC
                """,
                (search_query_id,),
            ).fetchall()

            results: list[VacationOptionProposal] = []
            for p_row in p_rows:
                p_dict = dict(p_row)
                q_created = p_dict.pop("query_created_at", None)
                ts_to_check = p_dict.get("created_at") or q_created
                if not include_expired and not _is_timestamp_fresh(
                    ts_to_check, ttl_seconds, now_dt=now_dt
                ):
                    continue
                i_row = conn.execute(
                    "SELECT * FROM flight_itineraries WHERE id = ?",
                    (p_dict["itinerary_id"],),
                ).fetchone()
                if i_row is not None:
                    p_dict["itinerary"] = FlightItinerary.from_dict(dict(i_row))
                results.append(VacationOptionProposal.from_dict(p_dict))
        return results

    # ------------------------------------------------------------------
    # Gmail OIDC Users, Auth Sessions, PKCE Login States & Owner Scoping
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_notification_preferences(raw_prefs: Any) -> dict[str, Any]:
        """Normalize legacy or current `notification_preferences_json` payloads."""
        try:
            prefs = (
                json.loads(raw_prefs)
                if isinstance(raw_prefs, str)
                else (dict(raw_prefs) if isinstance(raw_prefs, dict) else {})
            )
            if not isinstance(prefs, dict):
                prefs = {}
        except Exception:
            prefs = {}

        marketing_opt_in = bool(prefs.get("marketing_opt_in", False))
        raw_status = prefs.get("marketing_status")
        if marketing_opt_in:
            marketing_status = "OPTED_IN"
        elif raw_status in ("UNSET", "OPTED_OUT"):
            marketing_status = str(raw_status)
        else:
            marketing_status = "UNSET"

        raw_topics = prefs.get("marketing_topics")
        if not isinstance(raw_topics, dict):
            raw_topics = {}
        marketing_topics = {
            "tuesday_deals": bool(raw_topics.get("tuesday_deals", True)),
            "hot_drops": bool(raw_topics.get("hot_drops", True)),
            "holidays_weekends": bool(raw_topics.get("holidays_weekends", True)),
        }

        return {
            "award_seat_alerts": bool(prefs.get("award_seat_alerts", False)),
            "holiday_reminders": bool(prefs.get("holiday_reminders", False)),
            "preferred_locale": str(prefs.get("preferred_locale") or "he"),
            "marketing_opt_in": marketing_opt_in,
            "marketing_status": marketing_status,
            "marketing_topics": marketing_topics,
            "marketing_banner_dismissed": bool(
                prefs.get("marketing_banner_dismissed", False)
            ),
            "onboarding_opt_out": bool(prefs.get("onboarding_opt_out", False)),
        }

    @staticmethod
    def _row_to_user_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        norm_prefs = SQLiteRepository._normalize_notification_preferences(
            d.get("notification_preferences_json") or "{}"
        )
        email_verified = bool(int(d.get("email_verified", 1)))
        notif_email = str(d.get("notification_email") or d.get("email") or "")
        return {
            "id": str(d["id"]),
            "google_sub": str(d["google_sub"]),
            "email": str(d["email"]),
            "email_verified": email_verified,
            "display_name": str(d.get("display_name") or ""),
            "notification_email": notif_email,
            "notifications_enabled": bool(int(d.get("notifications_enabled", 0))),
            "notification_preferences": norm_prefs,
            "notification_consent_updated_at": d.get("notification_consent_updated_at"),
            "notification_channel_ready": bool(email_verified and notif_email),
            "created_at": str(d.get("created_at") or ""),
            "updated_at": str(d.get("updated_at") or ""),
            "last_login_at": str(d.get("last_login_at") or ""),
        }

    def upsert_google_user(
        self,
        google_sub: str,
        email: str,
        email_verified: bool = True,
        display_name: str = "",
    ) -> dict[str, Any]:
        """Atomically upsert a verified Google/Gmail user record keyed by immutable `google_sub`."""
        norm_sub = str(google_sub or "").strip()
        norm_email = str(email or "").strip().lower()
        if not norm_sub or not norm_email:
            raise ValueError("google_sub and email are required")
        clean_name = str(display_name or "").strip()[:120]
        now = _now_iso()
        ev_int = 1 if email_verified else 0

        with self._lock:
            with self.connection() as conn:
                if not conn.in_transaction:
                    conn.execute("BEGIN IMMEDIATE")
                conflict_row = conn.execute(
                    "SELECT id FROM users WHERE email = ? AND google_sub != ?",
                    (norm_email, norm_sub),
                ).fetchone()
                if conflict_row is not None:
                    raise ValueError("Email already bound to a different Google subject")

                candidate_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO users (
                        id, google_sub, email, email_verified, display_name,
                        notification_email, notifications_enabled,
                        notification_preferences_json, notification_consent_updated_at,
                        created_at, updated_at, last_login_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, NULL, ?, ?, ?)
                    ON CONFLICT(google_sub) DO UPDATE SET
                        email = excluded.email,
                        email_verified = excluded.email_verified,
                        display_name = CASE
                            WHEN excluded.display_name != '' THEN excluded.display_name
                            ELSE users.display_name
                        END,
                        notification_email = excluded.notification_email,
                        updated_at = excluded.updated_at,
                        last_login_at = excluded.last_login_at
                    """,
                    (
                        candidate_id,
                        norm_sub,
                        norm_email,
                        ev_int,
                        clean_name,
                        norm_email,
                        '{"award_seat_alerts":false,"holiday_reminders":false,"preferred_locale":"he"}',
                        now,
                        now,
                        now,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM users WHERE google_sub = ?", (norm_sub,)
                ).fetchone()
        if row is None:
            raise RuntimeError("Failed to load upserted user")
        return self._row_to_user_dict(row)

    def get_user_by_id(self, user_id: str) -> Optional[dict[str, Any]]:
        """Fetch a user record by internal UUID."""
        if not user_id:
            return None
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (str(user_id),)).fetchone()
        return self._row_to_user_dict(row) if row is not None else None

    def get_user_by_email(self, email: str) -> Optional[dict[str, Any]]:
        """Fetch a user record by normalized email address (case-insensitive)."""
        norm = str(email or "").strip().lower()
        if not norm:
            return None
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE lower(email) = ? LIMIT 1", (norm,)
            ).fetchone()
        return self._row_to_user_dict(row) if row is not None else None

    def update_user_notifications(
        self,
        user_id: str,
        notifications_enabled: Optional[bool] = None,
        preferences: Optional[dict[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        """Update explicit opt-in notification and/or marketing consent for `user_id`.

        When `notifications_enabled` is `None`, the existing Bonus Hunter
        `users.notifications_enabled` flag is preserved untouched.
        """
        now = _now_iso()
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (str(user_id),)).fetchone()
            if row is None:
                return None
            existing_user = self._row_to_user_dict(row)
            effective_notifications_enabled = (
                existing_user["notifications_enabled"]
                if notifications_enabled is None
                else bool(notifications_enabled)
            )
            merged_prefs = dict(existing_user["notification_preferences"])
            merged_prefs["marketing_topics"] = dict(
                merged_prefs.get("marketing_topics") or {}
            )
            if isinstance(preferences, dict):
                if "award_seat_alerts" in preferences:
                    merged_prefs["award_seat_alerts"] = bool(preferences["award_seat_alerts"])
                if "holiday_reminders" in preferences:
                    merged_prefs["holiday_reminders"] = bool(preferences["holiday_reminders"])
                if "preferred_locale" in preferences and preferences["preferred_locale"] in ("he", "en"):
                    merged_prefs["preferred_locale"] = str(preferences["preferred_locale"])
                if "marketing_opt_in" in preferences:
                    opt_in_val = bool(preferences["marketing_opt_in"])
                    merged_prefs["marketing_opt_in"] = opt_in_val
                    merged_prefs["marketing_status"] = (
                        "OPTED_IN" if opt_in_val else "OPTED_OUT"
                    )
                    merged_prefs["marketing_banner_dismissed"] = True
                if "marketing_topics" in preferences and isinstance(
                    preferences["marketing_topics"], dict
                ):
                    for topic_key in ("tuesday_deals", "hot_drops", "holidays_weekends"):
                        if topic_key in preferences["marketing_topics"]:
                            merged_prefs["marketing_topics"][topic_key] = bool(
                                preferences["marketing_topics"][topic_key]
                            )
                if "marketing_banner_dismissed" in preferences:
                    merged_prefs["marketing_banner_dismissed"] = bool(
                        preferences["marketing_banner_dismissed"]
                    )
                if "onboarding_opt_out" in preferences:
                    merged_prefs["onboarding_opt_out"] = bool(
                        preferences["onboarding_opt_out"]
                    )
            elif notifications_enabled is True:
                merged_prefs["award_seat_alerts"] = True

            conn.execute(
                """
                UPDATE users
                SET notifications_enabled = ?,
                    notification_email = email,
                    notification_preferences_json = ?,
                    notification_consent_updated_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    1 if effective_notifications_enabled else 0,
                    json.dumps(merged_prefs, separators=(",", ":")),
                    now,
                    now,
                    str(user_id),
                ),
            )
            updated_row = conn.execute(
                "SELECT * FROM users WHERE id = ?", (str(user_id),)
            ).fetchone()
        return self._row_to_user_dict(updated_row) if updated_row is not None else None

    def delete_user_account(self, user_id: str) -> bool:
        """Delete a user account (cascading to sessions, family_profiles, children, wallets, queries, proposals)."""
        if not user_id:
            return False
        with self.connection() as conn:
            cur = conn.execute("DELETE FROM users WHERE id = ?", (str(user_id),))
            return cur.rowcount > 0

    def create_oauth_login_state(
        self,
        state_sha256: str,
        code_verifier: str,
        nonce: str,
        browser_binding_sha256: str,
        return_to: str,
        expires_at: str,
    ) -> None:
        """Persist a single-use PKCE + Login-CSRF state record and purge expired rows."""
        now = _now_iso()
        with self.connection() as conn:
            conn.execute("DELETE FROM oauth_login_states WHERE expires_at <= ?", (now,))
            conn.execute(
                """
                INSERT OR REPLACE INTO oauth_login_states (
                    state_sha256, code_verifier, nonce,
                    browser_binding_sha256, return_to, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state_sha256,
                    code_verifier,
                    nonce,
                    browser_binding_sha256,
                    return_to or "/",
                    now,
                    expires_at,
                ),
            )

    def consume_oauth_login_state(self, state_sha256: str) -> Optional[dict[str, Any]]:
        """Atomically fetch and delete a single-use OAuth login state by SHA-256 hash."""
        if not state_sha256:
            return None
        with self._lock:
            with self.connection() as conn:
                if not conn.in_transaction:
                    conn.execute("BEGIN IMMEDIATE")
                rows = conn.execute(
                    """
                    DELETE FROM oauth_login_states
                    WHERE state_sha256 = ?
                    RETURNING state_sha256, code_verifier, nonce,
                              browser_binding_sha256, return_to, created_at, expires_at
                    """,
                    (state_sha256,),
                ).fetchall()
                if not rows:
                    return None
                return dict(rows[0])

    def create_auth_session(
        self,
        user_id: str,
        token_sha256: str,
        csrf_token: str,
        expires_at: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
    ) -> dict[str, Any]:
        """Insert a hashed session record into `auth_sessions` (raw token is never stored)."""
        now_dt = datetime.now(UTC)
        now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        resolved_expires = expires_at
        if not resolved_expires:
            secs = max(60, int(ttl_seconds or 1209600))
            resolved_expires = (now_dt + timedelta(seconds=secs)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        session_id = str(uuid.uuid4())
        with self.connection() as conn:
            conn.execute(
                "DELETE FROM auth_sessions WHERE expires_at <= ? OR revoked_at IS NOT NULL",
                (now,),
            )
            conn.execute(
                """
                INSERT INTO auth_sessions (
                    id, user_id, token_sha256, csrf_token,
                    created_at, last_seen_at, expires_at, revoked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (session_id, user_id, token_sha256, csrf_token, now, now, resolved_expires),
            )
        return {
            "id": session_id,
            "user_id": user_id,
            "csrf_token": csrf_token,
            "created_at": now,
            "expires_at": resolved_expires,
        }

    def get_active_session_by_token_hash(
        self, token_sha256: str
    ) -> Optional[dict[str, Any]]:
        """Resolve an active, unrevoked, non-expired session joined with its `users` record."""
        if not token_sha256:
            return None
        now_dt = datetime.now(UTC).replace(microsecond=0)
        now_str = now_dt.isoformat().replace("+00:00", "Z")
        with self.connection() as conn:
            s_row = conn.execute(
                """
                SELECT id AS session_id, user_id, csrf_token, created_at, last_seen_at, expires_at, revoked_at
                FROM auth_sessions
                WHERE token_sha256 = ?
                """,
                (token_sha256,),
            ).fetchone()
            if s_row is None or s_row["revoked_at"] is not None:
                return None
            exp_dt = _parse_iso_utc(str(s_row["expires_at"]))
            if exp_dt is None or exp_dt <= now_dt:
                return None
            u_row = conn.execute(
                "SELECT * FROM users WHERE id = ?",
                (str(s_row["user_id"]),),
            ).fetchone()
            if u_row is None:
                return None
            conn.execute(
                "UPDATE auth_sessions SET last_seen_at = ? WHERE id = ?",
                (now_str, str(s_row["session_id"])),
            )
        return {
            "session_id": str(s_row["session_id"]),
            "user_id": str(s_row["user_id"]),
            "csrf_token": str(s_row["csrf_token"]),
            "expires_at": str(s_row["expires_at"]),
            "user": self._row_to_user_dict(u_row),
        }

    def revoke_session_by_token_hash(self, token_sha256: str) -> bool:
        """Immediately revoke an `auth_sessions` record by SHA-256 token digest."""
        if not token_sha256:
            return False
        now = _now_iso()
        with self.connection() as conn:
            cur = conn.execute(
                "UPDATE auth_sessions SET revoked_at = ? WHERE token_sha256 = ? AND revoked_at IS NULL",
                (now, token_sha256),
            )
            return cur.rowcount > 0

    def get_proposal_owner_info(self, proposal_id: str) -> Optional[dict[str, Any]]:
        """Return ownership metadata for a SQLite-persisted `VacationOptionProposal`."""
        if not proposal_id:
            return None
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT p.id AS proposal_id,
                       q.family_profile_id AS family_profile_id,
                       fp.user_id AS user_id,
                       COALESCE(fp.is_legacy_quarantined, 0) AS is_legacy_quarantined
                FROM vacation_option_proposals p
                JOIN flight_search_queries q ON p.search_query_id = q.id
                LEFT JOIN family_profiles fp ON q.family_profile_id = fp.id
                WHERE p.id = ?
                """,
                (proposal_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "proposal_id": str(row["proposal_id"]),
            "family_profile_id": row["family_profile_id"],
            "user_id": row["user_id"],
            "is_legacy_quarantined": bool(int(row["is_legacy_quarantined"] or 0)),
        }

    def get_bonus_sync_diagnostics(
        self, now_dt: Optional[datetime] = None
    ) -> dict[str, Any]:
        """Compute admin-only El Al bonus flight sync freshness and 12-month yearly period coverage diagnostics."""
        he_month_short = [
            "",
            "ינו׳",
            "פבר׳",
            "מרץ",
            "אפר׳",
            "מאי",
            "יונ׳",
            "יול׳",
            "אוג׳",
            "ספט׳",
            "אוק׳",
            "נוב׳",
            "דצמ׳",
        ]
        en_month_short = [
            "",
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        ]

        ref_now = (now_dt or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
        now_iso = ref_now.isoformat().replace("+00:00", "Z")
        anchor_d = ref_now.date()
        anchor_iso = anchor_d.isoformat()
        horizon_days = 350
        horizon_end_iso = (anchor_d + timedelta(days=horizon_days - 1)).isoformat()

        total_m_last = (anchor_d.year * 12 + (anchor_d.month - 1)) + 11
        last_y = total_m_last // 12
        last_m = (total_m_last % 12) + 1
        last_period_end_d = (
            date(last_y + 1, 1, 1) if last_m == 12 else date(last_y, last_m + 1, 1)
        ) - timedelta(days=1)
        last_period_end_iso = last_period_end_d.isoformat()

        with self.connection() as conn:
            live_rows = conn.execute(
                """
                SELECT origin_iata, destination_iata, direction, flight_date, fetched_at, expires_at
                FROM elal_bonus_availability
                WHERE source_url LIKE '%#live%'
                  AND expires_at > ?
                  AND flight_date >= ?
                """,
                (now_iso, anchor_iso),
            ).fetchall()
            if live_rows or self.is_live_fetch_mode():
                active_rows = live_rows
                inv_source = "LIVE" if live_rows else "EMPTY"
            else:
                active_rows = conn.execute(
                    """
                    SELECT origin_iata, destination_iata, direction, flight_date, fetched_at, expires_at
                    FROM elal_bonus_availability
                    WHERE expires_at > ?
                      AND flight_date >= ?
                    """,
                    (now_iso, anchor_iso),
                ).fetchall()
                inv_source = "SEEDED" if active_rows else "EMPTY"

            moe_holidays = conn.execute(
                """
                SELECT holiday_code,
                       MIN(holiday_name_he) AS name_he,
                       MIN(holiday_name_en) AS name_en,
                       MIN(start_date) AS start_date,
                       MAX(end_date) AS end_date
                FROM moe_vacation_windows
                WHERE end_date >= ? AND start_date <= ?
                GROUP BY school_year, holiday_code
                ORDER BY start_date ASC
                """,
                (anchor_iso, last_period_end_iso),
            ).fetchall()

        parsed_items: list[tuple[str, str, str, Optional[datetime]]] = []
        dests_all: set[str] = set()
        flight_dates: list[str] = []
        fetched_pairs: list[tuple[datetime, str]] = []

        for r in active_rows:
            orig = str(r["origin_iata"] or "").strip().upper()
            dest = str(r["destination_iata"] or "").strip().upper()
            route_dest = orig if dest == "TLV" else dest
            fdate = str(r["flight_date"] or "")[:10]
            f_raw = str(r["fetched_at"] or "").strip()
            f_dt = _parse_iso_utc(f_raw)
            f_norm = (
                f_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
                if f_dt is not None
                else f_raw
            )
            if route_dest and route_dest != "TLV":
                dests_all.add(route_dest)
            if fdate:
                flight_dates.append(fdate)
            if f_dt is not None:
                fetched_pairs.append((f_dt, f_norm))
            parsed_items.append((fdate, route_dest, f_norm, f_dt))

        total_rows = len(parsed_items)
        last_sync_utc: Optional[str] = None
        last_partial_sync_utc: Optional[str] = None
        oldest_sync_utc: Optional[str] = None
        last_age_hours: Optional[float] = None
        completed_meta = self.get_last_completed_bonus_sync()
        if fetched_pairs:
            max_dt, max_iso = max(fetched_pairs, key=lambda x: x[0])
            _, min_iso = min(fetched_pairs, key=lambda x: x[0])
            last_partial_sync_utc = max_iso
            oldest_sync_utc = min_iso
            comp_dt = (
                _parse_iso_utc(str(completed_meta.get("completed_at") or ""))
                if isinstance(completed_meta, dict)
                else None
            )
            if comp_dt is not None:
                eff_dt = comp_dt
                eff_iso = (
                    comp_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
                )
            else:
                eff_dt = max_dt
                eff_iso = max_iso
            last_sync_utc = eff_iso
            last_age_hours = round(
                max(0.0, (ref_now - eff_dt).total_seconds() / 3600.0), 1
            )

        parsed_holidays: list[tuple[str, str, str, str]] = []
        for h_row in moe_holidays:
            h_start = str(h_row["start_date"] or "")[:10]
            h_end = str(h_row["end_date"] or "")[:10]
            h_he = re.sub(
                r"(?<![\u05d0-\u05ea])\u05d9\u05d5\u05e0\u05d9(?![\u05d0-\u05ea])",
                "יונ׳",
                str(h_row["name_he"] or "").strip(),
            )
            h_en = str(h_row["name_en"] or "").strip()
            if h_start and h_end and (h_he or h_en):
                parsed_holidays.append((h_start, h_end, h_he, h_en))

        periods: list[dict[str, Any]] = []
        covered_cnt = 0
        partial_cnt = 0
        empty_cnt = 0

        for idx in range(12):
            total_m = (anchor_d.year * 12 + (anchor_d.month - 1)) + idx
            year = total_m // 12
            month = (total_m % 12) + 1
            period_key = f"{year:04d}-{month:02d}"
            month_first = date(year, month, 1)
            month_last = (
                date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
            ) - timedelta(days=1)
            eff_start_d = max(anchor_d, month_first)
            eff_start = eff_start_d.isoformat()
            eff_end = month_last.isoformat()
            active_days = max(1, (month_last - eff_start_d).days + 1)

            p_rows = [it for it in parsed_items if eff_start <= it[0] <= eff_end]
            rows_count = len(p_rows)
            destinations_count = len(
                {it[1] for it in p_rows if it[1] and it[1] != "TLV"}
            )
            distinct_dates_count = len({it[0] for it in p_rows if it[0]})
            p_fetched = [(it[3], it[2]) for it in p_rows if it[3] is not None]
            p_last_sync_utc: Optional[str] = None
            p_age_hours: Optional[float] = None
            if p_fetched:
                p_max_dt, p_max_iso = max(p_fetched, key=lambda x: x[0])
                p_last_sync_utc = p_max_iso
                p_age_hours = round(
                    max(0.0, (ref_now - p_max_dt).total_seconds() / 3600.0), 1
                )

            if rows_count == 0:
                p_status = "EMPTY"
                empty_cnt += 1
            elif (
                active_days <= 3 and rows_count >= 1 and destinations_count >= 1
            ) or (
                distinct_dates_count >= min(4, max(1, (active_days + 2) // 4))
                and destinations_count >= 3
            ):
                p_status = "COVERED"
                covered_cnt += 1
            else:
                p_status = "PARTIAL"
                partial_cnt += 1

            p_holidays_he: list[str] = []
            p_holidays_en: list[str] = []
            for h_start, h_end, h_he, h_en in parsed_holidays:
                if h_end >= eff_start and h_start <= eff_end:
                    if h_he and h_he not in p_holidays_he:
                        p_holidays_he.append(h_he)
                    if h_en and h_en not in p_holidays_en:
                        p_holidays_en.append(h_en)

            periods.append(
                {
                    "period_index": idx + 1,
                    "period_key": period_key,
                    "year": year,
                    "month": month,
                    "start_date": eff_start,
                    "end_date": eff_end,
                    "label_he": f"{he_month_short[month]} {year}",
                    "label_en": f"{en_month_short[month]} {year}",
                    "status": p_status,
                    "rows_count": rows_count,
                    "destinations_count": destinations_count,
                    "distinct_dates_count": distinct_dates_count,
                    "last_synced_at": p_last_sync_utc,
                    "last_synced_at_utc": p_last_sync_utc,
                    "sync_age_hours": p_age_hours,
                    "has_school_holiday": bool(p_holidays_he),
                    "holidays_he": p_holidays_he,
                    "holidays_en": p_holidays_en,
                }
            )

        if total_rows == 0 or last_age_hours is None:
            health_state = "EMPTY"
            overall_status = "empty"
        elif last_age_hours > 168.0:
            health_state = "STALE"
            overall_status = "stale"
        elif last_age_hours > 72.0:
            health_state = "DELAYED"
            overall_status = "delayed"
        elif covered_cnt == 0:
            health_state = "PARTIAL"
            overall_status = "partial"
        else:
            health_state = "HEALTHY"
            overall_status = "fresh"

        min_fdate = min(flight_dates) if flight_dates else None
        max_fdate = max(flight_dates) if flight_dates else None

        return {
            "checked_at_utc": now_iso,
            "as_of_utc": now_iso,
            "inventory_source": inv_source,
            "sync_source": "CHROME_EXTENSION_MANUAL",
            "sync_mode": "manual_extension_full_year",
            "horizon_days": horizon_days,
            "horizon_start_date": anchor_iso,
            "horizon_end_date": horizon_end_iso,
            "overall_status": overall_status,
            "health_state": health_state,
            "last_synced_at": last_sync_utc,
            "last_synced_at_utc": last_sync_utc,
            "last_partial_sync_at_utc": last_partial_sync_utc,
            "last_completed_sync": completed_meta,
            "oldest_synced_at_utc": oldest_sync_utc,
            "age_hours": last_age_hours,
            "last_sync_age_hours": last_age_hours,
            "total_rows": total_rows,
            "total_active_rows": total_rows,
            "destinations_count": len(dests_all),
            "active_destinations_count": len(dests_all),
            "min_flight_date": min_fdate,
            "max_flight_date": max_fdate,
            "period_count": len(periods),
            "total_periods_count": len(periods),
            "covered_periods_count": covered_cnt,
            "partial_periods_count": partial_cnt,
            "empty_periods_count": empty_cnt,
            "periods": periods,
        }

    def get_public_inventory_freshness(
        self,
        stale_threshold_hours: Optional[float] = None,
        now_dt: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Return minimal public inventory freshness metadata with zero admin diagnostics.

        Returns ONLY `{"inventory_last_synced_at": str | None, "is_inventory_stale": bool}`.
        """
        threshold_hours = (
            float(stale_threshold_hours)
            if stale_threshold_hours is not None
            else resolve_inventory_stale_threshold_hours()
        )
        ref_now = (now_dt or datetime.now(UTC)).astimezone(UTC)
        now_iso = ref_now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        anchor_iso = ref_now.date().isoformat()
        live_mode = self.is_live_fetch_mode()

        with self.connection() as conn:
            active_rows = conn.execute(
                """
                SELECT DISTINCT fetched_at
                FROM elal_bonus_availability
                WHERE source_url LIKE '%#live%'
                  AND expires_at > ?
                  AND flight_date >= ?
                """,
                (now_iso, anchor_iso),
            ).fetchall()
            if not active_rows and not live_mode:
                active_rows = conn.execute(
                    """
                    SELECT DISTINCT fetched_at
                    FROM elal_bonus_availability
                    WHERE expires_at > ?
                      AND flight_date >= ?
                    """,
                    (now_iso, anchor_iso),
                ).fetchall()

            parsed_active = [
                dt
                for dt in (_parse_iso_utc(r["fetched_at"]) for r in active_rows)
                if dt is not None
            ]
            completed_meta = self.get_last_completed_bonus_sync()
            completed_dt = (
                _parse_iso_utc(str(completed_meta.get("completed_at") or ""))
                if isinstance(completed_meta, dict)
                else None
            )
            if parsed_active:
                eff_dt = completed_dt if completed_dt is not None else max(parsed_active)
                last_synced_iso = (
                    eff_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
                )
                age_hours_raw = max(
                    0.0, (ref_now - eff_dt).total_seconds() / 3600.0
                )
                return {
                    "inventory_last_synced_at": last_synced_iso,
                    "is_inventory_stale": bool(age_hours_raw > threshold_hours),
                }

            if live_mode:
                hist_rows = conn.execute(
                    """
                    SELECT DISTINCT fetched_at
                    FROM elal_bonus_availability
                    WHERE source_url LIKE '%#live%'
                    """
                ).fetchall()
            else:
                hist_rows = conn.execute(
                    "SELECT DISTINCT fetched_at FROM elal_bonus_availability"
                ).fetchall()
            parsed_hist = [
                dt
                for dt in (_parse_iso_utc(r["fetched_at"]) for r in hist_rows)
                if dt is not None
            ]
            if completed_dt is not None and (parsed_hist or not live_mode):
                last_synced_iso = (
                    completed_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
                )
            else:
                last_synced_iso = (
                    max(parsed_hist).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                    if parsed_hist
                    else None
                )
            return {
                "inventory_last_synced_at": last_synced_iso,
                "is_inventory_stale": True,
            }

    # ------------------------------------------------------------------
    # El Al Tuesday 50% Points Deal Persistence (Table #17)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_elal_tuesday_deal(row: sqlite3.Row) -> dict[str, Any]:
        periods_raw = row["periods_json"]
        try:
            periods = json.loads(periods_raw) if isinstance(periods_raw, str) else []
        except Exception:
            periods = []
        if not isinstance(periods, list):
            periods = []

        normalized_periods: list[dict[str, Any]] = []
        for period in periods:
            if not isinstance(period, dict):
                continue
            norm_period = dict(period)
            for field in (
                "economy_destinations",
                "premium_destinations",
                "business_destinations",
            ):
                val = norm_period.get(field)
                if isinstance(val, list):
                    norm_period[field] = [
                        item
                        for item in val
                        if isinstance(item, dict)
                        and any(
                            isinstance(item.get(k), str) and item.get(k).strip()
                            for k in ("search_code", "city_he", "city_en")
                        )
                    ]
                else:
                    norm_period[field] = []
            normalized_periods.append(norm_period)

        available_cabins = [
            cabin
            for cabin, field in (
                ("ECONOMY", "economy_destinations"),
                ("PREMIUM", "premium_destinations"),
                ("BUSINESS", "business_destinations"),
            )
            if any(bool(p.get(field)) for p in normalized_periods)
        ]

        return {
            "deal_date": str(row["deal_date"]),
            "discount_pct": int(row["discount_pct"]),
            "headline_he": str(row["headline_he"] or ""),
            "subtitle_he": str(row["subtitle_he"] or ""),
            "periods": normalized_periods,
            "available_cabins": available_cabins,
            "source_url": str(row["source_url"] or ""),
            "ingestion_method": str(row["ingestion_method"] or "browser_extension"),
            "raw_text_sha256": (
                str(row["raw_text_sha256"]) if row["raw_text_sha256"] is not None else None
            ),
            "scanned_at": str(row["scanned_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def upsert_elal_tuesday_deal(self, deal: dict[str, Any]) -> dict[str, Any]:
        """Atomically insert or update an El Al Tuesday deal keyed by `deal_date` (YYYY-MM-DD)."""
        deal_date = str(deal["deal_date"]).strip()
        discount_pct = int(deal.get("discount_pct", 50))
        headline_he = str(deal.get("headline_he") or "").strip()
        subtitle_he = str(deal.get("subtitle_he") or "").strip()
        periods = deal.get("periods")
        if not isinstance(periods, list):
            raise ValueError("periods must be a list")
        periods_json = json.dumps(periods, ensure_ascii=False)
        source_url = str(
            deal.get("source_url")
            or "https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points"
        ).strip()
        ingestion_method = str(deal.get("ingestion_method") or "browser_extension").strip()
        raw_text_sha256 = deal.get("raw_text_sha256")
        if raw_text_sha256 is not None:
            raw_text_sha256 = str(raw_text_sha256).strip() or None
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        scanned_at = str(deal.get("scanned_at") or now_iso).strip()

        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO elal_tuesday_deals (
                    deal_date, discount_pct, headline_he, subtitle_he,
                    periods_json, source_url, ingestion_method,
                    raw_text_sha256, scanned_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(deal_date) DO UPDATE SET
                    discount_pct = excluded.discount_pct,
                    headline_he = excluded.headline_he,
                    subtitle_he = excluded.subtitle_he,
                    periods_json = excluded.periods_json,
                    source_url = excluded.source_url,
                    ingestion_method = excluded.ingestion_method,
                    raw_text_sha256 = excluded.raw_text_sha256,
                    scanned_at = excluded.scanned_at,
                    updated_at = excluded.updated_at
                """,
                (
                    deal_date,
                    discount_pct,
                    headline_he,
                    subtitle_he,
                    periods_json,
                    source_url,
                    ingestion_method,
                    raw_text_sha256,
                    scanned_at,
                    now_iso,
                ),
            )
            row = conn.execute(
                "SELECT * FROM elal_tuesday_deals WHERE deal_date = ?",
                (deal_date,),
            ).fetchone()
        assert row is not None
        return self._row_to_elal_tuesday_deal(row)

    TUESDAY_FEATURE_CONFIG_KEY = "__FEATURE_CONFIG__"
    BONUS_SYNC_COMPLETION_KEY = "__BONUS_SYNC_COMPLETION__"
    _INTERNAL_CONFIG_KEYS = (TUESDAY_FEATURE_CONFIG_KEY, BONUS_SYNC_COMPLETION_KEY)

    def get_elal_tuesday_deal(self, deal_date: str) -> Optional[dict[str, Any]]:
        """Fetch a stored El Al Tuesday deal by ISO date (`YYYY-MM-DD`)."""
        key = str(deal_date or "").strip()
        if not key or key in self._INTERNAL_CONFIG_KEYS:
            return None
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM elal_tuesday_deals WHERE deal_date = ?",
                (key,),
            ).fetchone()
        return self._row_to_elal_tuesday_deal(row) if row is not None else None

    def get_latest_elal_tuesday_deal(self) -> Optional[dict[str, Any]]:
        """Fetch the most recent stored El Al Tuesday deal ordered by `deal_date DESC`."""
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM elal_tuesday_deals WHERE deal_date NOT IN (?, ?) ORDER BY deal_date DESC, updated_at DESC LIMIT 1",
                self._INTERNAL_CONFIG_KEYS,
            ).fetchone()
        return self._row_to_elal_tuesday_deal(row) if row is not None else None

    def get_last_completed_bonus_sync(self) -> Optional[dict[str, Any]]:
        """Return metadata for the last fully completed bonus availability sync run, or None."""
        with self.connection() as conn:
            row = conn.execute(
                "SELECT periods_json FROM elal_tuesday_deals WHERE deal_date = ?",
                (self.BONUS_SYNC_COMPLETION_KEY,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(str(row["periods_json"] or "{}"))
            if isinstance(data, dict) and data.get("completed_at"):
                parsed_dt = _parse_iso_utc(str(data["completed_at"]))
                if parsed_dt is not None:
                    data["completed_at"] = (
                        parsed_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
                    )
                    return data
        except (ValueError, TypeError):
            pass
        return None

    def record_bonus_sync_completion(
        self,
        *,
        sync_mode: str = "all",
        sync_source: str = "browser_extension",
        windows_total: int = 0,
        windows_synced: int = 0,
        records_synced: int = 0,
        completed_at: Optional[str] = None,
    ) -> dict[str, Any]:
        """Record the exact UTC timestamp of a fully completed bonus availability sync run."""
        if completed_at:
            parsed_dt = _parse_iso_utc(str(completed_at))
            if parsed_dt is None:
                raise ValueError("completed_at must be a valid ISO-8601 UTC timestamp")
            comp_iso = parsed_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        else:
            comp_iso = (
                datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            )
        clean_mode = str(sync_mode or "all").strip().lower()
        if clean_mode not in ("all", "holidays", "date", "manual"):
            clean_mode = "all"
        clean_source = str(sync_source or "browser_extension").strip()[:64] or "browser_extension"
        payload = {
            "completed_at": comp_iso,
            "sync_mode": clean_mode,
            "sync_source": clean_source,
            "windows_total": max(0, int(windows_total)),
            "windows_synced": max(0, int(windows_synced)),
            "records_synced": max(0, int(records_synced)),
        }
        payload_json = json.dumps(payload, ensure_ascii=False)
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO elal_tuesday_deals (
                    deal_date, discount_pct, headline_he, subtitle_he,
                    periods_json, source_url, ingestion_method,
                    raw_text_sha256, scanned_at, updated_at
                ) VALUES (?, 50, '', '', ?, 'https://www.elal.com/rbddataclients/', 'browser_extension', NULL, ?, ?)
                ON CONFLICT(deal_date) DO UPDATE SET
                    periods_json = excluded.periods_json,
                    scanned_at = excluded.scanned_at,
                    updated_at = excluded.updated_at
                """,
                (self.BONUS_SYNC_COMPLETION_KEY, payload_json, comp_iso, comp_iso),
            )
        return payload

    def get_elal_tuesday_deal_feature_enabled(self) -> bool:
        """Return whether the EL AL Tuesday 50% Deal feature is enabled (defaults to True)."""
        with self.connection() as conn:
            row = conn.execute(
                "SELECT periods_json FROM elal_tuesday_deals WHERE deal_date = ?",
                (self.TUESDAY_FEATURE_CONFIG_KEY,),
            ).fetchone()
        if row is None:
            return True
        try:
            cfg = json.loads(str(row["periods_json"] or "{}"))
            if isinstance(cfg, dict) and isinstance(cfg.get("enabled"), bool):
                return cfg["enabled"]
        except (ValueError, TypeError):
            pass
        return True

    def set_elal_tuesday_deal_feature_enabled(self, enabled: bool) -> bool:
        """Persist the EL AL Tuesday 50% Deal feature enabled/disabled flag in SQLite."""
        flag = bool(enabled)
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        cfg_json = json.dumps({"enabled": flag}, ensure_ascii=False)
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO elal_tuesday_deals (
                    deal_date, discount_pct, headline_he, subtitle_he,
                    periods_json, source_url, ingestion_method,
                    raw_text_sha256, scanned_at, updated_at
                ) VALUES (?, 50, '', '', ?, 'https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points', 'manual_api', NULL, ?, ?)
                ON CONFLICT(deal_date) DO UPDATE SET
                    periods_json = excluded.periods_json,
                    updated_at = excluded.updated_at
                """,
                (self.TUESDAY_FEATURE_CONFIG_KEY, cfg_json, now_iso, now_iso),
            )
        return flag

    # ------------------------------------------------------------------
    # Feedback & Bug Report Submissions
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_feedback_submission(row: sqlite3.Row) -> dict[str, Any]:
        try:
            ctx = json.loads(str(row["context_json"] or "{}"))
            if not isinstance(ctx, dict):
                ctx = {}
        except (ValueError, TypeError):
            ctx = {}
        return {
            "id": str(row["id"]),
            "ref_code": str(row["ref_code"]),
            "category": str(row["category"]),
            "message": str(row["message"]),
            "reply_email": str(row["reply_email"] or ""),
            "user_id": str(row["user_id"]) if row["user_id"] is not None else None,
            "is_authenticated": bool(row["is_authenticated"]),
            "locale": str(row["locale"] or "he"),
            "context": ctx,
            "has_screenshot": bool(row["has_screenshot"]),
            "delivery_status": str(row["delivery_status"]),
            "error_code": str(row["error_code"]) if row["error_code"] is not None else None,
            "created_at": str(row["created_at"]),
        }

    def create_feedback_submission(
        self,
        *,
        submission_id: str,
        ref_code: str,
        category: str,
        message: str,
        reply_email: str = "",
        user_id: Optional[str] = None,
        is_authenticated: bool = False,
        locale: str = "he",
        context: Optional[dict[str, Any]] = None,
        has_screenshot: bool = False,
        delivery_status: str = "PENDING",
    ) -> dict[str, Any]:
        """Insert a privacy-preserving feedback/bug submission audit record."""
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        ctx_json = json.dumps(context if isinstance(context, dict) else {}, ensure_ascii=False)
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO feedback_submissions (
                    id, ref_code, category, message, reply_email, user_id,
                    is_authenticated, locale, context_json, has_screenshot,
                    delivery_status, error_code, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    submission_id,
                    ref_code,
                    category,
                    message,
                    reply_email,
                    user_id,
                    1 if is_authenticated else 0,
                    "en" if locale == "en" else "he",
                    ctx_json,
                    1 if has_screenshot else 0,
                    delivery_status,
                    now_iso,
                ),
            )
            row = conn.execute(
                "SELECT * FROM feedback_submissions WHERE id = ?",
                (submission_id,),
            ).fetchone()
        assert row is not None
        return self._row_to_feedback_submission(row)

    def update_feedback_delivery_status(
        self,
        submission_id: str,
        *,
        delivery_status: str,
        error_code: Optional[str] = None,
    ) -> None:
        """Update email dispatch outcome for an existing feedback submission."""
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE feedback_submissions
                SET delivery_status = ?, error_code = ?
                WHERE id = ?
                """,
                (delivery_status, error_code, submission_id),
            )

    def get_feedback_submission_by_ref(self, ref_code: str) -> Optional[dict[str, Any]]:
        """Fetch a feedback submission by its public reference code (e.g. `BF-7K2M`)."""
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM feedback_submissions WHERE ref_code = ?",
                (str(ref_code or "").strip(),),
            ).fetchone()
        return self._row_to_feedback_submission(row) if row is not None else None

    def list_recent_feedback_submissions(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return recent feedback submissions ordered newest-first."""
        safe_limit = max(1, min(100, int(limit)))
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM feedback_submissions ORDER BY created_at DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        return [self._row_to_feedback_submission(r) for r in rows]

    # ------------------------------------------------------------------
    # Official EL AL Award Chart Snapshots & Quarterly Expiry Ledger (Tables #19 & #20)
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_elal_award_chart_snapshot(row: sqlite3.Row) -> dict[str, Any]:
        raw_records_json = str(row["records_json"] or "{}")
        try:
            records = json.loads(raw_records_json)
            if not isinstance(records, dict):
                records = {}
        except (ValueError, TypeError):
            records = {}
        return {
            "sale_end_day": str(row["sale_end_day"]),
            "sale_start_day": str(row["sale_start_day"]),
            "destinations_count": int(row["destinations_count"]),
            "records": records,
            "records_json": raw_records_json,
            "source_url": str(row["source_url"] or "https://www.elal.com/api/bonusCal/getClubAirRates"),
            "ingestion_method": str(row["ingestion_method"] or "browser_extension"),
            "payload_sha256": (
                str(row["payload_sha256"]) if row["payload_sha256"] is not None else None
            ),
            "synced_at": str(row["synced_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def upsert_elal_award_chart_snapshot(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        """Atomically insert or update an official EL AL award chart snapshot keyed by `sale_end_day`."""
        sale_end_day = str(snapshot["sale_end_day"]).strip()[:10]
        sale_start_day = str(snapshot["sale_start_day"]).strip()[:10]
        records_raw = snapshot.get("records")
        records_json_raw = snapshot.get("records_json")
        if isinstance(records_json_raw, str) and records_json_raw.strip():
            records_json = records_json_raw
            if isinstance(records_raw, dict):
                dest_count = int(snapshot.get("destinations_count") or len(records_raw))
            else:
                parsed = json.loads(records_json)
                if not isinstance(parsed, dict) or not parsed:
                    raise ValueError("records_json must encode a non-empty JSON object")
                dest_count = int(snapshot.get("destinations_count") or len(parsed))
        elif isinstance(records_raw, dict) and records_raw:
            records_json = json.dumps(
                records_raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            )
            dest_count = int(snapshot.get("destinations_count") or len(records_raw))
        else:
            raise ValueError("snapshot must include a non-empty records dict or records_json")

        if dest_count < 1:
            raise ValueError("destinations_count must be >= 1")

        source_url = str(
            snapshot.get("source_url") or "https://www.elal.com/api/bonusCal/getClubAirRates"
        ).strip()
        ingestion_method = str(
            snapshot.get("ingestion_method") or "browser_extension"
        ).strip().lower()
        payload_sha256 = snapshot.get("payload_sha256")
        if payload_sha256 is not None:
            payload_sha256 = str(payload_sha256).strip() or None
        now_iso = _now_iso()
        synced_at = str(snapshot.get("synced_at") or now_iso).strip()

        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO elal_award_chart_snapshots (
                    sale_end_day, sale_start_day, destinations_count, records_json,
                    source_url, ingestion_method, payload_sha256, synced_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sale_end_day) DO UPDATE SET
                    sale_start_day = excluded.sale_start_day,
                    destinations_count = excluded.destinations_count,
                    records_json = excluded.records_json,
                    source_url = excluded.source_url,
                    ingestion_method = excluded.ingestion_method,
                    payload_sha256 = excluded.payload_sha256,
                    synced_at = excluded.synced_at,
                    updated_at = excluded.updated_at
                """,
                (
                    sale_end_day,
                    sale_start_day,
                    dest_count,
                    records_json,
                    source_url,
                    ingestion_method,
                    payload_sha256,
                    synced_at,
                    now_iso,
                ),
            )
            row = conn.execute(
                "SELECT * FROM elal_award_chart_snapshots WHERE sale_end_day = ?",
                (sale_end_day,),
            ).fetchone()
        assert row is not None
        return self._row_to_elal_award_chart_snapshot(row)

    def get_latest_elal_award_chart_snapshot(self) -> Optional[dict[str, Any]]:
        """Return the latest persisted EL AL award chart snapshot ordered by `sale_end_day DESC, updated_at DESC`."""
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM elal_award_chart_snapshots
                ORDER BY sale_end_day DESC, updated_at DESC
                LIMIT 1
                """
            ).fetchone()
        return self._row_to_elal_award_chart_snapshot(row) if row is not None else None

    @staticmethod
    def _row_to_award_chart_expiry_notification(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "sale_end_day": str(row["sale_end_day"]),
            "delivery_status": str(row["delivery_status"]),
            "recipient_email_sha256": str(row["recipient_email_sha256"] or ""),
            "error_code": (
                str(row["error_code"]) if row["error_code"] is not None else None
            ),
            "sent_at": str(row["sent_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def claim_award_chart_expiry_notification(
        self, sale_end_day: str, recipient_email_sha256: str
    ) -> bool:
        """Atomically claim the exclusive one-time expiry reminder lock for `sale_end_day`."""
        key = str(sale_end_day or "").strip()[:10]
        if not key:
            raise ValueError("sale_end_day is required")
        rec_hash = str(recipient_email_sha256 or "").strip()
        now_iso = _now_iso()
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO elal_award_chart_expiry_notifications (
                    sale_end_day, delivery_status, recipient_email_sha256,
                    error_code, sent_at, updated_at
                ) VALUES (?, 'PENDING', ?, NULL, ?, ?)
                """,
                (key, rec_hash, now_iso, now_iso),
            )
            return int(cur.rowcount or 0) == 1

    def finalize_award_chart_expiry_notification(
        self,
        sale_end_day: str,
        delivery_status: str,
        error_code: Optional[str] = None,
    ) -> None:
        """Finalize delivery outcome (`SENT`, `TEST_OUTBOX`, or `FAILED_SMTP`) for a claimed expiry reminder."""
        key = str(sale_end_day or "").strip()[:10]
        status_u = str(delivery_status or "").strip().upper()
        if status_u not in ("PENDING", "SENT", "TEST_OUTBOX", "FAILED_SMTP"):
            raise ValueError(f"Invalid delivery_status: {delivery_status!r}")
        now_iso = _now_iso()
        with self.connection() as conn:
            if status_u in ("SENT", "TEST_OUTBOX"):
                conn.execute(
                    """
                    UPDATE elal_award_chart_expiry_notifications
                    SET delivery_status = ?, error_code = ?, sent_at = ?, updated_at = ?
                    WHERE sale_end_day = ?
                    """,
                    (status_u, error_code, now_iso, now_iso, key),
                )
            else:
                conn.execute(
                    """
                    UPDATE elal_award_chart_expiry_notifications
                    SET delivery_status = ?, error_code = ?, updated_at = ?
                    WHERE sale_end_day = ?
                    """,
                    (status_u, error_code, now_iso, key),
                )

    def get_award_chart_expiry_notification(
        self, sale_end_day: str
    ) -> Optional[dict[str, Any]]:
        """Return expiry notification status record for `sale_end_day`, or `None`."""
        key = str(sale_end_day or "").strip()[:10]
        if not key:
            return None
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM elal_award_chart_expiry_notifications WHERE sale_end_day = ?",
                (key,),
            ).fetchone()
        return self._row_to_award_chart_expiry_notification(row) if row is not None else None

    # ------------------------------------------------------------------
    # Admin Settings (Table #21: app_admin_settings)
    # ------------------------------------------------------------------
    AI_BRIEFING_CACHE_PREFIX: str = "ai_briefing_cache:"

    DEFAULT_ADMIN_SETTINGS: dict[str, Any] = {
        "analytics_default_exclude_admin": True,
        "analytics_extra_excluded_emails": [],
        "mailing_enabled": True,
        "mailing_onboarding_enabled": True,
        "mailing_tuesday_auto_send": False,
        "mailing_daily_cap": 100,
        "mailing_alerts_reserve": 20,
        "mailing_weekly_user_cap": 2,
    }

    @classmethod
    def _default_admin_settings_copy(cls) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in cls.DEFAULT_ADMIN_SETTINGS.items():
            if isinstance(v, list):
                out[k] = list(v)
            elif isinstance(v, dict):
                out[k] = dict(v)
            else:
                out[k] = v
        return out

    def get_admin_settings(self) -> dict[str, Any]:
        """Return all server-persisted admin settings merged over canonical defaults."""
        merged = self._default_admin_settings_copy()
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT key, value_json FROM app_admin_settings WHERE key NOT GLOB ?",
                (f"{self.AI_BRIEFING_CACHE_PREFIX}*",),
            ).fetchall()
        for row in rows:
            k = str(row["key"] or "").strip()
            if not k or k.startswith(self.AI_BRIEFING_CACHE_PREFIX):
                continue
            try:
                merged[k] = json.loads(str(row["value_json"]))
            except (ValueError, TypeError):
                continue
        return merged

    def get_admin_setting(self, key: str, default: Any = None) -> Any:
        """Return a single admin setting value, falling back to `default` or canonical default."""
        clean_key = str(key or "").strip()
        if not clean_key:
            return default
        with self.connection() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_admin_settings WHERE key = ?",
                (clean_key,),
            ).fetchone()
        if row is not None:
            try:
                return json.loads(str(row["value_json"]))
            except (ValueError, TypeError):
                pass
        if default is not None:
            return default
        if clean_key in self.DEFAULT_ADMIN_SETTINGS:
            val = self.DEFAULT_ADMIN_SETTINGS[clean_key]
            if isinstance(val, list):
                return list(val)
            if isinstance(val, dict):
                return dict(val)
            return val
        return None

    def set_admin_settings(
        self,
        updates: dict[str, Any],
        *,
        updated_by_user_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Atomically upsert one or more admin settings inside a single transaction."""
        if not isinstance(updates, dict):
            raise ValueError("updates must be a dict")
        now_iso = _now_iso()
        actor_uid = str(updated_by_user_id).strip() if updated_by_user_id else None
        if updates:
            with self.connection() as conn:
                for raw_key, value in updates.items():
                    key = str(raw_key or "").strip()
                    if not key:
                        continue
                    value_json = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                    conn.execute(
                        """
                        INSERT INTO app_admin_settings (
                            key, value_json, updated_at, updated_by_user_id
                        ) VALUES (?, ?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET
                            value_json = excluded.value_json,
                            updated_at = excluded.updated_at,
                            updated_by_user_id = excluded.updated_by_user_id
                        """,
                        (key, value_json, now_iso, actor_uid),
                    )
        return self.get_admin_settings()

    def _normalize_ai_briefing_cache_key(self, cache_key: str) -> str:
        clean = str(cache_key or "").strip()
        if not clean:
            raise ValueError("cache_key must be a non-empty string")
        if clean.startswith(self.AI_BRIEFING_CACHE_PREFIX):
            return clean
        return f"{self.AI_BRIEFING_CACHE_PREFIX}{clean}"

    def get_ai_briefing_cache(self, cache_key: str) -> Optional[dict[str, Any]]:
        """Read a cached AI briefing payload from `app_admin_settings` under `ai_briefing_cache:*`."""
        clean = str(cache_key or "").strip()
        if not clean:
            return None
        full_key = (
            clean
            if clean.startswith(self.AI_BRIEFING_CACHE_PREFIX)
            else f"{self.AI_BRIEFING_CACHE_PREFIX}{clean}"
        )
        with self.connection() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_admin_settings WHERE key = ?",
                (full_key,),
            ).fetchone()
        if row is None:
            return None
        try:
            parsed = json.loads(str(row["value_json"]))
        except (ValueError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def set_ai_briefing_cache(
        self,
        cache_key: str,
        payload: dict[str, Any],
        *,
        updated_by_user_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Persist an AI briefing payload in `app_admin_settings` without touching schema tables."""
        if not isinstance(payload, dict):
            raise ValueError("payload must be a dict")
        full_key = self._normalize_ai_briefing_cache_key(cache_key)
        value_json = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        now_iso = _now_iso()
        actor_uid = (
            str(updated_by_user_id).strip() or None
            if updated_by_user_id is not None
            else None
        )
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO app_admin_settings (
                    key, value_json, updated_at, updated_by_user_id
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at,
                    updated_by_user_id = excluded.updated_by_user_id
                """,
                (full_key, value_json, now_iso, actor_uid),
            )
        return json.loads(value_json)

    def clear_ai_briefing_caches(self) -> int:
        """Delete all cached AI briefings (`ai_briefing_cache:*`) from `app_admin_settings`."""
        with self.connection() as conn:
            cur = conn.execute(
                "DELETE FROM app_admin_settings WHERE key GLOB ?",
                (f"{self.AI_BRIEFING_CACHE_PREFIX}*",),
            )
            return int(cur.rowcount or 0)

    # ------------------------------------------------------------------
    # Email Campaigns & Idempotent Delivery Ledger (Tables #22 & #23)
    # ------------------------------------------------------------------
    _TERMINAL_DELIVERY_STATUSES: tuple[str, ...] = (
        "SENT",
        "TEST_OUTBOX",
        "SKIPPED_OPT_OUT",
        "SKIPPED_FREQ_CAP",
        "SKIPPED_ONBOARDING_GRACE",
    )

    _EMAIL_CAMPAIGN_UPDATABLE_COLUMNS: frozenset[str] = frozenset(
        {
            "status",
            "subject_he",
            "subject_en",
            "preview_text_he",
            "preview_text_en",
            "intro_he",
            "intro_en",
            "html_snapshot_he",
            "html_snapshot_en",
            "plain_snapshot_he",
            "plain_snapshot_en",
            "metadata_json",
            "utm_medium",
            "utm_campaign",
            "target_topic",
            "estimated_recipients",
            "sent_count",
            "skipped_count",
            "failed_count",
            "started_at",
            "completed_at",
            "updated_at",
        }
    )

    @staticmethod
    def _row_to_email_campaign(row: sqlite3.Row) -> dict[str, Any]:
        raw_meta = str(row["metadata_json"] or "{}")
        try:
            meta = json.loads(raw_meta)
            if not isinstance(meta, dict):
                meta = {}
        except (ValueError, TypeError):
            meta = {}
        return {
            "id": str(row["id"]),
            "campaign_type": str(row["campaign_type"]),
            "status": str(row["status"]),
            "subject_he": str(row["subject_he"] or ""),
            "subject_en": str(row["subject_en"] or ""),
            "preview_text_he": str(row["preview_text_he"] or ""),
            "preview_text_en": str(row["preview_text_en"] or ""),
            "intro_he": str(row["intro_he"] or ""),
            "intro_en": str(row["intro_en"] or ""),
            "html_snapshot_he": str(row["html_snapshot_he"] or ""),
            "html_snapshot_en": str(row["html_snapshot_en"] or ""),
            "plain_snapshot_he": str(row["plain_snapshot_he"] or ""),
            "plain_snapshot_en": str(row["plain_snapshot_en"] or ""),
            "metadata": meta,
            "metadata_json": raw_meta,
            "utm_medium": str(row["utm_medium"] or ""),
            "utm_campaign": str(row["utm_campaign"] or ""),
            "target_topic": str(row["target_topic"] or ""),
            "estimated_recipients": int(row["estimated_recipients"] or 0),
            "sent_count": int(row["sent_count"] or 0),
            "skipped_count": int(row["skipped_count"] or 0),
            "failed_count": int(row["failed_count"] or 0),
            "created_by_user_id": (
                str(row["created_by_user_id"])
                if row["created_by_user_id"] is not None
                else None
            ),
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
            "started_at": str(row["started_at"]) if row["started_at"] is not None else None,
            "completed_at": (
                str(row["completed_at"]) if row["completed_at"] is not None else None
            ),
        }

    @staticmethod
    def _row_to_email_delivery(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "campaign_id": str(row["campaign_id"]),
            "user_id": str(row["user_id"]),
            "campaign_type": str(row["campaign_type"]),
            "delivery_status": str(row["delivery_status"]),
            "utm_medium": str(row["utm_medium"] or ""),
            "utm_campaign": str(row["utm_campaign"] or ""),
            "locale": str(row["locale"] or "he"),
            "error_code": (
                str(row["error_code"]) if row["error_code"] is not None else None
            ),
            "sent_at": str(row["sent_at"] or ""),
        }

    @staticmethod
    def _serialize_campaign_metadata(
        metadata: Any = None, metadata_json: Any = None
    ) -> str:
        if isinstance(metadata_json, str) and metadata_json.strip():
            parsed = json.loads(metadata_json)
            if not isinstance(parsed, dict):
                raise ValueError("metadata_json must encode a JSON object")
            return json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))
        if isinstance(metadata, dict):
            return json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))
        return "{}"

    def create_email_campaign(self, campaign: dict[str, Any]) -> dict[str, Any]:
        """Insert a new `email_campaigns` row and return the normalized campaign dict."""
        if not isinstance(campaign, dict):
            raise ValueError("campaign must be a dict")
        now_iso = _now_iso()
        cid = str(campaign.get("id") or uuid.uuid4()).strip()
        campaign_type = str(campaign["campaign_type"]).strip()
        status = str(campaign.get("status") or "DRAFT").strip().upper()
        meta_json = self._serialize_campaign_metadata(
            campaign.get("metadata"), campaign.get("metadata_json")
        )
        created_by = (
            str(campaign["created_by_user_id"]).strip()
            if campaign.get("created_by_user_id")
            else None
        )
        created_at = str(campaign.get("created_at") or now_iso)
        updated_at = str(campaign.get("updated_at") or now_iso)
        started_at = (
            str(campaign["started_at"]) if campaign.get("started_at") is not None else None
        )
        completed_at = (
            str(campaign["completed_at"])
            if campaign.get("completed_at") is not None
            else None
        )

        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO email_campaigns (
                    id, campaign_type, status,
                    subject_he, subject_en, preview_text_he, preview_text_en,
                    intro_he, intro_en,
                    html_snapshot_he, html_snapshot_en,
                    plain_snapshot_he, plain_snapshot_en,
                    metadata_json, utm_medium, utm_campaign, target_topic,
                    estimated_recipients, sent_count, skipped_count, failed_count,
                    created_by_user_id, created_at, updated_at, started_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    campaign_type,
                    status,
                    str(campaign.get("subject_he") or ""),
                    str(campaign.get("subject_en") or ""),
                    str(campaign.get("preview_text_he") or ""),
                    str(campaign.get("preview_text_en") or ""),
                    str(campaign.get("intro_he") or ""),
                    str(campaign.get("intro_en") or ""),
                    str(campaign.get("html_snapshot_he") or ""),
                    str(campaign.get("html_snapshot_en") or ""),
                    str(campaign.get("plain_snapshot_he") or ""),
                    str(campaign.get("plain_snapshot_en") or ""),
                    meta_json,
                    str(campaign.get("utm_medium") or ""),
                    str(campaign.get("utm_campaign") or ""),
                    str(campaign.get("target_topic") or ""),
                    max(0, int(campaign.get("estimated_recipients") or 0)),
                    max(0, int(campaign.get("sent_count") or 0)),
                    max(0, int(campaign.get("skipped_count") or 0)),
                    max(0, int(campaign.get("failed_count") or 0)),
                    created_by,
                    created_at,
                    updated_at,
                    started_at,
                    completed_at,
                ),
            )
            row = conn.execute(
                "SELECT * FROM email_campaigns WHERE id = ?", (cid,)
            ).fetchone()
        assert row is not None
        return self._row_to_email_campaign(row)

    def update_email_campaign(
        self, campaign_id: str, updates: dict[str, Any]
    ) -> Optional[dict[str, Any]]:
        """Update allowlisted fields on an existing `email_campaigns` row."""
        cid = str(campaign_id or "").strip()
        if not cid or not isinstance(updates, dict):
            return None
        clean_updates: dict[str, Any] = {}
        for k, v in updates.items():
            if k == "metadata":
                clean_updates["metadata_json"] = self._serialize_campaign_metadata(
                    metadata=v
                )
            elif k == "metadata_json":
                clean_updates["metadata_json"] = self._serialize_campaign_metadata(
                    metadata_json=v
                )
            elif k in self._EMAIL_CAMPAIGN_UPDATABLE_COLUMNS:
                if k in (
                    "estimated_recipients",
                    "sent_count",
                    "skipped_count",
                    "failed_count",
                ):
                    clean_updates[k] = max(0, int(v or 0))
                elif k == "status":
                    clean_updates[k] = str(v).strip().upper()
                else:
                    clean_updates[k] = v

        if "updated_at" not in clean_updates:
            clean_updates["updated_at"] = _now_iso()

        set_clauses = [f"{col} = ?" for col in clean_updates.keys()]
        params = list(clean_updates.values()) + [cid]
        with self.connection() as conn:
            cur = conn.execute(
                f"UPDATE email_campaigns SET {', '.join(set_clauses)} WHERE id = ?",
                tuple(params),
            )
            if int(cur.rowcount or 0) == 0:
                return None
            row = conn.execute(
                "SELECT * FROM email_campaigns WHERE id = ?", (cid,)
            ).fetchone()
        return self._row_to_email_campaign(row) if row is not None else None

    def try_claim_campaign_for_sending(
        self, campaign_id: str, started_at: Optional[str] = None
    ) -> bool:
        """Atomically claim a `DRAFT` or `PARTIAL` campaign for dispatch via SQL CAS."""
        cid = str(campaign_id or "").strip()
        if not cid:
            return False
        now_iso = str(started_at or _now_iso())
        with self.connection() as conn:
            cur = conn.execute(
                """
                UPDATE email_campaigns
                SET status = 'SENDING',
                    started_at = COALESCE(started_at, ?),
                    updated_at = ?
                WHERE id = ?
                  AND status IN ('DRAFT', 'PARTIAL')
                """,
                (now_iso, now_iso, cid),
            )
            return int(cur.rowcount or 0) == 1

    def recover_interrupted_sending_campaigns(self) -> int:
        """Transition any leftover `'SENDING'` campaigns from a crashed process to `'PARTIAL'`."""
        now_iso = _now_iso()
        with self.connection() as conn:
            cur = conn.execute(
                """
                UPDATE email_campaigns
                SET status = 'PARTIAL',
                    updated_at = ?
                WHERE status = 'SENDING'
                """,
                (now_iso,),
            )
            return int(cur.rowcount or 0)

    def get_email_campaign(self, campaign_id: str) -> Optional[dict[str, Any]]:
        """Fetch an `email_campaigns` record by ID."""
        cid = str(campaign_id or "").strip()
        if not cid:
            return None
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM email_campaigns WHERE id = ?", (cid,)
            ).fetchone()
        return self._row_to_email_campaign(row) if row is not None else None

    def list_email_campaigns(
        self, limit: int = 30, *, include_onboarding: bool = False
    ) -> list[dict[str, Any]]:
        """List recent campaigns newest-first; excludes automated onboarding steps by default."""
        safe_limit = max(1, min(200, int(limit)))
        where_sql = (
            "" if include_onboarding else "WHERE campaign_type NOT LIKE 'onboarding_step_%'"
        )
        with self.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM email_campaigns
                {where_sql}
                ORDER BY COALESCE(updated_at, created_at) DESC, id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [self._row_to_email_campaign(r) for r in rows]

    def find_latest_draft_by_type(self, campaign_type: str) -> Optional[dict[str, Any]]:
        """Find the single most-recent unsent `DRAFT` campaign for `campaign_type` (with 0 deliveries)."""
        c_type = str(campaign_type or "").strip()
        if not c_type:
            return None
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM email_campaigns
                WHERE campaign_type = ?
                  AND status = 'DRAFT'
                  AND NOT EXISTS (
                      SELECT 1 FROM email_deliveries d WHERE d.campaign_id = email_campaigns.id
                  )
                ORDER BY updated_at DESC, created_at DESC, id DESC
                LIMIT 1
                """,
                (c_type,),
            ).fetchone()
        return self._row_to_email_campaign(row) if row is not None else None

    def delete_email_campaign_draft(self, campaign_id: str) -> bool:
        """Delete an unsent `DRAFT` campaign only if it has zero delivery records. Never deletes sent campaigns."""
        cid = str(campaign_id or "").strip()
        if not cid:
            return False
        with self.connection() as conn:
            cur = conn.execute(
                """
                DELETE FROM email_campaigns
                WHERE id = ?
                  AND status = 'DRAFT'
                  AND NOT EXISTS (
                      SELECT 1 FROM email_deliveries d WHERE d.campaign_id = email_campaigns.id
                  )
                """,
                (cid,),
            )
            return int(cur.rowcount or 0) > 0

    def prune_stale_email_drafts(
        self,
        *,
        older_than_days: int = 14,
        keep_latest_per_type: bool = True,
        now_dt: Optional[datetime] = None,
    ) -> int:
        """Remove duplicate unsent `DRAFT` rows per campaign_type and abandoned drafts older than `older_than_days`.

        Never touches `SENT`, `PARTIAL`, `SENDING`, `CANCELLED`, onboarding rows, or any campaign with deliveries.
        """
        days = max(1, int(older_than_days))
        ref_now = (now_dt or datetime.now(UTC)).astimezone(UTC)
        cutoff_iso = (ref_now - timedelta(days=days)).isoformat().replace("+00:00", "Z")
        removed = 0
        with self.connection() as conn:
            if keep_latest_per_type:
                rows = conn.execute(
                    """
                    SELECT id, campaign_type FROM email_campaigns
                    WHERE status = 'DRAFT'
                      AND campaign_type NOT LIKE 'onboarding_step_%'
                      AND NOT EXISTS (
                          SELECT 1 FROM email_deliveries d WHERE d.campaign_id = email_campaigns.id
                      )
                    ORDER BY updated_at DESC, created_at DESC, id DESC
                    """
                ).fetchall()
                seen_types: set[str] = set()
                dup_ids: list[str] = []
                for r in rows:
                    ct = str(r["campaign_type"] or "")
                    if ct in seen_types:
                        dup_ids.append(str(r["id"]))
                    else:
                        seen_types.add(ct)
                if dup_ids:
                    placeholders = ",".join("?" for _ in dup_ids)
                    cur = conn.execute(
                        f"DELETE FROM email_campaigns WHERE status = 'DRAFT' AND id IN ({placeholders})",
                        dup_ids,
                    )
                    removed += int(cur.rowcount or 0)

            cur_old = conn.execute(
                """
                DELETE FROM email_campaigns
                WHERE status = 'DRAFT'
                  AND campaign_type NOT LIKE 'onboarding_step_%'
                  AND COALESCE(updated_at, created_at) < ?
                  AND NOT EXISTS (
                      SELECT 1 FROM email_deliveries d WHERE d.campaign_id = email_campaigns.id
                  )
                """,
                (cutoff_iso,),
            )
            removed += int(cur_old.rowcount or 0)
        return removed

    def find_latest_campaign_by_type_and_utm(
        self, campaign_type: str, utm_campaign: str
    ) -> Optional[dict[str, Any]]:
        """Find the latest campaign matching `(campaign_type, utm_campaign)` for idempotent drafts/sends."""
        c_type = str(campaign_type or "").strip()
        u_camp = str(utm_campaign or "").strip()
        if not c_type or not u_camp:
            return None
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM email_campaigns
                WHERE campaign_type = ? AND utm_campaign = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (c_type, u_camp),
            ).fetchone()
        return self._row_to_email_campaign(row) if row is not None else None

    def record_email_delivery(self, delivery: dict[str, Any]) -> bool:
        """Record an idempotent 1-to-1 delivery row; allows promoting `SKIPPED_QUOTA` or `FAILED_SMTP` on retry/resume.

        Never overwrites terminal statuses (`SENT`, `TEST_OUTBOX`, `SKIPPED_OPT_OUT`,
        `SKIPPED_FREQ_CAP`, `SKIPPED_ONBOARDING_GRACE`). Returns `True` if inserted or updated.
        """
        if not isinstance(delivery, dict):
            raise ValueError("delivery must be a dict")
        did = str(delivery.get("id") or uuid.uuid4()).strip()
        campaign_id = str(delivery["campaign_id"]).strip()
        user_id = str(delivery["user_id"]).strip()
        campaign_type = str(delivery["campaign_type"]).strip()
        delivery_status = str(delivery["delivery_status"]).strip().upper()
        utm_medium = str(delivery.get("utm_medium") or "")
        utm_campaign = str(delivery.get("utm_campaign") or "")
        locale = "en" if str(delivery.get("locale") or "he").strip().lower() == "en" else "he"
        error_code = (
            str(delivery["error_code"]) if delivery.get("error_code") is not None else None
        )
        sent_at = str(delivery.get("sent_at") or _now_iso())

        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO email_deliveries (
                    id, campaign_id, user_id, campaign_type, delivery_status,
                    utm_medium, utm_campaign, locale, error_code, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(campaign_id, user_id) DO UPDATE SET
                    delivery_status = excluded.delivery_status,
                    utm_medium = excluded.utm_medium,
                    utm_campaign = excluded.utm_campaign,
                    locale = excluded.locale,
                    error_code = excluded.error_code,
                    sent_at = excluded.sent_at
                WHERE email_deliveries.delivery_status IN ('SKIPPED_QUOTA', 'FAILED_SMTP')
                """,
                (
                    did,
                    campaign_id,
                    user_id,
                    campaign_type,
                    delivery_status,
                    utm_medium,
                    utm_campaign,
                    locale,
                    error_code,
                    sent_at,
                ),
            )
            return int(cur.rowcount or 0) > 0

    def get_campaign_terminal_user_ids(self, campaign_id: str) -> set[str]:
        """Return `user_id`s with terminal delivery statuses for `campaign_id`."""
        cid = str(campaign_id or "").strip()
        if not cid:
            return set()
        placeholders = ",".join("?" for _ in self._TERMINAL_DELIVERY_STATUSES)
        with self.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT user_id FROM email_deliveries
                WHERE campaign_id = ?
                  AND delivery_status IN ({placeholders})
                """,
                (cid, *self._TERMINAL_DELIVERY_STATUSES),
            ).fetchall()
        return {str(r["user_id"]) for r in rows}

    def has_user_received_campaign_type(
        self, user_id: str, campaign_type: str
    ) -> bool:
        """Return `True` iff `user_id` has a `SENT` or `TEST_OUTBOX` row for `campaign_type`."""
        uid = str(user_id or "").strip()
        c_type = str(campaign_type or "").strip()
        if not uid or not c_type:
            return False
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM email_deliveries
                WHERE user_id = ?
                  AND campaign_type = ?
                  AND delivery_status IN ('SENT', 'TEST_OUTBOX')
                LIMIT 1
                """,
                (uid, c_type),
            ).fetchone()
        return row is not None

    def recompute_campaign_delivery_counts(self, campaign_id: str) -> dict[str, int]:
        """Aggregate exact delivery counters directly from `email_deliveries` for `campaign_id`."""
        cid = str(campaign_id or "").strip()
        if not cid:
            return {
                "sent_count": 0,
                "skipped_count": 0,
                "failed_count": 0,
                "quota_skipped_count": 0,
            }
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN delivery_status IN ('SENT', 'TEST_OUTBOX') THEN 1 ELSE 0 END), 0) AS sent_count,
                    COALESCE(SUM(CASE WHEN delivery_status IN (
                        'SKIPPED_OPT_OUT', 'SKIPPED_FREQ_CAP', 'SKIPPED_QUOTA', 'SKIPPED_ONBOARDING_GRACE'
                    ) THEN 1 ELSE 0 END), 0) AS skipped_count,
                    COALESCE(SUM(CASE WHEN delivery_status = 'FAILED_SMTP' THEN 1 ELSE 0 END), 0) AS failed_count,
                    COALESCE(SUM(CASE WHEN delivery_status = 'SKIPPED_QUOTA' THEN 1 ELSE 0 END), 0) AS quota_skipped_count
                FROM email_deliveries
                WHERE campaign_id = ?
                """,
                (cid,),
            ).fetchone()
        return {
            "sent_count": int(row["sent_count"] or 0) if row is not None else 0,
            "skipped_count": int(row["skipped_count"] or 0) if row is not None else 0,
            "failed_count": int(row["failed_count"] or 0) if row is not None else 0,
            "quota_skipped_count": (
                int(row["quota_skipped_count"] or 0) if row is not None else 0
            ),
        }

    def list_campaign_deliveries(
        self, campaign_id: str, limit: int = 200
    ) -> list[dict[str, Any]]:
        """Return delivery ledger rows for `campaign_id` ordered newest-first."""
        cid = str(campaign_id or "").strip()
        if not cid:
            return []
        safe_limit = max(1, min(1000, int(limit)))
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM email_deliveries
                WHERE campaign_id = ?
                ORDER BY sent_at DESC, id DESC
                LIMIT ?
                """,
                (cid, safe_limit),
            ).fetchall()
        return [self._row_to_email_delivery(r) for r in rows]

    def count_emails_sent_today_utc(
        self, now_dt: Optional[datetime] = None
    ) -> dict[str, int]:
        """Count Bonus Hunter alert emails and newsletter/onboarding emails sent today (UTC)."""
        if now_dt is None:
            ref_dt = datetime.now(UTC)
        elif now_dt.tzinfo is None:
            ref_dt = now_dt.replace(tzinfo=UTC)
        else:
            ref_dt = now_dt.astimezone(UTC)
        today_utc = ref_dt.date().isoformat()
        with self.connection() as conn:
            alert_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM alert_deliveries
                WHERE delivery_status IN ('SENT', 'TEST_OUTBOX')
                  AND substr(sent_at, 1, 10) = ?
                """,
                (today_utc,),
            ).fetchone()
            camp_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM email_deliveries
                WHERE delivery_status IN ('SENT', 'TEST_OUTBOX')
                  AND substr(sent_at, 1, 10) = ?
                """,
                (today_utc,),
            ).fetchone()
        alerts_cnt = int(alert_row["cnt"] or 0) if alert_row is not None else 0
        camp_cnt = int(camp_row["cnt"] or 0) if camp_row is not None else 0
        return {
            "alerts_sent_today": alerts_cnt,
            "campaigns_sent_today": camp_cnt,
            "total_sent_today": alerts_cnt + camp_cnt,
        }

    def count_user_marketing_deliveries_since(
        self, user_id: str, since_iso: str
    ) -> int:
        """Count sent broadcast marketing emails for `user_id` since `since_iso` (excludes onboarding & opt-in invite)."""
        uid = str(user_id or "").strip()
        if not uid or not since_iso:
            return 0
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM email_deliveries
                WHERE user_id = ?
                  AND delivery_status IN ('SENT', 'TEST_OUTBOX')
                  AND campaign_type NOT IN (
                      'onboarding_step_1',
                      'onboarding_step_2',
                      'onboarding_step_3',
                      'opt_in_invite'
                  )
                  AND datetime(sent_at) >= datetime(?)
                """,
                (uid, str(since_iso)),
            ).fetchone()
        return int(row["cnt"] or 0) if row is not None else 0

    def list_verified_users_for_mailing(self) -> list[dict[str, Any]]:
        """Return all verified users with non-empty email addresses normalized via `_row_to_user_dict`."""
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM users
                WHERE email_verified = 1
                  AND TRIM(COALESCE(email, '')) != ''
                ORDER BY created_at ASC, id ASC
                """
            ).fetchall()
        return [self._row_to_user_dict(r) for r in rows]

    def get_mailing_audience_stats(self) -> dict[str, int]:
        """Compute verified subscriber counts across Opt-In status and marketing topic buckets."""
        users = self.list_verified_users_for_mailing()
        opted_in_count = 0
        unset_count = 0
        opted_out_count = 0
        topic_tuesday_count = 0
        topic_hot_drops_count = 0
        topic_holidays_count = 0

        for u in users:
            prefs = u.get("notification_preferences") or {}
            is_opt_in = bool(prefs.get("marketing_opt_in", False))
            status = str(prefs.get("marketing_status") or "UNSET")
            topics = prefs.get("marketing_topics") or {}
            if is_opt_in:
                opted_in_count += 1
                if topics.get("tuesday_deals", True):
                    topic_tuesday_count += 1
                if topics.get("hot_drops", True):
                    topic_hot_drops_count += 1
                if topics.get("holidays_weekends", True):
                    topic_holidays_count += 1
            elif status == "OPTED_OUT":
                opted_out_count += 1
            else:
                unset_count += 1

        return {
            "total_verified_users": len(users),
            "opted_in_count": opted_in_count,
            "unset_count": unset_count,
            "opted_out_count": opted_out_count,
            "topic_tuesday_count": topic_tuesday_count,
            "topic_hot_drops_count": topic_hot_drops_count,
            "topic_holidays_count": topic_holidays_count,
        }

    # ------------------------------------------------------------------
    # User Onboarding Drip State (Table #24: user_onboarding_state)
    # ------------------------------------------------------------------
    _ONBOARDING_UPDATABLE_COLUMNS: frozenset[str] = frozenset(
        {
            "enrolled_at",
            "step_1_sent_at",
            "step_2_sent_at",
            "step_2_skipped_reason",
            "step_3_sent_at",
            "exited_at",
            "exit_reason",
            "updated_at",
        }
    )

    @staticmethod
    def _row_to_onboarding_state(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "user_id": str(row["user_id"]),
            "enrolled_at": str(row["enrolled_at"] or ""),
            "step_1_sent_at": (
                str(row["step_1_sent_at"]) if row["step_1_sent_at"] is not None else None
            ),
            "step_2_sent_at": (
                str(row["step_2_sent_at"]) if row["step_2_sent_at"] is not None else None
            ),
            "step_2_skipped_reason": (
                str(row["step_2_skipped_reason"])
                if row["step_2_skipped_reason"] is not None
                else None
            ),
            "step_3_sent_at": (
                str(row["step_3_sent_at"]) if row["step_3_sent_at"] is not None else None
            ),
            "exited_at": (
                str(row["exited_at"]) if row["exited_at"] is not None else None
            ),
            "exit_reason": (
                str(row["exit_reason"]) if row["exit_reason"] is not None else None
            ),
            "updated_at": str(row["updated_at"] or ""),
        }

    def enroll_user_onboarding(
        self, user_id: str, enrolled_at: Optional[str] = None
    ) -> dict[str, Any]:
        """Idempotently enroll `user_id` into the 3-step onboarding drip (`INSERT OR IGNORE`)."""
        uid = str(user_id or "").strip()
        if not uid:
            raise ValueError("user_id is required")
        now_iso = str(enrolled_at or _now_iso())
        with self.connection() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO user_onboarding_state (
                    user_id, enrolled_at, updated_at
                ) VALUES (?, ?, ?)
                """,
                (uid, now_iso, now_iso),
            )
            row = conn.execute(
                "SELECT * FROM user_onboarding_state WHERE user_id = ?", (uid,)
            ).fetchone()
        assert row is not None
        return self._row_to_onboarding_state(row)

    def get_user_onboarding_state(self, user_id: str) -> Optional[dict[str, Any]]:
        """Fetch the onboarding state row for `user_id`, or `None`."""
        uid = str(user_id or "").strip()
        if not uid:
            return None
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM user_onboarding_state WHERE user_id = ?", (uid,)
            ).fetchone()
        return self._row_to_onboarding_state(row) if row is not None else None

    def update_user_onboarding_state(
        self, user_id: str, updates: dict[str, Any]
    ) -> Optional[dict[str, Any]]:
        """Update allowlisted fields on `user_onboarding_state` for `user_id`."""
        uid = str(user_id or "").strip()
        if not uid or not isinstance(updates, dict):
            return None
        clean_updates: dict[str, Any] = {
            k: v
            for k, v in updates.items()
            if k in self._ONBOARDING_UPDATABLE_COLUMNS
        }
        if "updated_at" not in clean_updates:
            clean_updates["updated_at"] = _now_iso()
        set_clauses = [f"{col} = ?" for col in clean_updates.keys()]
        params = list(clean_updates.values()) + [uid]
        with self.connection() as conn:
            cur = conn.execute(
                f"UPDATE user_onboarding_state SET {', '.join(set_clauses)} WHERE user_id = ?",
                tuple(params),
            )
            if int(cur.rowcount or 0) == 0:
                return None
            row = conn.execute(
                "SELECT * FROM user_onboarding_state WHERE user_id = ?", (uid,)
            ).fetchone()
        return self._row_to_onboarding_state(row) if row is not None else None

    def list_active_onboarding_states(self) -> list[dict[str, Any]]:
        """List all non-exited onboarding enrollments ordered oldest-first."""
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM user_onboarding_state
                WHERE exited_at IS NULL
                ORDER BY enrolled_at ASC, user_id ASC
                """
            ).fetchall()
        return [self._row_to_onboarding_state(r) for r in rows]

    def get_onboarding_stats(self) -> dict[str, int]:
        """Return aggregate counts for the automated onboarding drip pipeline."""
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS enrolled_total,
                    COALESCE(SUM(CASE WHEN exited_at IS NULL THEN 1 ELSE 0 END), 0) AS active_count,
                    COALESCE(SUM(CASE WHEN step_1_sent_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS step_1_sent,
                    COALESCE(SUM(CASE WHEN step_2_sent_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS step_2_sent,
                    COALESCE(SUM(CASE WHEN step_2_skipped_reason IS NOT NULL THEN 1 ELSE 0 END), 0) AS step_2_skipped,
                    COALESCE(SUM(CASE WHEN step_3_sent_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS step_3_sent,
                    COALESCE(SUM(CASE WHEN exited_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS exited_count
                FROM user_onboarding_state
                """
            ).fetchone()
        return {
            "enrolled_total": int(row["enrolled_total"] or 0) if row is not None else 0,
            "active_count": int(row["active_count"] or 0) if row is not None else 0,
            "step_1_sent": int(row["step_1_sent"] or 0) if row is not None else 0,
            "step_2_sent": int(row["step_2_sent"] or 0) if row is not None else 0,
            "step_2_skipped": int(row["step_2_skipped"] or 0) if row is not None else 0,
            "step_3_sent": int(row["step_3_sent"] or 0) if row is not None else 0,
            "exited_count": int(row["exited_count"] or 0) if row is not None else 0,
        }

    def count_user_saved_alerts(self, user_id: str) -> int:
        """Count total `saved_alerts` rows owned by `user_id`."""
        uid = str(user_id or "").strip()
        if not uid:
            return 0
        with self.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM saved_alerts WHERE user_id = ?",
                (uid,),
            ).fetchone()
        return int(row["cnt"] or 0) if row is not None else 0

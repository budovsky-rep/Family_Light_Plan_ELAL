"""User-Facing Data Insights & Scarcity Aggregation Service ("תובנות וזמינות", `M6d`).

Provides:
- Public read-only endpoints backed by a 15-minute in-memory TTL cache (invalidated on rollups).
- Strict k-anonymity (`k >= 10` distinct daily `visitor_day_hash` per bucket) before
  surfacing demand pressure signals or search-derived holiday tags.
- Transparent Day-1 Cold-Start Fallback (`LIVE_INVENTORY_ONLY` when `< 50` searches or
  `< 10` distinct daily visitors in the rolling 30-day window; automatically blends to
  `BLENDED_DEMAND_AND_INVENTORY` once thresholds are crossed).
- Symmetric many-to-1 `airport_to_metro` canonicalization across all 11 airport pairs of
  `METRO_IATA_EXPANSION` (`LON`/`LHR`/`LTN`, `NYC`/`JFK`/`EWR`, `MIA_AREA`/`MIA`/`FLL`, etc.).
- Daily & post-sync `bonus_inventory_snapshots` rollup helper (`plan-vacation rollup-insights`).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import threading
import time
from typing import Any, Optional

from backend.app.providers.elal_rbd_client import METRO_IATA_EXPANSION
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import DESTINATION_CATALOG


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _now_iso() -> str:
    return _utc_now().isoformat().replace("+00:00", "Z")


_K_MIN_VISITORS = 10
_BLENDED_MIN_SEARCHES = 50
_CACHE_TTL_SECONDS = 900  # 15 minutes

_LONG_HAUL_CANONICAL: frozenset[str] = frozenset(
    {"NYC", "JFK", "EWR", "MIA_AREA", "MIA", "FLL", "LAX", "BOS", "TYO", "NRT", "BKK", "HKT", "JNB", "LAS"}
)

_HOLIDAY_LABELS_HE: dict[str, str] = {
    "PESACH": "פסח",
    "SUKKOT": "סוכות",
    "HANUKKAH": "חנוכה",
    "ROSH_HASHANAH": "ראש השנה",
    "YOM_KIPPUR": "יום כיפור",
    "SHAVUOT": "שבועות",
    "PURIM": "פורים",
    "YOM_HAATZMAUT": "יום העצמאות",
    "SUMMER_JULY": "חופש גדול",
    "SUMMER_AUGUST": "חופש גדול",
    "LAG_BAOMER": "ל״ג בעומר",
    "YOM_KIPPUR_SUKKOT_BRIDGE": "גשר סוכות",
    "FULL_TISHREI": "חגי תשרי",
}

_HOLIDAY_LABELS_EN: dict[str, str] = {
    "PESACH": "Passover",
    "SUKKOT": "Sukkot",
    "HANUKKAH": "Hanukkah",
    "ROSH_HASHANAH": "Rosh Hashanah",
    "YOM_KIPPUR": "Yom Kippur",
    "SHAVUOT": "Shavuot",
    "PURIM": "Purim",
    "YOM_HAATZMAUT": "Independence Day",
    "SUMMER_JULY": "Summer Break",
    "SUMMER_AUGUST": "Summer Break",
    "LAG_BAOMER": "Lag BaOmer",
    "YOM_KIPPUR_SUKKOT_BRIDGE": "Sukkot Bridge",
    "FULL_TISHREI": "Tishrei Holidays",
}

_MONTH_NAMES_HE: dict[int, str] = {
    1: "ינו׳",
    2: "פבר׳",
    3: "מרץ",
    4: "אפר׳",
    5: "מאי",
    6: "יונ׳",
    7: "יול׳",
    8: "אוג׳",
    9: "ספט׳",
    10: "אוק׳",
    11: "נוב׳",
    12: "דצמ׳",
}

_MONTH_NAMES_EN: dict[int, str] = {
    1: "Jan",
    2: "Feb",
    3: "Mar",
    4: "Apr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Aug",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dec",
}

_CANONICAL_CITY_OVERRIDES: dict[str, tuple[str, str]] = {
    "NYC": ("ניו יורק", "New York"),
    "LON": ("לונדון", "London"),
    "PAR": ("פריז", "Paris"),
    "MIL": ("מילאנו", "Milan"),
    "ROM": ("רומא", "Rome"),
    "TYO": ("טוקיו", "Tokyo"),
    "MIA_AREA": ("מיאמי", "Miami"),
    "KIV": ("קישינב", "Chisinau"),
}


def _dest_labels(code: str) -> tuple[str, str]:
    c = str(code or "").strip().upper()
    if c in _CANONICAL_CITY_OVERRIDES:
        return _CANONICAL_CITY_OVERRIDES[c]
    entry = DESTINATION_CATALOG.get(c)
    if entry:
        return str(entry.get("city_he") or c), str(entry.get("city") or c)
    # Try first expanded airport
    expanded = METRO_IATA_EXPANSION.get(c)
    if expanded:
        entry2 = DESTINATION_CATALOG.get(expanded[0])
        if entry2:
            return str(entry2.get("city_he") or c), str(entry2.get("city") or c)
    return c, c


def _matches_region(dest_code: str, region: str) -> bool:
    reg = str(region or "ALL").strip().upper()
    if reg == "ALL":
        return True
    is_long = str(dest_code or "").strip().upper() in _LONG_HAUL_CANONICAL
    if reg == "LONG_HAUL":
        return is_long
    if reg == "EUROPE":
        return not is_long
    return True


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


class InsightsService:
    """Computes k-anonymous demand & live bonus-seat scarcity insights for travelers."""

    def __init__(self, repository: SQLiteRepository) -> None:
        self.repository = repository
        self._cache_lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def invalidate_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()

    def rollup_daily_snapshots(self, *, snapshot_date: Optional[str] = None) -> dict[str, Any]:
        """Roll up live OUTBOUND El Al bonus inventory into `bonus_inventory_snapshots` (idempotent upsert)."""
        now_iso = _now_iso()
        snap_date = snapshot_date or now_iso[:10]

        with self.repository.connection() as conn:
            # General monthly bucket per airport (holiday_code = '')
            rows = conn.execute(
                """
                SELECT
                    UPPER(TRIM(destination_iata)) AS destination_iata,
                    substr(flight_date, 1, 7) AS travel_month,
                    COUNT(*) AS active_flights_count,
                    SUM(CASE WHEN economy_seats_is_two_plus = 1 OR premium_seats_is_two_plus = 1 THEN 1 ELSE 0 END) AS two_plus_seat_flights_count,
                    SUM(CASE WHEN economy_award_seats > 0 THEN 1 ELSE 0 END) AS economy_seat_flights_count,
                    SUM(CASE WHEN premium_award_seats > 0 THEN 1 ELSE 0 END) AS premium_seat_flights_count,
                    SUM(CASE WHEN business_award_seats > 0 THEN 1 ELSE 0 END) AS business_seat_flights_count,
                    CAST(ROUND(AVG(COALESCE(economy_points_per_pax, premium_points_per_pax, business_points_per_pax))) AS INTEGER) AS avg_min_points
                FROM elal_bonus_availability
                WHERE direction = 'OUTBOUND'
                  AND expires_at >= ?
                  AND source_url LIKE '%#live%'
                GROUP BY UPPER(TRIM(destination_iata)), substr(flight_date, 1, 7)
                """,
                (now_iso,),
            ).fetchall()

            upserted = 0
            for r in rows:
                conn.execute(
                    """
                    INSERT INTO bonus_inventory_snapshots (
                        snapshot_date, destination_iata, travel_month, holiday_code,
                        active_flights_count, two_plus_seat_flights_count,
                        economy_seat_flights_count, premium_seat_flights_count,
                        business_seat_flights_count, sold_out_events_count,
                        avg_min_points, created_at
                    ) VALUES (?, ?, ?, '', ?, ?, ?, ?, ?, 0, ?, ?)
                    ON CONFLICT(snapshot_date, destination_iata, travel_month, holiday_code)
                    DO UPDATE SET
                        active_flights_count = excluded.active_flights_count,
                        two_plus_seat_flights_count = excluded.two_plus_seat_flights_count,
                        economy_seat_flights_count = excluded.economy_seat_flights_count,
                        premium_seat_flights_count = excluded.premium_seat_flights_count,
                        business_seat_flights_count = excluded.business_seat_flights_count,
                        avg_min_points = excluded.avg_min_points
                    """,
                    (
                        snap_date,
                        str(r["destination_iata"]),
                        str(r["travel_month"]),
                        int(r["active_flights_count"] or 0),
                        int(r["two_plus_seat_flights_count"] or 0),
                        int(r["economy_seat_flights_count"] or 0),
                        int(r["premium_seat_flights_count"] or 0),
                        int(r["business_seat_flights_count"] or 0),
                        int(r["avg_min_points"]) if r["avg_min_points"] is not None else None,
                        now_iso,
                    ),
                )
                upserted += 1

        self.invalidate_cache()
        return {"status": "ok", "snapshot_date": snap_date, "buckets_upserted": upserted}

    def _determine_data_basis(self, conn: Any, lookback_start_date: str) -> tuple[str, Optional[str]]:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_searches,
                COUNT(DISTINCT visitor_day_hash) AS distinct_visitors
            FROM usage_events
            WHERE event_type = 'search_executed'
              AND event_date >= ?
            """,
            (lookback_start_date,),
        ).fetchone()
        total_s = int((row["total_searches"] if row else 0) or 0)
        distinct_v = int((row["distinct_visitors"] if row else 0) or 0)
        basis = (
            "BLENDED_DEMAND_AND_INVENTORY"
            if (total_s >= _BLENDED_MIN_SEARCHES and distinct_v >= _K_MIN_VISITORS)
            else "LIVE_INVENTORY_ONLY"
        )
        sync_row = conn.execute(
            "SELECT MAX(fetched_at) AS last_sync FROM elal_bonus_availability WHERE source_url LIKE '%#live%'"
        ).fetchone()
        last_sync = str(sync_row["last_sync"]) if (sync_row and sync_row["last_sync"]) else None
        return basis, last_sync

    def get_overview(
        self,
        *,
        horizon_months: int = 12,
        region: str = "ALL",
        bypass_cache: bool = False,
    ) -> dict[str, Any]:
        """Compute 12-month holiday scarcity matrix, depletion leaderboard, and opportunity windows."""
        horizon = max(3, min(18, int(horizon_months or 12)))
        reg = str(region or "ALL").strip().upper()
        if reg not in ("ALL", "EUROPE", "LONG_HAUL"):
            reg = "ALL"

        cache_key = f"overview:{horizon}:{reg}"
        now_mono = time.monotonic()
        if not bypass_cache:
            with self._cache_lock:
                cached = self._cache.get(cache_key)
                if cached and (now_mono - cached[0]) < _CACHE_TTL_SECONDS:
                    return cached[1]

        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        lookback_start = (now_dt.date() - timedelta(days=30)).isoformat()
        start_y, start_m = now_dt.year, now_dt.month
        month_list: list[str] = []
        for i in range(horizon):
            yy, mm = _add_months(start_y, start_m, i)
            month_list.append(f"{yy:04d}-{mm:02d}")
        start_month = month_list[0]
        end_month = month_list[-1]

        params = {
            "now_iso": now_iso,
            "lookback_start_date": lookback_start,
            "start_month": start_month,
            "end_month": end_month,
            "k_min": _K_MIN_VISITORS,
            "min_two_plus_flights": 2,
        }

        with self.repository.connection() as conn:
            data_basis, last_synced_at = self._determine_data_basis(conn, lookback_start)

            # Query 1 — Monthly Demand & Scarcity
            m_rows = conn.execute(
                """
                WITH monthly_supply AS (
                    SELECT
                        substr(flight_date, 1, 7) AS travel_month,
                        COUNT(*) AS live_flights_count,
                        SUM(CASE WHEN economy_seats_is_two_plus = 1 OR premium_seats_is_two_plus = 1 THEN 1 ELSE 0 END) AS two_plus_flights_count,
                        SUM(CASE WHEN economy_award_seats = 0 AND premium_award_seats = 0 AND business_award_seats = 0 THEN 1 ELSE 0 END) AS zero_seat_flights_count
                    FROM elal_bonus_availability
                    WHERE direction = 'OUTBOUND'
                      AND expires_at >= :now_iso
                      AND source_url LIKE '%#live%'
                      AND substr(flight_date, 1, 7) BETWEEN :start_month AND :end_month
                    GROUP BY substr(flight_date, 1, 7)
                ),
                monthly_depletion AS (
                    SELECT
                        travel_month,
                        SUM(sold_out_events_count) AS sold_out_events_30d
                    FROM bonus_inventory_snapshots
                    WHERE snapshot_date >= :lookback_start_date
                      AND travel_month BETWEEN :start_month AND :end_month
                    GROUP BY travel_month
                ),
                monthly_demand AS (
                    SELECT
                        travel_month,
                        COUNT(*) AS raw_searches_30d,
                        COUNT(DISTINCT visitor_day_hash) AS distinct_visitors_30d,
                        SUM(is_zero_bonus_seats) AS zero_bonus_searches_30d
                    FROM usage_events
                    WHERE event_type = 'search_executed'
                      AND event_date >= :lookback_start_date
                      AND travel_month BETWEEN :start_month AND :end_month
                    GROUP BY travel_month
                ),
                monthly_holidays AS (
                    SELECT
                        substr(start_date, 1, 7) AS travel_month,
                        GROUP_CONCAT(DISTINCT holiday_code) AS holiday_codes_csv
                    FROM moe_vacation_windows
                    WHERE substr(start_date, 1, 7) BETWEEN :start_month AND :end_month
                    GROUP BY substr(start_date, 1, 7)
                ),
                all_months AS (
                    SELECT travel_month FROM monthly_supply
                    UNION SELECT travel_month FROM monthly_depletion
                    UNION SELECT travel_month FROM monthly_demand
                    UNION SELECT travel_month FROM monthly_holidays
                )
                SELECT
                    am.travel_month,
                    COALESCE(mh.holiday_codes_csv, '') AS holiday_codes_csv,
                    COALESCE(ms.live_flights_count, 0) AS live_flights_count,
                    COALESCE(ms.two_plus_flights_count, 0) AS two_plus_flights_count,
                    COALESCE(mdpl.sold_out_events_30d, 0) AS sold_out_events_30d,
                    CASE WHEN COALESCE(md.distinct_visitors_30d, 0) >= :k_min THEN md.raw_searches_30d ELSE 0 END AS k_safe_searches,
                    CASE WHEN COALESCE(md.distinct_visitors_30d, 0) >= :k_min THEN 1 ELSE 0 END AS demand_meets_k_threshold,
                    ROUND(
                        100.0 * COALESCE(ms.two_plus_flights_count, 0) / NULLIF(COALESCE(ms.live_flights_count, 0), 0),
                        1
                    ) AS two_plus_availability_pct,
                    CASE
                        WHEN COALESCE(md.distinct_visitors_30d, 0) >= :k_min
                        THEN ROUND(100.0 * COALESCE(md.zero_bonus_searches_30d, 0) / NULLIF(md.raw_searches_30d, 0), 1)
                        ELSE NULL
                    END AS zero_bonus_search_pct
                FROM all_months am
                LEFT JOIN monthly_supply ms ON ms.travel_month = am.travel_month
                LEFT JOIN monthly_depletion mdpl ON mdpl.travel_month = am.travel_month
                LEFT JOIN monthly_demand md ON md.travel_month = am.travel_month
                LEFT JOIN monthly_holidays mh ON mh.travel_month = am.travel_month
                ORDER BY am.travel_month ASC
                """,
                params,
            ).fetchall()

            # Query 2 — Fastest-Depleting Destinations Leaderboard (with k_min gate on top_holiday_code too)
            d_rows = conn.execute(
                """
                WITH airport_to_metro(airport_iata, canonical_code) AS (
                    VALUES
                        ('JFK', 'NYC'), ('EWR', 'NYC'),
                        ('LHR', 'LON'), ('LTN', 'LON'),
                        ('CDG', 'PAR'),
                        ('MXP', 'MIL'),
                        ('FCO', 'ROM'),
                        ('NRT', 'TYO'),
                        ('MIA', 'MIA_AREA'), ('FLL', 'MIA_AREA'),
                        ('RMO', 'KIV')
                ),
                dest_supply AS (
                    SELECT
                        COALESCE(am.canonical_code, UPPER(TRIM(eba.destination_iata))) AS destination_iata,
                        substr(eba.flight_date, 1, 7) AS travel_month,
                        COUNT(*) AS live_flights,
                        SUM(CASE WHEN eba.economy_seats_is_two_plus = 1 OR eba.premium_seats_is_two_plus = 1 THEN 1 ELSE 0 END) AS two_plus_flights
                    FROM elal_bonus_availability eba
                    LEFT JOIN airport_to_metro am
                      ON am.airport_iata = UPPER(TRIM(eba.destination_iata))
                    WHERE eba.direction = 'OUTBOUND'
                      AND eba.expires_at >= :now_iso
                      AND eba.source_url LIKE '%#live%'
                      AND substr(eba.flight_date, 1, 7) BETWEEN :start_month AND :end_month
                    GROUP BY COALESCE(am.canonical_code, UPPER(TRIM(eba.destination_iata))), substr(eba.flight_date, 1, 7)
                ),
                dest_snapshots_daily AS (
                    SELECT
                        bis.snapshot_date,
                        COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))) AS destination_iata,
                        bis.travel_month,
                        SUM(bis.active_flights_count) AS daily_active_flights,
                        SUM(bis.sold_out_events_count) AS daily_sold_out_events
                    FROM bonus_inventory_snapshots bis
                    LEFT JOIN airport_to_metro am
                      ON am.airport_iata = UPPER(TRIM(bis.destination_iata))
                    WHERE bis.snapshot_date >= :lookback_start_date
                      AND bis.travel_month BETWEEN :start_month AND :end_month
                    GROUP BY
                        bis.snapshot_date,
                        COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))),
                        bis.travel_month
                ),
                dest_snapshot_holidays AS (
                    SELECT
                        destination_iata,
                        travel_month,
                        holiday_code AS peak_holiday_code
                    FROM (
                        SELECT
                            COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))) AS destination_iata,
                            bis.travel_month,
                            UPPER(TRIM(bis.holiday_code)) AS holiday_code,
                            ROW_NUMBER() OVER (
                                PARTITION BY COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))), bis.travel_month
                                ORDER BY SUM(bis.sold_out_events_count) DESC, SUM(bis.active_flights_count) DESC, UPPER(TRIM(bis.holiday_code)) ASC
                            ) AS rn
                        FROM bonus_inventory_snapshots bis
                        LEFT JOIN airport_to_metro am
                          ON am.airport_iata = UPPER(TRIM(bis.destination_iata))
                        WHERE bis.snapshot_date >= :lookback_start_date
                          AND bis.travel_month BETWEEN :start_month AND :end_month
                          AND TRIM(bis.holiday_code) != ''
                        GROUP BY
                            COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))),
                            bis.travel_month,
                            UPPER(TRIM(bis.holiday_code))
                    )
                    WHERE rn = 1
                ),
                dest_snapshots AS (
                    SELECT
                        d.destination_iata,
                        d.travel_month,
                        COALESCE(MAX(h.peak_holiday_code), '') AS peak_holiday_code,
                        SUM(d.daily_sold_out_events) AS sold_out_events_30d,
                        MAX(d.daily_active_flights) AS peak_active_flights
                    FROM dest_snapshots_daily d
                    LEFT JOIN dest_snapshot_holidays h
                      ON h.destination_iata = d.destination_iata AND h.travel_month = d.travel_month
                    GROUP BY d.destination_iata, d.travel_month
                ),
                expanded_demand_events AS (
                    SELECT DISTINCT
                        ue.id AS event_id,
                        COALESCE(am.canonical_code, UPPER(TRIM(CAST(je.value AS TEXT)))) AS destination_iata,
                        ue.travel_month,
                        COALESCE(NULLIF(UPPER(TRIM(ue.holiday_code)), ''), '') AS holiday_code,
                        ue.visitor_day_hash,
                        ue.is_zero_bonus_seats
                    FROM usage_events ue
                    JOIN json_each(
                        CASE
                            WHEN ue.destinations_json IS NOT NULL
                             AND json_valid(ue.destinations_json)
                             AND json_type(ue.destinations_json) = 'array'
                             AND json_array_length(ue.destinations_json) > 0
                            THEN ue.destinations_json
                            WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
                            THEN json_array(UPPER(TRIM(ue.destination_iata)))
                            ELSE '[]'
                        END
                    ) je
                    LEFT JOIN airport_to_metro am
                      ON am.airport_iata = UPPER(TRIM(CAST(je.value AS TEXT)))
                    WHERE ue.event_type = 'search_executed'
                      AND ue.event_date >= :lookback_start_date
                      AND ue.travel_month BETWEEN :start_month AND :end_month
                      AND UPPER(TRIM(CAST(je.value AS TEXT))) NOT IN ('', 'ANYWHERE')
                ),
                dest_demand AS (
                    SELECT
                        destination_iata,
                        travel_month,
                        COALESCE(MAX(NULLIF(holiday_code, '')), '') AS top_holiday_code,
                        COUNT(DISTINCT event_id) AS searches_30d,
                        COUNT(DISTINCT visitor_day_hash) AS distinct_visitors_30d,
                        SUM(is_zero_bonus_seats) AS zero_bonus_searches_30d
                    FROM expanded_demand_events
                    GROUP BY destination_iata, travel_month
                ),
                all_routes AS (
                    SELECT destination_iata, travel_month FROM dest_supply
                    UNION SELECT destination_iata, travel_month FROM dest_snapshots
                    UNION SELECT destination_iata, travel_month FROM dest_demand
                ),
                scored AS (
                    SELECT
                        ar.destination_iata,
                        ar.travel_month,
                        COALESCE(
                            CASE WHEN COALESCE(dd.distinct_visitors_30d, 0) >= :k_min THEN NULLIF(dd.top_holiday_code, '') ELSE NULL END,
                            NULLIF(dsn.peak_holiday_code, ''),
                            ''
                        ) AS holiday_code,
                        COALESCE(ds.live_flights, 0) AS live_flights,
                        COALESCE(ds.two_plus_flights, 0) AS two_plus_flights,
                        COALESCE(dsn.sold_out_events_30d, 0) AS sold_out_events_30d,
                        CASE WHEN COALESCE(dd.distinct_visitors_30d, 0) >= :k_min THEN 1 ELSE 0 END AS demand_meets_k,
                        MIN(100.0,
                            (100.0 - COALESCE(100.0 * COALESCE(ds.two_plus_flights, 0) / NULLIF(COALESCE(ds.live_flights, 0), 0), 0.0)) * 0.65
                            + MIN(100.0, COALESCE(
                                100.0 * COALESCE(dsn.sold_out_events_30d, 0)
                                / NULLIF(MAX(COALESCE(dsn.peak_active_flights, 0), COALESCE(dsn.sold_out_events_30d, 0)), 0),
                                0.0
                            )) * 0.35
                        ) AS inventory_scarcity_score,
                        CASE
                            WHEN COALESCE(dd.distinct_visitors_30d, 0) >= :k_min
                            THEN MIN(100.0, COALESCE(100.0 * dd.zero_bonus_searches_30d / NULLIF(dd.searches_30d, 0), 0.0))
                            ELSE NULL
                        END AS zero_bonus_demand_score
                    FROM all_routes ar
                    LEFT JOIN dest_supply ds
                      ON ds.destination_iata = ar.destination_iata AND ds.travel_month = ar.travel_month
                    LEFT JOIN dest_snapshots dsn
                      ON dsn.destination_iata = ar.destination_iata AND dsn.travel_month = ar.travel_month
                    LEFT JOIN dest_demand dd
                      ON dd.destination_iata = ar.destination_iata AND dd.travel_month = ar.travel_month
                )
                SELECT
                    destination_iata,
                    travel_month,
                    holiday_code,
                    live_flights,
                    two_plus_flights,
                    sold_out_events_30d,
                    demand_meets_k,
                    ROUND(
                        CASE
                            WHEN zero_bonus_demand_score IS NOT NULL
                            THEN (inventory_scarcity_score * 0.55) + (zero_bonus_demand_score * 0.45)
                            ELSE inventory_scarcity_score
                        END,
                        1
                    ) AS depletion_pressure_score
                FROM scored
                WHERE live_flights > 0 OR sold_out_events_30d > 0 OR demand_meets_k = 1
                ORDER BY depletion_pressure_score DESC, sold_out_events_30d DESC
                LIMIT 25
                """,
                params,
            ).fetchall()

            # Query 3 — Opportunity Windows
            o_rows = conn.execute(
                """
                WITH airport_to_metro(airport_iata, canonical_code) AS (
                    VALUES
                        ('JFK', 'NYC'), ('EWR', 'NYC'),
                        ('LHR', 'LON'), ('LTN', 'LON'),
                        ('CDG', 'PAR'),
                        ('MXP', 'MIL'),
                        ('FCO', 'ROM'),
                        ('NRT', 'TYO'),
                        ('MIA', 'MIA_AREA'), ('FLL', 'MIA_AREA'),
                        ('RMO', 'KIV')
                ),
                supply_by_route AS (
                    SELECT
                        COALESCE(am.canonical_code, UPPER(TRIM(eba.destination_iata))) AS destination_iata,
                        substr(eba.flight_date, 1, 7) AS travel_month,
                        COUNT(*) AS live_flights,
                        SUM(CASE WHEN eba.economy_seats_is_two_plus = 1 OR eba.premium_seats_is_two_plus = 1 THEN 1 ELSE 0 END) AS two_plus_flights,
                        MIN(COALESCE(eba.economy_points_per_pax, eba.premium_points_per_pax)) AS min_points_one_way
                    FROM elal_bonus_availability eba
                    LEFT JOIN airport_to_metro am
                      ON am.airport_iata = UPPER(TRIM(eba.destination_iata))
                    WHERE eba.direction = 'OUTBOUND'
                      AND eba.expires_at >= :now_iso
                      AND eba.source_url LIKE '%#live%'
                      AND substr(eba.flight_date, 1, 7) BETWEEN :start_month AND :end_month
                    GROUP BY COALESCE(am.canonical_code, UPPER(TRIM(eba.destination_iata))), substr(eba.flight_date, 1, 7)
                    HAVING two_plus_flights >= :min_two_plus_flights
                ),
                expanded_demand_events AS (
                    SELECT DISTINCT
                        ue.id AS event_id,
                        COALESCE(am.canonical_code, UPPER(TRIM(CAST(je.value AS TEXT)))) AS destination_iata,
                        ue.travel_month,
                        ue.visitor_day_hash
                    FROM usage_events ue
                    JOIN json_each(
                        CASE
                            WHEN ue.destinations_json IS NOT NULL
                             AND json_valid(ue.destinations_json)
                             AND json_type(ue.destinations_json) = 'array'
                             AND json_array_length(ue.destinations_json) > 0
                            THEN ue.destinations_json
                            WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
                            THEN json_array(UPPER(TRIM(ue.destination_iata)))
                            ELSE '[]'
                        END
                    ) je
                    LEFT JOIN airport_to_metro am
                      ON am.airport_iata = UPPER(TRIM(CAST(je.value AS TEXT)))
                    WHERE ue.event_type = 'search_executed'
                      AND ue.event_date >= :lookback_start_date
                      AND ue.travel_month BETWEEN :start_month AND :end_month
                      AND UPPER(TRIM(CAST(je.value AS TEXT))) NOT IN ('', 'ANYWHERE')
                ),
                demand_by_route AS (
                    SELECT
                        destination_iata,
                        travel_month,
                        COUNT(DISTINCT event_id) AS searches_30d,
                        COUNT(DISTINCT visitor_day_hash) AS distinct_visitors_30d
                    FROM expanded_demand_events
                    GROUP BY destination_iata, travel_month
                )
                SELECT
                    s.destination_iata,
                    s.travel_month,
                    s.live_flights,
                    s.two_plus_flights,
                    ROUND(100.0 * s.two_plus_flights / NULLIF(s.live_flights, 0), 1) AS two_plus_share_pct,
                    s.min_points_one_way,
                    CASE
                        WHEN COALESCE(d.distinct_visitors_30d, 0) >= :k_min
                        THEN ROUND(1.0 * d.searches_30d / NULLIF(s.two_plus_flights, 0), 2)
                        ELSE 0.0
                    END AS congestion_ratio
                FROM supply_by_route s
                LEFT JOIN demand_by_route d
                  ON d.destination_iata = s.destination_iata AND d.travel_month = s.travel_month
                ORDER BY two_plus_share_pct DESC, congestion_ratio ASC, s.two_plus_flights DESC
                LIMIT 20
                """,
                params,
            ).fetchall()

        # Normalize 12-month matrix
        m_by_key = {str(r["travel_month"]): dict(r) for r in m_rows}
        max_k_searches = max((int(r["k_safe_searches"] or 0) for r in m_rows), default=0)
        monthly_matrix: list[dict[str, Any]] = []
        for ym in month_list:
            row = m_by_key.get(ym, {})
            yy_num, mm_num = int(ym[:4]), int(ym[5:7])
            h_codes = [c.strip() for c in str(row.get("holiday_codes_csv") or "").split(",") if c.strip()]
            h_labels_he = [_HOLIDAY_LABELS_HE.get(c, c) for c in h_codes[:2]]
            h_labels_en = [_HOLIDAY_LABELS_EN.get(c, c) for c in h_codes[:2]]
            live_cnt = int(row.get("live_flights_count") or 0)
            two_plus_pct = float(row.get("two_plus_availability_pct") or 0.0) if live_cnt > 0 else 0.0
            avail_idx = round(min(100.0, max(0.0, two_plus_pct)), 1)
            k_searches = int(row.get("k_safe_searches") or 0)
            meets_k = bool(row.get("demand_meets_k_threshold"))

            if meets_k and max_k_searches > 0:
                demand_idx = round(100.0 * k_searches / max_k_searches, 1)
            else:
                # Inventory & Israeli holiday seasonal pressure index when below k-anonymity threshold
                holiday_boost = 35.0 if h_codes else 0.0
                summer_boost = 25.0 if mm_num in (7, 8) else 0.0
                inv_scarcity = (100.0 - avail_idx) if live_cnt > 0 else 45.0
                demand_idx = round(min(100.0, max(15.0, inv_scarcity * 0.65 + holiday_boost + summer_boost)), 1)

            if demand_idx >= 75 or (live_cnt > 0 and avail_idx <= 25):
                tier = "PEAK"
                tier_he, tier_en = "שיא ביקוש", "Peak Demand"
            elif demand_idx >= 55 or (live_cnt > 0 and avail_idx <= 45):
                tier = "BUSY"
                tier_he, tier_en = "עומס גבוה", "Busy"
            elif avail_idx >= 65 and demand_idx < 45:
                tier = "OPPORTUNITY"
                tier_he, tier_en = "חלון הזדמנות", "Opportunity"
            else:
                tier = "MODERATE"
                tier_he, tier_en = "בינוני", "Moderate"

            monthly_matrix.append(
                {
                    "travel_month": ym,
                    "label_he": f"{_MONTH_NAMES_HE.get(mm_num, str(mm_num))} {str(yy_num)[2:]}",
                    "label_en": f"{_MONTH_NAMES_EN.get(mm_num, str(mm_num))} {str(yy_num)[2:]}",
                    "holiday_codes": h_codes,
                    "holiday_labels_he": h_labels_he,
                    "holiday_labels_en": h_labels_en,
                    "live_flights_count": live_cnt,
                    "two_plus_flights_count": int(row.get("two_plus_flights_count") or 0),
                    "sold_out_events_30d": int(row.get("sold_out_events_30d") or 0),
                    "demand_meets_k_threshold": meets_k,
                    "demand_index_0_100": demand_idx,
                    "availability_index_0_100": avail_idx,
                    "scarcity_tier": tier,
                    "scarcity_tier_he": tier_he,
                    "scarcity_tier_en": tier_en,
                }
            )

        depletion_leaderboard: list[dict[str, Any]] = []
        for r in d_rows:
            dest = str(r["destination_iata"])
            if not _matches_region(dest, reg):
                continue
            city_he, city_en = _dest_labels(dest)
            h_code = str(r["holiday_code"] or "")
            depletion_leaderboard.append(
                {
                    "destination_iata": dest,
                    "city_he": city_he,
                    "city_en": city_en,
                    "travel_month": str(r["travel_month"]),
                    "holiday_code": h_code or None,
                    "holiday_label_he": _HOLIDAY_LABELS_HE.get(h_code, h_code) if h_code else None,
                    "holiday_label_en": _HOLIDAY_LABELS_EN.get(h_code, h_code) if h_code else None,
                    "live_flights": int(r["live_flights"] or 0),
                    "two_plus_flights": int(r["two_plus_flights"] or 0),
                    "sold_out_events_30d": int(r["sold_out_events_30d"] or 0),
                    "demand_meets_k": bool(r["demand_meets_k"]),
                    "depletion_pressure_score": float(r["depletion_pressure_score"] or 0.0),
                }
            )
            if len(depletion_leaderboard) >= 8:
                break

        opportunity_windows: list[dict[str, Any]] = []
        for r in o_rows:
            dest = str(r["destination_iata"])
            if not _matches_region(dest, reg):
                continue
            city_he, city_en = _dest_labels(dest)
            opportunity_windows.append(
                {
                    "destination_iata": dest,
                    "city_he": city_he,
                    "city_en": city_en,
                    "travel_month": str(r["travel_month"]),
                    "live_flights": int(r["live_flights"] or 0),
                    "two_plus_flights": int(r["two_plus_flights"] or 0),
                    "two_plus_share_pct": float(r["two_plus_share_pct"] or 0.0),
                    "min_points_one_way": int(r["min_points_one_way"]) if r["min_points_one_way"] is not None else None,
                    "congestion_ratio": float(r["congestion_ratio"] or 0.0),
                }
            )
            if len(opportunity_windows) >= 6:
                break

        result = {
            "data_basis": data_basis,
            "last_synced_at": last_synced_at,
            "horizon_months": horizon,
            "region": reg,
            "k_anonymity_min_visitors": _K_MIN_VISITORS,
            "data_basis_notice_he": (
                "מבוסס על מלאי מושבי הבונוס החי של אל על (12 חודשים) + נתוני חיפושים אנונימיים (k≥10)"
                if data_basis == "BLENDED_DEMAND_AND_INVENTORY"
                else "מבוסס על מלאי מושבי הבונוס החי של אל על ולוח חגי ישראל (מדד הביקוש מהחיפושים ישולב אוטומטית עם צבירת תנועה אנונימית)"
            ),
            "data_basis_notice_en": (
                "Based on live EL AL bonus inventory (12 months) + k-anonymous search demand (k>=10)"
                if data_basis == "BLENDED_DEMAND_AND_INVENTORY"
                else "Based on live EL AL bonus inventory and Israeli holiday calendars (anonymous search demand blends automatically as traffic grows)"
            ),
            "monthly_matrix": monthly_matrix,
            "depletion_leaderboard": depletion_leaderboard,
            "opportunity_windows": opportunity_windows,
        }
        with self._cache_lock:
            self._cache[cache_key] = (now_mono, result)
        return result

    def get_route_signal(
        self,
        *,
        destination: str,
        month: str,
        holiday: Optional[str] = None,
    ) -> dict[str, Any]:
        """Compute quiet inline search micro-signal with symmetric metro canonicalization and k>=10 gating."""
        dest_u = str(destination or "").strip().upper()
        ym = str(month or "").strip()[:7]
        if not dest_u or len(ym) != 7 or ym[4] != "-":
            return {
                "has_signal": False,
                "signal_tier": "NONE",
                "scarcity_score": 0.0,
                "data_basis": "LIVE_INVENTORY_ONLY",
                "message_he": "",
                "message_en": "",
            }

        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        lookback_start = (now_dt.date() - timedelta(days=30)).isoformat()

        with self.repository.connection() as conn:
            data_basis, _ = self._determine_data_basis(conn, lookback_start)
            row = conn.execute(
                """
                WITH airport_to_metro(airport_iata, canonical_code) AS (
                    VALUES
                        ('JFK', 'NYC'), ('EWR', 'NYC'),
                        ('LHR', 'LON'), ('LTN', 'LON'),
                        ('CDG', 'PAR'),
                        ('MXP', 'MIL'),
                        ('FCO', 'ROM'),
                        ('NRT', 'TYO'),
                        ('MIA', 'MIA_AREA'), ('FLL', 'MIA_AREA'),
                        ('RMO', 'KIV')
                ),
                target_canonical AS (
                    SELECT COALESCE(
                        (SELECT canonical_code FROM airport_to_metro WHERE airport_iata = UPPER(TRIM(:destination_iata))),
                        UPPER(TRIM(:destination_iata))
                    ) AS canonical_code
                ),
                target_airports AS (
                    SELECT am.airport_iata
                    FROM airport_to_metro am
                    JOIN target_canonical tc ON tc.canonical_code = am.canonical_code
                    UNION
                    SELECT tc.canonical_code AS airport_iata
                    FROM target_canonical tc
                    WHERE NOT EXISTS (
                        SELECT 1 FROM airport_to_metro am WHERE am.canonical_code = tc.canonical_code
                    )
                ),
                target_demand_codes AS (
                    SELECT canonical_code AS code FROM target_canonical
                    UNION
                    SELECT airport_iata AS code FROM target_airports
                ),
                route_supply AS (
                    SELECT
                        COUNT(*) AS live_flights,
                        COALESCE(SUM(CASE WHEN economy_seats_is_two_plus = 1 OR premium_seats_is_two_plus = 1 THEN 1 ELSE 0 END), 0) AS two_plus_flights
                    FROM elal_bonus_availability
                    WHERE direction = 'OUTBOUND'
                      AND UPPER(TRIM(destination_iata)) IN (SELECT airport_iata FROM target_airports)
                      AND substr(flight_date, 1, 7) = :travel_month
                      AND expires_at >= :now_iso
                      AND source_url LIKE '%#live%'
                ),
                route_snapshots AS (
                    SELECT COALESCE(SUM(sold_out_events_count), 0) AS sold_out_events_30d
                    FROM bonus_inventory_snapshots
                    WHERE UPPER(TRIM(destination_iata)) IN (SELECT airport_iata FROM target_airports)
                      AND travel_month = :travel_month
                      AND snapshot_date >= :lookback_start_date
                ),
                matched_demand_events AS (
                    SELECT DISTINCT
                        ue.id AS event_id,
                        ue.visitor_day_hash,
                        ue.is_zero_bonus_seats
                    FROM usage_events ue
                    JOIN json_each(
                        CASE
                            WHEN ue.destinations_json IS NOT NULL
                             AND json_valid(ue.destinations_json)
                             AND json_type(ue.destinations_json) = 'array'
                             AND json_array_length(ue.destinations_json) > 0
                            THEN ue.destinations_json
                            WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
                            THEN json_array(UPPER(TRIM(ue.destination_iata)))
                            ELSE '[]'
                        END
                    ) je
                    WHERE ue.event_type = 'search_executed'
                      AND ue.travel_month = :travel_month
                      AND ue.event_date >= :lookback_start_date
                      AND UPPER(TRIM(CAST(je.value AS TEXT))) IN (SELECT code FROM target_demand_codes)
                ),
                route_demand AS (
                    SELECT
                        COUNT(DISTINCT event_id) AS searches_30d,
                        COUNT(DISTINCT visitor_day_hash) AS raw_distinct_visitors_30d,
                        COALESCE(SUM(is_zero_bonus_seats), 0) AS raw_zero_bonus_searches_30d
                    FROM matched_demand_events
                )
                SELECT
                    tc.canonical_code AS destination_iata,
                    :travel_month AS travel_month,
                    rs.live_flights,
                    rs.two_plus_flights,
                    rsn.sold_out_events_30d,
                    CASE WHEN rd.raw_distinct_visitors_30d >= :k_min THEN 1 ELSE 0 END AS demand_meets_k,
                    CASE WHEN rd.raw_distinct_visitors_30d >= :k_min THEN rd.raw_distinct_visitors_30d ELSE 0 END AS distinct_visitors_30d,
                    CASE WHEN rd.raw_distinct_visitors_30d >= :k_min THEN rd.raw_zero_bonus_searches_30d ELSE 0 END AS zero_bonus_searches_30d,
                    CASE
                        WHEN rd.raw_distinct_visitors_30d >= :k_min
                        THEN ROUND(100.0 * rd.raw_zero_bonus_searches_30d / NULLIF(rd.searches_30d, 0), 1)
                        ELSE NULL
                    END AS zero_bonus_search_pct
                FROM target_canonical tc
                CROSS JOIN route_supply rs
                CROSS JOIN route_snapshots rsn
                CROSS JOIN route_demand rd
                """,
                {
                    "destination_iata": dest_u,
                    "travel_month": ym,
                    "now_iso": now_iso,
                    "lookback_start_date": lookback_start,
                    "k_min": _K_MIN_VISITORS,
                },
            ).fetchone()

        if row is None:
            return {
                "has_signal": False,
                "signal_tier": "NONE",
                "scarcity_score": 0.0,
                "data_basis": data_basis,
                "message_he": "",
                "message_en": "",
            }

        canon_dest = str(row["destination_iata"])
        live_flts = int(row["live_flights"] or 0)
        two_plus = int(row["two_plus_flights"] or 0)
        sold_out = int(row["sold_out_events_30d"] or 0)
        meets_k = bool(row["demand_meets_k"])
        zb_pct = row["zero_bonus_search_pct"]

        two_plus_pct = (100.0 * two_plus / live_flts) if live_flts > 0 else 0.0
        inv_scarcity = min(100.0, (100.0 - two_plus_pct) * 0.7 + min(100.0, sold_out * 15.0) * 0.3)
        if meets_k and zb_pct is not None:
            scarcity_score = round(inv_scarcity * 0.55 + float(zb_pct) * 0.45, 1)
        else:
            scarcity_score = round(inv_scarcity, 1)

        city_he, city_en = _dest_labels(canon_dest)
        h_code = str(holiday or "").strip().upper()
        h_he = _HOLIDAY_LABELS_HE.get(h_code, "")
        h_en = _HOLIDAY_LABELS_EN.get(h_code, "")
        prefix_he = f"{h_he} ({ym})" if h_he else ym
        prefix_en = f"{h_en} ({ym})" if h_en else ym

        if (
            (live_flts == 0 and (sold_out > 0 or meets_k))
            or scarcity_score >= 60.0
            or (meets_k and zb_pct is not None and float(zb_pct) >= 65.0)
        ):
            return {
                "has_signal": True,
                "signal_tier": "PEAK_SCARCITY",
                "destination_iata": canon_dest,
                "travel_month": ym,
                "scarcity_score": scarcity_score,
                "live_flights": live_flts,
                "two_plus_flights": two_plus,
                "demand_meets_k": meets_k,
                "data_basis": data_basis,
                "message_he": f"🔥 {prefix_he} · שיא ביקוש — מושבי בונוס ל{city_he} ({canon_dest}) אוזלים מהר מהממוצע",
                "message_en": f"🔥 {prefix_en} · Peak scarcity — bonus seats to {city_en} ({canon_dest}) deplete faster than average",
            }

        if live_flts >= 3 and two_plus_pct >= 65.0 and scarcity_score <= 35.0:
            return {
                "has_signal": True,
                "signal_tier": "HIGH_OPPORTUNITY",
                "destination_iata": canon_dest,
                "travel_month": ym,
                "scarcity_score": scarcity_score,
                "live_flights": live_flts,
                "two_plus_flights": two_plus,
                "demand_meets_k": meets_k,
                "data_basis": data_basis,
                "message_he": f"🌿 {prefix_he} · חלון הזדמנות — זמינות גבוהה של 2+ מושבי בונוס ל{city_he} ({canon_dest})",
                "message_en": f"🌿 {prefix_en} · Opportunity window — strong 2+ bonus seat availability to {city_en} ({canon_dest})",
            }

        return {
            "has_signal": False,
            "signal_tier": "NONE",
            "destination_iata": canon_dest,
            "travel_month": ym,
            "scarcity_score": scarcity_score,
            "live_flights": live_flts,
            "two_plus_flights": two_plus,
            "demand_meets_k": meets_k,
            "data_basis": data_basis,
            "message_he": "",
            "message_en": "",
        }

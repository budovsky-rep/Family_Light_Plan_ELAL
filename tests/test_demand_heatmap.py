"""Black-box acceptance tests for Phase 3: Demand Heatmap (`DemandHeatmapService` + HTTP wiring).

Covers SPEC.md §4 & ORIGINAL_REQUEST.md R3:
1. Configuration defaults & environment overrides (`resolve_demand_heatmap_config`).
2. 4-signal weighting (`5x` alerts > `3x` favorites > `2x` outbound clicks > `1x` searches),
   actor deduplication (1 spam user cannot inflate a cell past `k_min`), admin exclusion,
   and `_NON_AUTOLOAD_UE_SQL` autoload trigger exclusion.
3. Phase 1 synergy (`flex_window_months` expansion across all months in flexible range),
   `destinations_json` multi-destination expansion (`["BKK", "HKT"]`), and
   `METRO_IATA_EXPANSION` (`ROM -> FCO`, `NYC -> JFK`/`EWR`).
4. Holiday axis (`mode="holidays"`) strictly excludes `WEEKEND_GETAWAY` & `BEST_YEAR_MAXIMIZER`
   while including real holidays (`PESACH`, etc.).
5. Privacy threshold `k_min = 3` (and env override `DEMAND_HEATMAP_MIN_UNIQUE_ACTORS`), plus
   ZERO raw counts or PII leaked anywhere in public JSON.
6. Scarcity multiplier (`available_days_bucket` + `zero_bonus_rate`) & `only_available=True`.
7. Public HTTP endpoints: `GET /api/v1/demand/heatmap` open to guests (422 on invalid mode),
   `GET /api/v1/auth/session` includes `demand_heatmap_enabled`, `POST /api/v1/vacations/search`
   attaches `demand_heat` (including `INBOUND_ONLY` one-way cards!) and `demand_context` +
   `calm_alternatives` on zero-results, `DEMAND_HEATMAP_ENABLED=0` kill-switch, and cache
   invalidation on `POST /api/v1/elal-bonus/sync`.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
os.environ["ELAL_ALLOW_DIRECT_HTTP_EGRESS"] = "0"

from backend.app.config_manager.settings import resolve_demand_heatmap_config
from backend.app.demand_heatmap_service import DemandHeatmapService
from backend.app.main import VacationPlannerTestClient
from backend.app.storage_cache.repository import SQLiteRepository
from tests.e2e.m7_upgrade.harness import EnvGuard, M7TestEnv

AS_OF = date(2027, 5, 1)
AS_OF_ISO = AS_OF.isoformat()
EVENT_DATE = "2027-04-20"  # Safely inside 30-day window before 2027-05-01
CREATED_AT = "2027-04-20 12:00:00"
TARGET_MONTH = "2027-08"

FORBIDDEN_PUBLIC_KEYS = {
    "unique_actors_count",
    "unique_actors",
    "n_alerts",
    "n_favorites",
    "n_clicks",
    "n_searches",
    "alerts_count",
    "favorites_count",
    "clicks_count",
    "searches_count",
    "user_id",
    "email",
    "visitor_day_hash",
    "weighted_demand",
    "competition_raw",
}


def _visitor_hash(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def _seed_user(repo: SQLiteRepository, uid: str, email: str) -> str:
    with repo.connection() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO users (id, google_sub, email, notification_email, display_name)
            VALUES (?, ?, ?, ?, ?)
            """,
            (uid, f"sub-{uid}", email, email, uid),
        )
    return uid


def _seed_alert(
    repo: SQLiteRepository,
    user_id: str,
    dest_iatas: list[str],
    expanded_iatas: list[str],
    *,
    window_start: str = "2027-08-05",
    window_end: str = "2027-08-15",
    date_selection_mode: str = "SPECIFIC_DATES",
    holiday_code: str | None = None,
    status: str = "ACTIVE",
) -> None:
    aid = f"al-{uuid.uuid4().hex[:12]}"
    tok = hashlib.sha256(aid.encode("utf-8")).hexdigest()
    with repo.connection() as conn:
        conn.execute(
            """
            INSERT INTO saved_alerts (
                id, user_id, alert_name, origin_iata, destination_iatas_json,
                expanded_airport_iatas_json, date_selection_mode, holiday_code,
                window_start_date, window_end_date, min_trip_nights, max_trip_nights,
                required_seats, match_direction, preferred_cabins_json, status,
                unsubscribe_token_sha256, created_at, updated_at
            )
            VALUES (?, ?, ?, 'TLV', ?, ?, ?, ?, ?, ?, 4, 8, 2, 'BOTH_DIRECTIONS', '["ECONOMY"]', ?, ?, ?, ?)
            """,
            (
                aid,
                user_id,
                f"Alert {aid}",
                json.dumps(dest_iatas),
                json.dumps(expanded_iatas),
                date_selection_mode,
                holiday_code,
                window_start,
                window_end,
                status,
                tok,
                CREATED_AT,
                CREATED_AT,
            ),
        )


def _seed_favorite(
    repo: SQLiteRepository,
    user_id: str,
    dest_iata: str,
    *,
    dep_date: str = "2027-08-10",
    ret_date: str = "2027-08-17",
    holiday_code: str | None = None,
) -> None:
    fid = f"fav-{uuid.uuid4().hex[:12]}"
    fp = hashlib.sha256(f"{fid}-{dest_iata}".encode("utf-8")).hexdigest()
    with repo.connection() as conn:
        conn.execute(
            """
            INSERT INTO saved_proposals (
                id, user_id, proposal_fingerprint, origin_iata, destination_iata,
                destination_city_he, destination_city_en, departure_date, return_date,
                trip_nights, holiday_code, proposal_snapshot_json, is_archived,
                created_at, updated_at
            )
            VALUES (?, ?, ?, 'TLV', ?, ?, ?, ?, ?, 7, ?, '{}', 0, ?, ?)
            """,
            (
                fid,
                user_id,
                fp,
                dest_iata,
                dest_iata,
                dest_iata,
                dep_date,
                ret_date,
                holiday_code,
                CREATED_AT,
                CREATED_AT,
            ),
        )


def _seed_usage_event(
    repo: SQLiteRepository,
    *,
    event_type: str,
    visitor_seed: str,
    user_id: str | None = None,
    dest_iata: str | None = None,
    destinations: list[str] | None = None,
    travel_month: str | None = TARGET_MONTH,
    holiday_code: str | None = None,
    is_zero_bonus: int = 0,
    metadata: dict[str, Any] | None = None,
    event_date: str = EVENT_DATE,
) -> None:
    with repo.connection() as conn:
        conn.execute(
            """
            INSERT INTO usage_events (
                event_type, event_date, visitor_day_hash, user_id, is_authenticated,
                date_selection_mode, airline_selection_mode, holiday_code, travel_month,
                destination_iata, destinations_json, is_zero_bonus_seats,
                outbound_target, metadata_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, 'SPECIFIC_DATES', 'EL_AL_ONLY', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_type,
                event_date,
                _visitor_hash(visitor_seed),
                user_id,
                1 if user_id else 0,
                holiday_code,
                travel_month,
                dest_iata,
                json.dumps(destinations) if destinations is not None else None,
                int(is_zero_bonus),
                "ELAL_BOOKING" if event_type == "outbound_booking_click" else None,
                json.dumps(metadata or {}),
                f"{event_date} 12:00:00",
            ),
        )


def _seed_live_bonus_days(
    repo: SQLiteRepository,
    dest_iata: str,
    month_ym: str,
    num_days: int,
    *,
    direction: str = "OUTBOUND",
) -> None:
    year, month = (int(x) for x in month_ym.split("-"))
    expires = (date.today() + timedelta(days=365)).isoformat() + " 23:59:59"
    with repo.connection() as conn:
        for d in range(1, num_days + 1):
            fdate = date(year, month, d).isoformat()
            rid = f"live-{dest_iata}-{direction}-{fdate}"
            conn.execute(
                """
                INSERT OR REPLACE INTO elal_bonus_availability (
                    id, origin_iata, destination_iata, direction, flight_number,
                    operating_carrier, flight_date, departure_time_local, arrival_time_local,
                    economy_award_seats, economy_seats_is_two_plus,
                    source_url, expires_at
                )
                VALUES (?, ?, ?, ?, 'LY381', 'LY', ?, '08:00', '11:00', 2, 1,
                        'https://www.elal.com/rbddataclients/#live', ?)
                """,
                (
                    rid,
                    "TLV" if direction == "OUTBOUND" else dest_iata,
                    dest_iata if direction == "OUTBOUND" else "TLV",
                    direction,
                    fdate,
                    expires,
                ),
            )


def _row_by_iata(payload: dict[str, Any], iata: str) -> dict[str, Any] | None:
    for r in payload.get("rows") or []:
        if r.get("destination_iata") == iata:
            return r
    return None


def _collect_keys_and_strings(obj: Any, keys_out: set[str], strings_out: list[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys_out.add(str(k))
            _collect_keys_and_strings(v, keys_out, strings_out)
    elif isinstance(obj, list):
        for item in obj:
            _collect_keys_and_strings(item, keys_out, strings_out)
    elif isinstance(obj, str):
        strings_out.append(obj)


# ---------------------------------------------------------------------------
# 1. Config Defaults & Env Overrides
# ---------------------------------------------------------------------------
def test_demand_heatmap_config_defaults_and_env_overrides() -> None:
    with EnvGuard(
        {
            "DEMAND_HEATMAP_ENABLED": None,
            "DEMAND_HEATMAP_WINDOW_DAYS": None,
            "DEMAND_HEATMAP_MIN_UNIQUE_ACTORS": None,
            "DEMAND_HEATMAP_CACHE_TTL_SEC": None,
        }
    ):
        cfg = resolve_demand_heatmap_config()
        assert cfg["enabled"] is True
        assert cfg["window_days"] == 30
        assert cfg["min_unique_actors"] == 3
        assert cfg["cache_ttl_sec"] == 600

    with EnvGuard(
        {
            "DEMAND_HEATMAP_ENABLED": "0",
            "DEMAND_HEATMAP_WINDOW_DAYS": "14",
            "DEMAND_HEATMAP_MIN_UNIQUE_ACTORS": "5",
            "DEMAND_HEATMAP_CACHE_TTL_SEC": "120",
        }
    ):
        cfg2 = resolve_demand_heatmap_config()
        assert cfg2["enabled"] is False
        assert cfg2["window_days"] == 14
        assert cfg2["min_unique_actors"] == 5
        assert cfg2["cache_ttl_sec"] == 120


# ---------------------------------------------------------------------------
# 2. 4-Signal Weighting (5x / 3x / 2x / 1x), Actor Dedupe, Admin & Autoload Exclusion
# ---------------------------------------------------------------------------
def test_demand_heatmap_signal_weights_dedupe_admin_and_autoload_exclusions() -> None:
    repo = SQLiteRepository(":memory:", auto_seed=False)
    try:
        # Equal abundant live seats so scarcity multiplier is identical (1.0) across all 4 destinations
        for d in ("FCO", "ATH", "BCN", "BUD", "LIS", "MAD", "PRG"):
            _seed_live_bonus_days(repo, d, TARGET_MONTH, 8)

        # 3 distinct non-admin users for each of the 4 signals:
        for i in range(1, 4):
            u_al = _seed_user(repo, f"u-al-{i}", f"alert{i}@example.com")
            _seed_alert(repo, u_al, ["FCO"], ["FCO"])  # 5x

            u_fav = _seed_user(repo, f"u-fav-{i}", f"fav{i}@example.com")
            _seed_favorite(repo, u_fav, "ATH")  # 3x

            u_clk = _seed_user(repo, f"u-clk-{i}", f"clk{i}@example.com")
            _seed_usage_event(
                repo,
                event_type="outbound_booking_click",
                visitor_seed=f"v-clk-{i}",
                user_id=u_clk,
                dest_iata="BCN",
                destinations=["BCN"],
            )  # 2x

            u_src = _seed_user(repo, f"u-src-{i}", f"src{i}@example.com")
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-src-{i}",
                user_id=u_src,
                dest_iata="BUD",
                destinations=["BUD"],
            )  # 1x

        # Actor deduplication: 1 spam user creates 5 alerts + 5 favorites + 10 clicks + 20 searches on LIS
        spam_uid = _seed_user(repo, "u-spam", "spammer@example.com")
        for n in range(5):
            _seed_alert(repo, spam_uid, ["LIS"], ["LIS"])
            _seed_favorite(repo, spam_uid, "LIS")
        for n in range(10):
            _seed_usage_event(
                repo,
                event_type="outbound_booking_click",
                visitor_seed=f"v-spam-c-{n}",
                user_id=spam_uid,
                dest_iata="LIS",
                destinations=["LIS"],
            )
        for n in range(20):
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-spam-s-{n}",
                user_id=spam_uid,
                dest_iata="LIS",
                destinations=["LIS"],
            )

        # Admin exclusion: 3 admin users alerting on MAD -> MUST be excluded
        admin_emails = ["adm1@example.com", "adm2@example.com", "adm3@example.com"]
        for i, em in enumerate(admin_emails, 1):
            auid = _seed_user(repo, f"u-adm-{i}", em)
            _seed_alert(repo, auid, ["MAD"], ["MAD"])
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-adm-{i}",
                user_id=auid,
                dest_iata="MAD",
                destinations=["MAD"],
            )

        # Autoload exclusion: 5 visitors with trigger='autoload' on PRG -> MUST be excluded
        for i in range(1, 6):
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-auto-{i}",
                dest_iata="PRG",
                destinations=["PRG"],
                metadata={"trigger": "autoload"},
            )

        with EnvGuard(
            {
                "VACATION_PLANNER_ADMIN_EMAILS": ",".join(admin_emails),
                "DEMAND_HEATMAP_MIN_UNIQUE_ACTORS": "3",
                "DEMAND_HEATMAP_ENABLED": "1",
            }
        ):
            svc = DemandHeatmapService(repo)
            data = svc.get_public_heatmap(mode="months", as_of_date=AS_OF)

        fco_cell = _row_by_iata(data, "FCO")["cells"][TARGET_MONTH]
        ath_cell = _row_by_iata(data, "ATH")["cells"][TARGET_MONTH]
        bcn_cell = _row_by_iata(data, "BCN")["cells"][TARGET_MONTH]
        bud_cell = _row_by_iata(data, "BUD")["cells"][TARGET_MONTH]

        assert (
            fco_cell["heat_score"]
            > ath_cell["heat_score"]
            > bcn_cell["heat_score"]
            > bud_cell["heat_score"]
            > 0
        ), (fco_cell, ath_cell, bcn_cell, bud_cell)
        assert fco_cell["top_signals"][0] == "alerts"
        assert ath_cell["top_signals"][0] == "favorites"
        assert bcn_cell["top_signals"][0] == "booking_clicks"
        assert bud_cell["top_signals"][0] == "searches"

        # Single spam user, admins, and autoload must all remain INSUFFICIENT_DATA (score == 0)
        for excluded_iata in ("LIS", "MAD", "PRG"):
            row = _row_by_iata(data, excluded_iata)
            if row is not None and TARGET_MONTH in row["cells"]:
                cell = row["cells"][TARGET_MONTH]
                assert cell["heat_tier"] == "INSUFFICIENT_DATA", (excluded_iata, cell)
                assert cell["heat_score"] == 0, (excluded_iata, cell)
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 3. Phase 1 flex_window_months, destinations_json, METRO_IATA_EXPANSION & Holiday Exclusions
# ---------------------------------------------------------------------------
def test_demand_heatmap_flex_months_multi_dest_metro_and_synthetic_holiday_exclusion() -> None:
    repo = SQLiteRepository(":memory:", auto_seed=False)
    try:
        # 3 distinct visitors searching ["BKK", "HKT"] with flex_window_months=["2027-08","2027-09","2027-10"]
        for i in range(1, 4):
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-thai-{i}",
                dest_iata="BKK",
                destinations=["BKK", "HKT"],
                travel_month="2027-08",
                metadata={
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "flex_window_months": ["2027-08", "2027-09", "2027-10"],
                },
            )

        # 3 distinct visitors targeting metro codes ROM (-> FCO) and NYC (-> JFK)
        for i in range(1, 4):
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-rom-{i}",
                dest_iata="ROM",
                destinations=["ROM"],
                travel_month="2027-08",
            )
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-nyc-{i}",
                dest_iata="NYC",
                destinations=["NYC"],
                travel_month="2027-08",
            )

        # 4 distinct users searching synthetic presets + real PESACH holiday
        for i in range(1, 5):
            uid = _seed_user(repo, f"u-hol-{i}", f"hol{i}@example.com")
            for hcode in ("WEEKEND_GETAWAY", "BEST_YEAR_MAXIMIZER", "PESACH"):
                _seed_usage_event(
                    repo,
                    event_type="search_executed",
                    visitor_seed=f"v-hol-{hcode}-{i}",
                    user_id=uid,
                    dest_iata="FCO",
                    destinations=["FCO"],
                    travel_month="2027-04",
                    holiday_code=hcode,
                )

        svc = DemandHeatmapService(repo)
        months_data = svc.get_public_heatmap(mode="months", as_of_date=AS_OF)

        # Both BKK & HKT must be heated across ALL 3 flex_window_months!
        for iata in ("BKK", "HKT"):
            row = _row_by_iata(months_data, iata)
            assert row is not None, f"Missing row for {iata}"
            for ym in ("2027-08", "2027-09", "2027-10"):
                cell = row["cells"][ym]
                assert cell["heat_tier"] != "INSUFFICIENT_DATA", (iata, ym, cell)
                assert cell["heat_score"] > 0, (iata, ym, cell)

        # Metro ROM -> FCO and NYC -> JFK
        assert _row_by_iata(months_data, "FCO")["cells"]["2027-08"]["heat_score"] > 0
        assert _row_by_iata(months_data, "JFK")["cells"]["2027-08"]["heat_score"] > 0

        # Holidays axis MUST exclude WEEKEND_GETAWAY and BEST_YEAR_MAXIMIZER, and include PESACH
        hol_data = svc.get_public_heatmap(mode="holidays", as_of_date=date(2027, 1, 15))
        col_keys = {c["key"] for c in hol_data["columns"]}
        assert "WEEKEND_GETAWAY" not in col_keys, col_keys
        assert "BEST_YEAR_MAXIMIZER" not in col_keys, col_keys
        assert "PESACH" in col_keys, col_keys
        fco_hol = _row_by_iata(hol_data, "FCO")
        assert fco_hol is not None
        assert "WEEKEND_GETAWAY" not in fco_hol["cells"]
        assert "BEST_YEAR_MAXIMIZER" not in fco_hol["cells"]
        assert fco_hol["cells"]["PESACH"]["heat_tier"] != "INSUFFICIENT_DATA"
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 4. k_min Privacy Enforcement, Scarcity Multiplier & Zero Raw Counts / PII
# ---------------------------------------------------------------------------
def test_demand_heatmap_k_min_scarcity_multiplier_and_zero_pii_leakage() -> None:
    repo = SQLiteRepository(":memory:", auto_seed=False)
    try:
        # 2 actors on VIE -> below k_min=3 -> INSUFFICIENT_DATA
        for i in range(1, 3):
            uid = _seed_user(repo, f"u-vie-{i}", f"secret.vie{i}@private.example")
            _seed_alert(repo, uid, ["VIE"], ["VIE"])

        # Identical 3-actor demand on FCO (0 live days + 100% zero-bonus -> high scarcity)
        # vs ATH (10 live days + 0% zero-bonus -> low scarcity)
        _seed_live_bonus_days(repo, "ATH", TARGET_MONTH, 10)
        for i in range(1, 4):
            u_f = _seed_user(repo, f"u-fco-{i}", f"secret.fco{i}@private.example")
            _seed_alert(repo, u_f, ["FCO"], ["FCO"])
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-fco-{i}",
                user_id=u_f,
                dest_iata="FCO",
                destinations=["FCO"],
                is_zero_bonus=1,
            )

            u_a = _seed_user(repo, f"u-ath-{i}", f"secret.ath{i}@private.example")
            _seed_alert(repo, u_a, ["ATH"], ["ATH"])
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-ath-{i}",
                user_id=u_a,
                dest_iata="ATH",
                destinations=["ATH"],
                is_zero_bonus=0,
            )

        svc = DemandHeatmapService(repo)
        with EnvGuard({"DEMAND_HEATMAP_MIN_UNIQUE_ACTORS": "3"}):
            data = svc.get_public_heatmap(mode="months", as_of_date=AS_OF)

        vie_row = _row_by_iata(data, "VIE")
        if vie_row and TARGET_MONTH in vie_row["cells"]:
            assert vie_row["cells"][TARGET_MONTH]["heat_tier"] == "INSUFFICIENT_DATA"
            assert vie_row["cells"][TARGET_MONTH]["heat_score"] == 0

        fco_cell = _row_by_iata(data, "FCO")["cells"][TARGET_MONTH]
        ath_cell = _row_by_iata(data, "ATH")["cells"][TARGET_MONTH]
        assert fco_cell["has_live_seats"] is False
        assert fco_cell["available_days_bucket"] == "NONE"
        assert ath_cell["has_live_seats"] is True
        assert ath_cell["available_days_bucket"] == "MANY"
        assert fco_cell["heat_score"] > ath_cell["heat_score"], (fco_cell, ath_cell)

        # only_available=True keeps ATH and excludes FCO (no live seats)
        avail_data = svc.get_public_heatmap(mode="months", only_available=True, as_of_date=AS_OF)
        assert _row_by_iata(avail_data, "ATH") is not None
        assert _row_by_iata(avail_data, "FCO") is None

        # k_min override to 4 suppresses 3-actor FCO/ATH to INSUFFICIENT_DATA
        with EnvGuard({"DEMAND_HEATMAP_MIN_UNIQUE_ACTORS": "4"}):
            svc.invalidate_cache()
            strict_data = svc.get_public_heatmap(mode="months", as_of_date=AS_OF)
        fco_strict = _row_by_iata(strict_data, "FCO")
        if fco_strict and TARGET_MONTH in fco_strict["cells"]:
            assert fco_strict["cells"][TARGET_MONTH]["heat_tier"] == "INSUFFICIENT_DATA"

        # Privacy audit: ZERO raw counts or PII strings anywhere in public JSON
        all_keys: set[str] = set()
        all_strings: list[str] = []
        _collect_keys_and_strings(data, all_keys, all_strings)
        leaked_keys = all_keys & FORBIDDEN_PUBLIC_KEYS
        assert leaked_keys == set(), f"Forbidden raw/PII keys in public heatmap JSON: {leaked_keys}"
        joined = " ".join(all_strings)
        assert "private.example" not in joined
        assert "u-fco-1" not in joined
        assert "u-vie-1" not in joined
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# 5. HTTP Endpoints: /demand/heatmap, /auth/session, /vacations/search (incl. INBOUND_ONLY) & Cache Invalidation
# ---------------------------------------------------------------------------
def test_demand_heatmap_http_endpoints_search_enrichment_inbound_only_and_kill_switch() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        repo = guest.router.repository

        # Seed HOT demand on FCO in 2027-08 (6 distinct users with alerts + clicks + searches)
        for i in range(1, 7):
            uid = _seed_user(repo, f"u-hot-{i}", f"hot{i}@example.com")
            _seed_alert(repo, uid, ["FCO"], ["FCO"], window_start="2027-08-05", window_end="2027-08-18")
            _seed_usage_event(
                repo,
                event_type="outbound_booking_click",
                visitor_seed=f"v-hot-c-{i}",
                user_id=uid,
                dest_iata="FCO",
                destinations=["FCO"],
                travel_month="2027-08",
            )
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-hot-s-{i}",
                user_id=uid,
                dest_iata="FCO",
                destinations=["FCO"],
                travel_month="2027-08",
            )

        # Seed QUIET live seats on BUD in 2027-08 so calm_alternatives has an open calm route
        _seed_live_bonus_days(repo, "BUD", "2027-08", 8, direction="OUTBOUND")
        _seed_live_bonus_days(repo, "BUD", "2027-08", 8, direction="INBOUND")

        # 1. GET /api/v1/auth/session exposes demand_heatmap_enabled=True to guests
        sess = guest.get("/api/v1/auth/session")
        assert sess.status_code == 200
        assert sess.json().get("demand_heatmap_enabled") is True

        # 2. GET /api/v1/demand/heatmap is open to guests; invalid mode returns 422
        r_bad = guest.get("/api/v1/demand/heatmap?mode=invalid")
        assert r_bad.status_code == 422

        r_hm = guest.get(f"/api/v1/demand/heatmap?mode=months&as_of={AS_OF_ISO}")
        assert r_hm.status_code == 200, r_hm.text
        hm = r_hm.json()
        assert hm["enabled"] is True
        assert hm["has_sufficient_data"] is True
        fco_hm = _row_by_iata(hm, "FCO")
        assert fco_hm is not None
        assert fco_hm["cells"]["2027-08"]["heat_tier"] == "HOT"
        assert fco_hm["cells"]["2027-08"]["has_live_seats"] is False

        # 3. Zero-bonus search on HOT FCO returns demand_context + calm_alternatives
        r_zero = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-08-10",
                "specific_return_date": "2027-08-17",
                "as_of_date": AS_OF_ISO,
            },
        )
        assert r_zero.status_code == 200, r_zero.text
        d_zero = r_zero.json()
        ctx = d_zero.get("demand_context")
        assert isinstance(ctx, dict), f"Expected demand_context on hot zero-bonus search: {d_zero}"
        assert ctx["tier"] in ("HOT", "HIGH")
        assert len(ctx.get("calm_alternatives") or []) >= 1, ctx

        # 4. Syncing live FCO INBOUND_ONLY flight invalidates heatmap cache & attaches demand_heat on INBOUND_ONLY card!
        r_sync = guest.post(
            "/api/v1/elal-bonus/sync",
            json={
                "origin": "TLV",
                "destinations": ["FCO"],
                "start_date": "2027-08-01",
                "end_date": "2027-08-31",
                "force_refresh": True,
                "rbd_payload": [
                    {
                        "origin_iata": "FCO",
                        "destination_iata": "FCO",
                        "direction": "INBOUND",
                        "flight_date": "2027-08-14",
                        "flight_number": "LY386",
                        "operating_carrier": "LY",
                        "departure_time_local": "22:00",
                        "arrival_time_local": "02:10",
                        "economy_seats": "2+",
                        "source_url": "https://www.elal.com/rbddataclients/#live",
                    }
                ],
            },
        )
        assert r_sync.status_code == 200, r_sync.text

        # Cache invalidated -> FCO now reports has_live_seats=True
        r_hm2 = guest.get(f"/api/v1/demand/heatmap?mode=months&as_of={AS_OF_ISO}")
        assert _row_by_iata(r_hm2.json(), "FCO")["cells"]["2027-08"]["has_live_seats"] is True

        # INBOUND_ONLY search (departure_date is None!) MUST still attach demand_heat!
        r_in = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "INBOUND_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-08-12",
                "specific_return_date": "2027-08-16",
                "as_of_date": AS_OF_ISO,
            },
        )
        assert r_in.status_code == 200, r_in.text
        d_in = r_in.json()
        assert d_in["count"] >= 1
        first_prop = d_in["proposals"][0]
        assert first_prop["itinerary"]["departure_date"] is None
        assert first_prop["itinerary"]["return_date"] == "2027-08-14"
        assert isinstance(first_prop.get("demand_heat"), dict), first_prop
        assert first_prop["demand_heat"]["tier"] in ("HOT", "HIGH")

        # 5. Kill-switch DEMAND_HEATMAP_ENABLED=0
        with EnvGuard({"DEMAND_HEATMAP_ENABLED": "0"}):
            r_off_sess = guest.get("/api/v1/auth/session")
            assert r_off_sess.json().get("demand_heatmap_enabled") is False

            r_off_hm = guest.get(f"/api/v1/demand/heatmap?mode=months&as_of={AS_OF_ISO}")
            assert r_off_hm.status_code == 200
            assert r_off_hm.json()["enabled"] is False
            assert r_off_hm.json()["rows"] == []

            r_off_search = guest.post(
                "/api/v1/vacations/search",
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "search_direction": "INBOUND_ONLY",
                    "destination_iatas": ["FCO"],
                    "specific_departure_date": "2027-08-12",
                    "specific_return_date": "2027-08-16",
                    "as_of_date": AS_OF_ISO,
                },
            )
            assert r_off_search.status_code == 200
            assert r_off_search.json()["proposals"][0].get("demand_heat") is None


# ---------------------------------------------------------------------------
# 6. Regression: Stale direct_holiday_code in SPECIFIC_DATES / FLEXIBLE_RANGE must NOT leak or warm PESACH
# ---------------------------------------------------------------------------
def test_demand_heatmap_specific_dates_stale_holiday_code_does_not_leak_or_warm_holidays() -> None:
    browser_ua = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    )
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        repo = guest.router.repository
        # Keep live_fetch_mode=True with unrelated MAD flight
        _seed_live_bonus_days(repo, "MAD", "2027-06", 2, direction="OUTBOUND")

        # Seed HOT PESACH demand on FCO (zero demand on FCO in 2027-08)
        for i in range(1, 7):
            uid = _seed_user(repo, f"u-pesach-only-{i}", f"pesachonly{i}@example.com")
            _seed_alert(
                repo,
                uid,
                ["FCO"],
                ["FCO"],
                window_start="2027-04-21",
                window_end="2027-04-28",
                date_selection_mode="HOLIDAY_DIRECT_INTENT",
                holiday_code="PESACH",
            )
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-po-{i}",
                user_id=uid,
                dest_iata="FCO",
                destinations=["FCO"],
                travel_month="2027-04",
                holiday_code="PESACH",
            )

        # Execute SPECIFIC_DATES + FLEXIBLE_RANGE search for Aug 2027 carrying STALE direct_holiday_code="PESACH"
        r_fco = guest.post(
            "/api/v1/vacations/search",
            headers={"User-Agent": browser_ua},
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "date_window_mode": "FLEXIBLE_RANGE",
                "direct_holiday_code": "PESACH",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-08-01",
                "specific_return_date": "2027-08-31",
                "min_trip_nights": 6,
                "max_trip_nights": 8,
                "as_of_date": AS_OF_ISO,
            },
        )
        assert r_fco.status_code == 200, r_fco.text
        d_fco = r_fco.json()
        # Must NOT leak PESACH demand_context onto an August SPECIFIC_DATES search!
        ctx = d_fco.get("demand_context")
        assert ctx is None or ctx.get("holiday_code") != "PESACH", d_fco

        # Now run 4 distinct users searching LIS in SPECIFIC_DATES with stale direct_holiday_code="PESACH"
        for i in range(1, 5):
            uc, _ = env.make_user_client(f"stale.lis{i}@gmail.com")
            r_lis = uc.post(
                "/api/v1/vacations/search",
                headers={"User-Agent": browser_ua},
                json={
                    "date_selection_mode": "SPECIFIC_DATES",
                    "date_window_mode": "FLEXIBLE_RANGE",
                    "direct_holiday_code": "PESACH",
                    "destination_iatas": ["LIS"],
                    "specific_departure_date": "2027-08-01",
                    "specific_return_date": "2027-08-31",
                    "min_trip_nights": 6,
                    "max_trip_nights": 8,
                    "as_of_date": AS_OF_ISO,
                },
            )
            assert r_lis.status_code == 200, r_lis.text

        # Verify usage_events rows for LIS have holiday_code IS NULL (never polluted with PESACH)
        with repo.connection() as conn:
            lis_hols = [
                r["holiday_code"]
                for r in conn.execute(
                    "SELECT holiday_code FROM usage_events WHERE event_type='search_executed' AND destination_iata='LIS'"
                ).fetchall()
            ]
        assert len(lis_hols) == 4 and all(h is None for h in lis_hols), lis_hols

        # Verify LIS is NOT warmed under mode=holidays -> PESACH
        guest.router.demand_heatmap_service.invalidate_cache()
        hm_hol = guest.get("/api/v1/demand/heatmap?mode=holidays&as_of=2027-01-15").json()
        lis_row = _row_by_iata(hm_hol, "LIS")
        if lis_row is not None and "PESACH" in lis_row["cells"]:
            assert lis_row["cells"]["PESACH"]["heat_tier"] == "INSUFFICIENT_DATA", lis_row["cells"]["PESACH"]


# ---------------------------------------------------------------------------
# 7. Coverage: window_days cutoff, admin exclusion in saved_proposals, and cache hit + TTL expiry via clock_fn
# ---------------------------------------------------------------------------
def test_demand_heatmap_window_cutoff_admin_favorites_and_ttl_cache_expiry() -> None:
    repo = SQLiteRepository(":memory:", auto_seed=False)
    try:
        # (a) usage_events older than window_days (45 days before AS_OF when window_days=30) -> excluded
        old_date = (AS_OF - timedelta(days=45)).isoformat()
        for i in range(1, 5):
            _seed_usage_event(
                repo,
                event_type="search_executed",
                visitor_seed=f"v-old-{i}",
                dest_iata="BCN",
                destinations=["BCN"],
                travel_month=TARGET_MONTH,
                event_date=old_date,
            )

        # (b) Admin users in saved_proposals (3 admins saving VIE) -> excluded
        admin_emails = ["favadm1@example.com", "favadm2@example.com", "favadm3@example.com"]
        for i, em in enumerate(admin_emails, 1):
            auid = _seed_user(repo, f"u-favadm-{i}", em)
            _seed_favorite(repo, auid, "VIE", dep_date="2027-08-10", ret_date="2027-08-17")

        # (c) Cache hit + TTL expiry via injectable clock_fn
        fake_now = [100.0]
        with EnvGuard(
            {
                "VACATION_PLANNER_ADMIN_EMAILS": ",".join(admin_emails),
                "DEMAND_HEATMAP_WINDOW_DAYS": "30",
                "DEMAND_HEATMAP_MIN_UNIQUE_ACTORS": "3",
                "DEMAND_HEATMAP_CACHE_TTL_SEC": "60",
            }
        ):
            svc = DemandHeatmapService(repo, clock_fn=lambda: fake_now[0])
            snap1 = svc.get_public_heatmap(mode="months", as_of_date=AS_OF)

            # Verify (a) old usage_events excluded
            bcn_row = _row_by_iata(snap1, "BCN")
            if bcn_row and TARGET_MONTH in bcn_row["cells"]:
                assert bcn_row["cells"][TARGET_MONTH]["heat_tier"] == "INSUFFICIENT_DATA"

            # Verify (b) admin saved_proposals excluded
            vie_row = _row_by_iata(snap1, "VIE")
            if vie_row and TARGET_MONTH in vie_row["cells"]:
                assert vie_row["cells"][TARGET_MONTH]["heat_tier"] == "INSUFFICIENT_DATA"

            # Seed 4 non-admin alerts on PRG directly in DB while cache is still warm
            for i in range(1, 5):
                uid = _seed_user(repo, f"u-prg-ttl-{i}", f"prgttl{i}@example.com")
                _seed_alert(repo, uid, ["PRG"], ["PRG"])

            # At t=130.0 (30s < 60s TTL) -> cache HIT returns stale snapshot without PRG heat
            fake_now[0] = 130.0
            snap_cached = svc.get_public_heatmap(mode="months", as_of_date=AS_OF)
            prg_cached = _row_by_iata(snap_cached, "PRG")
            if prg_cached and TARGET_MONTH in prg_cached["cells"]:
                assert prg_cached["cells"][TARGET_MONTH]["heat_tier"] == "INSUFFICIENT_DATA"

            # At t=165.0 (65s > 60s TTL) -> cache EXPIRED recomputes and sees heated PRG!
            fake_now[0] = 165.0
            snap_fresh = svc.get_public_heatmap(mode="months", as_of_date=AS_OF)
            prg_fresh = _row_by_iata(snap_fresh, "PRG")
            assert prg_fresh is not None
            assert prg_fresh["cells"][TARGET_MONTH]["heat_tier"] != "INSUFFICIENT_DATA"
            assert prg_fresh["cells"][TARGET_MONTH]["heat_score"] > 0
    finally:
        repo.close()


def test_tier_calibration_monotonic_without_p80_cliff() -> None:
    """Verify Option B monotonic thresholds (HOT>=75, HIGH>=45, MODERATE>=20, QUIET<20) with no P80 cliff."""
    from backend.app.demand_heatmap_service import (
        _RawCellSignals,
        _score_and_classify_cells,
    )

    def _sig(n_alerts: int, n_searches: int = 0) -> _RawCellSignals:
        s = _RawCellSignals()
        for i in range(n_alerts):
            s.alerts_actors.add(f"u:a{i}")
        for j in range(n_searches):
            s.searches_actors.add(f"v:s{j}")
        return s

    # Power-law skewed demand: 1 peak cell (raw=100), 1 HIGH (raw=50), 1 MOD (raw=25),
    # 1 QUIET at raw=15 (still inside top 20% of 20 cells!), plus 16 low-demand cells (raw=3).
    raw_signals: dict[tuple[str, str], _RawCellSignals] = {
        ("BKK", "PESACH"): _sig(20),  # weighted=100 -> score=100 -> HOT
        ("NRT", "PESACH"): _sig(10),  # weighted=50  -> score=50  -> HIGH
        ("FCO", "PESACH"): _sig(5),   # weighted=25  -> score=25  -> MODERATE
        ("HKT", "PESACH"): _sig(3),   # weighted=15  -> score=15  -> QUIET (must NOT jump to HOT!)
    }
    avail: dict[tuple[str, str], int] = {
        ("BKK", "PESACH"): 20,
        ("NRT", "PESACH"): 20,
        ("FCO", "PESACH"): 20,
        ("HKT", "PESACH"): 20,
    }
    for idx in range(16):
        k = (f"D{idx:02d}", "PESACH")
        raw_signals[k] = _sig(0, n_searches=3)  # weighted=3 -> score=3 -> QUIET
        avail[k] = 20

    cells = _score_and_classify_cells(raw_signals, avail, min_unique_actors=3)
    assert cells[("BKK", "PESACH")]["heat_tier"] == "HOT"
    assert cells[("NRT", "PESACH")]["heat_tier"] == "HIGH"
    assert cells[("FCO", "PESACH")]["heat_tier"] == "MODERATE"
    assert cells[("HKT", "PESACH")]["heat_tier"] == "QUIET"
    assert cells[("HKT", "PESACH")]["heat_score"] == 15


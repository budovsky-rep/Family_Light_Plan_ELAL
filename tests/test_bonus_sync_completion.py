"""Tests for completed-only bonus sync timestamp tracking (`POST /api/v1/elal-bonus/sync/complete`)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
import tempfile

from backend.app.main import VacationPlannerTestClient
from backend.app.storage_cache.repository import SQLiteRepository
from tests.test_elal_tuesday_deal import ChromeCDPSession

REPO_ROOT = Path(__file__).resolve().parents[1]


def _insert_live_row(
    repo: SQLiteRepository,
    *,
    flight_date: str,
    fetched_at: str,
    dest: str = "FCO",
) -> None:
    expires_at = (
        datetime.now(UTC) + timedelta(days=30)
    ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    row_id = f"LY385_{dest}_{flight_date}"
    with repo.connection() as conn:
        conn.execute(
            """
            INSERT INTO elal_bonus_availability (
                id, origin_iata, destination_iata, direction, flight_number,
                flight_date, departure_time_local, arrival_time_local,
                economy_award_seats, source_url, fetched_at, expires_at
            ) VALUES (
                ?, 'TLV', ?, 'OUTBOUND', 'LY385',
                ?, '08:00', '11:30',
                4, 'https://www.elal.com/rbddataclients/#live', ?, ?
            )
            """,
            (row_id, dest, flight_date, fetched_at, expires_at),
        )


def test_partial_sync_does_not_advance_last_synced_until_complete() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "sync_complete.db"
        client = VacationPlannerTestClient(db_path=str(db_path))
        repo = client.router.repository

        yesterday = "2026-12-10T08:30:00Z"
        today_partial = "2026-12-11T08:02:00Z"
        now_ref = datetime(2026, 12, 11, 8, 5, 0, tzinfo=UTC)

        _insert_live_row(repo, flight_date="2027-04-12", fetched_at=yesterday)
        repo.record_bonus_sync_completion(
            sync_mode="all",
            sync_source="shield_tv_autosync",
            windows_total=25,
            windows_synced=25,
            records_synced=1200,
            completed_at=yesterday,
        )

        # Simulate window 1/25 uploading a newer row mid-sync
        _insert_live_row(repo, flight_date="2027-04-13", fetched_at=today_partial, dest="ATH")

        admin_status = repo.get_bonus_sync_diagnostics(now_dt=now_ref)
        public_freshness = repo.get_public_inventory_freshness(now_dt=now_ref)

        # Headline "last synced" stays at yesterday's completed sync, NOT today's partial upload
        assert admin_status["last_synced_at_utc"] == yesterday
        assert admin_status["last_partial_sync_at_utc"] == today_partial
        assert public_freshness["inventory_last_synced_at"] == yesterday

        # Tuesday deal queries must completely ignore the internal completion key
        assert repo.get_latest_elal_tuesday_deal() is None
        assert repo.get_elal_tuesday_deal(repo.BONUS_SYNC_COMPLETION_KEY) is None
        assert repo.get_health_status()["tables_count"] == 20

        # Now call the completion endpoint once all windows finish
        resp = client.post(
            "/api/v1/elal-bonus/sync/complete",
            json={
                "sync_mode": "all",
                "sync_source": "shield_tv_autosync",
                "windows_total": 25,
                "windows_synced": 25,
                "records_synced": 4200,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        comp_ts = body["completion"]["completed_at"]
        assert comp_ts != yesterday

        admin_after = repo.get_bonus_sync_diagnostics()
        public_after = repo.get_public_inventory_freshness()
        assert admin_after["last_synced_at_utc"] == comp_ts
        assert public_after["inventory_last_synced_at"] == comp_ts


def test_migration_seeds_baseline_on_existing_live_db() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "existing_live.db"
        repo1 = SQLiteRepository(db_path=str(db_path))
        repo1.init_schema()
        baseline_ts = "2026-12-09T10:15:00Z"
        _insert_live_row(repo1, flight_date="2027-05-01", fetched_at=baseline_ts)

        # Simulate server restart on an existing production DB with live rows
        repo2 = SQLiteRepository(db_path=str(db_path))
        repo2.init_schema()
        comp = repo2.get_last_completed_bonus_sync()
        assert comp is not None
        assert comp["completed_at"] == baseline_ts
        assert comp["sync_source"] == "migration_baseline"

        # New partial upload does not move last_synced_at away from the seeded baseline
        _insert_live_row(repo2, flight_date="2027-05-02", fetched_at="2026-12-11T08:01:00Z", dest="LHR")
        assert repo2.get_bonus_sync_diagnostics()["last_synced_at_utc"] == baseline_ts
        assert repo2.get_public_inventory_freshness()["inventory_last_synced_at"] == baseline_ts


def test_sync_client_scripts_compile_cleanly_in_v8() -> None:
    files = [
        REPO_ROOT / "ios_safari_userscript/elal_bonus_sync.user.js",
        REPO_ROOT / "chrome_extension/content.js",
        REPO_ROOT / "chrome_extension/background.js",
    ]
    with ChromeCDPSession(width=1024, height=700) as cdp:
        for fpath in files:
            src = fpath.read_text(encoding="utf-8")
            res = cdp.call(
                "Runtime.compileScript",
                {"expression": src, "sourceURL": f"script://{fpath.name}", "persistScript": False},
            )
            assert "exceptionDetails" not in res, f"V8 compile error in {fpath}: {res}"
            assert "/api/v1/elal-bonus/sync/complete" in src or "SYNC_ELAL_COMPLETE" in src

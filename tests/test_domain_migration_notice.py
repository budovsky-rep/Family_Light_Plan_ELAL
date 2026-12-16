"""Unit tests for scripts/send_domain_migration_notice.py."""

from __future__ import annotations

import json
import sqlite3
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from scripts.send_domain_migration_notice import (
    email_sha256,
    load_recipients,
    load_sent_hashes,
    parse_env_file,
    run_migration_notice,
)


def _create_test_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE users (
            id TEXT PRIMARY KEY,
            google_sub TEXT NOT NULL UNIQUE,
            email TEXT NOT NULL UNIQUE,
            email_verified INTEGER NOT NULL DEFAULT 1,
            display_name TEXT NOT NULL DEFAULT '',
            notification_email TEXT NOT NULL,
            notifications_enabled INTEGER NOT NULL DEFAULT 0,
            notification_preferences_json TEXT NOT NULL DEFAULT '{"preferred_locale":"he"}',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    rows = [
        ("u1", "sub1", "yoni@gmail.com", 1, "Yoni Budovsky", "yoni@gmail.com", 1, '{"preferred_locale":"he"}', "2026-12-01 10:00:00"),
        ("u2", "sub2", "dana@gmail.com", 1, "Dana Cohen", "dana@gmail.com", 0, '{"preferred_locale":"en"}', "2026-12-02 10:00:00"),
        ("u3", "sub3", "unverified@gmail.com", 0, "No Verify", "unverified@gmail.com", 1, '{"preferred_locale":"he"}', "2026-12-03 10:00:00"),
        ("u4", "sub4", "avi@gmail.com", 1, "Avi <script>", "avi@gmail.com", 1, '{"preferred_locale":"he"}', "2026-12-04 10:00:00"),
    ]
    conn.executemany(
        "INSERT INTO users (id, google_sub, email, email_verified, display_name, notification_email, notifications_enabled, notification_preferences_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()


def _create_env_file(env_path: Path) -> None:
    env_path.write_text(
        "\n".join(
            [
                "# comment line",
                "SMTP_HOST=smtp.resend.com",
                "SMTP_PORT=465",
                "SMTP_USE_TLS=1",
                "SMTP_USERNAME=resend",
                "SMTP_PASSWORD=re_test_key",
                "SMTP_FROM_EMAIL=info@bonusflights.co.il",
                "SMTP_FROM_NAME=BonusFlights",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def test_parse_env_file_and_recipient_scopes(tmp_path: Path) -> None:
    db = tmp_path / "app.db"
    env = tmp_path / "auth.env"
    _create_test_db(db)
    _create_env_file(env)

    parsed = parse_env_file(env)
    assert parsed["SMTP_HOST"] == "smtp.resend.com"
    assert parsed["SMTP_FROM_EMAIL"] == "info@bonusflights.co.il"

    all_rec = load_recipients(db, scope="all")
    assert [r.email for r in all_rec] == ["yoni@gmail.com", "dana@gmail.com", "avi@gmail.com"]
    assert all_rec[1].locale == "en"

    opt_rec = load_recipients(db, scope="opted-in")
    assert [r.email for r in opt_rec] == ["yoni@gmail.com", "avi@gmail.com"]


def test_dry_run_only_email_and_idempotent_send(tmp_path: Path, monkeypatch: Any) -> None:
    for k in ("SMTP_HOST", "SMTP_PORT", "SMTP_USE_TLS", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM_EMAIL", "SMTP_FROM_NAME"):
        monkeypatch.delenv(k, raising=False)

    db = tmp_path / "app.db"
    env = tmp_path / "auth.env"
    state = tmp_path / "sent.jsonl"
    preview = tmp_path / "preview.html"
    _create_test_db(db)
    _create_env_file(env)

    dispatched: list[EmailMessage] = []

    def fake_transport(msg: EmailMessage, cfg: dict[str, Any]) -> None:
        assert cfg["host"] == "smtp.resend.com"
        assert cfg["port"] == 465
        dispatched.append(msg)

    # 1. Dry run sends nothing and writes HTML preview
    dry = run_migration_notice(
        db_path=db,
        env_file=env,
        state_file=state,
        do_send=False,
        preview_html=preview,
        transport=fake_transport,
    )
    assert dry["mode"] == "dry-run"
    assert dry["total_eligible"] == 3
    assert dry["batch_size"] == 3
    assert dry["locale_counts"] == {"he": 2, "en": 1}
    assert dispatched == []
    assert preview.exists() and "bonusflights.co.il" in preview.read_text(encoding="utf-8")

    # 2. --only-email test sends 1 email and does NOT write production ledger
    test_res = run_migration_notice(
        db_path=db,
        env_file=env,
        state_file=state,
        only_email="yoni@gmail.com",
        do_send=True,
        delay_seconds=0,
        transport=fake_transport,
    )
    assert test_res["sent_count"] == 1
    assert len(dispatched) == 1
    assert dispatched[0]["To"] == "yoni@gmail.com"
    assert "info@bonusflights.co.il" in dispatched[0]["From"]
    assert dispatched[0]["Reply-To"] == "support@bonusflights.co.il"
    assert not state.exists()

    # 3. Full --send with max_batch=2 sends 2 users, records hashes, escapes HTML
    dispatched.clear()
    res1 = run_migration_notice(
        db_path=db,
        env_file=env,
        state_file=state,
        do_send=True,
        delay_seconds=0,
        max_batch=2,
        transport=fake_transport,
    )
    assert res1["sent_count"] == 2
    assert res1["pending_total"] == 3
    assert [m["To"] for m in dispatched] == ["yoni@gmail.com", "dana@gmail.com"]
    en_html = dispatched[1].get_body(preferencelist=("html",)).get_content()
    assert "We moved!" in dispatched[1]["Subject"]
    assert "info@bonusflights.co.il" in en_html
    assert "support@bonusflights.co.il" in en_html
    assert len(load_sent_hashes(state)) == 2
    assert email_sha256("yoni@gmail.com") in load_sent_hashes(state)

    # 4. Re-running --send sends ONLY the remaining 3rd user (idempotent!)
    dispatched.clear()
    res2 = run_migration_notice(
        db_path=db,
        env_file=env,
        state_file=state,
        do_send=True,
        delay_seconds=0,
        max_batch=90,
        transport=fake_transport,
    )
    assert res2["already_sent_skipped"] == 2
    assert res2["sent_count"] == 1
    assert [m["To"] for m in dispatched] == ["avi@gmail.com"]
    avi_html = dispatched[0].get_body(preferencelist=("html",)).get_content()
    assert "<script>" not in avi_html
    assert "info@bonusflights.co.il" in avi_html
    assert "support@bonusflights.co.il" in avi_html

    # Ledger stores hashes only, never raw email strings
    raw_ledger = state.read_text(encoding="utf-8")
    assert "gmail.com" not in raw_ledger
    assert len(json.loads(raw_ledger.splitlines()[0])["email_sha256"]) == 64

    # 5. Third run sends 0
    dispatched.clear()
    res3 = run_migration_notice(
        db_path=db,
        env_file=env,
        state_file=state,
        do_send=True,
        delay_seconds=0,
        transport=fake_transport,
    )
    assert res3["sent_count"] == 0
    assert res3["pending_total"] == 0
    assert dispatched == []

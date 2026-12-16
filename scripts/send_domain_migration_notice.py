#!/usr/bin/env python3
"""One-time, idempotent CLI to notify registered BonusFlights users about the
domain & email migration (`breezyflights.com` -> `bonusflights.co.il`).

Safety guarantees:
- Defaults to `--dry-run` (prints recipient counts only; never sends unless `--send` is passed).
- Supports `--only-email <addr>` so the owner can preview the live email in their own inbox first.
- Sends 1-to-1 individual emails (never CC/BCC) over the configured SMTP server (`auth.env` / Resend).
- Tracks sent recipients by SHA-256 hash in a JSONL ledger so re-runs never double-send.
- Respects Resend Free-tier rate limits (`--delay-seconds 1.0`, `--max-batch 90`).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import smtplib
import sqlite3
import ssl
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.headerregistry import Address
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Callable, Optional

DEFAULT_DB_PATH = "/opt/family_vacation_planner/data/vacation_planner.db"
DEFAULT_ENV_FILE = "/etc/family_vacation_planner/auth.env"
DEFAULT_STATE_FILE = "/opt/family_vacation_planner/data/domain_migration_notice_sent.jsonl"
DEFAULT_NEW_URL = "https://bonusflights.co.il"
DEFAULT_OLD_DOMAIN = "breezyflights.com"
DEFAULT_INFO_EMAIL = "info@bonusflights.co.il"
DEFAULT_SUPPORT_EMAIL = "support@bonusflights.co.il"
DEFAULT_BRAND_NAME = "BonusFlights"


@dataclass(frozen=True)
class Recipient:
    email: str
    display_name: str
    locale: str
    notifications_enabled: bool


def normalize_email(raw: str) -> str:
    return str(raw or "").strip().lower()


def email_sha256(email: str) -> str:
    return hashlib.sha256(normalize_email(email).encode("utf-8")).hexdigest()


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE dotenv file without executing shell commands."""
    parsed: dict[str, str] = {}
    if not path.exists():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            parsed[key] = val
    return parsed


def load_smtp_config(env_file: Optional[Path], from_email_override: str = "") -> dict[str, Any]:
    file_env = parse_env_file(env_file) if env_file else {}

    def _get(name: str, default: str = "") -> str:
        val = os.environ.get(name)
        if val is not None and str(val).strip():
            return str(val).strip()
        return str(file_env.get(name, default)).strip()

    raw_port = _get("SMTP_PORT", "465")
    try:
        port = int(raw_port)
    except ValueError:
        port = 465

    use_tls_raw = _get("SMTP_USE_TLS", "1").lower()
    use_tls = use_tls_raw not in ("0", "false", "no", "off")
    from_email = normalize_email(from_email_override) or normalize_email(
        _get("SMTP_FROM_EMAIL", DEFAULT_INFO_EMAIL)
    ) or DEFAULT_INFO_EMAIL
    from_name = _get("SMTP_FROM_NAME", DEFAULT_BRAND_NAME) or DEFAULT_BRAND_NAME

    return {
        "host": _get("SMTP_HOST", ""),
        "port": port,
        "use_tls": use_tls,
        "username": _get("SMTP_USERNAME", ""),
        "password": _get("SMTP_PASSWORD", ""),
        "from_email": from_email,
        "from_name": from_name,
    }


def load_recipients(db_path: Path, scope: str = "all") -> list[Recipient]:
    """Read verified user emails from the SQLite `users` table."""
    if not db_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {db_path}")

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        where_clauses = ["email_verified = 1", "TRIM(email) != ''"]
        if scope == "opted-in":
            where_clauses.append("notifications_enabled = 1")
        sql = (
            "SELECT email, display_name, notifications_enabled, notification_preferences_json "
            "FROM users "
            f"WHERE {' AND '.join(where_clauses)} "
            "ORDER BY created_at ASC, email ASC"
        )
        rows = conn.execute(sql).fetchall()
    finally:
        conn.close()

    seen: set[str] = set()
    recipients: list[Recipient] = []
    for row in rows:
        addr = normalize_email(row["email"])
        if not addr or "@" not in addr or addr in seen:
            continue
        seen.add(addr)
        locale = "he"
        raw_prefs = row["notification_preferences_json"]
        if raw_prefs:
            try:
                prefs = json.loads(raw_prefs)
                pref_loc = str(prefs.get("preferred_locale") or "").strip().lower()
                if pref_loc in ("he", "en"):
                    locale = pref_loc
            except Exception:
                pass
        recipients.append(
            Recipient(
                email=addr,
                display_name=str(row["display_name"] or "").strip(),
                locale=locale,
                notifications_enabled=bool(row["notifications_enabled"]),
            )
        )
    return recipients


def load_sent_hashes(state_file: Path) -> set[str]:
    sent: set[str] = set()
    if not state_file.exists():
        return sent
    for line in state_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            digest = str(obj.get("email_sha256") or "").strip().lower()
            if digest:
                sent.add(digest)
        except Exception:
            continue
    return sent


def record_sent_hash(state_file: Path, email: str, locale: str) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "email_sha256": email_sha256(email),
        "locale": locale,
        "sent_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    with state_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _first_name(display_name: str) -> str:
    clean = " ".join(str(display_name or "").strip().split())
    if not clean:
        return ""
    return clean.split(" ", 1)[0][:40]


def build_migration_email(
    recipient: Recipient,
    *,
    from_email: str,
    from_name: str = DEFAULT_BRAND_NAME,
    reply_to: str = DEFAULT_SUPPORT_EMAIL,
    info_email: str = DEFAULT_INFO_EMAIL,
    support_email: str = DEFAULT_SUPPORT_EMAIL,
    new_url: str = DEFAULT_NEW_URL,
    old_domain: str = DEFAULT_OLD_DOMAIN,
    locale_override: str = "auto",
) -> EmailMessage:
    loc = recipient.locale if locale_override == "auto" else locale_override
    is_he = loc != "en"
    fname = _first_name(recipient.display_name)
    esc = html.escape
    new_host = new_url.replace("https://", "").replace("http://", "").rstrip("/")

    if is_he:
        subject = f"התחדשנו! {old_domain} עבר ל-{DEFAULT_BRAND_NAME} ({new_host})"
        greeting = f"היי {fname}," if fname else "שלום,"
        plain_body = "\n".join(
            [
                greeting,
                "",
                f"רצינו לעדכן שהאתר {old_domain} התחדש בשם ובכתובת חדשים: {DEFAULT_BRAND_NAME}",
                f"הכתובת החדשה שלנו היא: {new_url}",
                "",
                "מה חשוב לדעת:",
                "• כל הנתונים שלכם נשמרו — הפרופיל, המועדפים וההתראות על מושבי הבונוס מחכים לכם כרגיל.",
                "• בכניסה הראשונה לכתובת החדשה תידרש רק לחיצה אחת על 'התחבר עם Google'.",
                f"• מומלץ לשמור את {new_url} בסימניות (או להוסיף מחדש למסך הבית בטלפון).",
                "",
                "כתובות המייל החדשות שלנו:",
                f"• התראות ועדכונים: {info_email}",
                f"• תמיכה, שאלות ופידבק: {support_email}",
                "",
                "חופשות מעולות,",
                f"צוות {DEFAULT_BRAND_NAME}",
                "",
                "---",
                "זו הודעת שירות חד-פעמית בעקבות החלפת כתובת האתר ואינה מבקשת סיסמה או פרטי אשראי.",
                f"אפליקציית {DEFAULT_BRAND_NAME} היא מתכנן חופשות עצמאי ואינה שייכת או קשורה לאל על.",
            ]
        )
        html_body = f"""<!DOCTYPE html>
<html dir="rtl" lang="he">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(subject)}</title>
</head>
<body style="margin:0;padding:0;background-color:#F2F7FC;font-family:Arial,Helvetica,sans-serif;color:#0F253D;direction:rtl;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#F2F7FC;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:580px;background-color:#FFFFFF;border-radius:16px;overflow:hidden;border:1px solid #D5E3F0;">
          <tr>
            <td style="background:linear-gradient(135deg,#092747 0%,#0E4270 60%,#196D9E 100%);padding:22px 26px;text-align:right;border-bottom:2px solid #FFD166;">
              <div dir="ltr" style="display:inline-block;font-size:22px;font-weight:800;letter-spacing:-0.02em;color:#FFFBF2;">
                <span style="font-size:25px;font-weight:900;">B</span>onus<span style="color:#FFD166;"><span style="font-size:25px;font-weight:900;">F</span>lights</span>
              </div>
              <div style="font-size:13px;color:#D8ECFA;margin-top:6px;">
                מינימום ימי חופש · מקסימום כרטיסי בונוס
              </div>
            </td>
          </tr>
          <tr>
            <td style="padding:26px 26px 20px 26px;text-align:right;line-height:1.65;font-size:15px;">
              <p style="margin:0 0 14px 0;">{esc(greeting)}</p>
              <p style="margin:0 0 16px 0;">
                רצינו לעדכן שהאתר <span dir="ltr" style="font-family:monospace;color:#354E68;">{esc(old_domain)}</span> התחדש בשם ובכתובת חדשים:
                <strong>{esc(DEFAULT_BRAND_NAME)}</strong> בכתובת
                <a href="{esc(new_url)}" dir="ltr" style="color:#0B6EB5;font-weight:700;text-decoration:none;">{esc(new_host)}</a>.
              </p>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#FEF5DF;border:1px solid #EFC675;border-radius:12px;margin:0 0 18px 0;">
                <tr>
                  <td style="padding:14px 16px;text-align:right;font-size:14px;color:#0F253D;">
                    <div style="font-weight:700;color:#8A5408;margin-bottom:8px;">מה חשוב לדעת?</div>
                    <div style="margin-bottom:6px;">✓ <strong>כל הנתונים שלכם נשמרו:</strong> הפרופיל, המועדפים וההתראות על מושבי הבונוס מחכים לכם כרגיל.</div>
                    <div style="margin-bottom:6px;">✓ <strong>התחברות מחדש קצרה:</strong> בכניסה הראשונה לכתובת החדשה יש ללחוץ פעם אחת על ״כניסה״ עם Google.</div>
                    <div>✓ <strong>טיפ לדרך:</strong> מומלץ לשמור את הכתובת החדשה בסימניות או להוסיף אותה מחדש למסך הבית בטלפון.</div>
                  </td>
                </tr>
              </table>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#F2F7FC;border:1px solid #D5E3F0;border-radius:12px;margin:0 0 22px 0;">
                <tr>
                  <td style="padding:14px 16px;text-align:right;font-size:14px;color:#0F253D;">
                    <div style="font-weight:700;color:#092747;margin-bottom:8px;">כתובות המייל החדשות שלנו</div>
                    <div style="margin-bottom:5px;">• התראות ועדכונים מהאתר: <a href="mailto:{esc(info_email)}" dir="ltr" style="color:#0B6EB5;text-decoration:none;font-weight:600;">{esc(info_email)}</a></div>
                    <div>• תמיכה, שאלות ופידבק: <a href="mailto:{esc(support_email)}" dir="ltr" style="color:#0B6EB5;text-decoration:none;font-weight:600;">{esc(support_email)}</a></div>
                  </td>
                </tr>
              </table>

              <div style="text-align:center;margin:22px 0 8px 0;">
                <a href="{esc(new_url)}" style="display:inline-block;background-color:#0B6EB5;color:#FFFFFF;font-weight:700;font-size:15px;text-decoration:none;padding:12px 26px;border-radius:10px;">
                  מעבר אל {esc(DEFAULT_BRAND_NAME)} ←
                </a>
              </div>
            </td>
          </tr>
          <tr>
            <td style="background-color:#EDF3F8;padding:16px 24px;text-align:right;font-size:12px;color:#4D667F;line-height:1.6;border-top:1px solid #D5E3F0;">
              <div>זו הודעת שירות חד-פעמית בעקבות החלפת הדומיין והמייל, ואינה מבקשת סיסמאות או פרטי תשלום.</div>
              <div style="margin-top:4px;">אפליקציית {esc(DEFAULT_BRAND_NAME)} היא מתכנן חופשות עצמאי שאינה שייכת או קשורה לאל על.</div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""
    else:
        subject = f"We moved! {old_domain} is now {DEFAULT_BRAND_NAME} ({new_host})"
        greeting = f"Hi {fname}," if fname else "Hello,"
        plain_body = "\n".join(
            [
                greeting,
                "",
                f"Quick update: {old_domain} has moved to a new name and domain: {DEFAULT_BRAND_NAME}.",
                f"Our new address is: {new_url}",
                "",
                "What you should know:",
                "- All of your data is intact: your profile, favorites, and bonus-seat alerts are still waiting for you.",
                "- On your first visit to the new domain, just click 'Sign in with Google' once.",
                f"- We recommend bookmarking {new_url} (or re-adding it to your phone's home screen).",
                "",
                "Our new email addresses:",
                f"- Alerts & updates: {info_email}",
                f"- Support & feedback: {support_email}",
                "",
                "Happy travels,",
                f"The {DEFAULT_BRAND_NAME} Team",
                "",
                "---",
                "This is a one-time service notice about our domain and email update. We never ask for passwords or payment details.",
                f"{DEFAULT_BRAND_NAME} is an independent vacation planner not affiliated with EL AL.",
            ]
        )
        html_body = f"""<!DOCTYPE html>
<html dir="ltr" lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(subject)}</title>
</head>
<body style="margin:0;padding:0;background-color:#F2F7FC;font-family:Arial,Helvetica,sans-serif;color:#0F253D;direction:ltr;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#F2F7FC;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:580px;background-color:#FFFFFF;border-radius:16px;overflow:hidden;border:1px solid #D5E3F0;">
          <tr>
            <td style="background:linear-gradient(135deg,#092747 0%,#0E4270 60%,#196D9E 100%);padding:22px 26px;text-align:left;border-bottom:2px solid #FFD166;">
              <div style="display:inline-block;font-size:22px;font-weight:800;letter-spacing:-0.02em;color:#FFFBF2;">
                <span style="font-size:25px;font-weight:900;">B</span>onus<span style="color:#FFD166;"><span style="font-size:25px;font-weight:900;">F</span>lights</span>
              </div>
              <div style="font-size:13px;color:#D8ECFA;margin-top:6px;">
                Minimum PTO days · Maximum bonus seats
              </div>
            </td>
          </tr>
          <tr>
            <td style="padding:26px 26px 20px 26px;text-align:left;line-height:1.65;font-size:15px;">
              <p style="margin:0 0 14px 0;">{esc(greeting)}</p>
              <p style="margin:0 0 16px 0;">
                Quick update: <span style="font-family:monospace;color:#354E68;">{esc(old_domain)}</span> has a new name and address —
                <strong>{esc(DEFAULT_BRAND_NAME)}</strong> at
                <a href="{esc(new_url)}" style="color:#0B6EB5;font-weight:700;text-decoration:none;">{esc(new_host)}</a>.
              </p>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#FEF5DF;border:1px solid #EFC675;border-radius:12px;margin:0 0 18px 0;">
                <tr>
                  <td style="padding:14px 16px;text-align:left;font-size:14px;color:#0F253D;">
                    <div style="font-weight:700;color:#8A5408;margin-bottom:8px;">What to know</div>
                    <div style="margin-bottom:6px;">✓ <strong>All your data is preserved:</strong> your profile, favorites, and bonus-seat alerts remain intact.</div>
                    <div style="margin-bottom:6px;">✓ <strong>One quick sign-in:</strong> click Sign in with Google once on the new domain.</div>
                    <div>✓ <strong>Tip:</strong> bookmark the new URL or re-add it to your phone's home screen.</div>
                  </td>
                </tr>
              </table>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#F2F7FC;border:1px solid #D5E3F0;border-radius:12px;margin:0 0 22px 0;">
                <tr>
                  <td style="padding:14px 16px;text-align:left;font-size:14px;color:#0F253D;">
                    <div style="font-weight:700;color:#092747;margin-bottom:8px;">Our new email addresses</div>
                    <div style="margin-bottom:5px;">• Alerts &amp; updates: <a href="mailto:{esc(info_email)}" style="color:#0B6EB5;text-decoration:none;font-weight:600;">{esc(info_email)}</a></div>
                    <div>• Support &amp; feedback: <a href="mailto:{esc(support_email)}" style="color:#0B6EB5;text-decoration:none;font-weight:600;">{esc(support_email)}</a></div>
                  </td>
                </tr>
              </table>

              <div style="text-align:center;margin:22px 0 8px 0;">
                <a href="{esc(new_url)}" style="display:inline-block;background-color:#0B6EB5;color:#FFFFFF;font-weight:700;font-size:15px;text-decoration:none;padding:12px 26px;border-radius:10px;">
                  Open {esc(DEFAULT_BRAND_NAME)} →
                </a>
              </div>
            </td>
          </tr>
          <tr>
            <td style="background-color:#EDF3F8;padding:16px 24px;text-align:left;font-size:12px;color:#4D667F;line-height:1.6;border-top:1px solid #D5E3F0;">
              <div>This is a one-time service notice about our domain and email update. We never ask for passwords or payment cards.</div>
              <div style="margin-top:4px;">{esc(DEFAULT_BRAND_NAME)} is an independent vacation planner not affiliated with EL AL.</div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    msg = EmailMessage()
    from_local, from_domain = from_email.split("@", 1)
    msg["From"] = str(Address(display_name=from_name, username=from_local, domain=from_domain))
    msg["To"] = recipient.email
    if reply_to and "@" in reply_to:
        msg["Reply-To"] = reply_to
    msg["Subject"] = subject
    msg["X-BonusFlights-Notice"] = "domain-migration-2026-12"
    msg.set_content(plain_body, subtype="plain", charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")
    return msg


def send_via_smtp(msg: EmailMessage, cfg: dict[str, Any], timeout: float = 15.0) -> None:
    if not (cfg["host"] and cfg["username"] and cfg["password"] and cfg["from_email"]):
        raise RuntimeError(
            "Incomplete SMTP configuration (need SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD, SMTP_FROM_EMAIL)."
        )
    ctx = ssl.create_default_context()
    port = int(cfg["port"])
    if port == 465:
        with smtplib.SMTP_SSL(cfg["host"], port, timeout=timeout, context=ctx) as server:
            server.login(cfg["username"], cfg["password"])
            server.send_message(msg)
    else:
        with smtplib.SMTP(cfg["host"], port, timeout=timeout) as server:
            server.ehlo()
            if cfg["use_tls"]:
                server.starttls(context=ctx)
                server.ehlo()
            server.login(cfg["username"], cfg["password"])
            server.send_message(msg)


def run_migration_notice(
    *,
    db_path: Path,
    env_file: Optional[Path],
    state_file: Path,
    scope: str = "all",
    only_email: str = "",
    locale_override: str = "auto",
    from_email_override: str = "",
    reply_to: str = DEFAULT_SUPPORT_EMAIL,
    info_email: str = DEFAULT_INFO_EMAIL,
    support_email: str = DEFAULT_SUPPORT_EMAIL,
    new_url: str = DEFAULT_NEW_URL,
    old_domain: str = DEFAULT_OLD_DOMAIN,
    do_send: bool = False,
    delay_seconds: float = 1.0,
    max_batch: int = 90,
    preview_html: Optional[Path] = None,
    transport: Optional[Callable[[EmailMessage, dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    cfg = load_smtp_config(env_file, from_email_override=from_email_override)
    sender_fn = transport or send_via_smtp

    if only_email:
        target_addr = normalize_email(only_email)
        matched_user: Optional[Recipient] = None
        if db_path.exists():
            for u in load_recipients(db_path, scope="all"):
                if u.email == target_addr:
                    matched_user = u
                    break
        recipients = [
            matched_user
            or Recipient(
                email=target_addr,
                display_name="",
                locale="he" if locale_override == "auto" else locale_override,
                notifications_enabled=True,
            )
        ]
        already_sent: set[str] = set()
    else:
        recipients = load_recipients(db_path, scope=scope)
        already_sent = load_sent_hashes(state_file)

    pending = [r for r in recipients if email_sha256(r.email) not in already_sent]
    batch = pending[: max(0, int(max_batch))]

    if preview_html and batch:
        sample_msg = build_migration_email(
            batch[0],
            from_email=cfg["from_email"],
            from_name=cfg["from_name"],
            reply_to=reply_to,
            info_email=info_email,
            support_email=support_email,
            new_url=new_url,
            old_domain=old_domain,
            locale_override=locale_override,
        )
        html_part = sample_msg.get_body(preferencelist=("html",))
        if html_part:
            preview_html.write_text(html_part.get_content(), encoding="utf-8")

    summary: dict[str, Any] = {
        "mode": "send" if do_send else "dry-run",
        "only_email_mode": bool(only_email),
        "scope": scope,
        "from_email": cfg["from_email"],
        "reply_to": reply_to,
        "smtp_host": cfg["host"],
        "smtp_port": cfg["port"],
        "total_eligible": len(recipients),
        "already_sent_skipped": len(recipients) - len(pending),
        "pending_total": len(pending),
        "batch_size": len(batch),
        "locale_counts": {
            "he": sum(1 for r in batch if (r.locale if locale_override == "auto" else locale_override) != "en"),
            "en": sum(1 for r in batch if (r.locale if locale_override == "auto" else locale_override) == "en"),
        },
        "sent_count": 0,
        "failed_count": 0,
        "failures": [],
    }

    if not do_send:
        return summary

    for idx, rec in enumerate(batch):
        msg = build_migration_email(
            rec,
            from_email=cfg["from_email"],
            from_name=cfg["from_name"],
            reply_to=reply_to,
            info_email=info_email,
            support_email=support_email,
            new_url=new_url,
            old_domain=old_domain,
            locale_override=locale_override,
        )
        try:
            sender_fn(msg, cfg)
            summary["sent_count"] += 1
            if not only_email:
                effective_loc = rec.locale if locale_override == "auto" else locale_override
                record_sent_hash(state_file, rec.email, effective_loc)
        except Exception as exc:
            summary["failed_count"] += 1
            summary["failures"].append({"email_sha256": email_sha256(rec.email)[:12], "error": str(exc)})
        if idx + 1 < len(batch) and delay_seconds > 0:
            time.sleep(delay_seconds)

    return summary


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Send one-time BonusFlights domain & email migration notice to registered users."
    )
    parser.add_argument("--db-path", default=DEFAULT_DB_PATH, help="Path to SQLite database.")
    parser.add_argument("--env-file", default=DEFAULT_ENV_FILE, help="Path to auth.env with SMTP_* credentials.")
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE, help="Path to SHA-256 sent ledger JSONL.")
    parser.add_argument("--scope", choices=("all", "opted-in"), default="all", help="Recipient cohort.")
    parser.add_argument("--only-email", default="", help="Send a test email ONLY to this single address.")
    parser.add_argument("--locale", choices=("auto", "he", "en"), default="auto", help="Override email language.")
    parser.add_argument("--from-email", default="", help="Override From email (defaults to SMTP_FROM_EMAIL).")
    parser.add_argument("--reply-to", default=DEFAULT_SUPPORT_EMAIL, help="Reply-To email address.")
    parser.add_argument("--info-email", default=DEFAULT_INFO_EMAIL, help="Alerts/updates address shown in body.")
    parser.add_argument("--support-email", default=DEFAULT_SUPPORT_EMAIL, help="Support address shown in body.")
    parser.add_argument("--delay-seconds", type=float, default=1.0, help="Pause between individual sends.")
    parser.add_argument("--max-batch", type=int, default=90, help="Max emails per run (Resend free cap is 100/day).")
    parser.add_argument("--preview-html", default="", help="Optional path to save sample rendered HTML.")
    parser.add_argument("--send", action="store_true", help="Actually transmit emails via SMTP (otherwise dry-run).")
    args = parser.parse_args(argv)

    summary = run_migration_notice(
        db_path=Path(args.db_path),
        env_file=Path(args.env_file) if args.env_file else None,
        state_file=Path(args.state_file),
        scope=args.scope,
        only_email=args.only_email,
        locale_override=args.locale,
        from_email_override=args.from_email,
        reply_to=args.reply_to,
        info_email=args.info_email,
        support_email=args.support_email,
        do_send=bool(args.send),
        delay_seconds=args.delay_seconds,
        max_batch=args.max_batch,
        preview_html=Path(args.preview_html) if args.preview_html else None,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["failed_count"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

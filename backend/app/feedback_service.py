"""Feedback & Bug Report Service (SMTP Dispatch + Screenshot Validation + Anti-Abuse).

Routes visitor and signed-in user feedback/bug reports directly to a server-locked
destination address (`FEEDBACK_RECIPIENT_EMAIL`, defaulting to
`breezyflights.planner@gmail.com`) using the shared pure-stdlib
`ShareEmailService.send_raw_email` transport.

Security & Privacy guarantees:
- Recipient address is strictly server-controlled (zero open-relay risk).
- Guests may submit without signing in; reply email is optional (auto-filled when signed in).
- Optional single screenshot validated by real PNG/JPEG/WebP magic bytes and capped at 1.5 MiB.
- Layered in-memory rolling-hour rate limits (per-IP, per-user, global) with zero raw IP
  persistence in SQLite, plus honeypot field & same-origin checks.
- Honest delivery semantics: SMTP failures preserve user copy via Gmail Compose / mailto
  fallback links and record `FAILED_SMTP` / `NOT_CONFIGURED` in `feedback_submissions`.
"""

from __future__ import annotations

import base64
import binascii
from collections import deque
from dataclasses import dataclass, field
from email.utils import formataddr
import html
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
import uuid
from typing import Any, Optional

from backend.app.analytics_service import AnalyticsService
from backend.app.share_email_service import (
    ShareEmailError,
    ShareEmailService,
    _CONTROL_RE,
    _EMAIL_RE,
    _LOOPBACK_HOSTS,
    _clean_single_line,
    _parse_host_only,
)
from backend.app.storage_cache.repository import SQLiteRepository


DEFAULT_FEEDBACK_RECIPIENT = "breezyflights.planner@gmail.com"
_VALID_CATEGORIES = frozenset({"bug", "idea", "general"})
_REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_DATA_URL_RE = re.compile(
    r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_ALLOWED_CONTEXT_KEYS = (
    "locale",
    "viewport",
    "page_path",
    "active_tab",
    "date_mode",
    "airline_mode",
    "destinations",
    "holiday_code",
    "target_year",
    "cabin_filter",
    "pax_count",
    "results_count",
    "app_ua_family",
)


class FeedbackError(Exception):
    """Structured HTTP-mapped error raised by `FeedbackService`."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        error_code: str = "feedback_error",
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = str(detail)
        self.error_code = str(error_code)
        self.extra = dict(extra or {})


def _clean_feedback_message(val: Any, max_len: int = 2500) -> str:
    raw = str(val or "").replace("\r\n", "\n").replace("\r", "\n")
    raw = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw).strip()
    return raw[:max_len]


def _generate_ref_code() -> str:
    suffix = "".join(secrets.choice(_REF_ALPHABET) for _ in range(4))
    return f"BF-{suffix}"


def _sanitize_filename(raw_name: Any, forced_ext: str) -> str:
    base = _clean_single_line(raw_name, 80)
    base = os.path.basename(base)
    stem, _ = os.path.splitext(base)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")
    if not stem:
        stem = "screenshot"
    return f"{stem[:48]}{forced_ext}"


@dataclass
class FeedbackService:
    """Validates, persists, rate-limits, and emails feedback/bug submissions."""

    repository: SQLiteRepository
    share_email_service: ShareEmailService
    min_message_len: int = 5
    max_message_len: int = 2500
    max_screenshot_bytes: int = 1_500_000  # 1.5 MiB decoded
    max_per_ip_per_hour: int = 5
    max_per_auth_ip_per_hour: int = 15
    max_per_user_per_hour: int = 10
    max_global_per_hour: int = 60
    rate_window_seconds: int = 3600
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _ip_buckets: dict[str, deque[float]] = field(default_factory=dict, init=False, repr=False)
    _user_buckets: dict[str, deque[float]] = field(default_factory=dict, init=False, repr=False)
    _global_bucket: deque[float] = field(default_factory=deque, init=False, repr=False)

    @staticmethod
    def get_recipient_email() -> str:
        """Return server-locked feedback destination email (never client-supplied)."""
        env_addr = str(os.environ.get("FEEDBACK_RECIPIENT_EMAIL", "")).strip().lower()
        if env_addr and len(env_addr) <= 254 and _EMAIL_RE.match(env_addr) and not _CONTROL_RE.search(env_addr):
            return env_addr
        return DEFAULT_FEEDBACK_RECIPIENT

    @staticmethod
    def _verify_origin(request_headers: Optional[dict[str, str]]) -> None:
        """Reject cross-origin browser POSTs when Origin/Referer disagrees with Host."""
        if not request_headers:
            return
        lowered = {str(k).lower(): str(v).strip() for k, v in request_headers.items()}
        origin = lowered.get("origin", "")
        referer = lowered.get("referer", "")
        source_url = origin or referer
        if not source_url or source_url.lower() == "null":
            return
        parsed_src = urllib.parse.urlsplit(source_url)
        src_host = _parse_host_only(parsed_src.netloc)
        if not src_host:
            return

        allowed_hosts = set(_LOOPBACK_HOSTS)
        host_hdr = _parse_host_only(lowered.get("x-forwarded-host") or lowered.get("host", ""))
        if host_hdr:
            allowed_hosts.add(host_hdr)
        pub = str(os.environ.get("PUBLIC_BASE_URL", "")).strip()
        if pub:
            pub_host = _parse_host_only(urllib.parse.urlsplit(pub).netloc)
            if pub_host:
                allowed_hosts.add(pub_host)

        if src_host not in allowed_hosts:
            raise FeedbackError(
                403,
                "Cross-origin feedback submission is not permitted.",
                error_code="origin_mismatch",
            )

    def _parse_and_validate_screenshot(self, raw_screenshot: Any) -> Optional[dict[str, Any]]:
        """Validate optional base64/data-URL image via real PNG/JPEG/WebP magic bytes."""
        if raw_screenshot is None or raw_screenshot == "":
            return None

        raw_name = ""
        raw_payload = ""
        if isinstance(raw_screenshot, dict):
            raw_name = str(raw_screenshot.get("filename") or "")
            raw_payload = str(
                raw_screenshot.get("data_url") or raw_screenshot.get("base64") or ""
            ).strip()
        elif isinstance(raw_screenshot, str):
            raw_payload = raw_screenshot.strip()
        else:
            raise FeedbackError(
                422,
                "Screenshot payload must be a data URL string or object.",
                error_code="invalid_screenshot",
            )

        if not raw_payload:
            return None

        b64_part = raw_payload
        if raw_payload.lower().startswith("data:"):
            match = _DATA_URL_RE.match(raw_payload)
            if not match:
                raise FeedbackError(
                    422,
                    "Unsupported screenshot format. Only PNG, JPEG, and WebP images are allowed.",
                    error_code="invalid_screenshot",
                )
            b64_part = match.group(2)

        b64_compact = re.sub(r"\s+", "", b64_part)
        # Base64 expands binary by ~4/3; reject huge payloads before decoding
        max_b64_chars = int(self.max_screenshot_bytes * 1.45) + 128
        if len(b64_compact) > max_b64_chars:
            raise FeedbackError(
                413,
                "Screenshot exceeds the 1.5 MB maximum allowed size.",
                error_code="screenshot_too_large",
            )

        try:
            raw_bytes = base64.b64decode(b64_compact, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise FeedbackError(
                422,
                "Invalid base64 screenshot payload.",
                error_code="invalid_screenshot",
            ) from exc

        if len(raw_bytes) < 16:
            raise FeedbackError(
                422,
                "Screenshot image is empty or corrupted.",
                error_code="invalid_screenshot",
            )
        if len(raw_bytes) > self.max_screenshot_bytes:
            raise FeedbackError(
                413,
                "Screenshot exceeds the 1.5 MB maximum allowed size.",
                error_code="screenshot_too_large",
            )

        # Verify actual file signature (magic bytes) — never trust MIME label alone
        if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            subtype, ext = "png", ".png"
        elif raw_bytes.startswith(b"\xff\xd8\xff"):
            subtype, ext = "jpeg", ".jpg"
        elif len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
            subtype, ext = "webp", ".webp"
        else:
            raise FeedbackError(
                422,
                "Screenshot must be a valid PNG, JPEG, or WebP image.",
                error_code="invalid_screenshot",
            )

        return {
            "maintype": "image",
            "subtype": subtype,
            "filename": _sanitize_filename(raw_name, ext),
            "data": raw_bytes,
            "size_bytes": len(raw_bytes),
        }

    @staticmethod
    def sanitize_context(
        raw_context: Any,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Sanitize optional non-PII diagnostic context using a strict key allowlist."""
        if not isinstance(raw_context, dict):
            return {}
        clean: dict[str, Any] = {}
        for key in _ALLOWED_CONTEXT_KEYS:
            if key not in raw_context:
                continue
            val = raw_context.get(key)
            if val is None or val == "":
                continue
            if key == "destinations":
                if isinstance(val, list):
                    items = [_clean_single_line(v, 24) for v in val[:12] if _clean_single_line(v, 24)]
                    if items:
                        clean[key] = ", ".join(items)
                else:
                    s_val = _clean_single_line(val, 160)
                    if s_val:
                        clean[key] = s_val
            elif key in ("target_year", "pax_count", "results_count"):
                try:
                    clean[key] = int(val)
                except (TypeError, ValueError):
                    pass
            else:
                s_val = _clean_single_line(val, 120)
                if s_val:
                    clean[key] = s_val

        if "app_ua_family" not in clean and request_headers:
            ua = ""
            for hk, hv in request_headers.items():
                if str(hk).lower() == "user-agent":
                    ua = str(hv)
                    break
            if ua:
                clean["app_ua_family"] = AnalyticsService.classify_ua_family(ua)

        # Enforce 2 KiB cap on serialized JSON
        encoded = json.dumps(clean, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > 2048:
            trimmed: dict[str, Any] = {}
            for k, v in clean.items():
                candidate = dict(trimmed)
                candidate[k] = v
                if len(json.dumps(candidate, ensure_ascii=False).encode("utf-8")) <= 2048:
                    trimmed[k] = v
            clean = trimmed
        return clean

    def _check_and_record_rate_limit(
        self,
        *,
        client_ip: str,
        user_id: Optional[str],
        now_ts: Optional[float] = None,
    ) -> None:
        now = time.monotonic() if now_ts is None else float(now_ts)
        cutoff = now - float(self.rate_window_seconds)
        with self._lock:
            while self._global_bucket and self._global_bucket[0] < cutoff:
                self._global_bucket.popleft()
            if len(self._global_bucket) >= self.max_global_per_hour:
                raise FeedbackError(
                    429,
                    "Feedback service is temporarily busy. Please try again later.",
                    error_code="rate_limit_exceeded",
                )

            ip_limit = self.max_per_auth_ip_per_hour if user_id else self.max_per_ip_per_hour
            ip_bucket = self._ip_buckets.setdefault(client_ip, deque())
            while ip_bucket and ip_bucket[0] < cutoff:
                ip_bucket.popleft()
            if len(ip_bucket) >= ip_limit:
                raise FeedbackError(
                    429,
                    "Hourly feedback limit reached. Please try again later.",
                    error_code="rate_limit_exceeded",
                )

            user_bucket: Optional[deque[float]] = None
            if user_id:
                user_bucket = self._user_buckets.setdefault(user_id, deque())
                while user_bucket and user_bucket[0] < cutoff:
                    user_bucket.popleft()
                if len(user_bucket) >= self.max_per_user_per_hour:
                    raise FeedbackError(
                        429,
                        "Hourly feedback limit reached. Please try again later.",
                        error_code="rate_limit_exceeded",
                    )

            self._global_bucket.append(now)
            ip_bucket.append(now)
            if user_bucket is not None:
                user_bucket.append(now)

    @classmethod
    def compose_feedback_email(
        cls,
        *,
        ref_code: str,
        category: str,
        message: str,
        reply_email: str,
        sender_name: str,
        is_authenticated: bool,
        locale: str,
        context: dict[str, Any],
        attachment_info: Optional[dict[str, Any]],
        recipient_email: str,
    ) -> tuple[str, str, str, str, str]:
        """Build `(subject, plain_body, html_body, gmail_compose_url, mailto_url)`."""
        is_he = locale != "en"
        tag_map = {"bug": "BUG", "idea": "IDEA", "general": "FEEDBACK"}
        tag = tag_map.get(category, "FEEDBACK")

        excerpt_src = _clean_single_line(message, 64)
        if len(message.strip()) > 64:
            excerpt = excerpt_src.rstrip() + "…"
        else:
            excerpt = excerpt_src
        subject = f"[breezyflights][{tag}] #{ref_code} — {excerpt}"

        badge_meta = {
            "bug": {
                "he": "תקלה / באג · BUG",
                "en": "Bug report · BUG",
                "bg": "#FEF2F2",
                "fg": "#991B1B",
                "border": "#FECACA",
            },
            "idea": {
                "he": "רעיון לשיפור · IDEA",
                "en": "Feature idea · IDEA",
                "bg": "#FEF5E7",
                "fg": "#854D0E",
                "border": "#F3CE8E",
            },
            "general": {
                "he": "פידבק כללי · FEEDBACK",
                "en": "General feedback · FEEDBACK",
                "bg": "#EAF1FB",
                "fg": "#1452A6",
                "border": "#B8CFF0",
            },
        }[category]

        badge_text = badge_meta["he"] if is_he else badge_meta["en"]
        sender_status = (
            ("משתמש מחובר" if is_he else "Signed-in user")
            if is_authenticated
            else ("אורח" if is_he else "Guest visitor")
        )
        sender_display = (
            f"{sender_name} <{reply_email}> ({sender_status})"
            if reply_email and sender_name
            else (f"{reply_email} ({sender_status})" if reply_email else sender_status)
        )

        # Plain-text body
        lines: list[str] = [
            f"breezyflights — #{ref_code} [{tag}]",
            "=" * 46,
            f"{'סוג פנייה' if is_he else 'Category'}: {badge_text}",
            f"{'שולח' if is_he else 'Sender'}: {sender_display}",
            f"{'שפה' if is_he else 'Locale'}: {locale}",
            "",
            ("הודעה:" if is_he else "Message:"),
            message,
            "",
        ]
        if context:
            lines.append("פרטים טכניים וחיפוש נוכחי:" if is_he else "Technical & active search context:")
            for ck, cv in context.items():
                lines.append(f"- {ck}: {cv}")
            lines.append("")
        if attachment_info:
            size_kb = max(1, round(int(attachment_info["size_bytes"]) / 1024))
            lines.append(
                f"{'קובץ מצורף' if is_he else 'Attachment'}: "
                f"{attachment_info['filename']} (image/{attachment_info['subtype']}, ~{size_kb} KB)"
            )
            lines.append("")
        if reply_email:
            lines.append(
                f"{'למענה ישיר לחצו Reply אל' if is_he else 'Hit Reply to respond directly to'}: {reply_email}"
            )
        plain_body = "\n".join(lines).strip()

        # HTML body (email-safe inline styles, RTL for HE / LTR for EN)
        dir_attr = "rtl" if is_he else "ltr"
        align = "right" if is_he else "left"
        esc = html.escape

        ctx_rows_html = ""
        if context:
            label_map_he = {
                "locale": "שפה",
                "viewport": "גודל מסך",
                "page_path": "נתיב דף",
                "active_tab": "לשונית פעילה",
                "date_mode": "מצב תאריכים",
                "airline_mode": "מצב חברות תעופה",
                "destinations": "יעדים",
                "holiday_code": "חג",
                "target_year": "שנה",
                "cabin_filter": "מחלקות",
                "pax_count": "מספר נוסעים",
                "results_count": "תוצאות מוצגות",
                "app_ua_family": "דפדפן",
            }
            label_map_en = {
                "locale": "Locale",
                "viewport": "Viewport",
                "page_path": "Page path",
                "active_tab": "Active tab",
                "date_mode": "Date mode",
                "airline_mode": "Airline mode",
                "destinations": "Destinations",
                "holiday_code": "Holiday",
                "target_year": "Target year",
                "cabin_filter": "Cabin filter",
                "pax_count": "Passengers",
                "results_count": "Results count",
                "app_ua_family": "Browser",
            }
            lmap = label_map_he if is_he else label_map_en
            rows = "".join(
                f'<tr>'
                f'<td style="padding:7px 10px;border-bottom:1px solid #E2E8F0;background:#F8FAFC;color:#475569;font-weight:700;width:36%;text-align:{align};">{esc(lmap.get(k, k))}</td>'
                f'<td style="padding:7px 10px;border-bottom:1px solid #E2E8F0;color:#0F172A;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;text-align:{align};"><span dir="ltr">{esc(str(v))}</span></td>'
                f"</tr>"
                for k, v in context.items()
            )
            ctx_title = "פרטים טכניים וחיפוש נוכחי" if is_he else "Technical & active search context"
            ctx_rows_html = (
                f'<div style="margin-top:16px;">'
                f'<div style="margin:0 0 6px 0;font-size:12px;font-weight:700;color:#364B66;text-align:{align};">{esc(ctx_title)}</div>'
                f'<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;font-size:13px;border:1px solid #E2E8F0;">'
                f"<tbody>{rows}</tbody></table></div>"
            )

        att_html = ""
        if attachment_info:
            size_kb = max(1, round(int(attachment_info["size_bytes"]) / 1024))
            att_lbl = "קובץ צילום מסך מצורף למייל זה:" if is_he else "Screenshot attached to this email:"
            att_html = (
                f'<div style="margin-top:14px;padding:10px 12px;background:#F8FAFC;border:1px solid #CBD5E1;border-radius:10px;font-size:13px;color:#0B1F3A;text-align:{align};">'
                f'📎 <strong>{esc(att_lbl)}</strong> '
                f'<span dir="ltr" style="font-family:ui-monospace,Menlo,Consolas,monospace;">{esc(attachment_info["filename"])}</span> '
                f'<span style="color:#60758F;">(image/{esc(attachment_info["subtype"])} · ~{size_kb} KB)</span>'
                f"</div>"
            )

        footer_text = (
            (
                f'לחיצה על Reply תשיב ישירות אל <span dir="ltr">{esc(reply_email)}</span>.'
                if is_he
                else f'Clicking Reply responds directly to <span dir="ltr">{esc(reply_email)}</span>.'
            )
            if reply_email
            else (
                "הפנייה נשלחה ללא כתובת אימייל לחזרה."
                if is_he
                else "Submitted without a reply email address."
            )
        )
        msg_html = esc(message).replace("\n", "<br/>")
        header_title = "פידבק או דיווח תקלה" if is_he else "Feedback & bug report"

        html_body = f"""<!DOCTYPE html>
<html lang="{'he' if is_he else 'en'}" dir="{dir_attr}">
<head><meta charset="utf-8" /></head>
<body style="margin:0;padding:16px;background:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;direction:{dir_attr};text-align:{align};">
  <div style="max-width:600px;margin:0 auto;background:#FFFFFF;border-radius:14px;overflow:hidden;border:1px solid #CBD5E1;">
    <div style="background:#0B1F3A;border-bottom:3px solid #C67A12;padding:16px 20px;color:#FFFFFF;text-align:{align};">
      <div style="font-size:12px;color:#F5B841;font-weight:700;font-family:ui-monospace,Menlo,Consolas,monospace;" dir="ltr">breezyflights · #{esc(ref_code)}</div>
      <div style="font-size:18px;font-weight:800;margin-top:4px;">{esc(header_title)}</div>
      <div style="margin-top:8px;">
        <span style="display:inline-block;padding:4px 10px;border-radius:999px;background:{badge_meta['bg']};color:{badge_meta['fg']};border:1px solid {badge_meta['border']};font-size:12px;font-weight:700;">{esc(badge_text)}</span>
      </div>
    </div>
    <div style="padding:18px 20px;">
      <p style="margin:0 0 12px 0;font-size:13px;color:#475569;text-align:{align};">
        <strong>{'שולח:' if is_he else 'Sender:'}</strong> {esc(sender_display)}
      </p>
      <div style="padding:14px 16px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;color:#0F172A;font-size:14px;line-height:1.6;text-align:{align};">
        {msg_html}
      </div>
      {ctx_rows_html}
      {att_html}
    </div>
    <div style="background:#F8FAFC;padding:12px 20px;border-top:1px solid #E2E8F0;font-size:12px;color:#64748B;text-align:{align};">
      {footer_text}
    </div>
  </div>
</body>
</html>"""

        gmail_qs = urllib.parse.urlencode(
            {
                "view": "cm",
                "fs": "1",
                "to": recipient_email,
                "su": subject,
                "body": plain_body[:1600],
            }
        )
        gmail_compose_url = f"https://mail.google.com/mail/?{gmail_qs}"

        mailto_qs = urllib.parse.urlencode(
            {"subject": subject, "body": plain_body[:1600]},
            quote_via=urllib.parse.quote,
        )
        mailto_url = f"mailto:{recipient_email}?{mailto_qs}"
        return subject, plain_body, html_body, gmail_compose_url, mailto_url

    def submit_feedback(
        self,
        *,
        body: dict[str, Any],
        session: Optional[dict[str, Any]] = None,
        request_headers: Optional[dict[str, str]] = None,
        remote_addr: Optional[str] = None,
    ) -> dict[str, Any]:
        """Validate, persist, and email a feedback or bug report to the team inbox."""
        if not isinstance(body, dict):
            raise FeedbackError(400, "Request body must be a JSON object.", error_code="invalid_body")

        self._verify_origin(request_headers)

        # Silent honeypot trap for automated spam bots (never persist or email)
        honeypot_val = str(body.get("website") or body.get("company_url") or "").strip()
        if honeypot_val:
            return {
                "ok": True,
                "status": "sent",
                "ref_code": "BF-0000",
                "delivery_mode": "accepted",
                "category": "general",
                "has_screenshot": False,
            }

        raw_cat = str(body.get("category") or "general").strip().lower()
        if raw_cat not in _VALID_CATEGORIES:
            raise FeedbackError(
                422,
                "category must be one of: bug, idea, general.",
                error_code="invalid_category",
            )

        message = _clean_feedback_message(body.get("message"), self.max_message_len)
        if len(message) < self.min_message_len:
            raise FeedbackError(
                422,
                f"Message must be at least {self.min_message_len} characters long.",
                error_code="message_too_short",
            )

        locale = "en" if str(body.get("locale") or "he").strip().lower() == "en" else "he"

        user = (session or {}).get("user") or {}
        user_id = str((session or {}).get("user_id") or user.get("id") or "").strip() or None
        is_authenticated = bool(user_id)
        session_email = str(user.get("email") or "").strip().lower()
        sender_name = _clean_single_line(user.get("display_name") or "", 80)

        # Reply email is optional; when authenticated and omitted, default to verified Gmail
        if "reply_email" in body and body.get("reply_email") is not None:
            raw_reply = str(body.get("reply_email") or "").strip()
        else:
            raw_reply = session_email if is_authenticated else ""

        reply_email = ""
        if raw_reply:
            if _CONTROL_RE.search(raw_reply):
                raise FeedbackError(
                    422,
                    "Reply email contains illegal control characters.",
                    error_code="invalid_reply_email",
                )
            norm_reply = raw_reply.strip().lower()
            if len(norm_reply) > 254 or not _EMAIL_RE.match(norm_reply):
                raise FeedbackError(
                    422,
                    "Please enter a valid reply email address.",
                    error_code="invalid_reply_email",
                )
            reply_email = norm_reply

        attachment = self._parse_and_validate_screenshot(body.get("screenshot"))
        include_context = body.get("include_context")
        if include_context is False:
            context: dict[str, Any] = {}
        else:
            context = self.sanitize_context(body.get("context"), request_headers)

        client_ip = AnalyticsService.extract_client_ip(remote_addr, request_headers)
        self._check_and_record_rate_limit(client_ip=client_ip, user_id=user_id)

        recipient_email = self.get_recipient_email()
        submission_id = str(uuid.uuid4())
        ref_code = _generate_ref_code()
        # Ensure rare ref_code collision is avoided cleanly
        for _ in range(5):
            if self.repository.get_feedback_submission_by_ref(ref_code) is None:
                break
            ref_code = _generate_ref_code()

        subject, plain_body, html_body, gmail_compose_url, mailto_url = (
            self.compose_feedback_email(
                ref_code=ref_code,
                category=raw_cat,
                message=message,
                reply_email=reply_email,
                sender_name=sender_name,
                is_authenticated=is_authenticated,
                locale=locale,
                context=context,
                attachment_info=attachment,
                recipient_email=recipient_email,
            )
        )

        self.repository.create_feedback_submission(
            submission_id=submission_id,
            ref_code=ref_code,
            category=raw_cat,
            message=message,
            reply_email=reply_email,
            user_id=user_id,
            is_authenticated=is_authenticated,
            locale=locale,
            context=context,
            has_screenshot=bool(attachment),
            delivery_status="PENDING",
        )

        reply_to_hdr: Optional[str] = None
        if reply_email:
            reply_to_hdr = (
                formataddr((sender_name, reply_email))
                if sender_name
                else reply_email
            )

        try:
            send_res = self.share_email_service.send_raw_email(
                recipients=[recipient_email],
                subject=subject,
                plain_body=plain_body,
                html_body=html_body,
                reply_to=reply_to_hdr,
                extra_headers={
                    "X-Breezyflights-Feedback-Id": ref_code,
                    "X-Breezyflights-Feedback-Category": raw_cat,
                },
                attachments=[attachment] if attachment else None,
                request_headers=request_headers,
                fallback_gmail_compose_url=gmail_compose_url,
                outbox_meta={
                    "kind": "feedback",
                    "ref_code": ref_code,
                    "category": raw_cat,
                    "locale": locale,
                    "is_authenticated": is_authenticated,
                },
            )
        except ShareEmailError as exc:
            status_val = (
                "NOT_CONFIGURED"
                if exc.error_code == "email_not_configured"
                else "FAILED_SMTP"
            )
            self.repository.update_feedback_delivery_status(
                submission_id,
                delivery_status=status_val,
                error_code=exc.error_code,
            )
            raise FeedbackError(
                exc.status_code,
                exc.detail,
                error_code=exc.error_code,
                extra={
                    "ref_code": ref_code,
                    "fallback_gmail_compose_url": gmail_compose_url,
                    "fallback_mailto_url": mailto_url,
                },
            ) from exc

        delivery_mode = str(send_res.get("delivery_mode") or "smtp")
        db_status = "TEST_OUTBOX" if delivery_mode == "test_outbox" else "SENT"
        self.repository.update_feedback_delivery_status(
            submission_id,
            delivery_status=db_status,
            error_code=None,
        )

        return {
            "ok": True,
            "status": "sent",
            "ref_code": ref_code,
            "delivery_mode": delivery_mode,
            "category": raw_cat,
            "has_screenshot": bool(attachment),
        }

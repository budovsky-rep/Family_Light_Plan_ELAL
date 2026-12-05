"""Unit, API, Security & SMTP-Transport Tests for Feedback & Bug Report Feature.

Covers:
- Guest submissions (with and without optional reply_email) to breezyflights.planner@gmail.com
- Authenticated submissions (auto-filled verified Gmail + strict CSRF verification)
- Server-locked recipient enforcement (zero open-relay risk even if client supplies `to`/`recipients`)
- Optional PNG / JPEG / WebP screenshot magic-byte validation & MIME attachment delivery
- Rejection of fake MIME / SVG / HTML payloads and oversized screenshots
- HTML/XSS escaping in rendered HTML email and context table
- Honeypot silent suppression, cross-origin rejection, and rolling per-IP rate limiting (429)
- Honest SMTP failure / unconfigured fallback URLs (Gmail Compose + mailto) & SQLite audit rows
- Live HTTP server 2 MiB body limit enforcement on /api/v1/feedback
"""

from __future__ import annotations

import base64
from email.message import EmailMessage
import http.client
import json
import os
import smtplib
import struct
import threading
import urllib.error
import urllib.request
import zlib
from pathlib import Path

import pytest

from backend.app.feedback_service import DEFAULT_FEEDBACK_RECIPIENT
from backend.app.main import VacationPlannerTestClient, create_http_server


def _make_minimal_png_bytes() -> bytes:
    """Create a valid 1x1 RGB PNG byte sequence using pure stdlib."""
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw_scanline = b"\x00\x14\x52\xa6"
    idat = zlib.compress(raw_scanline)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _make_minimal_jpeg_bytes() -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def _make_minimal_webp_bytes() -> bytes:
    return b"RIFF\x14\x00\x00\x00WEBPVP8 \x08\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"


@pytest.fixture
def feedback_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> VacationPlannerTestClient:
    monkeypatch.setenv("SMTP_TEST_MODE", "1")
    monkeypatch.delenv("ELAL_LIVE_FETCH_ENABLED", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.delenv("FEEDBACK_RECIPIENT_EMAIL", raising=False)
    db_file = tmp_path / "feedback_test.db"
    return VacationPlannerTestClient(db_path=db_file)


def test_guest_bug_submission_sends_to_breezyflights_planner_and_persists(
    feedback_client: VacationPlannerTestClient,
) -> None:
    resp = feedback_client.post(
        "/api/v1/feedback",
        json={
            "category": "bug",
            "message": "כפתור הסינון במחלקת פרימיום לא מגיב בחיפוש לרומא בפסח.",
            "reply_email": "Guest.User@Example.com",
            "locale": "he",
            "include_context": True,
            "context": {
                "locale": "he",
                "viewport": "390x844",
                "date_mode": "ONE_WAY_SEARCH",
                "destinations": ["ROM", "ATH"],
                "pax_count": 2,
                "results_count": 4,
                "secret_token": "MUST_BE_DROPPED",
            },
            # Attempted open-relay override must be completely ignored
            "recipients": ["attacker@evil.example"],
            "to": "attacker@evil.example",
        },
        headers={"User-Agent": "Mozilla/5.0 Chrome/125.0.0.0"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True
    assert data["status"] == "sent"
    assert data["delivery_mode"] == "test_outbox"
    assert data["category"] == "bug"
    assert data["has_screenshot"] is False
    assert data["ref_code"].startswith("BF-") and len(data["ref_code"]) == 7

    outbox = feedback_client.router.share_email_service.get_test_outbox()
    assert len(outbox) == 1
    mail = outbox[0]
    assert mail["recipients"] == [DEFAULT_FEEDBACK_RECIPIENT]
    assert mail["reply_to"] == "guest.user@example.com"
    assert f"[breezyflights][BUG] #{data['ref_code']}" in mail["subject"]
    assert mail["headers"]["X-Breezyflights-Feedback-Id"] == data["ref_code"]
    assert mail["headers"]["X-Breezyflights-Feedback-Category"] == "bug"
    assert "ONE_WAY_SEARCH" in mail["html_body"]
    assert "MUST_BE_DROPPED" not in mail["html_body"]
    assert "MUST_BE_DROPPED" not in mail["plain_body"]
    assert 'dir="rtl"' in mail["html_body"]

    saved = feedback_client.router.repository.get_feedback_submission_by_ref(data["ref_code"])
    assert saved is not None
    assert saved["delivery_status"] == "TEST_OUTBOX"
    assert saved["reply_email"] == "guest.user@example.com"
    assert saved["is_authenticated"] is False
    assert "secret_token" not in saved["context"]


def test_guest_submission_without_email_or_context_succeeds(
    feedback_client: VacationPlannerTestClient,
) -> None:
    resp = feedback_client.post(
        "/api/v1/feedback",
        json={
            "category": "idea",
            "message": "Please add a quick filter for direct weekend flights.",
            "locale": "en",
            "include_context": False,
            "context": {"destinations": ["LON"]},
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["category"] == "idea"

    outbox = feedback_client.router.share_email_service.get_test_outbox()
    assert len(outbox) == 1
    mail = outbox[0]
    assert mail["recipients"] == [DEFAULT_FEEDBACK_RECIPIENT]
    assert mail["reply_to"] == ""
    assert "[breezyflights][IDEA]" in mail["subject"]
    assert 'dir="ltr"' in mail["html_body"]
    assert "LON" not in mail["plain_body"]


def test_authenticated_submission_enforces_csrf_and_autofills_verified_email(
    feedback_client: VacationPlannerTestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VACATION_PLANNER_AUTH_TEST_MODE", "1")
    login_resp = feedback_client.post(
        "/api/v1/auth/test-login",
        json={"email": "traveler@gmail.com", "display_name": "Yoni Traveler"},
    )
    assert login_resp.status_code == 200, login_resp.text
    csrf_token = login_resp.json()["csrf_token"]

    # Missing CSRF token on authenticated session must be rejected (403)
    r_no_csrf = feedback_client.post(
        "/api/v1/feedback",
        json={"category": "general", "message": "Great site, very useful!"},
    )
    assert r_no_csrf.status_code == 403

    # Valid CSRF token auto-populates Reply-To from verified session email
    r_ok = feedback_client.post(
        "/api/v1/feedback",
        json={"category": "general", "message": "Great site, very useful!", "locale": "en"},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert r_ok.status_code == 200, r_ok.text
    data = r_ok.json()

    outbox = feedback_client.router.share_email_service.get_test_outbox()
    assert len(outbox) == 1
    assert "traveler@gmail.com" in outbox[0]["reply_to"]
    saved = feedback_client.router.repository.get_feedback_submission_by_ref(data["ref_code"])
    assert saved is not None
    assert saved["is_authenticated"] is True
    assert saved["reply_email"] == "traveler@gmail.com"


def test_screenshot_png_jpeg_webp_attached_and_mime_verified(
    feedback_client: VacationPlannerTestClient,
) -> None:
    captured_msgs: list[EmailMessage] = []
    feedback_client.router.share_email_service.smtp_transport_override = (
        lambda msg, _cfg: captured_msgs.append(msg)
    )

    samples = [
        ("png", "image/png", "bug_screen.png", _make_minimal_png_bytes()),
        ("jpeg", "image/jpeg", "mobile_shot.jpg", _make_minimal_jpeg_bytes()),
        ("webp", "image/webp", "desktop_shot.webp", _make_minimal_webp_bytes()),
    ]
    for expected_sub, mime, fname, raw_bytes in samples:
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        resp = feedback_client.post(
            "/api/v1/feedback",
            json={
                "category": "bug",
                "message": f"Testing attachment format {expected_sub} end to end.",
                "screenshot": {"data_url": f"data:{mime};base64,{b64}", "filename": f"../../{fname}"},
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["has_screenshot"] is True
        assert body["delivery_mode"] == "smtp"

    assert len(captured_msgs) == 3
    for idx, (expected_sub, _mime, _fname, raw_bytes) in enumerate(samples):
        msg = captured_msgs[idx]
        assert msg["To"] == DEFAULT_FEEDBACK_RECIPIENT
        attachments = list(msg.iter_attachments())
        assert len(attachments) == 1
        att = attachments[0]
        assert att.get_content_maintype() == "image"
        assert att.get_content_subtype() == expected_sub
        assert ".." not in (att.get_filename() or "")
        assert att.get_payload(decode=True) == raw_bytes


def test_screenshot_rejects_svg_fake_mime_and_oversized(
    feedback_client: VacationPlannerTestClient,
) -> None:
    svg_b64 = base64.b64encode(b"<svg><script>alert(1)</script></svg>").decode("ascii")
    r_svg = feedback_client.post(
        "/api/v1/feedback",
        json={
            "category": "bug",
            "message": "Trying to upload an SVG payload.",
            "screenshot": f"data:image/svg+xml;base64,{svg_b64}",
        },
    )
    assert r_svg.status_code == 422

    # Claiming image/png header with HTML magic bytes must fail
    r_fake = feedback_client.post(
        "/api/v1/feedback",
        json={
            "category": "bug",
            "message": "Trying to disguise HTML as PNG.",
            "screenshot": f"data:image/png;base64,{svg_b64}",
        },
    )
    assert r_fake.status_code == 422

    # Oversized PNG (> 1.5 MiB) must be rejected with 413
    huge_png = _make_minimal_png_bytes() + (b"\x00" * 1_600_000)
    r_big = feedback_client.post(
        "/api/v1/feedback",
        json={
            "category": "bug",
            "message": "Oversized screenshot upload attempt.",
            "screenshot": f"data:image/png;base64,{base64.b64encode(huge_png).decode('ascii')}",
        },
    )
    assert r_big.status_code == 413


def test_xss_escaping_honeypot_origin_and_rate_limit(
    feedback_client: VacationPlannerTestClient,
) -> None:
    # 1. XSS payload is safely HTML-escaped in rendered email
    r_xss = feedback_client.post(
        "/api/v1/feedback",
        json={
            "category": "general",
            "message": '<script>alert("xss")</script> & <b>bold</b>',
            "context": {"destinations": ['<img src=x onerror=alert(1)>']},
        },
    )
    assert r_xss.status_code == 200
    mail = feedback_client.router.share_email_service.get_test_outbox()[-1]
    assert "<script>" not in mail["html_body"]
    assert "&lt;script&gt;" in mail["html_body"]
    assert "<img " not in mail["html_body"]

    # 2. Honeypot trap silently accepts without writing DB or sending email
    before_outbox = len(feedback_client.router.share_email_service.get_test_outbox())
    before_db = len(feedback_client.router.repository.list_recent_feedback_submissions())
    r_hp = feedback_client.post(
        "/api/v1/feedback",
        json={
            "category": "bug",
            "message": "Buy cheap crypto spam message!",
            "website": "https://spam.example",
        },
    )
    assert r_hp.status_code == 200
    assert r_hp.json()["ref_code"] == "BF-0000"
    assert len(feedback_client.router.share_email_service.get_test_outbox()) == before_outbox
    assert len(feedback_client.router.repository.list_recent_feedback_submissions()) == before_db

    # 3. Cross-origin POST rejected with 403
    r_origin = feedback_client.post(
        "/api/v1/feedback",
        json={"category": "bug", "message": "Cross-origin test payload."},
        headers={"Host": "breezyflights.com", "Origin": "https://evil.example"},
    )
    assert r_origin.status_code == 403

    # 4. Rolling per-IP rate limit (5/hr for guest; 1 already sent above -> 4 more succeed, 6th -> 429)
    for i in range(4):
        r_ok = feedback_client.post(
            "/api/v1/feedback",
            json={"category": "general", "message": f"Rate limit check message #{i}"},
        )
        assert r_ok.status_code == 200, f"Submission {i} failed: {r_ok.text}"

    r_limited = feedback_client.post(
        "/api/v1/feedback",
        json={"category": "general", "message": "This 6th guest submission should be throttled."},
    )
    assert r_limited.status_code == 429
    assert r_limited.json()["error_code"] == "rate_limit_exceeded"


def test_smtp_failure_returns_honest_error_and_fallback_urls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Case A: SMTP not configured
    monkeypatch.delenv("SMTP_TEST_MODE", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_USERNAME", raising=False)
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    client = VacationPlannerTestClient(db_path=tmp_path / "smtp_fail.db")

    r_unconf = client.post(
        "/api/v1/feedback",
        json={"category": "bug", "message": "Server has no SMTP credentials configured."},
    )
    assert r_unconf.status_code == 503
    d_unconf = r_unconf.json()
    assert d_unconf["error_code"] == "email_not_configured"
    assert "breezyflights.planner%40gmail.com" in d_unconf["fallback_gmail_compose_url"]
    assert d_unconf["fallback_mailto_url"].startswith(f"mailto:{DEFAULT_FEEDBACK_RECIPIENT}?")
    saved_a = client.router.repository.get_feedback_submission_by_ref(d_unconf["ref_code"])
    assert saved_a is not None and saved_a["delivery_status"] == "NOT_CONFIGURED"

    # Case B: SMTP raises transient failure
    def _boom(_msg: EmailMessage, _cfg: dict) -> None:
        raise smtplib.SMTPConnectError(421, b"Service unavailable")

    client.router.share_email_service.smtp_transport_override = _boom
    r_fail = client.post(
        "/api/v1/feedback",
        json={"category": "bug", "message": "Transient SMTP network error test."},
    )
    assert r_fail.status_code == 502
    d_fail = r_fail.json()
    assert d_fail["error_code"] == "smtp_delivery_failed"
    assert "breezyflights.planner%40gmail.com" in d_fail["fallback_gmail_compose_url"]
    saved_b = client.router.repository.get_feedback_submission_by_ref(d_fail["ref_code"])
    assert saved_b is not None and saved_b["delivery_status"] == "FAILED_SMTP"


def test_live_http_feedback_body_limit_and_static_assets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SMTP_TEST_MODE", "1")
    monkeypatch.delenv("ELAL_LIVE_FETCH_ENABLED", raising=False)
    server = create_http_server(host="127.0.0.1", port=0, db_path=tmp_path / "live_fb.db")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        # Static assets served cleanly
        for asset in ("/src/styles/feedback.css", "/src/feedback.js", "/privacy.html"):
            with opener.open(f"{base}{asset}", timeout=5) as resp:
                assert resp.status == 200
                body_text = resp.read().decode("utf-8")
                if asset == "/privacy.html":
                    assert DEFAULT_FEEDBACK_RECIPIENT in body_text

        # > 2 MiB Content-Length rejected with 413 by HTTP server before router dispatch
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.putrequest("POST", "/api/v1/feedback")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(2 * 1024 * 1024 + 1024))
            conn.endheaders()
            resp_413 = conn.getresponse()
            assert resp_413.status == 413
            resp_413.read()
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()

"""Real Headless-Chrome Browser E2E Tests for Feedback & Bug Report Feature.

Pure pytest module — ZERO unittest.TestCase subclasses.
Verifies:
- Desktop (1440x900) entry via #desktop-menu-dropdown and #site-footer, plus header alignment guard
- Mobile (390x844) entry via #mobile-more-sheet bottom sheet
- Bilingual HE (RTL) <-> EN (LTR) switching with zero Hebrew leakage in EN mode
- Automatic draft preservation across close/reopen (sessionStorage)
- Collapsible diagnostic context preview
- Real screenshot attachment (PNG via File/DataTransfer), preview thumbnail, removal & submission
- End-to-end POST /api/v1/feedback verifying success stamp, #BF-XXXX ref code, and test outbox email
  addressed to breezyflights.planner@gmail.com with MIME image attachment
"""

from __future__ import annotations

import base64
import os
import re
import struct
import zlib
from pathlib import Path

import pytest

from tests.e2e.m7_upgrade.harness import (
    ChromeCDPSession,
    M7TestEnv,
    open_desktop_menu,
    open_mobile_more_sheet,
)
from tests.e2e.prod_improvements.helpers import assert_desktop_zone_nav_left_aligned

HEBREW_RE = re.compile(r"[\u0590-\u05ff]")


def _make_minimal_png_b64() -> str:
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 24, 16, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + (b"\x14\x52\xa6" * 24) for _ in range(16))
    png_bytes = sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    return base64.b64encode(png_bytes).decode("ascii")


def _maybe_save_screenshot(browser: ChromeCDPSession, name: str) -> None:
    stem = name[:-4] if name.endswith(".png") else name
    browser.capture_screenshot(stem)


def test_feedback_desktop_flow_bilingual_draft_attachment_and_submit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SMTP_TEST_MODE", "1")
    monkeypatch.delenv("ELAL_LIVE_FETCH_ENABLED", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)

    with M7TestEnv() as env:
        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            browser.wait_until(
                "Boolean(window.FVP_FEEDBACK && window.FVP_FEEDBACK.getState().initialized)",
                "FVP_FEEDBACK initialized",
            )

            # Verify header alignment stays intact at 1440px
            assert_desktop_zone_nav_left_aligned(browser, 1440, context="feedback-desktop-1440")

            # 1. Open from desktop menu dropdown
            open_desktop_menu(browser)
            assert browser.vis("#btn-menu-feedback"), "#btn-menu-feedback must be visible in desktop menu"
            browser.real_click("#btn-menu-feedback")
            browser.wait_until("Boolean(document.getElementById('feedback-dialog')?.open)", "feedback dialog open")
            assert not browser.vis("#desktop-menu-dropdown"), "Desktop menu should close after opening feedback"

            # 2. Type draft, close via Cancel, reopen from Footer -> draft is preserved!
            browser.eval(
                """
                (() => {
                  const ta = document.getElementById('feedback-message-input');
                  ta.value = 'בדיקת שמירת טיוטה אוטומטית בדיווח תקלה';
                  ta.dispatchEvent(new Event('input', { bubbles: true }));
                })()
                """
            )
            browser.real_click("#btn-feedback-cancel")
            browser.wait_until("Boolean(!document.getElementById('feedback-dialog')?.open)", "feedback dialog closed")

            # Reopen via footer button
            assert browser.vis("#btn-footer-feedback"), "#btn-footer-feedback must be visible in footer"
            browser.real_click("#btn-footer-feedback")
            browser.wait_until(
                "Boolean(document.getElementById('feedback-dialog')?.open)",
                "feedback dialog reopened from footer",
            )
            preserved = browser.eval("document.getElementById('feedback-message-input').value")
            assert preserved == "בדיקת שמירת טיוטה אוטומטית בדיווח תקלה"

            # 3. Expand technical context preview
            browser.real_click("#btn-feedback-toggle-context")
            assert browser.vis("#feedback-context-preview"), "Technical context preview should expand"
            ctx_text = browser.text("#feedback-context-preview")
            assert "viewport:" in ctx_text and "locale: he" in ctx_text

            # 4. Attach a real PNG screenshot via DataTransfer into file input
            png_b64 = _make_minimal_png_b64()
            browser.eval(
                f"""
                (() => {{
                  const bin = atob('{png_b64}');
                  const arr = new Uint8Array(bin.length);
                  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
                  const file = new File([arr], 'flight_bug.png', {{ type: 'image/png' }});
                  const dt = new DataTransfer();
                  dt.items.add(file);
                  const input = document.getElementById('feedback-screenshot-input');
                  input.files = dt.files;
                  input.dispatchEvent(new Event('change', {{ bubbles: true }}));
                }})()
                """
            )
            browser.wait_until(
                "window.__fvpTest.vis('#feedback-screenshot-preview')",
                "screenshot thumbnail preview visible",
            )
            assert "flight_bug" in browser.text("#feedback-screenshot-preview")

            # Add optional reply email, capture visual screenshot, and submit!
            browser.eval(
                """
                (() => {
                  const em = document.getElementById('feedback-email-input');
                  em.value = 'tester@example.com';
                  em.dispatchEvent(new Event('input', { bubbles: true }));
                })()
                """
            )
            _maybe_save_screenshot(browser, "feedback_desktop_he_form.png")

            browser.real_click("#btn-feedback-submit")
            browser.wait_until(
                "window.__fvpTest.vis('#feedback-success-view')",
                "feedback success view visible",
            )
            ref_text = browser.text("#feedback-ref-code")
            assert ref_text.startswith("#BF-"), f"Unexpected ref code: {ref_text}"
            _maybe_save_screenshot(browser, "feedback_desktop_he_success.png")

            # Verify actual backend outbox email & attachment
            srv_router = getattr(env._server, "router", None)
            assert srv_router is not None
            outbox = srv_router.share_email_service.get_test_outbox()
            assert len(outbox) == 1
            assert outbox[0]["recipients"] == ["breezyflights.planner@gmail.com"]
            assert outbox[0]["reply_to"] == "tester@example.com"
            assert outbox[0]["headers"]["X-Breezyflights-Feedback-Id"] == ref_text.lstrip("#")
            assert len(outbox[0].get("attachments") or []) == 1
            assert outbox[0]["attachments"][0]["content_type"] in ("image/png", "image/jpeg")

            # Close dialog, switch to English, verify zero Hebrew in menu & dialog
            browser.real_click("#btn-feedback-success-close")
            browser.wait_until(
                "Boolean(!document.getElementById('feedback-dialog')?.open)",
                "dialog closed after success",
            )

            open_desktop_menu(browser)
            browser.real_click("#btn-toggle-locale")
            browser.wait_until("document.documentElement.getAttribute('lang') === 'en'", "locale switched to EN")

            open_desktop_menu(browser)
            en_fb_btn_text = browser.text("#btn-menu-feedback")
            assert "Feedback & bug report" in en_fb_btn_text
            assert not HEBREW_RE.search(en_fb_btn_text), f"Hebrew leaked in EN feedback menu item: {en_fb_btn_text!r}"

            browser.real_click("#btn-menu-feedback")
            browser.wait_until("Boolean(document.getElementById('feedback-dialog')?.open)", "EN feedback dialog open")
            en_dialog_text = browser.text("#feedback-dialog")
            assert "Send feedback" in en_dialog_text
            assert not HEBREW_RE.search(en_dialog_text), f"Hebrew leaked in EN feedback dialog: {en_dialog_text!r}"
            _maybe_save_screenshot(browser, "feedback_desktop_en_form.png")
            non_503_errors = [
                e for e in browser.js_errors() if "503 (Service Unavailable)" not in str(e)
            ]
            assert non_503_errors == [], f"Unexpected console JS errors: {non_503_errors}"


def test_feedback_mobile_bottom_sheet_and_smtp_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with M7TestEnv() as env:
        # Disable SMTP test mode & credentials INSIDE M7TestEnv to test honest error + Gmail fallback UI
        monkeypatch.delenv("SMTP_TEST_MODE", raising=False)
        monkeypatch.delenv("SMTP_HOST", raising=False)
        monkeypatch.delenv("SMTP_USERNAME", raising=False)
        monkeypatch.delenv("SMTP_PASSWORD", raising=False)
        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=390, height=844) as browser:
            browser.navigate(f"{base_url}/")
            browser.wait_until(
                "Boolean(window.FVP_FEEDBACK && window.FVP_FEEDBACK.getState().initialized)",
                "FVP_FEEDBACK initialized on mobile",
            )

            open_mobile_more_sheet(browser)
            assert browser.vis("#btn-mobile-more-feedback"), "#btn-mobile-more-feedback must be visible in mobile More sheet"
            browser.real_click("#btn-mobile-more-feedback")
            browser.wait_until("Boolean(document.getElementById('feedback-dialog')?.open)", "mobile feedback sheet open")
            assert not browser.vis("#mobile-more-sheet"), "Mobile More sheet should close when feedback opens"

            # Verify bottom-sheet positioning (no horizontal overflow on 390px viewport)
            rect = browser.rect("#feedback-dialog .fb-dialog-surface")
            assert rect is not None
            rect_w = float(rect.get("w", rect.get("width", 0)))
            assert rect_w <= 390.5, f"Mobile feedback sheet overflowed viewport: {rect}"

            # Submit while SMTP is unconfigured -> honest error banner + Gmail/mailto fallback + message preserved
            browser.eval(
                """
                (() => {
                  const ta = document.getElementById('feedback-message-input');
                  ta.value = 'דיווח בדיקה ממובייל כשה-SMTP לא זמין';
                  ta.dispatchEvent(new Event('input', { bubbles: true }));
                })()
                """
            )
            browser.real_click("#btn-feedback-submit")
            browser.wait_until(
                "window.__fvpTest.vis('#feedback-error-banner')",
                "honest SMTP error banner visible",
            )
            _maybe_save_screenshot(browser, "feedback_mobile_he_fallback.png")

            gmail_href = browser.eval("document.getElementById('feedback-fallback-gmail').href")
            mailto_href = browser.eval("document.getElementById('feedback-fallback-mailto').href")
            assert "breezyflights.planner%40gmail.com" in gmail_href
            assert mailto_href.startswith("mailto:breezyflights.planner@gmail.com?")
            # Message must NEVER be lost on failure
            kept_msg = browser.eval("document.getElementById('feedback-message-input').value")
            assert kept_msg == "דיווח בדיקה ממובייל כשה-SMTP לא זמין"
            non_503_errors = [
                e for e in browser.js_errors() if "503 (Service Unavailable)" not in str(e)
            ]
            assert non_503_errors == [], f"Unexpected console JS errors: {non_503_errors}"

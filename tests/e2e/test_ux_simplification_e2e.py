"""Requirement-driven opaque-box 4-tier Chrome CDP E2E suite for `breezyflights` UX simplification (`R1–R4`).

Design & Isolation Guarantees:
- Pure `pytest` functions ONLY (`def test_tier{1..4}_...()`), ZERO `unittest.TestCase` classes
  and ZERO `load_tests` hooks — keeps `tests/e2e/run_e2e.py` and `unittest discover` at exact `400` legacy tests.
- Isolated temporary SQLite DB via `M7TestEnv` — ZERO writes or mutations to `data/vacation_planner.db*`.
- Hardened `UxCDPSession(ChromeCDPSession)` — blocks all external network traffic (`elal.com`,
  `google.com`, `accounts.google.com`, `googleapis.com`, `fonts.googleapis.com`, `fonts.gstatic.com`),
  tracks `Network.requestWillBeSent`, enforces `external_requests == []` and `js_errors() == []`,
  and guarantees zero leaked Chrome processes (`try...finally` + `atexit`).
- Non-tautological assertions derived directly from `ORIGINAL_REQUEST.md` (`R1–R4`) and
  `PROJECT.md § Interface Contracts` (cross-checked against live API responses, `getComputedStyle`
  chromatic properties, and `getBoundingClientRect` geometry).
"""

from __future__ import annotations

import ast
import atexit
from decimal import Decimal, ROUND_HALF_UP
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sqlite3
import subprocess
from typing import Any, Iterator, Optional
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_RET,
    PESACH_DEP,
    PESACH_RET,
    ChromeCDPSession,
    M7TestEnv,
    toggle_calendar_via_ui,
)
from tests.e2e.prod_improvements.helpers import (
    assert_booking_modal_geometry,
    cdp_enable_touch,
    cdp_hover_selector,
    cdp_move_mouse,
    cdp_settle_and_assert_clean,
    set_bonus_inventory_timestamps,
    sync_dest_roundtrip,
    wait_spa_boot,
)
from tests.test_elal_tuesday_deal import FIXTURE_24_11_2026_TEXT

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_DB_SHA256 = "7ab3b5022820df872453b562db6214493d2b61c68d8f1c4e2d16a0005b85f00b"
EXPECTED_ARCH_PDF_SHA256 = "d09734beb214564130bbdee7f05d5b079c22ba0cf5fe15aadc17653394e26c9d"

# Tuesday deal 2027-01 window dates (FIXTURE_24_11_2026_TEXT period 2: 01.01.27-31.01.27)
TUESDAY_JAN_START_DEP = "2027-01-01"
TUESDAY_JAN_START_RET = "2027-01-06"
TUESDAY_JAN_MID_DEP = "2027-01-10"
TUESDAY_JAN_MID_RET = "2027-01-17"
TUESDAY_DEC_DEP = "2026-12-20"
TUESDAY_DEC_RET = "2026-12-25"
JFK_RT_DEP = "2027-06-01"
JFK_RT_RET = "2027-06-08"
ONE_NIGHT_DEP = "2027-05-03"
ONE_NIGHT_RET = "2027-05-04"
YOM_KIPPUR_NEXT_DEP = "2027-10-11"
YOM_KIPPUR_NEXT_RET = "2027-10-15"

_ACTIVE_BROWSERS: list["UxCDPSession"] = []
_EXTERNAL_BLOCKED_URLS = [
    "*fonts.googleapis.com*",
    "*fonts.gstatic.com*",
    "*elal.com*",
    "*google.com*",
    "*accounts.google.com*",
    "*googleapis.com*",
]

_HEBREW_RE = re.compile(r"[\u0590-\u05FF]+")
_RGB_RE = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)")
_IATA_FRONT_RE = re.compile(r"\b(?:[A-Z]{3}|LY\d+)\b")


@atexit.register
def _cleanup_any_stray_browsers() -> None:
    """Failsafe process cleanup so interrupted runs never leak headless Chrome processes."""
    for br in list(_ACTIVE_BROWSERS):
        try:
            br.close()
        except Exception:
            pass
    _ACTIVE_BROWSERS.clear()


class UxCDPSession(ChromeCDPSession):
    """Hardened ChromeCDPSession with external-network blocking, hover, and mobile viewport helpers."""

    _KEYS = {
        **ChromeCDPSession._KEYS,
        " ": ("Space", 32),
        "Space": ("Space", 32),
        "ArrowDown": ("ArrowDown", 40),
        "ArrowUp": ("ArrowUp", 38),
    }

    def __init__(self, *, width: int = 1440, height: int = 900) -> None:
        self.external_requests: list[str] = []
        super().__init__(width=width, height=height)
        _ACTIVE_BROWSERS.append(self)
        self.call("Network.setBlockedURLs", {"urls": _EXTERNAL_BLOCKED_URLS})

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self in _ACTIVE_BROWSERS:
                _ACTIVE_BROWSERS.remove(self)

    def _handle_event(self, ev: dict[str, Any]) -> None:
        if ev.get("method") == "Network.requestWillBeSent":
            url = str(((ev.get("params") or {}).get("request") or {}).get("url") or "")
            if url and not url.startswith(
                ("http://127.0.0.1:", "http://localhost:", "about:", "data:", "blob:")
            ):
                if "fonts.googleapis.com" not in url and "fonts.gstatic.com" not in url:
                    self.external_requests.append(url)
        super()._handle_event(ev)

    def reset_for_test(
        self,
        base_url: str,
        *,
        width: int = 1440,
        height: int = 900,
        mobile: bool = False,
        dpr: int = 1,
    ) -> None:
        """Reset cookies, storage, mouse hover, viewport, touch emulation, JS errors, and network log."""
        self.clear_cookies()
        self.external_requests.clear()
        self.set_viewport(width, height, mobile=mobile, dpr=dpr)
        cdp_enable_touch(self, enabled=mobile)
        try:
            self.unhover(after_ms=40)
        except Exception:
            pass
        self.navigate(f"{base_url}/")
        self.eval(
            """
            (() => {
              try { localStorage.clear(); sessionStorage.clear(); } catch (_) {}
              try {
                if (window.caches && typeof window.caches.keys === 'function') {
                  window.caches.keys().then((ks) => ks.forEach((k) => window.caches.delete(k))).catch(() => {});
                }
              } catch (_) {}
              return true;
            })()
            """
        )
        self.clear_js_errors()
        self.external_requests.clear()

    def switch_viewport(
        self,
        width: int,
        height: int,
        *,
        mobile: bool = False,
        dpr: int = 1,
    ) -> None:
        self.set_viewport(width, height, mobile=mobile, dpr=dpr)
        cdp_enable_touch(self, enabled=mobile)
        self.pump(250)

    def hover(self, selector: str, after_ms: int = 220) -> None:
        cdp_hover_selector(self, selector, after_ms=after_ms)

    def unhover(self, after_ms: int = 160) -> None:
        cdp_move_mouse(self, 4, 4, after_ms=after_ms)


class UxHoverDesktopSession(UxCDPSession):
    """Desktop with a mouse: answers `(hover: hover) and (pointer: fine)`, which headless Chrome here does not by default."""

    EXTRA_CHROME_ARGS = ChromeCDPSession.HOVER_DESKTOP_CHROME_ARGS


def seed_standard_ux_inventory(
    env: M7TestEnv,
    *,
    stale_age_hours: float = 1.5,
    with_tuesday_deal: bool = True,
) -> None:
    """Seed deterministic, collision-free bonus inventory in isolated temp DB.

    Inventory coverage:
    - FCO (CLEAN_DEP..CLEAN_RET): 2-way bonus (`2+` / `2+`, green)
    - ATH (CLEAN_DEP..CLEAN_RET): outbound-only bonus (`2+` / `0`, orange-gold + grey dashed return)
    - LCA (CLEAN_DEP..CLEAN_RET): inbound-only bonus (`0` / `2+`, orange-gold + grey dashed outbound)
    - LHR out + LTN in (CLEAN_DEP..CLEAN_RET): same-city Open-Jaw (`2+` each)
    - FCO (PESACH_DEP..PESACH_RET): Pesach holiday calendar direct search (`2+` / `2+`)
    - WAW & CDG (PAR metro) inside Tuesday deal window (2027-01-01..06 & 2027-01-10..17, plus WAW Dec)
    - MAD intentionally unseeded (0 bonus rows) for empty-result boundary testing
    """
    guest = env.make_guest_client()
    env.clear_all_bonus_rows()

    assert (
        env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code
        == 200
    )
    assert (
        env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ=0, client=guest).status_code
        == 200
    )
    assert (
        sync_dest_roundtrip(env, "LCA", CLEAN_DEP, CLEAN_RET, out_econ=0, in_econ="2+", client=guest).status_code
        == 200
    )
    assert (
        env.sync_flights(
            [
                env.flight_row("LHR", CLEAN_DEP, "OUTBOUND", economy_seats="2+"),
                env.flight_row("LTN", CLEAN_RET, "INBOUND", economy_seats="2+"),
            ],
            destinations=["LHR", "LTN"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            client=guest,
        ).status_code
        == 200
    )
    assert (
        env.sync_flights(
            [
                env.flight_row("JFK", CLEAN_DEP, "OUTBOUND", economy_seats="2+"),
                env.flight_row("EWR", CLEAN_RET, "INBOUND", economy_seats="2+"),
            ],
            destinations=["JFK", "EWR"],
            start_date=CLEAN_DEP,
            end_date=CLEAN_RET,
            client=guest,
        ).status_code
        == 200
    )
    assert (
        env.sync_roundtrip("JFK", JFK_RT_DEP, JFK_RT_RET, out_econ="2+", in_econ="2+", client=guest).status_code
        == 200
    )
    assert (
        sync_dest_roundtrip(
            env,
            "ATH",
            ONE_NIGHT_DEP,
            ONE_NIGHT_RET,
            out_econ="2+",
            in_econ="2+",
            reconcile_first=False,
            client=guest,
        ).status_code
        == 200
    )
    assert (
        env.sync_flights(
            [
                env.flight_row("FCO", YOM_KIPPUR_NEXT_DEP, "OUTBOUND", economy_seats="2+"),
                env.flight_row(
                    "FCO",
                    YOM_KIPPUR_NEXT_RET,
                    "INBOUND",
                    economy_seats="2+",
                    dep_time="07:30",
                    arr_time="11:55",
                ),
            ],
            destinations=["FCO"],
            start_date=YOM_KIPPUR_NEXT_DEP,
            end_date=YOM_KIPPUR_NEXT_RET,
            client=guest,
        ).status_code
        == 200
    )
    assert (
        env.sync_roundtrip("FCO", PESACH_DEP, PESACH_RET, out_econ="2+", in_econ="2+", client=guest).status_code
        == 200
    )
    # Tuesday deal destinations (WAW and PAR -> CDG) for both period-start auto-prefill & mid-Jan window
    assert (
        sync_dest_roundtrip(
            env,
            "WAW",
            TUESDAY_DEC_DEP,
            TUESDAY_DEC_RET,
            out_econ="2+",
            in_econ="2+",
            reconcile_first=False,
            client=guest,
        ).status_code
        == 200
    )
    assert (
        sync_dest_roundtrip(
            env,
            "WAW",
            TUESDAY_JAN_START_DEP,
            TUESDAY_JAN_START_RET,
            out_econ="2+",
            in_econ="2+",
            reconcile_first=False,
            client=guest,
        ).status_code
        == 200
    )
    assert (
        sync_dest_roundtrip(
            env,
            "WAW",
            TUESDAY_JAN_MID_DEP,
            TUESDAY_JAN_MID_RET,
            out_econ="2+",
            in_econ="2+",
            reconcile_first=False,
            client=guest,
        ).status_code
        == 200
    )
    assert (
        sync_dest_roundtrip(
            env,
            "CDG",
            TUESDAY_JAN_START_DEP,
            TUESDAY_JAN_START_RET,
            out_econ="2+",
            in_econ="2+",
            reconcile_first=False,
            client=guest,
        ).status_code
        == 200
    )
    assert (
        sync_dest_roundtrip(
            env,
            "CDG",
            TUESDAY_JAN_MID_DEP,
            TUESDAY_JAN_MID_RET,
            out_econ="2+",
            in_econ="2+",
            reconcile_first=False,
            client=guest,
        ).status_code
        == 200
    )

    set_bonus_inventory_timestamps(env.db_path, age_hours=stale_age_hours, expires_in_hours=168.0)

    if with_tuesday_deal:
        resp = guest.post(
            "/api/v1/elal-tuesday-deal/sync",
            json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
        )
        assert resp.status_code == 200, f"Tuesday deal sync failed: {resp.status_code} {resp.json()}"


_INITIAL_FAMILY_PROFILE = {
    "adults_count": 2,
    "matmid_points_balance": 200000,
    "has_flycard": True,
    "children": [
        {"child_name": "נועם", "child_age_years": 10},
        {"child_name": "מאיה", "child_age_years": 7},
    ],
}
_INITIAL_COUPLE_PROFILE = {
    "adults_count": 2,
    "matmid_points_balance": 0,
    "has_flycard": False,
    "children": [],
}


def _reset_ux_env_mutable_state(ux_env: dict[str, Any]) -> None:
    """Fast per-test state reset on the isolated temp DB so every test & tier runs independently in any order."""
    env: M7TestEnv = ux_env["env"]
    for key in ("user_family", "user_zero_pts_no_kids", "admin"):
        cli = ux_env[key]
        fav_resp = cli.get("/api/v1/favorites")
        if fav_resp.status_code == 200:
            fav_data = fav_resp.json() or {}
            items = fav_data.get("favorites") or fav_data.get("items") or []
            for item in items:
                fid = item.get("id")
                if fid:
                    cli.delete(f"/api/v1/favorites/{fid}")
        al_resp = cli.get("/api/v1/alerts")
        if al_resp.status_code == 200:
            al_data = al_resp.json() or {}
            for al in al_data.get("alerts") or []:
                aid = al.get("id")
                if aid:
                    cli.delete(f"/api/v1/alerts/{aid}")
    ux_env["user_family"].put("/api/v1/profile", json=_INITIAL_FAMILY_PROFILE)
    ux_env["user_zero_pts_no_kids"].put("/api/v1/profile", json=_INITIAL_COUPLE_PROFILE)
    set_bonus_inventory_timestamps(env.db_path, age_hours=1.5, expires_in_hours=168.0)


@pytest.fixture(scope="module")
def ux_env() -> Iterator[dict[str, Any]]:
    """Single isolated temp-DB HTTP server + pre-created guest, regular, family, and admin clients."""
    with M7TestEnv(admin_email="admin.ux@gmail.com") as env:
        user_family, _ = env.make_user_client(
            "family.ux@gmail.com",
            display_name="משפחת בדיקה",
            profile=dict(_INITIAL_FAMILY_PROFILE),
        )
        user_zero_pts_no_kids, _ = env.make_user_client(
            "couple.ux@gmail.com",
            display_name="זוג בדיקה",
            profile=dict(_INITIAL_COUPLE_PROFILE),
        )
        admin_cli, _ = env.make_admin_client()
        seed_standard_ux_inventory(env, stale_age_hours=1.5, with_tuesday_deal=True)
        base_url, port = env.start_live_server()
        yield {
            "env": env,
            "base_url": base_url,
            "port": port,
            "user_family": user_family,
            "user_zero_pts_no_kids": user_zero_pts_no_kids,
            "admin": admin_cli,
        }


@pytest.fixture(scope="module")
def _shared_browser() -> Iterator[UxCDPSession]:
    browser = UxCDPSession(width=1440, height=900)
    try:
        yield browser
    finally:
        browser.close()


@pytest.fixture(scope="function")
def browser(ux_env: dict[str, Any], _shared_browser: UxCDPSession) -> Iterator[UxCDPSession]:
    """Per-test isolated browser & mutable temp-DB state with guaranteed clean teardown."""
    _reset_ux_env_mutable_state(ux_env)
    _shared_browser.reset_for_test(ux_env["base_url"], width=1440, height=900, mobile=False)
    try:
        yield _shared_browser
    finally:
        _shared_browser.clear_cookies()
        _shared_browser.switch_viewport(1440, 900, mobile=False, dpr=1)
        _reset_ux_env_mutable_state(ux_env)


@pytest.fixture()
def hover_browser(ux_env: dict[str, Any]) -> Iterator[UxCDPSession]:
    """A separate Chrome that reports a mouse, for the desktop compact card layout (`.is-desk-compact`)."""
    _reset_ux_env_mutable_state(ux_env)
    session = UxHoverDesktopSession(width=1440, height=900)
    try:
        session.reset_for_test(ux_env["base_url"], width=1440, height=900, mobile=False)
        yield session
    finally:
        session.close()
        _reset_ux_env_mutable_state(ux_env)


def _parse_google_flights_url(href: str, *, context: str = "") -> tuple[str, dict[str, list[str]]]:
    """Parse and validate a Google Flights pre-filled link, returning `(q_query, query_params)`."""
    assert href.startswith("https://www.google.com/travel/flights"), (
        f"[{context}] Invalid Google Flights URL: {href!r}"
    )
    parsed = urlsplit(href)
    params = parse_qs(parsed.query)
    assert params.get("curr") == ["USD"], f"[{context}] Expected curr=USD in {href!r}, got {params}"
    assert params.get("gl") == ["IL"], f"[{context}] Expected gl=IL in {href!r}, got {params}"
    assert params.get("hl") == ["en"], f"[{context}] Expected hl=en in {href!r}, got {params}"
    q_vals = params.get("q") or []
    assert len(q_vals) == 1 and q_vals[0].strip(), f"[{context}] Missing q param in {href!r}: {params}"
    q_text = q_vals[0]
    assert "nonstop" in q_text.lower(), f"[{context}] Expected 'nonstop' in Google Flights q: {q_text!r}"
    assert "on EL AL" not in q_text, f"[{context}] Unexpected 'on EL AL' in Google Flights q: {q_text!r}"
    return q_text, params


# ===========================================================================
# Shared Opaque-Box Helpers & Oracles (NO legacy UI wrapper imports)
# ===========================================================================
def assert_browser_clean(browser: UxCDPSession, context: str = "") -> None:
    """Assert zero external network traffic and zero uncaught JS/console errors."""
    assert browser.external_requests == [], (
        f"[{context}] Unexpected external network requests: {browser.external_requests}"
    )
    errs = browser.js_errors()
    assert errs == [], f"[{context}] Uncaught JS/console errors: {errs}"


def _parse_rgb(color_str: str) -> tuple[int, int, int]:
    m = _RGB_RE.search(color_str or "")
    assert m is not None, f"Could not parse RGB color from {color_str!r}"
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def _is_soft_green_bg(color_str: str) -> bool:
    r, g, b = _parse_rgb(color_str)
    return g > r and g > b and (g - r) >= 8 and g >= 210


def _is_green_text(color_str: str) -> bool:
    r, g, b = _parse_rgb(color_str)
    return g > r and g >= 80


def _expected_rating_10(ctos100: Any, locale: str = "he") -> tuple[float, str]:
    """Authoritative 1-10 rating & tier word oracle from PROJECT.md § Interface Contracts #4."""
    try:
        raw = float(ctos100) if ctos100 not in (None, "") else 10.0
    except (TypeError, ValueError):
        raw = 10.0
    if raw == 0.0:
        raw = 10.0
    clamped = max(10.0, min(100.0, raw))
    score10 = float(
        Decimal(clamped / 10.0).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    )
    if score10 >= 8.0:
        word = "מעולה" if locale == "he" else "Excellent"
    elif score10 >= 6.5:
        word = "טוב מאוד" if locale == "he" else "Very Good"
    elif score10 >= 5.0:
        word = "טוב" if locale == "he" else "Good"
    else:
        word = "בסיסי" if locale == "he" else "Basic"
    return score10, word


def _visible_text_without_tooltips(browser: UxCDPSession, selector: str) -> str:
    """Return textContent of selector after removing hidden tooltip nodes."""
    return str(
        browser.eval(
            f"""
            (() => {{
              const el = document.querySelector({json.dumps(selector)});
              if (!el) return '';
              const clone = el.cloneNode(true);
              clone.querySelectorAll('.kpi-tooltip, .bf-hover-tip, [role="tooltip"], [hidden]').forEach((n) => n.remove());
              return clone.textContent.replace(/\\s+/g, ' ').trim();
            }})()
            """
        )
        or ""
    )


def _boot_page(
    browser: UxCDPSession,
    base_url: str,
    *,
    path: str = "/",
    width: int = 1440,
    height: int = 900,
    mobile: bool = False,
    dpr: int = 1,
    client: Any = None,
    expected_email: Optional[str] = None,
    clear_storage: bool = True,
) -> None:
    browser.clear_cookies()
    browser.external_requests.clear()
    browser.switch_viewport(width, height, mobile=mobile, dpr=dpr)
    if client is not None:
        browser.inject_session_cookie(base_url, client)
    url = f"{base_url.rstrip('/')}{path}"
    browser.navigate(url)
    if clear_storage:
        browser.eval("try { localStorage.clear(); sessionStorage.clear(); } catch (_) {} true")
        browser.navigate(url)
    wait_spa_boot(browser, expected_email=expected_email)
    browser.clear_js_errors()


def _wait_tuesday_strip_state(browser: UxCDPSession, expected_state: str = "active") -> None:
    browser.wait_until(
        f"(() => {{ const s = document.getElementById('tuesday-deal-strip'); "
        f"return Boolean(s && s.getAttribute('data-tuesday-state') === {json.dumps(expected_state)}); }})()",
        f"#tuesday-deal-strip state == {expected_state}",
        timeout_ms=15000,
    )
    browser.pump(250)


def _switch_locale_via_ui(browser: UxCDPSession, target_locale: str, *, is_mobile: bool) -> None:
    """Switch UI language via the real menu (Desktop `#btn-desktop-menu` or Mobile `#btn-mobile-dock-more`)."""
    expected_dir = "ltr" if target_locale == "en" else "rtl"
    if browser.eval("document.documentElement.lang") == target_locale:
        assert browser.eval("document.documentElement.dir") == expected_dir
        return
    if is_mobile:
        browser.real_click("#btn-mobile-dock-more", after_ms=250)
        browser.wait_until(
            "window.__fvpTest.vis('#mobile-more-sheet') && window.__fvpTest.vis('#btn-mobile-more-locale')",
            "#mobile-more-sheet open with locale toggle",
            timeout_ms=8000,
        )
        browser.real_click("#btn-mobile-more-locale", after_ms=300)
    else:
        browser.real_click("#btn-desktop-menu", after_ms=250)
        browser.wait_until(
            "window.__fvpTest.vis('#desktop-menu-dropdown') && window.__fvpTest.vis('#btn-toggle-locale')",
            "#desktop-menu-dropdown open with locale toggle",
            timeout_ms=8000,
        )
        browser.real_click("#btn-toggle-locale", after_ms=300)
    browser.wait_until(
        f"document.documentElement.lang === {json.dumps(target_locale)} && "
        f"document.documentElement.dir === {json.dumps(expected_dir)}",
        f"locale switch to {target_locale} ({expected_dir})",
        timeout_ms=8000,
    )
    browser.pump(250)


def _set_date_value(browser: UxCDPSession, selector: str, iso_date: str) -> None:
    ok = browser.eval(
        f"""
        (() => {{
          const el = document.querySelector({json.dumps(selector)});
          if (!el) return false;
          el.value = {json.dumps(iso_date)};
          el.dispatchEvent(new Event('input', {{bubbles: true}}));
          el.dispatchEvent(new Event('change', {{bubbles: true}}));
          return el.value === {json.dumps(iso_date)};
        }})()
        """
    )
    assert ok is True, f"Failed to set date input {selector} to {iso_date}"
    browser.pump(120)


def _select_destinations_via_picker(browser: UxCDPSession, codes: list[str]) -> None:
    """Select destination codes via the real `#btn-dest-picker-toggle` UI popover."""
    normalized = [str(c).strip().upper() for c in codes if str(c).strip()]
    assert normalized, "Destination codes list must not be empty"

    browser.real_click("#btn-dest-picker-toggle", after_ms=250)
    browser.wait_until(
        "window.__fvpTest.vis('#dest-picker-popover')",
        "#dest-picker-popover visible",
        timeout_ms=8000,
    )
    # Clear destination filter input if non-empty so all options are present in live DOM
    if browser.vis("#input-dest-filter"):
        cur_filter = str(browser.eval("document.getElementById('input-dest-filter')?.value || ''"))
        if cur_filter:
            browser.real_replace_value("#input-dest-filter", "")
            browser.pump(120)

    # Always reset to ANYWHERE first (works whether clicking quick chip, option button, or legacy checkbox)
    reset_ok = browser.eval(
        """
        (() => {
          const opt = document.querySelector('#dest-picker-popover .dest-option-row[data-dest-option="ANYWHERE"]');
          if (opt) {
            if (opt.getAttribute('aria-selected') !== 'true') opt.click();
            return true;
          }
          const chip = document.querySelector(
            '#dest-picker-popover .dest-quick-chip[data-dest-quick="ANYWHERE"], ' +
            '.dest-quick-chips button[data-dest-quick="ANYWHERE"], ' +
            '.dest-quick-chips button[data-dest-code="ANYWHERE"], ' +
            '.dest-quick-chips button[data-code="ANYWHERE"]'
          );
          if (chip) { chip.click(); return true; }
          const cb = document.querySelector('#dest-picker-popover input[type="checkbox"][value="ANYWHERE"]');
          if (cb) { if (!cb.checked) cb.click(); return true; }
          return false;
        })()
        """
    )
    assert reset_ok is True, "Could not select/reset ANYWHERE inside #dest-picker-popover"
    browser.pump(150)

    if normalized != ["ANYWHERE"]:
        # Re-query live DOM for each requested code because clicking an option re-renders listEl.innerHTML
        for code in normalized:
            clicked = browser.eval(
                f"""
                (() => {{
                  const code = {json.dumps(code)};
                  const rows = Array.from(document.querySelectorAll('#dest-picker-popover .dest-option-row[data-dest-option]'));
                  const row = rows.find((el) => String(el.getAttribute('data-dest-option') || '').trim().toUpperCase() === code);
                  if (row) {{
                    if (row.getAttribute('aria-selected') !== 'true') row.click();
                    return true;
                  }}
                  const chips = Array.from(document.querySelectorAll('#dest-picker-popover .dest-quick-chip[data-dest-quick]'));
                  const chip = chips.find((el) => String(el.getAttribute('data-dest-quick') || '').trim().toUpperCase() === code);
                  if (chip) {{
                    if (!chip.classList.contains('active')) chip.click();
                    return true;
                  }}
                  const cbs = Array.from(document.querySelectorAll('#dest-picker-popover input[type="checkbox"]'));
                  const cb = cbs.find((el) => String(el.value || '').trim().toUpperCase() === code);
                  if (cb) {{
                    if (!cb.checked) cb.click();
                    return true;
                  }}
                  return false;
                }})()
                """
            )
            assert clicked is True, f"Destination option {code!r} not found inside #dest-picker-popover"
            browser.pump(120)

    browser.pump(180)
    if browser.vis("#dest-picker-popover"):
        browser.real_key("Escape", after_ms=180)
    if browser.vis("#dest-picker-popover"):
        browser.real_click("#btn-dest-picker-toggle", after_ms=180)

    selected_vals = browser.eval(
        "Array.from(document.getElementById('select-destination')?.selectedOptions || []).map((o) => String(o.value || '').trim().toUpperCase())"
    )
    assert sorted(set(selected_vals)) == sorted(set(normalized)), (
        f"#select-destination mismatch after picker selection: requested={normalized}, actual={selected_vals}"
    )


def _install_search_observer(browser: UxCDPSession) -> None:
    """Install a read-only `window.fetch` observer capturing `/api/v1/vacations/search` calls & JSON payloads."""
    browser.eval(
        """
        (() => {
          if (!window.__uxOrigFetch) {
            window.__uxOrigFetch = window.fetch.bind(window);
          }
          window.__uxSearchCalls = 0;
          window.__uxLastSearchPayload = null;
          window.__uxLastSearchRequest = null;
          window.fetch = async function(input, init) {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            if (url.includes('/api/v1/vacations/search')) {
              window.__uxSearchCalls += 1;
              try {
                window.__uxLastSearchRequest = init && init.body ? JSON.parse(String(init.body)) : null;
              } catch (_) {}
              const resp = await window.__uxOrigFetch(input, init);
              try {
                window.__uxLastSearchPayload = await resp.clone().json();
              } catch (_) {}
              return resp;
            }
            return window.__uxOrigFetch(input, init);
          };
          return true;
        })()
        """
    )


def _ensure_mobile_search_tab(browser: UxCDPSession) -> None:
    """On mobile viewports, return `#dashboard-shell` to `data-mobile-tab='search'` so `#zone-search` is visible."""
    if not browser.vis("#btn-mobile-dock-search"):
        return
    needs_switch = bool(
        browser.eval(
            """
            (() => {
              const shell = document.getElementById('dashboard-shell');
              const tab = shell ? shell.getAttribute('data-mobile-tab') : null;
              return tab !== 'search' || !window.__fvpTest.vis('#zone-search');
            })()
            """
        )
    )
    if needs_switch:
        browser.real_click("#btn-mobile-dock-search", after_ms=250)
        browser.wait_until(
            "document.getElementById('dashboard-shell')?.getAttribute('data-mobile-tab') === 'search' && "
            "window.__fvpTest.vis('#zone-search')",
            "mobile search tab active and #zone-search visible",
            timeout_ms=6000,
        )


def _expand_all_proposals_if_paginated(browser: UxCDPSession) -> bool:
    """Click `.btn-feed-toggle` ONLY when visible in expand state (never when already showing collapse state)."""
    if not browser.vis(".btn-feed-toggle"):
        return False
    toggle_info = browser.eval(
        """
        (() => {
          const btn = document.querySelector('.btn-feed-toggle');
          if (!btn) return {canExpand: false, count: 0, text: ''};
          const txt = (btn.textContent || '').replace(/\\s+/g, ' ').trim();
          const lower = txt.toLowerCase();
          const isCollapse = txt.includes('▴') || txt.includes('בלבד') || lower.includes('only');
          const count = document.querySelectorAll('#proposals-container .proposal-card').length;
          return {canExpand: !isCollapse, count, text: txt};
        })()
        """
    )
    if not (isinstance(toggle_info, dict) and toggle_info.get("canExpand")):
        return False
    before_count = int(toggle_info.get("count") or 0)
    browser.real_click(".btn-feed-toggle", after_ms=260)
    browser.wait_until(
        f"document.querySelectorAll('#proposals-container .proposal-card').length > {before_count}",
        f"paginated proposals expanded beyond {before_count}",
        timeout_ms=8000,
    )
    return True


def _run_specific_dates_search(
    browser: UxCDPSession,
    *,
    dep_date: str = CLEAN_DEP,
    ret_date: str = CLEAN_RET,
    dest_codes: Optional[list[str]] = None,
    expect_cards: bool = True,
    is_mobile: bool = False,
) -> dict[str, Any]:
    """Run a real specific-dates search via UI controls and return the captured live API JSON payload."""
    if is_mobile:
        _ensure_mobile_search_tab(browser)

    if browser.vis("#tab-mode-specific"):
        is_selected = browser.eval(
            "document.getElementById('tab-mode-specific')?.getAttribute('aria-selected') === 'true'"
        )
        if not is_selected:
            browser.real_click("#tab-mode-specific", after_ms=220)

    _set_date_value(browser, "#input-dep-date", dep_date)
    _set_date_value(browser, "#input-ret-date", ret_date)

    if dest_codes is not None:
        _select_destinations_via_picker(browser, dest_codes)

    _install_search_observer(browser)
    browser.real_click("#btn-run-search", after_ms=300)

    browser.wait_until(
        "window.__uxSearchCalls >= 1 && window.__uxLastSearchPayload !== null",
        "POST /api/v1/vacations/search response",
        timeout_ms=15000,
    )
    if expect_cards:
        browser.wait_until(
            "document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
            "at least 1 rendered .proposal-card",
            timeout_ms=12000,
        )
    else:
        browser.pump(450)
    payload = browser.eval("window.__uxLastSearchPayload")
    assert isinstance(payload, dict), f"Expected JSON dict from search API, got {payload!r}"
    return payload


def _read_profile_children_count(browser: UxCDPSession) -> int:
    """Read current children count from `#prof-children-display` / `#children-list-container` in `#zone-profile`."""
    return int(
        browser.eval(
            """
            (() => {
              const cntEl = document.querySelector('#prof-children-display, #prof-children-count, [data-children-count]');
              if (cntEl) {
                const raw = (cntEl.value !== undefined && cntEl.value !== null && String(cntEl.value).trim() !== '')
                  ? String(cntEl.value).trim()
                  : String(cntEl.textContent || '').trim();
                const m = raw.match(/\\d+/);
                if (m) return Number(m[0]);
              }
              const byCompact = document.querySelectorAll('#children-list-container .compact-profile-item').length;
              if (byCompact > 0) return byCompact;
              const byAge = document.querySelectorAll('#children-list-container [data-child-age]').length;
              if (byAge > 0) return byAge;
              const byLegacy = document.querySelectorAll('#prof-children-list .child-row, #zone-profile [data-child-row]').length;
              return byLegacy;
            })()
            """
        )
    )


def _set_travelers_via_profile_sheet(
    browser: UxCDPSession,
    *,
    adults: Optional[int] = None,
    children: Optional[int] = None,
    matmid: Optional[int] = None,
) -> None:
    """Update traveler counts using real clicks on the `44px+` stepper buttons inside `#zone-profile`."""
    _ensure_mobile_search_tab(browser)
    browser.real_click("#btn-open-profile-sheet", after_ms=250)
    browser.wait_until("window.__fvpTest.vis('#zone-profile')", "#zone-profile open", timeout_ms=8000)

    if adults is not None:
        for _ in range(10):
            cur = int(
                browser.eval(
                    "Number(document.getElementById('prof-adults-count')?.value || "
                    "document.getElementById('prof-adults-count')?.textContent || 2)"
                )
            )
            if cur == adults:
                break
            btn = ".btn-stepper-adults-plus" if cur < adults else ".btn-stepper-adults-minus"
            browser.real_click(btn, after_ms=120)
        final_adults = int(
            browser.eval(
                "Number(document.getElementById('prof-adults-count')?.value || "
                "document.getElementById('prof-adults-count')?.textContent || 0)"
            )
        )
        assert final_adults == adults, f"Expected adults={adults} after stepper clicks, got {final_adults}"

    if children is not None:
        for _ in range(10):
            cur_kids = _read_profile_children_count(browser)
            if cur_kids == children:
                break
            btn = ".btn-stepper-children-plus" if cur_kids < children else ".btn-stepper-children-minus"
            browser.real_click(btn, after_ms=140)
        final_kids = _read_profile_children_count(browser)
        assert final_kids == children, f"Expected children={children} after stepper clicks, got {final_kids}"

    if matmid is not None:
        if not browser.vis("#prof-matmid-points"):
            browser.real_click("#profile-matmid-details summary, #profile-matmid-details > button", after_ms=200)
        browser.wait_until("window.__fvpTest.vis('#prof-matmid-points')", "#prof-matmid-points visible", timeout_ms=5000)
        browser.real_replace_value("#prof-matmid-points", str(matmid))

    apply_sel = "#btn-apply-profile-sheet" if browser.vis("#btn-apply-profile-sheet") else "#btn-close-profile-sheet"
    browser.real_click(apply_sel, after_ms=280)
    browser.wait_until("!window.__fvpTest.vis('#zone-profile')", "#zone-profile closed", timeout_ms=8000)
    # On mobile, `#btn-apply-profile-sheet` switches to `results`; return to `search` so callers can continue configuring `#zone-search`.
    _ensure_mobile_search_tab(browser)


def _assert_zero_hebrew_in_visible_text(
    browser: UxCDPSession,
    selector: str = "body",
    context: str = "",
    *,
    allowed_tokens: tuple[str, ...] = (),
) -> None:
    """Assert zero Hebrew characters appear in visible UI text (excluding the explicit language switch button)."""
    text = str(
        browser.eval(
            f"""
            (() => {{
              const root = document.querySelector({json.dumps(selector)});
              if (!root) return '';
              const skipIds = new Set(['btn-toggle-locale', 'btn-mobile-more-locale']);
              const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
              const out = [];
              let node;
              while ((node = walker.nextNode())) {{
                const val = (node.nodeValue || '').trim();
                if (!val) continue;
                const el = node.parentElement;
                if (!el) continue;
                if (el.closest('script, style, noscript, template')) continue;
                let cur = el;
                let hidden = false;
                let isLocaleBtn = false;
                while (cur && cur !== document.documentElement) {{
                  if (skipIds.has(cur.id)) {{ isLocaleBtn = true; break; }}
                  if (cur.hidden || cur.getAttribute('aria-hidden') === 'true') {{ hidden = true; break; }}
                  const st = getComputedStyle(cur);
                  if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) {{
                    hidden = true;
                    break;
                  }}
                  cur = cur.parentElement;
                }}
                if (hidden || isLocaleBtn) continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 && r.height === 0) continue;
                out.push(val);
              }}
              return out.join(' ');
            }})()
            """
        )
        or ""
    )
    allowed_set = set(allowed_tokens)
    leaks = [tok for tok in _HEBREW_RE.findall(text) if tok not in allowed_set]
    assert leaks == [], f"[{context}] Hebrew text leaked into English LTR UI ({selector}): {leaks[:10]}"


def _find_card_index_by_dest_name(browser: UxCDPSession, substrs: list[str]) -> int:
    """Return 0-based index of first `.proposal-card` matching city text or explicit IATA attributes/booking hrefs.

    Never scans raw `innerHTML` (which would falsely match class names such as `weATHer` for `ATH`).
    Automatically expands `.btn-feed-toggle` once if paginated proposals hide the target card.
    """
    iata_needles = [s.strip() for s in substrs if re.fullmatch(r"[A-Z]{3}", s.strip())]
    text_needles = [s.strip().lower() for s in substrs if s.strip() and not re.fullmatch(r"[A-Z]{3}", s.strip())]

    def _search_cards() -> Any:
        return browser.eval(
            f"""
            (() => {{
              const iataNeedles = {json.dumps(iata_needles)};
              const textNeedles = {json.dumps(text_needles)};
              const explicitAttrs = [
                'data-destination-iata',
                'data-dest-iata',
                'data-destination',
                'data-iata',
                'data-return-origin-iata',
              ];
              const cards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
              if (iataNeedles.length > 0) {{
                const byAttr = cards.findIndex((c) => {{
                  const destAttr = (c.getAttribute('data-destination-iata') || '').trim().toUpperCase();
                  return iataNeedles.includes(destAttr);
                }});
                if (byAttr >= 0) return byAttr;
              }}
              return cards.findIndex((c) => {{
                const titleTxt = (c.querySelector('.proposal-dest-title')?.textContent || '').toLowerCase();
                if (textNeedles.some((n) => titleTxt.includes(n))) return true;
                const txt = (c.textContent || '').toLowerCase();
                if (textNeedles.some((n) => new RegExp('(^|[^a-z])' + n.replace(/[.*+?^${{}}()|[\\]\\\\]/g, '\\\\$&') + '($|[^a-z])', 'i').test(txt))) return true;
                if (iataNeedles.length === 0) return false;
                const attrNodes = [c, ...Array.from(c.querySelectorAll(explicitAttrs.map((a) => '[' + a + ']').join(',')))];
                for (const code of iataNeedles) {{
                  for (const node of attrNodes) {{
                    for (const attr of explicitAttrs) {{
                      const val = (node.getAttribute(attr) || '').trim().toUpperCase();
                      if (val === code) return true;
                    }}
                  }}
                  const wordRe = new RegExp('\\\\b' + code + '\\\\b');
                  const links = Array.from(c.querySelectorAll('a.btn-elal-book'));
                  for (const link of links) {{
                    const rawHref = link.getAttribute('href') || '';
                    let decodedHref = rawHref;
                    try {{ decodedHref = decodeURIComponent(rawHref); }} catch (_e) {{}}
                    if (wordRe.test(decodedHref)) return true;
                    for (const a of Array.from(link.attributes)) {{
                      if (a.name.startsWith('data-') && wordRe.test((a.value || '').toUpperCase())) return true;
                    }}
                  }}
                }}
                return false;
              }});
            }})()
            """
        )

    idx = _search_cards()
    if (not isinstance(idx, int) or idx < 0) and _expand_all_proposals_if_paginated(browser):
        idx = _search_cards()
    assert isinstance(idx, int) and idx >= 0, (
        f"No .proposal-card matched {substrs!r}; found cards: "
        f"{browser.eval('Array.from(document.querySelectorAll(\"#proposals-container .proposal-card\")).map(c => c.textContent.trim().slice(0, 80))')}"
    )
    return idx


# ===========================================================================
# Result-card redesign oracle: facts strip below the route, seat chips beside the dates, one-way points figure
# ===========================================================================
_CARD_POINTS_LABEL = {
    "he": "נקודות לכרטיס בונוס אחד (כיוון אחד)",
    "en": "Points for one bonus ticket (one way)",
}
_CARD_SEAT_UNIT = {"he": "בונוס", "en": "bonus"}
_CARD_PLAIN_FLIGHT = {"he": "טיסה רגילה", "en": "Regular flight"}
_ROUND_TRIP_WORDING = ("הלוך ושוב", "הלוך וחזור", "round trip", "round-trip", "roundtrip")
_COVERAGE_TO_DIR_ATTR = {"BOTH_DIRECTIONS": "both", "OUTBOUND_ONLY": "outbound", "INBOUND_ONLY": "inbound"}
_CARD_ITINERARY_FIELDS = (
    "min_points_per_bonus_ticket",
    "min_points_basis",
    "min_points_one_way",
    "outbound_bonus_seats",
    "inbound_bonus_seats",
    "outbound_bonus_seats_is_two_plus",
    "inbound_bonus_seats_is_two_plus",
)
# Selectors of the markup this redesign removed from every card.
_LEGACY_LANE_SEL = '.bonus-lanes, .bonus-lane, [class*="bonus-lane"]'
_LEGACY_BADGE_SEL = '.bonus-summary-badge, [class*="bonus-summary"], .bonus-direction-statement, .bonus-direction-badge'

_CARD_REDESIGN_AUDIT_JS = r"""
((rootSel, laneSel, badgeSel) => {
  const root = document.querySelector(rootSel);
  if (!root) return null;
  const r2 = (n) => Math.round(n * 100) / 100;
  const rect = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return {top: r2(r.top), bottom: r2(r.bottom), left: r2(r.left), right: r2(r.right), w: r2(r.width), h: r2(r.height)};
  };
  const vis = (el) => {
    if (!el) return false;
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0;
  };
  const txt = (el) => (el ? (el.textContent || '').replace(/\s+/g, ' ').trim() : '');
  return Array.from(root.querySelectorAll('.proposal-card')).map((card, idx) => {
    const main = card.querySelector('.proposal-pass-main');
    const stub = card.querySelector('.proposal-pass-stub');
    const route = card.querySelector('.boarding-route-bar');
    const strips = Array.from(card.querySelectorAll('.pass-facts-strip'));
    const strip = strips[0] || null;
    const pills = Array.from(card.querySelectorAll('.min-points-ticket'));
    const pill = pills[0] || null;
    const endpoints = Array.from(card.querySelectorAll('.boarding-route-bar .route-endpoint')).map((ep) => {
      const date = ep.querySelector('.route-date');
      const chips = Array.from(ep.querySelectorAll('.route-seat-chip'));
      const chip = chips[0] || null;
      const fl = ep.querySelector('.route-flight');
      const empty = ep.querySelector('.route-empty-leg');
      const emptyStatus = ep.querySelector('.route-empty-status');
      const alertBtn = ep.querySelector('.route-alert-trigger');
      return {
        isEnd: ep.classList.contains('route-endpoint-end'),
        rect: rect(ep),
        iso: date ? date.getAttribute('data-iso-date') : null,
        dateRect: rect(date),
        chipCount: chips.length,
        chip: chip ? {
          text: txt(chip),
          countText: txt(chip.querySelector('.route-seat-count')),
          direction: chip.getAttribute('data-direction'),
          seats: chip.getAttribute('data-seats'),
          twoPlus: chip.getAttribute('data-two-plus'),
          title: chip.getAttribute('title') || '',
          rect: rect(chip),
          visible: vis(chip),
          color: getComputedStyle(chip).color,
          bg: getComputedStyle(chip).backgroundColor,
          sharesDateLine: Boolean(date && chip.parentElement === date.parentElement),
        } : null,
        flight: fl ? {
          text: txt(fl),
          plain: fl.classList.contains('route-flight-plain'),
          visible: vis(fl),
          color: getComputedStyle(fl).color,
        } : null,
        emptyLeg: empty ? {
          visible: vis(empty),
          rect: rect(empty),
          statusText: emptyStatus ? (emptyStatus.innerText || '').replace(/\s+/g, ' ').trim() : '',
          hasAlertTrigger: Boolean(alertBtn && vis(alertBtn)),
        } : null,
      };
    });
    const front = card.cloneNode(true);
    front.querySelectorAll('.bf-details-drawer, .kpi-tooltip, .card-more-menu, [role="tooltip"], [hidden]').forEach((n) => n.remove());
    const stubPart = (sel) => {
      const all = Array.from(card.querySelectorAll(sel));
      const inStub = all.filter((el) => stub && stub.contains(el));
      return {total: all.length, inStub: inStub.length, visible: inStub.filter(vis).length, rects: inStub.map(rect)};
    };
    const owNarrowBox = main ? main.querySelector('.oneway-narrow-facts') : null;
    return {
      idx,
      compact: card.classList.contains('is-desk-compact'),
      factsStripClass: card.classList.contains('has-facts-strip'),
      isOneWay: card.getAttribute('data-oneway') === 'true',
      destIata: (card.getAttribute('data-destination-iata') || '').toUpperCase(),
      returnOriginIata: (card.getAttribute('data-return-origin-iata') || '').toUpperCase(),
      bonusDirections: card.getAttribute('data-bonus-directions'),
      strategy: card.getAttribute('data-strategy'),
      cardRect: rect(card),
      mainRect: rect(main),
      stubRect: rect(stub),
      routeRect: rect(route),
      laneCount: card.querySelectorAll(laneSel).length,
      badgeCount: card.querySelectorAll(badgeSel).length,
      chipTotal: card.querySelectorAll('.route-seat-chip').length,
      endpoints,
      stripCount: strips.length,
      strip: strip ? {
        rect: rect(strip),
        insideMain: Boolean(main && main.contains(strip)),
        isOneWay: strip.classList.contains('is-oneway-strip'),
        borderTopStyle: getComputedStyle(strip).borderTopStyle,
        children: Array.from(strip.children).map((c) => ({
          kind: c.getAttribute('data-kpi') || (c.getAttribute('data-oneway-fact') ? 'oneway-' + c.getAttribute('data-oneway-fact') : (c.classList.contains('min-points-ticket') ? 'points' : 'other:' + c.className)),
          rect: rect(c),
          visible: vis(c),
          hasDirectTooltip: Boolean(c.querySelector(':scope > .kpi-tooltip')),
        })),
      } : null,
      oneWayNarrowFacts: owNarrowBox ? {
        visible: vis(owNarrowBox),
        facts: Array.from(owNarrowBox.querySelectorAll('[data-oneway-fact]')).map((el) => el.getAttribute('data-oneway-fact')),
      } : null,
      stub: {
        rating: stubPart('.stub-ctos-badge'),
        weather: stubPart('.stub-weather-card'),
        book: stubPart('a.btn-elal-book[data-elal-book-link]'),
        kpiCells: stub ? stub.querySelectorAll('.kpi-cell').length : -1,
        kpiGrids: stub ? stub.querySelectorAll('.stub-kpi-grid').length : -1,
        pills: stub ? stub.querySelectorAll('.min-points-ticket').length : -1,
      },
      toggles: card.querySelectorAll('.bf-details-toggle').length,
      drawers: card.querySelectorAll('.bf-details-drawer').length,
      pillCount: pills.length,
      pill: pill ? {
        minPoints: pill.getAttribute('data-min-points'),
        scope: pill.getAttribute('data-scope'),
        source: pill.getAttribute('data-points-source'),
        label: txt(pill.querySelector('.stub-fare-label')),
        value: txt(pill.querySelector('.stub-fare-val')),
        text: txt(pill),
        rect: rect(pill),
        visible: vis(pill),
        inStrip: Boolean(pill.closest('.pass-facts-strip')),
        inStub: Boolean(pill.closest('.proposal-pass-stub')),
        inMain: Boolean(pill.closest('.proposal-pass-main')),
      } : null,
      frontText: txt(front),
      allText: txt(card),
      attrText: Array.from(card.querySelectorAll('[title], [aria-label]')).map((e) => (e.getAttribute('title') || '') + ' ' + (e.getAttribute('aria-label') || '')).join(' | '),
    };
  });
})
"""


def _is_muted_grey_text(color_str: str) -> bool:
    r, g, b = _parse_rgb(color_str)
    return max(r, g, b) - min(r, g, b) <= 45 and 70 <= min(r, g, b) and max(r, g, b) <= 180


def _card_redesign_audit(browser: UxCDPSession, root: str = "#proposals-container") -> list[dict[str, Any]]:
    """Measured facts about every `.proposal-card` under `root`: legacy markup counts, seat chips, strip, stub, points."""
    cards = browser.eval(
        f"({_CARD_REDESIGN_AUDIT_JS})({json.dumps(root)}, {json.dumps(_LEGACY_LANE_SEL)}, {json.dumps(_LEGACY_BADGE_SEL)})"
    )
    assert isinstance(cards, list), f"card audit found no root {root!r}: {cards!r}"
    return cards


def _itinerary_card_key(itinerary: dict[str, Any]) -> tuple[str, str, str, str, str]:
    dest = str(itinerary.get("destination_iata") or "").strip().upper()
    ret_origin = str(itinerary.get("return_origin_iata") or dest).strip().upper()
    coverage = str(itinerary.get("bonus_direction_coverage") or "").strip().upper()
    return (
        dest,
        ret_origin,
        str(itinerary.get("departure_date")),
        str(itinerary.get("return_date")),
        _COVERAGE_TO_DIR_ATTR.get(coverage, "none"),
    )


def _audited_card_key(card: dict[str, Any]) -> tuple[str, str, str, str, str]:
    eps = card["endpoints"]
    assert len(eps) == 2, f"card #{card['idx']} must have exactly two route endpoints: {eps}"
    return (card["destIata"], card["returnOriginIata"], str(eps[0]["iso"]), str(eps[1]["iso"]), str(card["bonusDirections"]))


def _index_api_itineraries(proposals: list[dict[str, Any]]) -> dict[tuple[str, str, str, str, str], dict[str, Any]]:
    """Map every API proposal to the key a rendered card carries (airports, dates, coverage)."""
    index: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    for prop in proposals:
        itinerary = prop.get("itinerary") or {}
        key = _itinerary_card_key(itinerary)
        prev = index.get(key)
        if prev is not None:
            differing = [f for f in _CARD_ITINERARY_FIELDS if prev.get(f) != itinerary.get(f)]
            assert differing == [], f"two API itineraries share the card key {key} but differ in {differing}"
        index[key] = itinerary
    return index


def _assert_redesigned_card(
    card: dict[str, Any],
    itinerary: dict[str, Any],
    *,
    layout: str,
    locale: str,
    has_kids: bool,
    ctx: str,
    allowed_hebrew: tuple[str, ...] = (),
) -> None:
    """One rendered card against the request, measured from bounding boxes and compared with its API itinerary.

    `layout`: `desk` (900px and up with a mouse), `wide` (900px and up, touch), `narrow` (below 900px).
    """
    assert layout in ("desk", "wide", "narrow") and locale in ("he", "en")
    where = f"[{ctx}] card #{card['idx']} {card['destIata']}/{card['returnOriginIata']} ({card['bonusDirections']})"
    wide = layout in ("desk", "wide")
    coverage = str(itinerary.get("bonus_direction_coverage") or "").upper()
    assert coverage in _COVERAGE_TO_DIR_ATTR, f"{where}: API coverage {coverage!r} is not a bonus coverage"
    assert card["bonusDirections"] == _COVERAGE_TO_DIR_ATTR[coverage], f"{where}: data-bonus-directions vs API {coverage}"

    # No per-direction lane row and no bonus label on any card.
    assert card["laneCount"] == 0, f"{where}: {card['laneCount']} legacy .bonus-lanes/.bonus-lane nodes"
    assert card["badgeCount"] == 0, f"{where}: {card['badgeCount']} legacy bonus badge/statement nodes"
    assert card["factsStripClass"] is wide, f"{where}: .has-facts-strip must be set exactly on 900px and up"
    assert card["compact"] is (layout == "desk"), f"{where}: .is-desk-compact must be set exactly on a mouse desktop"

    # Seat chip beside the date of each direction that has bonus; Variation B honest empty leg otherwise.
    is_one_way = coverage in ("OUTBOUND_ONLY", "INBOUND_ONLY")
    assert card["isOneWay"] is is_one_way, f"{where}: data-oneway mismatch for {coverage}"
    eps = card["endpoints"]
    assert len(eps) == 2 and not eps[0]["isEnd"] and eps[1]["isEnd"], f"{where}: route endpoints {eps}"
    expected_chips = 0
    for ep, other, direction in ((eps[0], eps[1], "outbound"), (eps[1], eps[0], "inbound")):
        has_bonus = coverage == "BOTH_DIRECTIONS" or coverage == f"{direction.upper()}_ONLY"
        chip = ep["chip"]
        date_r = ep["dateRect"]
        if has_bonus:
            assert date_r is not None and date_r["w"] > 0 and date_r["h"] > 0, f"{where}: {direction} date not rendered"
            assert ep["emptyLeg"] is None, f"{where}: {direction} has bonus but shows .route-empty-leg"
            expected_chips += 1
            assert ep["chipCount"] == 1 and chip is not None, f"{where}: {direction} has bonus but {ep['chipCount']} chips"
            seats = int(itinerary.get(f"{direction}_bonus_seats") or 0)
            two_plus = bool(itinerary.get(f"{direction}_bonus_seats_is_two_plus"))
            assert seats >= 1, f"{where}: API reports bonus {direction} with {seats} seats"
            count_txt = "2+" if two_plus else str(seats)
            assert chip["text"] == f"{count_txt} {_CARD_SEAT_UNIT[locale]}", f"{where}: {direction} chip text {chip['text']!r}"
            assert chip["countText"] == count_txt, f"{where}: {direction} chip count {chip['countText']!r}"
            assert chip["direction"] == direction, f"{where}: chip data-direction {chip['direction']!r} in the {direction} endpoint"
            assert chip["seats"] == str(seats) and chip["twoPlus"] == ("true" if two_plus else "false"), (
                f"{where}: {direction} chip attributes {chip} vs API seats={seats} two_plus={two_plus}"
            )
            assert chip["visible"] and chip["sharesDateLine"], f"{where}: {direction} chip hidden or outside the date line: {chip}"
            assert _is_green_text(chip["color"]) and _is_soft_green_bg(chip["bg"]), f"{where}: {direction} chip is not green: {chip}"
            chip_r = chip["rect"]
            ep_r = ep["rect"]
            assert (
                chip_r["left"] >= ep_r["left"] - 1
                and chip_r["right"] <= ep_r["right"] + 1
                and chip_r["top"] >= ep_r["top"] - 1
                and chip_r["bottom"] <= ep_r["bottom"] + 1
            ), f"{where}: {direction} chip {chip_r} sticks out of its endpoint {ep_r}"
            same_row = abs((chip_r["top"] + chip_r["bottom"]) / 2 - (date_r["top"] + date_r["bottom"]) / 2) <= 5
            # Horizontal distance between chip and date: positive = apart, negative = overlapping.
            h_gap = max(chip_r["left"] - date_r["right"], date_r["left"] - chip_r["right"])
            beside = same_row and -0.5 <= h_gap <= 14
            if wide:
                assert beside, f"{where}: {direction} chip must sit on its date's line: chip={chip_r} date={date_r}"
            else:
                # A narrow endpoint column wraps the chip onto the line directly under its date.
                under = (
                    -1 <= chip_r["top"] - date_r["bottom"] <= 8
                    and chip_r["left"] < date_r["right"]
                    and date_r["left"] < chip_r["right"]
                )
                assert beside or under, f"{where}: {direction} chip is not adjacent to its date: chip={chip_r} date={date_r}"
            other_date_r = other["dateRect"] or other["rect"]
            chip_cx = (chip_r["left"] + chip_r["right"]) / 2
            assert abs(chip_cx - (date_r["left"] + date_r["right"]) / 2) < abs(
                chip_cx - (other_date_r["left"] + other_date_r["right"]) / 2
            ), f"{where}: {direction} chip is closer to the other direction's date"
            assert not _IATA_FRONT_RE.search(chip["text"]), f"{where}: code or flight number in the chip: {chip['text']!r}"
            if locale == "en":
                assert not _HEBREW_RE.search(chip["title"]), f"{where}: Hebrew in the English chip title: {chip['title']!r}"
        else:
            assert ep["chipCount"] == 0 and chip is None, f"{where}: {direction} has no bonus but shows a chip: {chip}"
            assert date_r is None, f"{where}: {direction} missing leg must not render fabricated .route-date: {date_r}"
            empty = ep["emptyLeg"]
            assert empty is not None and empty["visible"], f"{where}: {direction} missing leg lacks visible .route-empty-leg"
            assert empty["hasAlertTrigger"], f"{where}: {direction} missing leg lacks visible .route-alert-trigger"
            assert _CARD_PLAIN_FLIGHT[locale] not in card["frontText"], f"{where}: fabricated plain flight copy leaked"
        flight = ep["flight"]
        if not has_bonus:
            assert flight is None, f"{where}: {direction} missing leg must not show fabricated .route-flight: {flight}"
        elif layout == "desk":
            assert flight is not None and not flight["plain"] and _ROUTE_FLIGHT_RE.match(flight["text"]), (
                f"{where}: {direction} bonus flight line on a mouse desktop: {flight}"
            )
        else:
            assert flight is None, f"{where}: {direction} must not show a flight line in the {layout} layout: {flight}"
    assert card["chipTotal"] == expected_chips, f"{where}: {card['chipTotal']} chips for {expected_chips} bonus directions"

    # Facts strip (wide) versus drawer layout (narrow); rating, weather and booking live in the stub.
    route_r, main_r, stub_r = card["routeRect"], card["mainRect"], card["stubRect"]
    figure = itinerary.get("min_points_per_bonus_ticket")
    has_figure = figure not in (None, "", 0)
    stub = card["stub"]
    for part in ("rating", "weather", "book"):
        info = stub[part]
        assert info["total"] >= 1 and info["inStub"] == info["total"] == info["visible"], (
            f"{where}: {part} must be visible inside the stub: {info}"
        )
        for part_r in info["rects"]:
            assert (
                part_r["left"] >= stub_r["left"] - 1
                and part_r["right"] <= stub_r["right"] + 1
                and part_r["top"] >= stub_r["top"] - 1
                and part_r["bottom"] <= stub_r["bottom"] + 1
            ), f"{where}: {part} box {part_r} is outside the stub box {stub_r}"
    assert stub["pills"] == 0, f"{where}: points figure inside the stub"
    if wide:
        assert card["stripCount"] == 1 and card["strip"] is not None, f"{where}: expected one .pass-facts-strip, got {card['stripCount']}"
        strip = card["strip"]
        kinds = [child["kind"] for child in strip["children"]]
        if is_one_way:
            assert strip["isOneWay"] is True, f"{where}: one-way strip missing .is-oneway-strip"
            expected_kinds = ["oneway-flight-date", "oneway-trip-length"] + (["points"] if has_figure else [])
        else:
            assert strip["isOneWay"] is False, f"{where}: round-trip strip must not carry .is-oneway-strip"
            expected_kinds = ["workdays-cost"] + (["school-fit"] if has_kids else []) + (["points"] if has_figure else [])
        assert kinds == expected_kinds, f"{where}: strip fields {kinds}, expected {expected_kinds}"
        assert all(child["visible"] for child in strip["children"]), f"{where}: hidden strip field: {strip['children']}"
        rects = [child["rect"] for child in strip["children"]]
        tops = [r["top"] for r in rects]
        bottoms = [r["bottom"] for r in rects]
        assert max(tops) - min(tops) <= 2 and max(bottoms) - min(bottoms) <= 2, f"{where}: strip fields are not in ONE row: {rects}"
        ordered = sorted(rects, key=lambda r: r["left"])
        for first, second in zip(ordered, ordered[1:]):
            assert first["right"] <= second["left"] + 1, f"{where}: strip fields overlap horizontally: {rects}"
        assert strip["rect"]["top"] >= route_r["bottom"] - 0.5 and min(tops) >= route_r["bottom"] - 0.5, (
            f"{where}: strip must be BELOW the route row: strip={strip['rect']} route={route_r}"
        )
        assert strip["insideMain"] and strip["rect"]["left"] >= main_r["left"] - 1 and strip["rect"]["right"] <= main_r["right"] + 1, (
            f"{where}: strip must lie inside the pass body: strip={strip['rect']} main={main_r}"
        )
        assert strip["borderTopStyle"] == "dashed", f"{where}: strip lacks the perforation line: {strip['borderTopStyle']}"
        if not is_one_way:
            assert all(child["hasDirectTooltip"] for child in strip["children"] if child["kind"] != "points"), (
                f"{where}: a strip fact lost its tooltip: {strip['children']}"
            )
        assert stub["kpiCells"] == 0 and stub["kpiGrids"] == 0, f"{where}: facts must leave the stub on 900px and up: {stub}"
        assert card["toggles"] == card["drawers"] == (0 if layout == "desk" else 1), (
            f"{where}: drawer count for the {layout} layout: toggles={card['toggles']} drawers={card['drawers']}"
        )
    else:
        assert card["stripCount"] == 0 and card["strip"] is None, f"{where}: the strip must not render below 900px"
        assert card["toggles"] == 1 and card["drawers"] == 1, f"{where}: narrow card must keep the details drawer"
        if is_one_way:
            assert stub["kpiGrids"] == 0 and stub["kpiCells"] == 0, f"{where}: one-way narrow stub must omit fabricated KPI grid: {stub}"
            ow_nf = card["oneWayNarrowFacts"]
            assert ow_nf is not None and ow_nf["visible"] and ow_nf["facts"] == ["flight-date", "trip-length"], (
                f"{where}: one-way narrow card missing honest .oneway-narrow-facts: {ow_nf}"
            )
        else:
            assert stub["kpiGrids"] == 1 and stub["kpiCells"] == (2 if has_kids else 1), f"{where}: narrow stub facts: {stub}"

    # Points for ONE bonus ticket, always one way.
    pill = card["pill"]
    if has_figure:
        assert card["pillCount"] == 1 and pill is not None and pill["visible"], f"{where}: API has a figure but no visible pill"
        shown = int(pill["minPoints"])
        one_way = itinerary.get("min_points_one_way")
        basis = itinerary.get("min_points_basis")
        assert isinstance(one_way, int) and one_way > 0, f"{where}: API min_points_one_way = {one_way!r}"
        assert pill["scope"] == "one_way", f"{where}: data-scope {pill['scope']!r}"
        assert pill["source"] in ("api", "basis"), f"{where}: data-points-source {pill['source']!r} (halving is a guard only)"
        if basis == "ROUND_TRIP":
            assert pill["source"] == "api", f"{where}: round-trip figure must be replaced from the API field: {pill}"
            assert shown == one_way, f"{where}: shown {shown} != API min_points_one_way {one_way}"
            assert shown < int(figure), f"{where}: shown {shown} is not below the combined figure {figure}"
        else:
            assert basis == "ONE_WAY" and pill["source"] == "basis", f"{where}: basis {basis!r} source {pill['source']!r}"
            assert shown == int(figure) == one_way, f"{where}: shown {shown}, API figure {figure}, one-way {one_way}"
        if coverage == "BOTH_DIRECTIONS":
            assert basis == "ROUND_TRIP" and shown != int(figure), (
                f"{where}: a both-direction card must show the one-way number, not the combined {figure}"
            )
        assert pill["label"] == _CARD_POINTS_LABEL[locale], f"{where}: points label {pill['label']!r}"
        expected_value = f"החל מ-{shown:,}" if locale == "he" else f"from {shown:,}"
        assert pill["value"] == expected_value, f"{where}: points value {pill['value']!r}, expected {expected_value!r}"
        pill_low = pill["text"].casefold()
        assert not any(word in pill_low for word in _ROUND_TRIP_WORDING), f"{where}: round-trip wording in {pill['text']!r}"
        if wide:
            assert pill["inStrip"] and not pill["inStub"], f"{where}: points figure must sit in the strip: {pill}"
        else:
            assert pill["inMain"] and not pill["inStrip"] and not pill["inStub"], f"{where}: narrow points placement: {pill}"
            assert pill["rect"]["top"] >= route_r["bottom"] - 0.5, f"{where}: narrow points figure must be under the route: {pill}"
    else:
        assert card["pillCount"] == 0, f"{where}: a points pill without an API figure"

    # Card face: no round-trip wording, no airport codes; English shows no Hebrew.
    front_low = card["frontText"].casefold()
    for word in ("הלוך ושוב", "round trip", "round-trip"):
        assert word not in front_low, f"{where}: {word!r} on the card face: {card['frontText']!r}"
    code_re = _CARD_FRONT_IATA_ONLY_RE if layout == "desk" else _IATA_FRONT_RE
    assert not code_re.search(card["frontText"]), f"{where}: airport code on the card face: {code_re.findall(card['frontText'])}"
    if locale == "en":
        for field in ("allText", "attrText"):
            text = card[field]
            for token in allowed_hebrew:
                text = text.replace(token, " ")
            assert _HEBREW_RE.findall(text) == [], f"{where}: Hebrew in the English card ({field}): {_HEBREW_RE.findall(text)[:8]}"


def _assert_all_cards_redesigned(
    browser: UxCDPSession,
    proposals: list[dict[str, Any]],
    *,
    layout: str,
    locale: str,
    has_kids: bool,
    ctx: str,
    root: str = "#proposals-container",
    allowed_hebrew: tuple[str, ...] = (),
) -> dict[tuple[str, str, str, str, str], dict[str, Any]]:
    """Audit every card under `root` against its API itinerary; returns the audited cards by card key."""
    index = _index_api_itineraries(proposals)
    cards = _card_redesign_audit(browser, root)
    assert len(cards) >= 1, f"[{ctx}] no cards under {root}"
    by_key: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    for card in cards:
        key = _audited_card_key(card)
        assert key in index, f"[{ctx}] card #{card['idx']} {key} has no API proposal; API keys: {sorted(index)}"
        _assert_redesigned_card(
            card, index[key], layout=layout, locale=locale, has_kids=has_kids, ctx=ctx, allowed_hebrew=allowed_hebrew
        )
        by_key[key] = card
    return by_key


# Names the seeded family profile gave its children: user data, the only Hebrew an English card may carry.
_FAMILY_CHILD_NAMES = ("נועם", "מאיה")


def _favorites_live_proposals(client: Any) -> list[dict[str, Any]]:
    """The live proposals of the user's saved trips, as `GET /api/v1/favorites` returns them."""
    resp = client.get("/api/v1/favorites")
    assert resp.status_code == 200, f"GET /api/v1/favorites -> {resp.status_code}"
    data = resp.json() or {}
    items = data.get("favorites") or data.get("items") or []
    proposals = [item["live_proposal"] for item in items if isinstance(item.get("live_proposal"), dict)]
    assert len(proposals) == len(items) and proposals, f"every saved trip must carry a live proposal: {len(proposals)}/{len(items)}"
    return proposals


# ===========================================================================
# TIER 1 — Core Feature Verification (`F1–F11`, 11 tests)
# ===========================================================================
def test_tier1_f1_thin_hero_and_above_the_fold_cta(ux_env: dict[str, Any], browser: UxCDPSession) -> None:
    """F1/AC1: Thin scenic `#vacation-hero` (~62px desktop, ~54px mobile search tab only) & above-the-fold CTA in both tabs."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier1-f1-desktop-init")

    # Desktop: hero ~62px (50..72px) with scenic SVG visible
    desktop_hero = browser.eval(
        """
        (() => {
          const hero = document.getElementById('vacation-hero');
          const svg = hero ? hero.querySelector('svg') : null;
          const hr = hero ? hero.getBoundingClientRect() : null;
          const sr = svg ? svg.getBoundingClientRect() : null;
          return {
            vis: window.__fvpTest.vis('#vacation-hero'),
            h: hr ? hr.height : 0,
            svgW: sr ? sr.width : 0,
            svgH: sr ? sr.height : 0,
            text: hero ? hero.textContent.replace(/\\s+/g, ' ').trim() : '',
          };
        })()
        """
    )
    assert desktop_hero["vis"] is True, f"Desktop #vacation-hero must be visible: {desktop_hero}"
    assert 50 <= desktop_hero["h"] <= 72, f"Desktop #vacation-hero height expected 50..72px (~62px), got {desktop_hero['h']}"
    assert desktop_hero["svgW"] > 400 and desktop_hero["svgH"] >= 44, f"Scenic bay SVG missing/collapsed: {desktop_hero}"
    for forbidden_dest in ("תאילנד", "בנגקוק", "פוקט"):
        assert forbidden_dest not in desktop_hero["text"], f"Unexpected destination promo {forbidden_dest!r} in hero"

    # Desktop above-the-fold CTA in both SPECIFIC_DATES and HOLIDAY_DIRECT tabs
    for tab_sel, tab_name in (("#tab-mode-specific", "SPECIFIC_DATES"), ("#tab-mode-holiday", "HOLIDAY_DIRECT")):
        browser.real_click(tab_sel, after_ms=220)
        cta_rect = browser.rect("#btn-run-search")
        flt_rect = browser.rect("#btn-toggle-search-filters")
        assert cta_rect is not None and flt_rect is not None, f"Missing CTA/filter button on desktop {tab_name}"
        assert cta_rect["bottom"] <= 900, f"Desktop #btn-run-search pushed below fold in {tab_name}: {cta_rect}"
        assert cta_rect["bottom"] <= flt_rect["y"] + 4, (
            f"Desktop #btn-run-search must be above #btn-toggle-search-filters in {tab_name}: {cta_rect} vs {flt_rect}"
        )

    # Mobile 390x844: thin hero (~54px, 44..64px) on search tab ONLY, CTA above dock in both tabs
    _boot_page(browser, base_url, width=390, height=844, mobile=True, dpr=2)
    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier1-f1-mobile-search")
    mob_hero = browser.rect("#vacation-hero")
    dock_rect = browser.rect("#mobile-thumb-dock")
    assert mob_hero is not None and dock_rect is not None, f"Missing mobile hero or dock: {mob_hero}, {dock_rect}"
    assert 44 <= mob_hero["h"] <= 64, f"Mobile #vacation-hero height expected 44..64px (~54px), got {mob_hero['h']}"

    for tab_sel, tab_name in (("#tab-mode-specific", "SPECIFIC_DATES"), ("#tab-mode-holiday", "HOLIDAY_DIRECT")):
        browser.real_click(tab_sel, after_ms=220)
        cta_rect = browser.rect("#btn-run-search")
        assert cta_rect is not None, f"Missing #btn-run-search on mobile {tab_name}"
        assert cta_rect["bottom"] <= dock_rect["y"] + 2, (
            f"Mobile #btn-run-search overlapped/below dock in {tab_name}: cta={cta_rect}, dock={dock_rect}"
        )

    # Switching to results tab MUST hide #vacation-hero
    browser.real_click("#btn-mobile-dock-results", after_ms=250)
    browser.wait_until(
        "document.getElementById('dashboard-shell')?.getAttribute('data-mobile-tab') === 'results'",
        "mobile tab switched to results",
        timeout_ms=6000,
    )
    assert browser.vis("#vacation-hero") is False, "#vacation-hero MUST be hidden when data-mobile-tab='results'"

    # Narrow 360x640 (HE & EN, with non-Tuesday & active Tuesday strip): CTA fully above dock in BOTH tabs including BEST_YEAR_MAXIMIZER & PESACH
    for path_opt, tue_tag in (("/?as_of=2026-11-25", "non-tuesday"), ("/?as_of=2026-11-24", "tuesday-active")):
        for loc, exp_dir in (("he", "rtl"), ("en", "ltr")):
            _boot_page(browser, base_url, path=path_opt, width=360, height=640, mobile=True, dpr=2)
            if tue_tag == "tuesday-active":
                _wait_tuesday_strip_state(browser, "active")
            if loc == "en":
                _switch_locale_via_ui(browser, "en", is_mobile=True)
            hero_360 = browser.rect("#vacation-hero")
            dock_360 = browser.rect("#mobile-thumb-dock")
            assert hero_360 is not None and 44 <= hero_360["h"] <= 64, f"[360x640-{tue_tag}-{loc}] Hero height invalid: {hero_360}"
            assert dock_360 is not None
            for tab_sel, tab_name in (("#tab-mode-specific", "SPECIFIC_DATES"), ("#tab-mode-holiday", "HOLIDAY_DIRECT")):
                browser.real_click(tab_sel, after_ms=200)
                if tab_name == "HOLIDAY_DIRECT":
                    for hol_val in ("BEST_YEAR_MAXIMIZER", "PESACH"):
                        browser.eval(
                            f"""
                            (() => {{
                              const sel = document.getElementById('select-direct-holiday');
                              if (!sel) return false;
                              const opt = Array.from(sel.options).find((o) => o.value.toUpperCase().includes({json.dumps(hol_val)}));
                              if (!opt) return false;
                              sel.value = opt.value;
                              sel.dispatchEvent(new Event('change', {{bubbles: true}}));
                              return true;
                            }})()
                            """
                        )
                        browser.pump(120)
                        cta_360 = browser.rect("#btn-run-search")
                        assert cta_360 is not None and cta_360["h"] >= 44, (
                            f"[360x640-{tue_tag}-{loc}-{hol_val}] CTA invalid: {cta_360}"
                        )
                        assert cta_360["bottom"] <= dock_360["y"], (
                            f"[360x640-{tue_tag}-{loc}-{hol_val}] #btn-run-search overlaps dock: cta={cta_360}, dock={dock_360}"
                        )
                else:
                    cta_360 = browser.rect("#btn-run-search")
                    assert cta_360 is not None and cta_360["h"] >= 44
                    assert cta_360["bottom"] <= dock_360["y"], (
                        f"[360x640-{tue_tag}-{loc}-{tab_name}] #btn-run-search overlaps dock: cta={cta_360}, dock={dock_360}"
                    )
            cdp_settle_and_assert_clean(browser, expected_dir=exp_dir, expected_lang=loc, context=f"tier1-f1-360x640-{tue_tag}-{loc}")

    assert_browser_clean(browser, "test_tier1_f1_thin_hero_and_above_the_fold_cta")


def test_tier1_f2_desktop_direct_login_and_hover_click_menu(ux_env: dict[str, Any], browser: UxCDPSession) -> None:
    """F2/AC3: Guest `#btn-header-auth` triggers direct login without popover; signed-in opens popover; `☰ תפריט ▾` works on Hover & Click."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)

    # 1. Guest direct login: clicking `#btn-header-auth` must NOT open `#header-auth-popover`,
    #    and must navigate directly to local `/api/v1/auth/test-oauth-authorize` (VACATION_PLANNER_AUTH_TEST_MODE=1).
    assert browser.vis("#btn-header-auth") is True, "Guest #btn-header-auth must be visible"
    browser.eval(
        """
        (() => {
          sessionStorage.removeItem('__popoverOpenedBeforeNav');
          const pop = document.getElementById('header-auth-popover');
          if (pop) {
            new MutationObserver(() => {
              if (!pop.hidden && getComputedStyle(pop).display !== 'none') {
                sessionStorage.setItem('__popoverOpenedBeforeNav', '1');
              }
            }).observe(pop, {attributes: true, attributeFilter: ['hidden', 'class', 'style']});
          }
          return true;
        })()
        """
    )
    browser.real_click("#btn-header-auth", after_ms=0)
    browser.wait_until(
        "window.location.pathname.includes('/api/v1/auth/test-oauth-authorize')",
        "direct OAuth redirect to local /api/v1/auth/test-oauth-authorize",
        timeout_ms=10000,
    )
    assert browser.eval("sessionStorage.getItem('__popoverOpenedBeforeNav')") is None, (
        "Guest #header-auth-popover opened transiently before direct OAuth navigation"
    )
    browser.eval("sessionStorage.removeItem('__popoverOpenedBeforeNav'); true")
    assert browser.external_requests == [], f"Direct login leaked external requests: {browser.external_requests}"

    # 2. Signed-in regular user: `#btn-header-account` opens `#header-auth-popover`
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )
    assert browser.vis("#btn-header-account") is True, "Signed-in #btn-header-account must be visible"
    browser.real_click("#btn-header-account", after_ms=250)
    browser.wait_until("window.__fvpTest.vis('#header-auth-popover')", "#header-auth-popover open", timeout_ms=6000)
    for item_sel in ("#btn-open-favorites", "#btn-signout"):
        assert browser.vis(item_sel) is True, f"Signed-in popover missing {item_sel}"
    browser.real_key("Escape", after_ms=200)

    # 3. Unified desktop menu `☰ תפריט ▾`: opens on BOTH hover AND click, contains calendar, bonus alerts (no צייד), locale
    assert browser.vis("#btn-desktop-menu") is True, "#btn-desktop-menu must be visible on desktop"
    assert "תפריט" in browser.text("#btn-desktop-menu"), f"Expected 'תפריט' label, got {browser.text('#btn-desktop-menu')!r}"

    # Hover open
    browser.hover("#btn-desktop-menu", after_ms=280)
    assert browser.vis("#desktop-menu-dropdown") is True, "#desktop-menu-dropdown must open on Hover"
    menu_text = browser.text("#desktop-menu-dropdown")
    assert "לוח חגים" in menu_text, f"Calendar link missing from desktop menu: {menu_text!r}"
    assert "התראות על מושבי בונוס" in menu_text, f"Bonus seat alerts label missing: {menu_text!r}"
    assert "צייד בונוסים" not in menu_text, f"Legacy 'צייד בונוסים' leaked into desktop menu: {menu_text!r}"
    assert browser.vis("#btn-toggle-calendar") is True
    assert browser.vis("#btn-menu-alerts") is True
    assert browser.vis("#btn-toggle-locale") is True

    # Unhover closes hover-only dropdown
    browser.unhover(after_ms=260)
    assert browser.vis("#desktop-menu-dropdown") is False, "#desktop-menu-dropdown should close after mouse leaves"

    # Hover -> Click transition pins dropdown so it stays open after mouse leaves; second click closes it
    browser.hover("#btn-desktop-menu", after_ms=240)
    assert browser.vis("#desktop-menu-dropdown") is True, "#desktop-menu-dropdown must open on hover before pin"
    browser.real_click("#btn-desktop-menu", after_ms=240)
    browser.unhover(after_ms=220)
    assert browser.vis("#desktop-menu-dropdown") is True, (
        "Clicking #btn-desktop-menu while hovered must pin dropdown open after mouse leaves"
    )
    assert browser.eval("document.getElementById('btn-desktop-menu')?.getAttribute('aria-expanded')") == "true"
    browser.real_click("#btn-desktop-menu", after_ms=220)
    browser.unhover(after_ms=200)
    assert browser.vis("#desktop-menu-dropdown") is False, "Second click on #btn-desktop-menu must close pinned dropdown"

    # Keyboard support: focus -> ArrowDown opens menu & focuses first .desktop-menu-item -> Escape closes & restores focus
    browser.eval("document.getElementById('btn-desktop-menu').focus(); true")
    browser.pump(100)
    browser.real_key("ArrowDown", after_ms=240)
    assert browser.vis("#desktop-menu-dropdown") is True, "ArrowDown on #btn-desktop-menu must open dropdown"
    focused_in_menu = bool(
        browser.eval("Boolean(document.activeElement && document.activeElement.classList.contains('desktop-menu-item'))")
    )
    assert focused_in_menu is True, "ArrowDown must move focus to first .desktop-menu-item"
    browser.real_key("Escape", after_ms=220)
    assert browser.vis("#desktop-menu-dropdown") is False, "Escape must close desktop menu dropdown"
    assert browser.eval("document.activeElement && document.activeElement.id") == "btn-desktop-menu", (
        "Escape must restore focus to #btn-desktop-menu"
    )

    # Selecting an item (#btn-toggle-locale) auto-closes dropdown and updates English labels cleanly
    browser.real_click("#btn-desktop-menu", after_ms=220)
    browser.real_click("#btn-toggle-locale", after_ms=300)
    browser.wait_until("document.documentElement.lang === 'en'", "locale switched to en", timeout_ms=8000)
    browser.unhover(after_ms=160)
    assert browser.vis("#desktop-menu-dropdown") is False, "Choosing #btn-toggle-locale must auto-close dropdown"
    assert "Menu" in browser.text("#btn-desktop-menu"), f"Expected 'Menu' in EN trigger: {browser.text('#btn-desktop-menu')!r}"

    browser.real_click("#btn-desktop-menu", after_ms=220)
    en_menu_text = browser.text("#desktop-menu-dropdown")
    assert "Calendar & Holidays" in en_menu_text, f"Missing EN Calendar label: {en_menu_text!r}"
    assert "Bonus Seat Alerts" in en_menu_text, f"Missing EN Bonus Seat Alerts label: {en_menu_text!r}"
    assert "Bonus Hunter" not in en_menu_text, f"Legacy 'Bonus Hunter' leaked into EN menu: {en_menu_text!r}"
    assert "עברית" in en_menu_text, f"Missing Hebrew switch option in EN menu: {en_menu_text!r}"
    browser.real_key("Escape", after_ms=180)

    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="tier1-f2-desktop")
    assert_browser_clean(browser, "test_tier1_f2_desktop_direct_login_and_hover_click_menu")


def test_tier1_f2_mobile_4tab_dock_more_sheet_and_holiday_direct_search(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F2/AC4: Mobile 4-tab thumb dock (`חיפוש`/`תוצאות`/`שמורים`/`עוד`), guest Saved view, counter badge, active states, More sheet, & direct holiday search."""
    base_url = ux_env["base_url"]

    # 0. Guest on mobile 390x844: Saved counter badge hidden; clicking `♥ שמורים` opens guest favorites state with `.active`
    _boot_page(browser, base_url, width=390, height=844, mobile=True, dpr=2)
    assert browser.vis("#m6-mobile-saved-badge") is False, "Guest #m6-mobile-saved-badge must be hidden"
    browser.real_click("#btn-mobile-dock-saved", after_ms=320)
    browser.wait_until(
        "window.__fvpTest.vis('#m6-favorites-guest-state') && window.__fvpTest.vis('#m6-fav-signin-btn')",
        "guest favorites view with sign-in CTA visible",
        timeout_ms=8000,
    )
    guest_dock_active = browser.eval(
        "Array.from(document.querySelectorAll('#mobile-thumb-dock .mobile-dock-btn.active')).map((b) => b.id)"
    )
    assert guest_dock_active == ["btn-mobile-dock-saved"], (
        f"Expected only #btn-mobile-dock-saved active for guest Saved view, got {guest_dock_active}"
    )

    # 1. Signed-in family on mobile 390x844
    _boot_page(
        browser,
        base_url,
        width=390,
        height=844,
        mobile=True,
        dpr=2,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )
    assert browser.vis("#m6-mobile-saved-badge") is False, "Signed-in user with 0 favorites must hide #m6-mobile-saved-badge"
    assert browser.eval("document.getElementById('btn-mobile-dock-search')?.classList.contains('active')") is True

    dock_audit = browser.eval(
        """
        (() => {
          const dock = document.getElementById('mobile-thumb-dock');
          if (!dock) return null;
          const btns = Array.from(dock.querySelectorAll('button, a')).filter((el) => {
            const st = getComputedStyle(el);
            const r = el.getBoundingClientRect();
            return !el.hidden && st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0;
          });
          return btns.map((el) => {
            const r = el.getBoundingClientRect();
            return {id: el.id, text: el.textContent.replace(/\\s+/g, ' ').trim(), h: r.height, top: r.top, bottom: r.bottom};
          });
        })()
        """
    )
    assert dock_audit is not None and len(dock_audit) == 4, f"Mobile dock must have EXACTLY 4 visible tabs: {dock_audit}"
    dock_ids = {b["id"] for b in dock_audit}
    assert dock_ids == {
        "btn-mobile-dock-search",
        "btn-mobile-dock-results",
        "btn-mobile-dock-saved",
        "btn-mobile-dock-more",
    }, f"Unexpected mobile dock IDs: {dock_ids}"
    for tab in dock_audit:
        assert tab["h"] >= 44, f"Dock tab {tab['id']} below 44px touch target: {tab}"
        assert abs(tab["top"] - dock_audit[0]["top"]) <= 4, f"Dock tabs must sit on a single row: {dock_audit}"

    # Open `☰ עוד` More Sheet and verify active state on `#btn-mobile-dock-more`
    browser.real_click("#btn-mobile-dock-more", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#mobile-more-sheet')", "#mobile-more-sheet visible", timeout_ms=6000)
    assert browser.eval("document.getElementById('btn-mobile-dock-more')?.classList.contains('active')") is True
    sheet_text = browser.text("#mobile-more-sheet")
    assert "לוח חגים" in sheet_text, f"Calendar item missing from More sheet: {sheet_text!r}"
    assert "התראות על מושבי בונוס" in sheet_text, f"Bonus alerts label missing from More sheet: {sheet_text!r}"
    assert "צייד בונוסים" not in sheet_text, f"Legacy 'צייד בונוסים' leaked into More sheet: {sheet_text!r}"
    for sel in ("#btn-mobile-more-calendar", "#btn-mobile-more-alerts", "#btn-mobile-more-locale"):
        assert browser.vis(sel) is True, f"Expected {sel} visible inside #mobile-more-sheet"

    # Open holiday calendar and verify direct search CTA on every holiday row
    browser.real_click("#btn-mobile-more-calendar", after_ms=300)
    browser.wait_until(
        "window.__fvpTest.vis('#zone-calendar') && document.querySelectorAll('#zone-calendar .btn-holiday-direct-search').length >= 1",
        "holiday calendar open with direct search buttons",
        timeout_ms=10000,
    )
    cal_audit = browser.eval(
        """
        (() => {
          const rows = Array.from(document.querySelectorAll('#moe-calendar-tbody tr, #workplace-calendar-tbody tr')).filter(
            (tr) => tr.querySelectorAll('td').length >= 2 && getComputedStyle(tr).display !== 'none'
          );
          const missingBtn = [];
          const btns = [];
          for (const tr of rows) {
            const btn = tr.querySelector('.btn-holiday-direct-search');
            if (!btn) {
              missingBtn.push(tr.textContent.trim().slice(0, 60));
            } else {
              const r = btn.getBoundingClientRect();
              btns.push({
                code: btn.getAttribute('data-search-holiday-code') || '',
                start: btn.getAttribute('data-search-start') || '',
                end: btn.getAttribute('data-search-end') || '',
                text: btn.textContent.replace(/\\s+/g, ' ').trim(),
                h: r.height,
              });
            }
          }
          return {rowCount: rows.length, missingBtn, btns};
        })()
        """
    )
    assert cal_audit["rowCount"] >= 3, f"Expected holiday calendar rows, got {cal_audit}"
    assert cal_audit["missingBtn"] == [], f"Holiday rows missing .btn-holiday-direct-search: {cal_audit['missingBtn']}"
    for b in cal_audit["btns"]:
        assert b["code"] and b["start"] and b["end"], f"Direct holiday button missing data-* attributes: {b}"
        assert "חפש טיסות בחג זה" in b["text"], f"Unexpected direct holiday CTA text: {b['text']!r}"
        assert b["h"] >= 36, f"Direct holiday CTA too small: {b}"

    # Click Pesach holiday direct search CTA -> closes calendar, triggers search, transitions to mobile results
    _install_search_observer(browser)
    browser.real_click_element_js(
        """
        Array.from(document.querySelectorAll('#zone-calendar .btn-holiday-direct-search')).find((b) => {
          const code = (b.getAttribute('data-search-holiday-code') || '').toUpperCase();
          const start = b.getAttribute('data-search-start') || '';
          return code.includes('PESACH') && start.startsWith('2027-04');
        }) || document.querySelector('#zone-calendar .btn-holiday-direct-search[data-search-holiday-code*="PESACH"]')
        """,
        what="Pesach direct holiday search button",
        after_ms=350,
    )
    browser.wait_until("!window.__fvpTest.vis('#zone-calendar')", "calendar closed after direct holiday search", timeout_ms=8000)
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "search results loaded from holiday calendar direct search",
        timeout_ms=15000,
    )
    assert browser.eval("document.getElementById('dashboard-shell')?.getAttribute('data-mobile-tab')") == "results"
    assert browser.eval("document.getElementById('btn-mobile-dock-results')?.classList.contains('active')") is True

    # Save 1 card -> `#m6-mobile-saved-badge` becomes visible with `"1"` -> tapping `♥ שמורים` marks it active + `aria-current="page"`
    browser.real_click("#proposals-container .proposal-card .btn-save-favorite", after_ms=350)
    browser.wait_until(
        "window.__fvpTest.vis('#m6-mobile-saved-badge') && document.getElementById('m6-mobile-saved-badge')?.textContent?.trim() === '1'",
        "#m6-mobile-saved-badge shows '1' after saving 1 favorite",
        timeout_ms=8000,
    )
    browser.real_click("#btn-mobile-dock-saved", after_ms=320)
    browser.wait_until(
        "window.__fvpTest.vis('#m6-dedicated-view') && document.querySelectorAll('#m6-dedicated-view .proposal-card').length >= 1",
        "signed-in Saved favorites view rendered",
        timeout_ms=8000,
    )
    assert browser.eval("document.getElementById('btn-mobile-dock-saved')?.classList.contains('active')") is True
    assert browser.eval("document.getElementById('btn-mobile-dock-saved')?.getAttribute('aria-current')") == "page"

    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier1-f2-mobile")
    assert_browser_clean(browser, "test_tier1_f2_mobile_4tab_dock_more_sheet_and_holiday_direct_search")


def test_tier1_f3_three_step_search_traveler_steppers_and_dest_quick_chips(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F3/AC2: 3-step search (`מי טס?`/`מתי?`/`לאן?`), `44px+` steppers, collapsible Matmid, quick dest chips, zero jargon."""
    base_url = ux_env["base_url"]
    for vw, vh, is_mob, dpr in ((1440, 900, False, 1), (390, 844, True, 2)):
        _boot_page(browser, base_url, width=vw, height=vh, mobile=is_mob, dpr=dpr)
        ctx = f"tier1-f3-{'mobile' if is_mob else 'desktop'}"

        # Removed/forbidden legacy controls & copy
        cleanup = browser.eval(
            """
            (() => {
              const zs = document.getElementById('zone-search');
              const summary = document.getElementById('household-summary-bar');
              const zText = zs ? zs.textContent.replace(/\\s+/g, ' ').trim() : '';
              return {
                summaryInsideSearch: Boolean(zs && summary && zs.contains(summary)),
                activeModeBadgeVis: window.__fvpTest.vis('#active-mode-badge'),
                bestYearQuickVis: window.__fvpTest.vis('#btn-best-year-quick'),
                calLinkInSearch: Boolean(zs && zs.querySelector('#btn-toggle-calendar, [data-open-calendar]')),
                hasAnywhereLiteral: zText.includes('(ANYWHERE)'),
                hasAutoWorkplaceJargon: zText.includes('מצב חגי משק אוטומטי'),
                zText,
              };
            })()
            """
        )
        assert cleanup["summaryInsideSearch"] is True, f"[{ctx}] #household-summary-bar must be inside #zone-search"
        assert cleanup["activeModeBadgeVis"] is False, f"[{ctx}] #active-mode-badge must be removed/hidden"
        assert cleanup["bestYearQuickVis"] is False, f"[{ctx}] Duplicate #btn-best-year-quick must be removed"
        assert cleanup["calLinkInSearch"] is False, f"[{ctx}] Calendar link must not appear inside #zone-search"
        assert cleanup["hasAnywhereLiteral"] is False, f"[{ctx}] '(ANYWHERE)' leaked into visible search form"
        assert cleanup["hasAutoWorkplaceJargon"] is False, f"[{ctx}] Legacy workplace-auto jargon leaked"

        # Step 1 (`מי טס?`): open `#zone-profile`, verify compact `✕`, `44px+` steppers, collapsible Matmid
        browser.real_click("#btn-open-profile-sheet", after_ms=260)
        browser.wait_until("window.__fvpTest.vis('#zone-profile')", f"[{ctx}] #zone-profile open", timeout_ms=8000)

        profile_audit = browser.eval(
            """
            (() => {
              const closeBtn = document.getElementById('btn-close-profile-sheet');
              const cr = closeBtn ? closeBtn.getBoundingClientRect() : null;
              const steppers = [
                '.btn-stepper-adults-minus',
                '.btn-stepper-adults-plus',
                '.btn-stepper-children-minus',
                '.btn-stepper-children-plus',
              ].map((sel) => {
                const el = document.querySelector(sel);
                const r = el ? el.getBoundingClientRect() : null;
                return {sel, vis: window.__fvpTest.vis(sel), w: r ? r.width : 0, h: r ? r.height : 0};
              });
              const matmidDetails = document.getElementById('profile-matmid-details');
              const profileText = document.getElementById('zone-profile')?.textContent || '';
              return {
                closeRect: cr ? {w: cr.width, h: cr.height} : null,
                steppers,
                matmidDetailsExists: Boolean(matmidDetails),
                matmidOpenDefault: Boolean(matmidDetails && matmidDetails.open),
                matmidInputVisDefault: window.__fvpTest.vis('#prof-matmid-points'),
                hasAutoWorkplaceJargon: profileText.includes('מצב חגי משק אוטומטי'),
              };
            })()
            """
        )
        assert profile_audit["closeRect"] is not None, f"[{ctx}] Missing #btn-close-profile-sheet"
        assert profile_audit["closeRect"]["w"] <= 56 and profile_audit["closeRect"]["h"] <= 56, (
            f"[{ctx}] #btn-close-profile-sheet must be compact (<=56x56), got {profile_audit['closeRect']}"
        )
        for st in profile_audit["steppers"]:
            assert st["vis"] is True and st["w"] >= 44 and st["h"] >= 44, (
                f"[{ctx}] Stepper {st['sel']} must be visible & >=44x44px, got {st}"
            )
        assert profile_audit["matmidDetailsExists"] is True, f"[{ctx}] Missing #profile-matmid-details"
        assert profile_audit["matmidOpenDefault"] is False and profile_audit["matmidInputVisDefault"] is False, (
            f"[{ctx}] Matmid points input must start collapsed by default: {profile_audit}"
        )
        assert profile_audit["hasAutoWorkplaceJargon"] is False, f"[{ctx}] Legacy workplace-auto text inside profile sheet"

        # Exercise steppers via real clicks
        adults_before = int(
            browser.eval("Number(document.getElementById('prof-adults-count')?.value || document.getElementById('prof-adults-count')?.textContent || 2)")
        )
        browser.real_click(".btn-stepper-adults-plus", after_ms=150)
        adults_after = int(
            browser.eval("Number(document.getElementById('prof-adults-count')?.value || document.getElementById('prof-adults-count')?.textContent || 0)")
        )
        assert adults_after == adults_before + 1, f"[{ctx}] Adults stepper + failed: {adults_before} -> {adults_after}"
        kids_before = _read_profile_children_count(browser)
        browser.real_click(".btn-stepper-children-plus", after_ms=160)
        kids_after = _read_profile_children_count(browser)
        assert kids_after == kids_before + 1, f"[{ctx}] Children stepper + failed: {kids_before} -> {kids_after}"
        browser.real_click("#btn-close-profile-sheet", after_ms=220)

        # Step 2 (`מתי?`): 2-column specific dates (no flex column inside), holiday dropdown starts with BEST_YEAR_MAXIMIZER
        browser.real_click("#tab-mode-specific", after_ms=200)
        dep_r = browser.rect("#input-dep-date")
        ret_r = browser.rect("#input-ret-date")
        assert dep_r is not None and ret_r is not None, f"[{ctx}] Missing date inputs"
        assert abs(dep_r["y"] - ret_r["y"]) <= 6, f"[{ctx}] Dep & Ret must share 2-column row: {dep_r} vs {ret_r}"
        assert browser.vis("#input-flex-days") is False, f"[{ctx}] Flex control must NOT clutter specific-dates row"

        browser.real_click("#tab-mode-holiday", after_ms=200)
        first_opt = browser.eval(
            """
            (() => {
              const sel = document.getElementById('select-direct-holiday');
              if (!sel || !sel.options.length) return null;
              return {value: sel.options[0].value, text: sel.options[0].textContent.trim()};
            })()
            """
        )
        assert first_opt is not None and first_opt["value"] == "BEST_YEAR_MAXIMIZER", (
            f"[{ctx}] First option in #select-direct-holiday must be BEST_YEAR_MAXIMIZER, got {first_opt}"
        )
        assert "משתלמת" in first_opt["text"], f"[{ctx}] Unexpected BEST_YEAR_MAXIMIZER label: {first_opt}"

        # Step 3 (`לאן?`): clean Hebrew destination toggle & quick chips (`>= 5`)
        dest_btn_txt = browser.text("#btn-dest-picker-toggle")
        assert "כל היעדים" in dest_btn_txt and "(ANYWHERE)" not in dest_btn_txt, (
            f"[{ctx}] Destination toggle label must be clean Hebrew without (ANYWHERE): {dest_btn_txt!r}"
        )
        browser.real_click("#btn-dest-picker-toggle", after_ms=250)
        browser.wait_until("window.__fvpTest.vis('#dest-picker-popover')", f"[{ctx}] dest popover open", timeout_ms=6000)
        chips = browser.eval(
            """
            Array.from(document.querySelectorAll('.dest-quick-chips button')).map((b) => ({
              text: b.textContent.replace(/\\s+/g, ' ').trim(),
              code: b.getAttribute('data-dest-quick') || b.getAttribute('data-dest-code') || b.getAttribute('data-code') || '',
              h: b.getBoundingClientRect().height,
            }))
            """
        )
        assert len(chips) >= 5, f"[{ctx}] Expected >= 5 quick destination chips in .dest-quick-chips, got {chips}"
        # Click Rome quick chip
        browser.real_click_element_js(
            "Array.from(document.querySelectorAll('.dest-quick-chips button')).find(b => b.textContent.includes('רומא'))",
            what="Rome quick destination chip",
            after_ms=250,
        )
        selected_vals = browser.eval(
            "Array.from(document.getElementById('select-destination')?.selectedOptions || []).map(o => o.value)"
        )
        assert any(c in ("ROM", "FCO") for c in selected_vals), (
            f"[{ctx}] Clicking Rome quick chip should select ROM/FCO, got {selected_vals}"
        )
        cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context=ctx)

    assert_browser_clean(browser, "test_tier1_f3_three_step_search_traveler_steppers_and_dest_quick_chips")


def test_tier1_f4_collapsible_filters_desktop_inline_and_mobile_bottom_sheet(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F4/AC2: `#search-secondary-drawer` collapsed by default on desktop & mobile; inline on desktop, fixed bottom sheet + sticky apply on mobile."""
    base_url = ux_env["base_url"]

    # 1. Desktop 1440x900
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    assert browser.vis("#search-secondary-drawer") is False, "Desktop secondary drawer MUST start collapsed"
    assert browser.eval("document.getElementById('btn-toggle-search-filters')?.getAttribute('aria-expanded')") == "false"

    browser.real_click("#btn-toggle-search-filters", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", "desktop drawer open", timeout_ms=6000)

    desk_drawer = browser.eval(
        """
        (() => {
          const d = document.getElementById('search-secondary-drawer');
          return {
            position: getComputedStyle(d).position,
            text: d.textContent.replace(/\\s+/g, ' ').trim(),
            hasWeatherMode: Boolean(document.getElementById('select-weather-filter-mode')),
          };
        })()
        """
    )
    assert desk_drawer["position"] != "fixed", f"Desktop drawer should open inline, got position={desk_drawer['position']}"
    assert desk_drawer["hasWeatherMode"] is False, "#select-weather-filter-mode must be removed"
    for forbidden in ("תעדוף חכם בציון", "סינון קשיח", "≤", "∞"):
        assert forbidden not in desk_drawer["text"], f"Forbidden jargon/symbol {forbidden!r} in filters: {desk_drawer['text']}"
    assert "לא משנה" in desk_drawer["text"]
    assert re.search(r"(?:0 ימים|בלי ימי חופש)", desk_drawer["text"]), f"Missing 0-days option: {desk_drawer['text']}"
    assert "עד יומיים" in desk_drawer["text"]
    assert "עד 4 ימים" in desk_drawer["text"]

    # Stage A — SPECIFIC_DATES (0 children / guest): workday budget + flex visible, holiday duration hidden
    assert browser.vis("#controls-workday-budget") is True, "M1-1: #controls-workday-budget must be visible for 0 kids in SPECIFIC_DATES"
    assert browser.vis("#controls-date-flex-drawer") is True, "#controls-date-flex-drawer must be visible in SPECIFIC_DATES"
    assert browser.vis("#controls-holiday-duration") is False, "#controls-holiday-duration must be hidden in SPECIFIC_DATES"
    assert browser.vis("#search-filters-active-badge") is False, "Active filter badge must start hidden"

    # Click workday preset ('עד יומיים'), flex preset ('±4'), and vacation style ('עיר ותרבות') -> verify badge count 1 -> 2 -> 3 & search request payload
    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#search-secondary-drawer button')).find(b => b.textContent.includes('עד יומיים'))",
        what="workday preset עד יומיים",
        after_ms=160,
    )
    assert browser.vis("#search-filters-active-badge") is True and browser.text("#search-filters-active-badge") == "1"

    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#search-secondary-drawer button')).find(b => b.textContent.includes('±4'))",
        what="flex preset ±4",
        after_ms=160,
    )
    assert browser.text("#search-filters-active-badge") == "2"

    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#search-secondary-drawer button')).find(b => b.textContent.includes('עיר ותרבות'))",
        what="vacation style URBAN_CULTURE",
        after_ms=160,
    )
    assert browser.text("#search-filters-active-badge") == "3"

    synced_specific = browser.eval(
        """
        ({
          maxWorkdays: document.getElementById('input-max-workdays-off')?.value,
          flexDays: document.getElementById('input-flex-days')?.value,
        })
        """
    )
    assert str(synced_specific["maxWorkdays"]) == "2", f"Workday preset did not sync: {synced_specific}"
    assert str(synced_specific["flexDays"]) == "4", f"Flex preset did not sync: {synced_specific}"

    _set_date_value(browser, "#input-dep-date", CLEAN_DEP)
    _set_date_value(browser, "#input-ret-date", CLEAN_RET)
    _install_search_observer(browser)
    browser.real_click("#btn-run-search", after_ms=300)
    browser.wait_until("window.__uxSearchCalls >= 1 && window.__uxLastSearchRequest !== null", "specific search req", timeout_ms=12000)
    req_spec = browser.eval("window.__uxLastSearchRequest")
    assert req_spec["max_workdays_off"] == 2, f"Search request missing max_workdays_off=2: {req_spec}"
    assert req_spec["flex_days_plus_minus"] == 4, f"Search request missing flex_days_plus_minus=4: {req_spec}"
    assert req_spec.get("preferred_vacation_types") == ["URBAN_CULTURE"], f"Search request missing URBAN_CULTURE: {req_spec}"

    # Re-open filter drawer (running search collapses it) and reset filters back to defaults -> active badge hides again
    if not browser.vis("#search-secondary-drawer"):
        browser.real_click("#btn-toggle-search-filters", after_ms=220)
        browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", "drawer reopened for reset", timeout_ms=6000)
    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#controls-workday-budget button')).find(b => b.textContent.includes('לא משנה'))",
        what="workday reset לא משנה",
        after_ms=140,
    )
    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#controls-date-flex-drawer button')).find(b => b.textContent.includes('±2'))",
        what="flex reset ±2",
        after_ms=140,
    )
    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#search-secondary-drawer button')).find(b => b.textContent.includes('הכל'))",
        what="vacation style reset הכל",
        after_ms=140,
    )
    assert browser.vis("#search-filters-active-badge") is False, "Active badge should hide after resetting filters"

    # Stage B — HOLIDAY_DIRECT_INTENT (still 0 children): M1-1 Option A keeps `#controls-workday-budget` visible; duration preset visible & flex hidden
    browser.real_click("#tab-mode-holiday", after_ms=220)
    assert browser.vis("#controls-workday-budget") is True, (
        "M1-1 Option A: #controls-workday-budget MUST stay visible for 0 kids in HOLIDAY_DIRECT_INTENT"
    )
    assert browser.vis("#controls-holiday-duration") is True, "#controls-holiday-duration must be visible in HOLIDAY_DIRECT_INTENT"
    assert browser.vis("#controls-date-flex-drawer") is False, "#controls-date-flex-drawer must be hidden in HOLIDAY_DIRECT_INTENT"

    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#controls-holiday-duration button')).find(b => b.textContent.includes('שבוע'))",
        what="duration preset שבוע",
        after_ms=160,
    )
    synced_hol = browser.eval(
        """
        ({
          minNights: document.getElementById('input-min-nights')?.value,
          maxNights: document.getElementById('input-max-nights')?.value,
        })
        """
    )
    assert int(synced_hol["minNights"]) == 5 and int(synced_hol["maxNights"]) == 7, (
        f"Duration preset 'שבוע' did not sync min/max nights (5-7): {synced_hol}"
    )
    _install_search_observer(browser)
    browser.real_click("#btn-run-search", after_ms=300)
    browser.wait_until("window.__uxSearchCalls >= 1 && window.__uxLastSearchRequest !== null", "holiday search req", timeout_ms=12000)
    req_hol = browser.eval("window.__uxLastSearchRequest")
    assert req_hol.get("min_trip_nights") == 5 and req_hol.get("max_trip_nights") == 7, (
        f"Holiday search request did not carry 5-7 nights: {req_hol}"
    )

    # Stage C — Add 1 child -> M1-1 Option A hides `#controls-workday-budget` in BOTH tabs
    _set_travelers_via_profile_sheet(browser, adults=2, children=1)
    if not browser.vis("#search-secondary-drawer"):
        browser.real_click("#btn-toggle-search-filters", after_ms=220)
    assert browser.vis("#controls-workday-budget") is False, (
        "M1-1 Option A: #controls-workday-budget MUST be hidden when children >= 1 (HOLIDAY_DIRECT_INTENT)"
    )
    browser.real_click("#tab-mode-specific", after_ms=200)
    assert browser.vis("#controls-workday-budget") is False, (
        "M1-1 Option A: #controls-workday-budget MUST be hidden when children >= 1 (SPECIFIC_DATES)"
    )

    # Breakpoint crossing (Desktop open -> 390px mobile auto-closes drawer)
    assert browser.vis("#search-secondary-drawer") is True
    browser.switch_viewport(390, 844, mobile=True, dpr=2)
    assert browser.vis("#search-secondary-drawer") is False, "Crossing 1024px Desktop->Mobile must auto-close filter drawer"

    # 2. Mobile 390x844: closed by default, opens as fixed bottom sheet with sticky `#btn-apply-search-filters`
    _boot_page(browser, base_url, width=390, height=844, mobile=True, dpr=2)
    assert browser.vis("#search-secondary-drawer") is False, "Mobile secondary drawer MUST start collapsed"
    browser.real_click("#btn-toggle-search-filters", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", "mobile bottom sheet open", timeout_ms=6000)

    mob_sheet = browser.eval(
        """
        (() => {
          const d = document.getElementById('search-secondary-drawer');
          const dr = d.getBoundingClientRect();
          const dock = document.getElementById('mobile-thumb-dock');
          const dockR = dock ? dock.getBoundingClientRect() : null;
          const btn = document.getElementById('btn-apply-search-filters');
          const br = btn ? btn.getBoundingClientRect() : null;
          return {
            position: getComputedStyle(d).position,
            bottom: dr.bottom,
            dockTop: dockR ? dockR.top : window.innerHeight,
            innerH: window.innerHeight,
            applyVis: window.__fvpTest.vis('#btn-apply-search-filters'),
            applyBottom: br ? br.bottom : 9999,
            applyH: br ? br.height : 0,
            applyText: btn ? btn.textContent.replace(/\\s+/g, ' ').trim() : '',
          };
        })()
        """
    )
    assert mob_sheet["position"] == "fixed", f"Mobile filter drawer must be position:fixed bottom sheet: {mob_sheet}"
    assert abs(mob_sheet["bottom"] - mob_sheet["dockTop"]) <= 6 or abs(mob_sheet["bottom"] - mob_sheet["innerH"]) <= 6, (
        f"Mobile bottom sheet not anchored above dock / bottom: {mob_sheet}"
    )
    assert mob_sheet["applyVis"] is True and mob_sheet["applyH"] >= 44 and mob_sheet["applyBottom"] <= mob_sheet["dockTop"] + 2, (
        f"Sticky #btn-apply-search-filters invalid: {mob_sheet}"
    )
    assert "החל סינון" in mob_sheet["applyText"], f"Unexpected apply button label: {mob_sheet['applyText']!r}"

    # Breakpoint crossing (Mobile Bottom Sheet open -> 1440px Desktop auto-closes sheet + backdrop)
    browser.switch_viewport(1440, 900, mobile=False, dpr=1)
    assert browser.vis("#search-secondary-drawer") is False, "Crossing 1024px Mobile->Desktop must auto-close bottom sheet"
    assert browser.vis("#search-filters-backdrop") is False, "Backdrop must also close on Mobile->Desktop crossing"

    # Re-open mobile bottom sheet and click sticky Apply -> closes sheet and triggers search
    browser.switch_viewport(390, 844, mobile=True, dpr=2)
    _ensure_mobile_search_tab(browser)
    browser.real_click("#btn-toggle-search-filters", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", "mobile bottom sheet reopened", timeout_ms=6000)
    _install_search_observer(browser)
    browser.real_click("#btn-apply-search-filters", after_ms=320)
    browser.wait_until("!window.__fvpTest.vis('#search-secondary-drawer')", "mobile filter sheet closed on apply", timeout_ms=6000)
    browser.wait_until("window.__uxSearchCalls >= 1", "search triggered by mobile filter apply", timeout_ms=10000)
    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier1-f4-mobile")
    assert_browser_clean(browser, "test_tier1_f4_collapsible_filters_desktop_inline_and_mobile_bottom_sheet")


def test_tier1_f5_tuesday_deal_admin_gating_and_auto_search(ux_env: dict[str, Any], browser: UxCDPSession) -> None:
    """F5/R3: Tuesday deal admin-only controls hidden from Guest/Regular, visible for Admin; clean chips (no IATA/`↵`); click auto-searches."""
    base_url = ux_env["base_url"]
    tuesday_path = "/?as_of=2026-11-24"

    # 1. Guest & Regular User MUST NOT see `.tuesday-paste-details` or `#btn-tuesday-refresh`
    for role_label, client, email in (
        ("guest", None, None),
        ("regular", ux_env["user_zero_pts_no_kids"], "couple.ux@gmail.com"),
    ):
        _boot_page(browser, base_url, path=tuesday_path, width=1440, height=900, mobile=False, client=client, expected_email=email)
        _wait_tuesday_strip_state(browser, "active")
        browser.real_click("#btn-tuesday-deal", after_ms=280)
        browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", f"[{role_label}] Tuesday modal open", timeout_ms=8000)

        assert browser.vis(".tuesday-paste-details") is False, f"[{role_label}] MUST NOT see .tuesday-paste-details"
        assert browser.vis("#btn-tuesday-refresh") is False, f"[{role_label}] MUST NOT see #btn-tuesday-refresh"
        browser.real_key("Escape", after_ms=200)

    # 2. Admin MUST see both `.tuesday-paste-details` and `#btn-tuesday-refresh`
    _boot_page(
        browser,
        base_url,
        path=tuesday_path,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["admin"],
        expected_email="admin.ux@gmail.com",
    )
    _wait_tuesday_strip_state(browser, "active")
    browser.real_click("#btn-tuesday-deal", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "[admin] Tuesday modal open", timeout_ms=8000)
    assert browser.vis(".tuesday-paste-details") is True, "Admin MUST see .tuesday-paste-details"
    assert browser.vis("#btn-tuesday-refresh") is True, "Admin MUST see #btn-tuesday-refresh"
    browser.real_key("Escape", after_ms=200)

    # 3. Guest click on WAW chip -> clean chips (no IATA, no `↵`, h>=44) + immediate auto-search + confirmation notice
    _boot_page(browser, base_url, path=tuesday_path, width=1440, height=900, mobile=False)
    _wait_tuesday_strip_state(browser, "active")
    browser.real_click("#btn-tuesday-deal", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal open for chip audit", timeout_ms=8000)

    chips = browser.eval(
        """
        Array.from(document.querySelectorAll('#tuesday-deal-modal .tuesday-dest-chip[data-tuesday-iata]')).map((b) => ({
          iata: b.getAttribute('data-tuesday-iata'),
          text: b.textContent.replace(/\\s+/g, ' ').trim(),
          h: b.getBoundingClientRect().height,
        }))
        """
    )
    assert len(chips) == 17, f"Expected 17 Economy destination chips, got {len(chips)}"
    for chip in chips:
        assert chip["h"] >= 44, f"Tuesday destination chip below 44px: {chip}"
        assert "↵" not in chip["text"], f"Legacy '↵' symbol leaked into chip: {chip}"
        assert not re.search(r"\b[A-Z]{3}\b", chip["text"]), f"IATA code leaked into chip text: {chip}"

    _install_search_observer(browser)
    browser.real_click(
        ".tuesday-period-card[data-period-start='2027-01-01'] .tuesday-dest-chip[data-tuesday-iata='WAW']",
        after_ms=350,
    )
    browser.wait_until("!window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal closed on chip click", timeout_ms=6000)
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "auto-search executed immediately after Tuesday deal chip click",
        timeout_ms=15000,
    )

    selected_dests = browser.eval(
        "Array.from(document.getElementById('select-destination')?.selectedOptions || []).map(o => o.value)"
    )
    assert "WAW" in selected_dests, f"Expected WAW selected in form, got {selected_dests}"

    confirm_text = str(
        browser.eval(
            """
            (() => {
              const els = Array.from(document.querySelectorAll('#m6-toast-root, #tuesday-prefilled-notice'));
              return els
                .filter((el) => {
                  const st = getComputedStyle(el);
                  return !el.hidden && st.display !== 'none' && st.visibility !== 'hidden' && el.textContent.trim().length > 0;
                })
                .map((el) => el.textContent.replace(/\\s+/g, ' ').trim())
                .join(' | ');
            })()
            """
        )
        or ""
    )
    assert "ורשה" in confirm_text and "1 בינואר – 6 בינואר 2027" in confirm_text, (
        f"Expected confirmation notice with city 'ורשה' & date range '1 בינואר – 6 בינואר 2027', got {confirm_text!r}"
    )
    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier1-f5")
    assert_browser_clean(browser, "test_tier1_f5_tuesday_deal_admin_gating_and_auto_search")


def test_tier1_f6_unified_results_info_line_and_banner_cleanup(ux_env: dict[str, Any], browser: UxCDPSession) -> None:
    """F6/AC5: Single thin collapsible `#inventory-freshness-banner` with `2+` explanation; zero yellow 0-points banner or per-card `.two-plus-note`."""
    base_url = ux_env["base_url"]
    # Sign in as 0-points user so the legacy yellow zero-points alert would have fired previously!
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_zero_pts_no_kids"],
        expected_email="couple.ux@gmail.com",
    )
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True)

    collapsed = browser.eval(
        """
        (() => {
          const b = document.getElementById('inventory-freshness-banner');
          const br = b ? b.getBoundingClientRect() : null;
          return {
            vis: window.__fvpTest.vis('#inventory-freshness-banner'),
            h: br ? br.height : 0,
            text: b ? b.textContent.replace(/\\s+/g, ' ').trim() : '',
            zeroPtsVis: window.__fvpTest.vis('#zero-points-search-alert'),
            awardNoteVis: window.__fvpTest.vis('#award-source-note-banner'),
            twoPlusInCards: document.querySelectorAll('.proposal-card .two-plus-note').length,
          };
        })()
        """
    )
    assert collapsed["vis"] is True, "Unified #inventory-freshness-banner must be visible"
    assert collapsed["h"] <= 64, f"Collapsed info strip must be thin (<=64px), got {collapsed['h']}px"
    assert "מתעדכנים" in collapsed["text"] and "איך זה עובד" in collapsed["text"], (
        f"Unified info line missing expected copy: {collapsed['text']!r}"
    )
    assert collapsed["zeroPtsVis"] is False, "Legacy yellow #zero-points-search-alert MUST be removed even with 0 Matmid points"
    assert collapsed["awardNoteVis"] is False, "Separate #award-source-note-banner MUST be merged and removed"
    assert collapsed["twoPlusInCards"] == 0, f"Repeated .two-plus-note inside cards MUST be removed, got {collapsed['twoPlusInCards']}"

    # Click expand trigger inside `#inventory-freshness-banner`
    browser.real_click_element_js(
        "document.querySelector('#inventory-freshness-banner summary, #inventory-freshness-banner button') || document.getElementById('inventory-freshness-banner')",
        what="unified info line expand trigger",
        after_ms=260,
    )
    expanded = browser.eval(
        """
        (() => {
          const b = document.getElementById('inventory-freshness-banner');
          return {
            h: b ? b.getBoundingClientRect().height : 0,
            text: b ? b.textContent.replace(/\\s+/g, ' ').trim() : '',
          };
        })()
        """
    )
    assert expanded["h"] > collapsed["h"] + 14, f"Info line did not expand on click: {collapsed['h']} -> {expanded['h']}"
    assert "2+" in expanded["text"], f"Expanded info line must explain '2+' seats: {expanded['text']!r}"
    assert "אל על" in expanded["text"], f"Expanded info line must mention EL AL / non-affiliation: {expanded['text']!r}"

    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier1-f6")
    assert_browser_clean(browser, "test_tier1_f6_unified_results_info_line_and_banner_cleanup")


def test_tier1_f7_refined_boarding_pass_colors_no_iata_and_mobile_2col_bonus(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F7/AC6: Perforated Boarding Pass, zero front IATA, green seat chip beside the date of each bonus direction,
    no chip and a muted "טיסה רגילה" line in a no-bonus direction, no lane row / bonus label; mobile: the two chips
    of a both-direction card share the route row without overlap. (The name is kept from the two-lane design.)"""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    payload = _run_specific_dates_search(
        browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ANYWHERE"], expect_cards=True
    )
    itineraries = _index_api_itineraries(payload["proposals"])

    fco_idx = _find_card_index_by_dest_name(browser, ["רומא", "Rome", "FCO"])
    ath_idx = _find_card_index_by_dest_name(browser, ["אתונה", "Athens", "ATH"])
    assert fco_idx != ath_idx, f"FCO and ATH must resolve to distinct cards: fco_idx={fco_idx}, ath_idx={ath_idx}"

    def _inspect_card(idx: int) -> dict[str, Any]:
        return browser.eval(
            f"""
            (() => {{
              const card = document.querySelectorAll('#proposals-container .proposal-card')[{idx}];
              const main = card.querySelector('.proposal-pass-main');
              const stub = card.querySelector('.proposal-pass-stub');
              const mr = main ? main.getBoundingClientRect() : null;
              const sr = stub ? stub.getBoundingClientRect() : null;

              // Collect visible front text EXCLUDING collapsed details drawer & hidden tooltips
              const clone = card.cloneNode(true);
              clone.querySelectorAll('.bf-details-drawer, .card-more-menu, .kpi-tooltip, .bf-hover-tip, [role="tooltip"], [hidden]').forEach((n) => n.remove());
              const frontText = clone.textContent.replace(/\\s+/g, ' ').trim();
              return {{
                mainRect: mr ? {{top: mr.top, bottom: mr.bottom}} : null,
                stubRect: sr ? {{top: sr.top, bottom: sr.bottom}} : null,
                frontText,
              }};
            }})()
            """
        )

    fco_d = _inspect_card(fco_idx)
    ath_d = _inspect_card(ath_idx)

    # Desktop Boarding Pass side-by-side stub
    assert fco_d["mainRect"] and fco_d["stubRect"]
    assert abs(fco_d["mainRect"]["top"] - fco_d["stubRect"]["top"]) <= 8, (
        f"Desktop boarding pass stub must sit beside main: {fco_d['mainRect']} vs {fco_d['stubRect']}"
    )
    # Zero IATA codes or flight numbers on closed card front
    assert _IATA_FRONT_RE.findall(fco_d["frontText"]) == [], f"IATA/flight leaked on FCO front: {fco_d['frontText']}"
    assert _IATA_FRONT_RE.findall(ath_d["frontText"]) == [], f"IATA/flight leaked on ATH front: {ath_d['frontText']}"
    assert "תל אביב" in fco_d["frontText"] and "רומא" in fco_d["frontText"]

    def _audit_fco_and_ath(layout: str) -> tuple[dict[str, Any], dict[str, Any]]:
        cards = _card_redesign_audit(browser)
        fco_card, ath_card = cards[fco_idx], cards[ath_idx]
        assert fco_card["destIata"] == "FCO" and fco_card["bonusDirections"] == "both", fco_card
        assert ath_card["destIata"] == "ATH" and ath_card["bonusDirections"] == "outbound", ath_card
        for one in (fco_card, ath_card):
            _assert_redesigned_card(
                one,
                itineraries[_audited_card_key(one)],
                layout=layout,
                locale="he",
                has_kids=False,
                ctx=f"tier1-f7-{layout}",
            )
        return fco_card, ath_card

    # Chromatic + placement assertions (headless Chrome without a mouse = wide touch layout):
    # FCO 2-way -> a green "2+ בונוס" chip beside EACH date; ATH 1-way -> green chip at the outbound date only,
    # and at the return date no chip but the muted grey "טיסה רגילה" line. No lane row, no bonus label.
    fco_w, ath_w = _audit_fco_and_ath("wide")
    assert [ep["chip"]["text"] for ep in fco_w["endpoints"]] == ["2+ בונוס", "2+ בונוס"], fco_w["endpoints"]
    for ep in fco_w["endpoints"]:
        assert _is_green_text(ep["chip"]["color"]) and _is_soft_green_bg(ep["chip"]["bg"]), f"2-way chip expected green: {ep}"
        assert ep["flight"] is None, f"a bonus direction shows no flight line on a touch screen: {ep}"
    ath_out, ath_in = ath_w["endpoints"]
    assert ath_out["chip"]["text"] == "2+ בונוס" and _is_soft_green_bg(ath_out["chip"]["bg"]), f"ATH outbound chip: {ath_out}"
    assert ath_in["chip"] is None and ath_in["chipCount"] == 0, f"ATH return (no bonus) must not show a chip: {ath_in}"
    assert ath_in["flight"] is None and ath_in["emptyLeg"] is not None and ath_in["emptyLeg"]["visible"], (
        f"ATH return expected honest Variation B empty leg: {ath_in}"
    )
    assert ath_in["emptyLeg"]["statusText"] == "אין בונוס בחזור" and ath_in["emptyLeg"]["hasAlertTrigger"], (
        f"ATH return missing honest status/alert trigger: {ath_in}"
    )
    assert "טיסה רגילה" not in ath_w["frontText"], f"fabricated 'טיסה רגילה' leaked into ATH front: {ath_w['frontText']}"
    assert "ללא בונוס" not in ath_d["frontText"], f"the 'ללא בונוס' lane copy must be gone: {ath_d['frontText']}"
    assert fco_w["laneCount"] == ath_w["laneCount"] == 0 and fco_w["badgeCount"] == ath_w["badgeCount"] == 0

    # Mobile 390x844: stub stacks below main; chips stay beside their dates; the two chips of the both-direction
    # card are on ONE row without overlap; the one-direction card keeps a single chip and no "טיסה רגילה" text.
    browser.switch_viewport(390, 844, mobile=True, dpr=2)
    browser.real_click("#btn-mobile-dock-results", after_ms=300)
    ath_m = _inspect_card(ath_idx)
    assert ath_m["stubRect"]["top"] >= ath_m["mainRect"]["bottom"] - 6, (
        f"Mobile boarding pass stub must stack below main: main={ath_m['mainRect']}, stub={ath_m['stubRect']}"
    )
    fco_n, ath_n = _audit_fco_and_ath("narrow")
    c0, c1 = fco_n["endpoints"][0]["chip"]["rect"], fco_n["endpoints"][1]["chip"]["rect"]
    assert abs(c0["top"] - c1["top"]) <= 5, f"Mobile seat chips of a 2-way card must share 1 row: {c0} vs {c1}"
    # No horizontal overlap (in RTL c0 is right of c1, or vice versa)
    assert c0["right"] <= c1["left"] + 2 or c1["right"] <= c0["left"] + 2, (
        f"Mobile seat chips overlap horizontally: {c0} vs {c1}"
    )
    assert ath_n["endpoints"][0]["chip"]["text"] == "2+ בונוס" and ath_n["endpoints"][1]["chip"] is None, ath_n["endpoints"]
    assert "טיסה רגילה" not in ath_n["frontText"], f"mobile shows no plain-flight text: {ath_n['frontText']}"

    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier1-f7-mobile")
    assert_browser_clean(browser, "test_tier1_f7_refined_boarding_pass_colors_no_iata_and_mobile_2col_bonus")


def test_tier1_f8_rating_1_to_10_details_drawer_and_desktop_hover_tooltips(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F8/AC7: `1–10` rating + tier word cross-checked with API, adjacent `פרטים נוספים ▾` thin-row drawer, & 4 desktop Hover Tooltips."""
    base_url = ux_env["base_url"]
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )
    api_payload = _run_specific_dates_search(
        browser,
        dep_date=PESACH_DEP,
        ret_date=PESACH_RET,
        dest_codes=["ROM"],
        expect_cards=True,
    )
    proposals = api_payload.get("proposals") or []
    assert len(proposals) >= 1, f"Expected >=1 Pesach FCO proposal from live API, got {api_payload}"
    first_api_ctos = proposals[0].get("combined_trip_optimization_score")
    exp_score10, exp_word = _expected_rating_10(first_api_ctos, locale="he")

    # 1. Cross-check `.stub-ctos-badge` against live API formula
    badge = browser.eval(
        """
        (() => {
          const b = document.querySelector('#proposals-container .proposal-card .stub-ctos-badge');
          if (!b) return null;
          const clone = b.cloneNode(true);
          clone.querySelectorAll('.kpi-tooltip, .bf-hover-tip, [role="tooltip"], [hidden]').forEach((n) => n.remove());
          return {
            rating10: b.getAttribute('data-rating-10'),
            ctosRaw: b.getAttribute('data-ctos-raw'),
            text: clone.textContent.replace(/\\s+/g, ' ').trim(),
          };
        })()
        """
    )
    assert badge is not None, "Missing .stub-ctos-badge on rendered card"
    assert "/100" not in badge["text"], f"Legacy '/100' score leaked into stub badge: {badge}"
    assert "★" not in badge["text"] and "☆" not in badge["text"], f"Unexpected star glyphs in 1-10 badge: {badge}"
    assert float(badge["rating10"]) == exp_score10, (
        f"data-rating-10 mismatch vs API CTOS {first_api_ctos}: got {badge['rating10']}, expected {exp_score10}"
    )
    assert f"{exp_score10:.1f}" in badge["text"] and exp_word in badge["text"], (
        f"Badge text {badge['text']!r} missing expected score {exp_score10:.1f} or tier word {exp_word!r}"
    )

    # 2. Desktop Hover Tooltips on all 4 targets: workday, school break, weather, and stub rating badge
    tooltip_targets = browser.eval(
        """
        (() => {
          const card = document.querySelector('#proposals-container .proposal-card');
          const cands = Array.from(
            card.querySelectorAll('[data-kpi], [data-tooltip-kind], .kpi-cell, .kpi-pill, .metric-pill, .kpi-chip, .stub-weather-card, .stub-ctos-badge, [aria-describedby], [tabindex]')
          );
          const pick = (directSel, kws) => {
            const direct = directSel ? card.querySelector(directSel) : null;
            if (direct && !direct.hasAttribute('data-ux-tip-target')) return direct;
            for (const kw of kws) {
              const found = cands.find((el) => {
                if (el.hasAttribute('data-ux-tip-target')) return false;
                const txt = (el.textContent || '');
                const kind = (el.getAttribute('data-tooltip-kind') || '') + ' ' + (el.getAttribute('data-kpi') || '');
                return txt.includes(kw) || kind.toLowerCase().includes(kw.toLowerCase());
              });
              if (found) return found;
            }
            return null;
          };
          const out = {};
          const mapping = [
            ['workdays', '[data-kpi="workdays-cost"]', ['חופשת עבודה', 'ימי חופש', 'עבודה', 'workday']],
            ['school', '[data-kpi="school-fit"]', ['בי״ס', 'בי"ס', 'בית ספר', 'school']],
            ['weather', '.stub-weather-card, [data-kpi="weather"]', ['°', 'מזג', 'weather']],
          ];
          for (const [key, directSel, kws] of mapping) {
            const el = pick(directSel, kws);
            if (el) {
              el.setAttribute('data-ux-tip-target', key);
              out[key] = true;
            } else {
              out[key] = false;
            }
          }
          const badgeEl = card.querySelector('.stub-ctos-badge');
          if (badgeEl) { badgeEl.setAttribute('data-ux-tip-target', 'rating'); out.rating = true; }
          return out;
        })()
        """
    )
    for key in ("workdays", "school", "weather", "rating"):
        assert tooltip_targets.get(key) is True, f"Missing desktop hover tooltip target {key!r}: {tooltip_targets}"
        sel = f"[data-ux-tip-target='{key}']"
        browser.hover(sel, after_ms=260)
        tip_info = browser.eval(
            f"""
            (() => {{
              const host = document.querySelector({json.dumps(sel)});
              const tips = Array.from(document.querySelectorAll('.kpi-tooltip, .bf-hover-tip, [role="tooltip"]')).filter((t) => {{
                const st = getComputedStyle(t);
                const r = t.getBoundingClientRect();
                return !t.hidden && st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) > 0.1 && r.width > 10 && r.height > 10;
              }});
              return {{
                count: tips.length,
                text: tips.map((t) => t.textContent.replace(/\\s+/g, ' ').trim()).join(' | '),
                hasTitleAttr: Boolean(host && host.getAttribute('title')),
              }};
            }})()
            """
        )
        assert tip_info["count"] >= 1 and len(tip_info["text"]) >= 4, (
            f"Desktop hover tooltip did not become visible on {key!r}: {tip_info}"
        )
        browser.unhover(after_ms=140)

        # Keyboard accessibility in Hebrew: focus opens tooltip, Escape dismisses it
        browser.eval(f"document.querySelector({json.dumps(sel)})?.focus(); true")
        browser.pump(180)
        kb_open = bool(
            browser.eval(
                """
                Array.from(document.querySelectorAll('.kpi-tooltip, .bf-hover-tip, [role="tooltip"]')).some((t) => {
                  const st = getComputedStyle(t);
                  const r = t.getBoundingClientRect();
                  return !t.hidden && st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) > 0.1 && r.width > 10 && r.height > 10;
                })
                """
            )
        )
        assert kb_open is True, f"Keyboard focus did not open tooltip on {key!r}"
        browser.real_key("Escape", after_ms=160)
        kb_closed = bool(
            browser.eval(
                """
                Array.from(document.querySelectorAll('.kpi-tooltip, .bf-hover-tip, [role="tooltip"]')).every((t) => {
                  const st = getComputedStyle(t);
                  const r = t.getBoundingClientRect();
                  return t.hidden || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) <= 0.1 || r.width <= 0 || r.height <= 0;
                })
                """
            )
        )
        assert kb_closed is True, f"Escape did not close keyboard-opened tooltip on {key!r}"

    # 3. `פרטים נוספים ▾` toggle directly above `.bf-details-drawer` with thin divider rows & complete content
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=260)
    drawer_audit = browser.eval(
        """
        (() => {
          const card = document.querySelector('#proposals-container .proposal-card');
          const toggle = card.querySelector('.bf-details-toggle');
          const drawer = card.querySelector('.bf-details-drawer');
          if (!toggle || !drawer) return null;
          const tr = toggle.getBoundingClientRect();
          const dr = drawer.getBoundingClientRect();
          const rows = Array.from(drawer.children).filter((c) => c.getBoundingClientRect().height > 0);
          const nestedShadows = rows.filter((r) => {
            const sh = getComputedStyle(r).boxShadow;
            return sh && sh !== 'none';
          }).length;
          return {
            expanded: toggle.getAttribute('aria-expanded'),
            drawerVis: window.__fvpTest.vis('#proposals-container .proposal-card .bf-details-drawer'),
            gapY: dr.top - tr.bottom,
            diffLeft: Math.abs(dr.left - tr.left),
            diffRight: Math.abs(dr.right - tr.right),
            rowCount: rows.length,
            nestedShadows,
            text: drawer.textContent.replace(/\\s+/g, ' ').trim(),
          };
        })()
        """
    )
    assert drawer_audit is not None and drawer_audit["drawerVis"] is True, f"Details drawer failed to open: {drawer_audit}"
    assert drawer_audit["expanded"] == "true"
    assert -2 <= drawer_audit["gapY"] <= 6, f".bf-details-toggle must sit directly above .bf-details-drawer: {drawer_audit}"
    assert drawer_audit["diffLeft"] <= 4 and drawer_audit["diffRight"] <= 4, (
        f".bf-details-drawer must align horizontally with toggle: {drawer_audit}"
    )
    assert drawer_audit["nestedShadows"] == 0, f"Drawer rows must use thin dividers (no nested boxed cards): {drawer_audit}"
    d_text = drawer_audit["text"]
    assert re.search(r"LY\d+", d_text) and re.search(r"\d{2}:\d{2}", d_text), f"Drawer missing EL AL flight numbers/times: {d_text}"
    assert "°" in d_text or "מזג" in d_text, f"Drawer missing weather details: {d_text}"
    assert "ילד/ה 1" in d_text and "ילד/ה 2" in d_text, f"Drawer missing per-child school breakdown for 2 kids: {d_text}"
    assert "נועם" not in d_text and "מאיה" not in d_text, f"PII child first names leaked into details drawer: {d_text}"
    assert "×" in d_text or "יעילות" in d_text, f"Drawer missing efficiency ratio / weighted score: {d_text}"

    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier1-f8")
    assert_browser_clean(browser, "test_tier1_f8_rating_1_to_10_details_drawer_and_desktop_hover_tooltips")


def test_tier1_f9_labeled_card_actions_overflow_menu_and_google_flights_handoff(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F9/AC8: Labeled card actions (`>=44px` mobile, fixes `m6_features.css`), exact 2-item `⋯ עוד` menu, and full `#booking-handoff-modal` Google Flights flow."""
    base_url = ux_env["base_url"]
    for vw, vh, is_mob, dpr in ((1440, 900, False, 1), (390, 844, True, 2)):
        ctx = f"tier1-f9-{'mobile' if is_mob else 'desktop'}"
        _boot_page(browser, base_url, width=vw, height=vh, mobile=is_mob, dpr=dpr)
        _run_specific_dates_search(
            browser,
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            dest_codes=["ROM"],
            expect_cards=True,
            is_mobile=is_mob,
        )

        actions = browser.eval(
            """
            (() => {
              const card = document.querySelector('#proposals-container .proposal-card');
              const inspect = (sel) => {
                const el = card.querySelector(sel);
                if (!el) return null;
                const r = el.getBoundingClientRect();
                const lbl = el.querySelector('.btn-save-favorite-label')
                  || el.querySelector('span:not([aria-hidden="true"]):not(.btn-save-favorite-icon)')
                  || el;
                const lr = lbl.getBoundingClientRect();
                return {
                  tag: el.tagName,
                  href: el.getAttribute('href') || '',
                  text: el.textContent.replace(/\\s+/g, ' ').trim(),
                  w: r.width,
                  h: r.height,
                  labelW: lr.width,
                };
              };
              return {
                book: inspect('a.btn-elal-book[data-elal-book-link="true"]'),
                save: inspect('.btn-save-favorite'),
                more: inspect('.btn-card-more'),
              };
            })()
            """
        )
        min_h = 44
        for name, expected_word in (("book", "המשך להזמנה"), ("save", "שמיר"), ("more", "עוד")):
            btn = actions[name]
            assert btn is not None, f"[{ctx}] Missing card action {name!r}"
            assert btn["h"] >= min_h, f"[{ctx}] Card action {name!r} height {btn['h']} < {min_h}px: {btn}"
            assert expected_word in btn["text"] and len(btn["text"]) >= 3 and btn["labelW"] >= 16, (
                f"[{ctx}] Card action {name!r} missing visible text label: {btn}"
            )
        assert actions["book"]["tag"] == "A" and "google.com/travel/flights" in actions["book"]["href"], (
            f"[{ctx}] Primary book button must be <a> with Google Flights href: {actions['book']}"
        )

        # Open `⋯ עוד` overflow menu -> MUST have EXACTLY 2 visible items (Share + EL AL Guide, NO duplicate details, each >=44px)
        browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=250)
        menu_items = browser.eval(
            """
            (() => {
              const menu = document.querySelector('#proposals-container .proposal-card .card-more-menu');
              if (!menu) return null;
              const items = Array.from(menu.querySelectorAll('button, a')).filter((el) => {
                const st = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                return !el.hidden && st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0;
              });
              return items.map((el) => {
                const r = el.getBoundingClientRect();
                return {cls: el.className, text: el.textContent.replace(/\\s+/g, ' ').trim(), h: r.height};
              });
            })()
            """
        )
        assert menu_items is not None and len(menu_items) == 2, (
            f"[{ctx}] .card-more-menu must have EXACTLY 2 items (Share + Guide), got {menu_items}"
        )
        for item in menu_items:
            assert item["h"] >= 44, f"[{ctx}] Overflow menu item below 44px: {item}"
        combined_menu = " ".join(i["text"] for i in menu_items)
        assert "שתף" in combined_menu and "מדריך" in combined_menu, f"[{ctx}] Missing Share/Guide in more menu: {menu_items}"
        assert "פרטים נוספים" not in combined_menu, f"[{ctx}] Duplicate 'פרטים נוספים' leaked into more menu: {menu_items}"

        # Share modal works from overflow menu
        browser.real_click("#proposals-container .proposal-card .card-more-menu .btn-share-plan", after_ms=260)
        browser.wait_until("window.__fvpTest.vis('#share-plan-modal')", f"[{ctx}] #share-plan-modal open", timeout_ms=6000)
        browser.real_key("Escape", after_ms=220)
        browser.wait_until("!window.__fvpTest.vis('#share-plan-modal')", f"[{ctx}] #share-plan-modal closed", timeout_ms=6000)

        # EL AL Booking Guide works from overflow menu
        if not browser.vis("#proposals-container .proposal-card .card-more-menu"):
            browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=220)
        browser.real_click("#proposals-container .proposal-card .card-more-menu .btn-booking-guide", after_ms=280)
        browser.wait_until(
            "window.__fvpTest.vis('#booking-handoff-modal') || window.__fvpTest.vis('#booking-guide-modal')",
            f"[{ctx}] booking guide modal open",
            timeout_ms=8000,
        )
        browser.real_key("Escape", after_ms=220)
        browser.wait_until(
            "!window.__fvpTest.vis('#booking-handoff-modal') && !window.__fvpTest.vis('#booking-guide-modal')",
            f"[{ctx}] booking guide modal closed",
            timeout_ms=6000,
        )

        # Primary CTA opens `#booking-handoff-modal` with intact Google Flights pre-filled links
        browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=300)
        browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", f"[{ctx}] #booking-handoff-modal open", timeout_ms=8000)
        assert_booking_modal_geometry(browser, vw=vw, vh=vh, is_mobile=is_mob, context=ctx)

        gf_links = browser.eval(
            """
            Array.from(document.querySelectorAll('#booking-handoff-cta-group a[href]')).map((a) => ({
              id: a.id,
              href: a.getAttribute('href') || '',
              target: a.getAttribute('target') || '',
              rel: a.getAttribute('rel') || '',
            }))
            """
        )
        assert len(gf_links) >= 1, f"[{ctx}] No Google Flights links in #booking-handoff-cta-group"
        for lnk in gf_links:
            q_text, _ = _parse_google_flights_url(lnk["href"], context=f"{ctx}:{lnk['id']}")
            assert "Rome" in q_text and "Tel Aviv" in q_text, f"[{ctx}] GF link missing route: {q_text!r}"
            assert CLEAN_DEP in q_text and CLEAN_RET in q_text, f"[{ctx}] GF link missing dates: {q_text!r}"
            assert lnk["target"] == "_blank" and "noopener" in lnk["rel"], f"[{ctx}] Unsafe link attrs: {lnk}"

        browser.real_key("Escape", after_ms=220)
        cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context=ctx)

    assert_browser_clean(browser, "test_tier1_f9_labeled_card_actions_overflow_menu_and_google_flights_handoff")


def test_tier1_f10_repo_invariants_sw_v8_schema_and_protected_files() -> None:
    """F10/F11/R4 (Static, <0.2s): `sw.js` v9, byte-identical `schema.sql`, protected files & DB SHA-256, `app.css`/`index.html` invariants, 0 `TestCase`.

    The function name keeps its historical `sw_v8`; the pinned cache name is the current one (`-v9`).
    """
    # 1. Service Worker cache bump to v9 (the card redesign changed `app.js` / `app.css`)
    sw_text = (REPO_ROOT / "frontend/public/sw.js").read_text(encoding="utf-8")
    assert "const CACHE_NAME = 'family-vacation-planner-v19';" in sw_text, (
        "frontend/public/sw.js MUST update CACHE_NAME to 'family-vacation-planner-v19'"
    )
    assert "family-vacation-planner-v8" not in sw_text, "the previous cache name must not remain in frontend/public/sw.js"

    # 2. Byte-for-byte schema parity
    s1 = (REPO_ROOT / "backend/app/storage_cache/schema.sql").read_bytes()
    s2 = (REPO_ROOT / "backend/app/db/schema.sql").read_bytes()
    assert s1 == s2, "backend/app/storage_cache/schema.sql and backend/app/db/schema.sql MUST be byte-identical"

    # 3. Production SQLite DB untouched (exact SHA-256) & POST-R6 strict 1-file data/ invariant (ZERO -wal/-shm)
    data_files = sorted(p.name for p in (REPO_ROOT / "data").iterdir())
    assert data_files == ["vacation_planner.db"], (
        f"POST-R6 violation: data/ must contain ONLY ['vacation_planner.db'], got {data_files}"
    )
    assert not (REPO_ROOT / "data/vacation_planner.db-wal").exists(), "POST-R6 violation: data/vacation_planner.db-wal exists"
    assert not (REPO_ROOT / "data/vacation_planner.db-shm").exists(), "POST-R6 violation: data/vacation_planner.db-shm exists"
    db_bytes = (REPO_ROOT / "data/vacation_planner.db").read_bytes()
    actual_sha = hashlib.sha256(db_bytes).hexdigest()
    assert actual_sha == EXPECTED_DB_SHA256, (
        f"data/vacation_planner.db SHA-256 mutated! expected={EXPECTED_DB_SHA256}, actual={actual_sha}"
    )

    # 4. Protected files untouched: tracked files via git status + pre-existing untracked PDF pinned by SHA-256
    arch_pdf = REPO_ROOT / "docs/breezyflights_architecture_for_dummies.pdf"
    assert arch_pdf.exists(), "Protected docs/breezyflights_architecture_for_dummies.pdf is missing"
    actual_pdf_sha = hashlib.sha256(arch_pdf.read_bytes()).hexdigest()
    assert actual_pdf_sha == EXPECTED_ARCH_PDF_SHA256, (
        f"docs/breezyflights_architecture_for_dummies.pdf SHA-256 mutated! "
        f"expected={EXPECTED_ARCH_PDF_SHA256}, actual={actual_pdf_sha}"
    )
    protected_tracked = [
        "chrome_extension/content.js",
        "ios_safari_userscript/",
        "data/vacation_planner.db",
    ]
    git_out = subprocess.check_output(
        ["git", "status", "--short", "--", *protected_tracked],
        cwd=str(REPO_ROOT),
        text=True,
    ).strip()
    assert git_out == "", f"Protected tracked files were modified:\n{git_out}"

    # 5. Hard `app.css` invariants + `#zone-profile[data-sheet-view="travelers"]` strictly inside `@media (min-width: 1180px)`
    css = (REPO_ROOT / "frontend/src/styles/app.css").read_text(encoding="utf-8")
    forbidden_css_words = re.findall(r"(?i)(left|right|ellipsis)", css)
    assert forbidden_css_words == [], f"app.css forbidden words (left/right/ellipsis): {forbidden_css_words[:10]}"
    assert re.findall(r"@media[^{]*max-width", css, re.I) == [], "app.css MUST NOT contain @media max-width"
    min_widths = [int(m) for m in re.findall(r"@media\s*\(\s*min-width\s*:\s*(\d+)px\s*\)", css)]
    assert min_widths == [560, 640, 768, 900, 1024, 1180, 1260, 1280, 1360, 1440], (
        f"app.css @media min-width breakpoints changed: {min_widths}"
    )
    ds_sels = {m.group(0).strip() for m in re.finditer(r"[^\n{};]*dashboard-shell[^\n{};]*", css)}
    assert ds_sels == {".dashboard-shell"}, f"app.css dashboard-shell selectors violation: {ds_sels}"

    m1180 = re.search(r"@media\s*\(\s*min-width\s*:\s*1180px\s*\)\s*\{", css)
    assert m1180 is not None, "Missing @media (min-width: 1180px) block in app.css"
    depth = 1
    pos = m1180.end()
    while pos < len(css) and depth > 0:
        if css[pos] == "{":
            depth += 1
        elif css[pos] == "}":
            depth -= 1
        pos += 1
    block_1180 = css[m1180.start():pos]
    outside_1180 = css[:m1180.start()] + css[pos:]
    assert '#zone-profile[data-sheet-view="travelers"]' in block_1180, (
        'app.css MUST preserve #zone-profile[data-sheet-view="travelers"] inside @media (min-width: 1180px)'
    )
    assert '#zone-profile[data-sheet-view="travelers"]' not in outside_1180, (
        '#zone-profile[data-sheet-view="travelers"] must only appear inside @media (min-width: 1180px)'
    )

    # Dead CSS selector cleanup verification
    for fpath in (REPO_ROOT / "frontend").rglob("*"):
        if fpath.is_file():
            assert "proposal-header-actions" not in fpath.read_text(encoding="utf-8", errors="ignore"), (
                f"Dead selector .proposal-header-actions still exists in {fpath}"
            )

    # 6. Strict `[data-he][data-en]` leaf-node & pairing invariant in `frontend/index.html`
    class _LeafChecker(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.stack: list[dict[str, Any]] = []
            self.violations: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            attr_map = dict(attrs)
            if self.stack and self.stack[-1]["has_i18n"]:
                self.violations.append(
                    f"<{self.stack[-1]['tag']} id={self.stack[-1]['id']}> has child <{tag}> inside [data-he]/[data-en]"
                )
            has_he, has_en = "data-he" in attr_map, "data-en" in attr_map
            if has_he != has_en or (has_he and (not attr_map["data-he"] or not attr_map["data-en"])):
                self.violations.append(f"Unpaired/empty data-he/data-en on <{tag} id={attr_map.get('id')}>")
            has_ahe, has_aen = "data-aria-he" in attr_map, "data-aria-en" in attr_map
            if has_ahe != has_aen:
                self.violations.append(f"Unpaired data-aria-he/en on <{tag} id={attr_map.get('id')}>")
            void_tags = {
                "area", "base", "br", "col", "embed", "hr", "img",
                "input", "link", "meta", "source", "track", "wbr",
            }
            if tag.lower() not in void_tags:
                self.stack.append({"tag": tag, "id": attr_map.get("id"), "has_i18n": has_he or has_en})

        def handle_endtag(self, tag: str) -> None:
            if self.stack and self.stack[-1]["tag"] == tag:
                self.stack.pop()

    checker = _LeafChecker()
    checker.feed((REPO_ROOT / "frontend/index.html").read_text(encoding="utf-8"))
    assert checker.violations == [], f"frontend/index.html i18n leaf/pairing violations: {checker.violations[:10]}"

    # 7. Forbidden & removed UX tokens across all 7 client assets (including `frontend/src/types/domain.ts`)
    domain_ts = REPO_ROOT / "frontend/src/types/domain.ts"
    assert domain_ts.exists(), "Expected frontend/src/types/domain.ts to exist"
    client_assets = [
        "frontend/index.html",
        "frontend/src/app.js",
        "frontend/src/m6_features.js",
        "frontend/src/styles/app.css",
        "frontend/src/styles/m6_features.css",
        "frontend/public/manifest.webmanifest",
        "frontend/src/types/domain.ts",
    ]
    removed_ux_tokens = (
        "≤",
        "∞",
        "צייד בונוסים",
        "צייד",
        "ציד",
        "תעדוף חכם",
        "סינון קשיח",
        "מיקסום שנתי",
        "מצב חגי משק אוטומטי",
    )
    for rel in client_assets:
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"(?<![א-ת])(?:של\s+)?(?:ה|ל|ב|ו|ש|כ)?בוגרים(?![א-ת])", txt), f"Forbidden 'בוגרים' in {rel}"
        assert not re.search(r"(?<![א-ת])יוני(?![א-ת])", txt), f"Forbidden 'יוני' in {rel}"
        if rel.endswith(".js"):
            assert not re.search(r"\$(?!\{|/)", txt), f"Forbidden '$' (outside '${{' / '$/') found in {rel}"
        else:
            assert "$" not in txt, f"Forbidden '$' found in {rel}"
        for tok in (
            "yoni",
            "budovsky",
            "בודובסקי",
            "חיסכון",
            "¢",
            "הערכת",
            "מזומן",
            "Est. Cash",
            "נקודות:",
            "לא מחייב",
            "non-binding",
        ):
            assert tok.lower() not in txt.lower(), f"Forbidden token {tok!r} found in {rel}"
        for rem in removed_ux_tokens:
            assert rem not in txt, f"Removed UX token {rem!r} leaked into {rel}"
        if rel != "frontend/src/m6_features.js":
            assert "(ANYWHERE)" not in txt, f"Removed '(ANYWHERE)' leaked into {rel}"
        else:
            anywhere_lines = [ln for ln in txt.splitlines() if "(ANYWHERE)" in ln]
            assert len(anywhere_lines) <= 1, f"Unexpected multiple '(ANYWHERE)' lines in m6_features.js: {anywhere_lines}"
            for ln in anywhere_lines:
                assert "anywhereDest" in ln and "share_of_searches_pct" in ln, (
                    f"Unexpected '(ANYWHERE)' occurrence outside admin telemetry in m6_features.js: {ln!r}"
                )

    # 8. Pure-pytest discovery isolation invariant (0 unittest.TestCase subclasses & 0 load_tests in this file)
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    testcase_classes = [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        and any(
            (isinstance(b, ast.Name) and b.id == "TestCase")
            or (isinstance(b, ast.Attribute) and b.attr == "TestCase")
            for b in node.bases
        )
    ]
    load_tests_funcs = [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "load_tests"
    ]
    assert testcase_classes == [], f"test_ux_simplification_e2e.py MUST NOT define unittest.TestCase: {testcase_classes}"
    assert load_tests_funcs == [], f"test_ux_simplification_e2e.py MUST NOT define load_tests: {load_tests_funcs}"

    # 9. Exact AST count of legacy 4-tier unittest suite == 400 (169 + 161 + 36 + 34)
    legacy_expected = [
        ("tests/e2e/test_tier1_features.py", 169),
        ("tests/e2e/test_tier2_boundaries.py", 161),
        ("tests/e2e/test_tier3_pairwise.py", 36),
        ("tests/e2e/test_tier4_scenarios.py", 34),
    ]
    legacy_total = 0
    for rel_path, exp_cnt in legacy_expected:
        ltree = ast.parse((REPO_ROOT / rel_path).read_text(encoding="utf-8"))
        bases_map: dict[str, list[str]] = {}
        methods_map: dict[str, list[str]] = {}
        for node in ltree.body:
            if isinstance(node, ast.ClassDef):
                bnames = []
                for b in node.bases:
                    if isinstance(b, ast.Name):
                        bnames.append(b.id)
                    elif isinstance(b, ast.Attribute):
                        bnames.append(b.attr)
                bases_map[node.name] = bnames
                methods_map[node.name] = [
                    fn.name for fn in node.body if isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_")
                ]

        def _inherits_testcase(cls_name: str, seen: Optional[set[str]] = None) -> bool:
            seen = seen or set()
            if cls_name in seen:
                return False
            seen.add(cls_name)
            for b in bases_map.get(cls_name, []):
                if b == "TestCase" or b.endswith("TestCase") or b.endswith("TestBase") or _inherits_testcase(b, seen):
                    return True
            return False

        file_cnt = sum(len(m) for c, m in methods_map.items() if _inherits_testcase(c))
        assert file_cnt == exp_cnt, f"Legacy AST test count drift in {rel_path}: got {file_cnt}, expected {exp_cnt}"
        legacy_total += file_cnt
    assert legacy_total == 400, f"Expected exact 400 legacy AST tests across tiers 1-4, got {legacy_total}"


# ===========================================================================
# TIER 2 — Boundary & Edge-Case Verification (`17` tests)
# ===========================================================================
def test_tier2_rating_1_to_10_formula_clamping_and_tier_thresholds(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F8 Boundary (100% opaque-box): Clamping `[1.0..10.0]` and exact tier word thresholds across 14 boundary values in `he` & `en`."""
    base_url = ux_env["base_url"]
    boundary_scores = [0, 5, 10, 49.4, 49.95, 50.0, 64.4, 64.95, 65.0, 79.4, 79.95, 80.0, 100, 125]

    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    _set_date_value(browser, "#input-dep-date", CLEAN_DEP)
    _set_date_value(browser, "#input-ret-date", CLEAN_RET)
    _select_destinations_via_picker(browser, ["ROM"])

    # Opaque-box fetch wrapper ONLY for POST /api/v1/vacations/search:
    # clones the real backend proposal with boundary CTOS scores & unique IDs/dates so the real UI pipeline renders all 14 cards.
    browser.eval(
        f"""
        (() => {{
          const boundaryScores = {json.dumps(boundary_scores)};
          const origFetch = window.fetch.bind(window);
          window.__tier2RatingCompleted = 0;
          window.fetch = async function(input, init) {{
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            if (url.includes('/api/v1/vacations/search')) {{
              const resp = await origFetch(input, init);
              const data = await resp.clone().json();
              const baseProp = (data.proposals && data.proposals[0]) || null;
              let outResp = resp;
              if (baseProp) {{
                const cloned = boundaryScores.map((sc, idx) => {{
                  const p = JSON.parse(JSON.stringify(baseProp));
                  const uid = 'boundary-ctos-' + idx + '-' + String(sc).replace('.', '_');
                  p.id = uid;
                  p.itinerary_id = uid;
                  p.combined_trip_optimization_score = sc;
                  // Vary day offset & flight number slightly so deduplicator preserves all 14 boundary cards
                  const day = String(1 + idx).padStart(2, '0');
                  const retDay = String(8 + idx).padStart(2, '0');
                  p.departure_date = '2027-05-' + day;
                  p.return_date = '2027-05-' + retDay;
                  if (p.itinerary) {{
                    p.itinerary.id = uid;
                    p.itinerary.departure_date = p.departure_date;
                    p.itinerary.return_date = p.return_date;
                    if (Array.isArray(p.itinerary.outbound_legs) && p.itinerary.outbound_legs[0]) {{
                      p.itinerary.outbound_legs[0].flight_number = 'LY' + (380 + idx);
                    }}
                  }}
                  return p;
                }});
                data.proposals = cloned;
                data.count = cloned.length;
                outResp = new Response(JSON.stringify(data), {{
                  status: resp.status,
                  headers: {{'Content-Type': 'application/json'}},
                }});
              }}
              window.__tier2RatingCompleted += 1;
              return outResp;
            }}
            return origFetch(input, init);
          }};
          return true;
        }})()
        """
    )

    for locale in ("he", "en"):
        if locale == "en":
            _switch_locale_via_ui(browser, "en", is_mobile=False)
        prev_completed = int(browser.eval("window.__tier2RatingCompleted || 0"))
        browser.real_click("#btn-run-search", after_ms=300)
        browser.wait_until(
            f"(window.__tier2RatingCompleted || 0) > {prev_completed} && "
            f"document.querySelectorAll('#proposals-container .proposal-card .stub-ctos-badge').length >= 1",
            f"initial boundary rating cards rendered in {locale}",
            timeout_ms=12000,
        )
        # Allow renderProposals() microtask to finish before checking pagination count
        browser.pump(180)
        # Feed paginates at 6 cards by default; expand ONLY when fewer than 14 cards are shown & toggle is not in collapse state
        cur_cards = int(
            browser.eval("document.querySelectorAll('#proposals-container .proposal-card .stub-ctos-badge').length")
        )
        if cur_cards < len(boundary_scores):
            _expand_all_proposals_if_paginated(browser)
        browser.wait_until(
            f"document.querySelectorAll('#proposals-container .proposal-card .stub-ctos-badge').length === {len(boundary_scores)}",
            f"14 boundary rating cards rendered in {locale}",
            timeout_ms=12000,
        )

        badges = browser.eval(
            """
            Array.from(document.querySelectorAll('#proposals-container .proposal-card')).map((card) => {
              const b = card.querySelector('.stub-ctos-badge');
              const clone = b.cloneNode(true);
              clone.querySelectorAll('.kpi-tooltip, .bf-hover-tip, [role="tooltip"], [hidden]').forEach((n) => n.remove());
              const drawerText = card.querySelector('.bf-details-drawer')?.textContent || '';
              const fm = drawerText.match(/LY(\\d+)/);
              return {
                flightNum: fm ? ('LY' + fm[1]) : '',
                rating10: b.getAttribute('data-rating-10'),
                ctosRaw: b.getAttribute('data-ctos-raw'),
                text: clone.textContent.replace(/\\s+/g, ' ').trim(),
              };
            })
            """
        )
        assert len(badges) == len(boundary_scores), f"[{locale}] Expected {len(boundary_scores)} badges, got {len(badges)}"
        # Map rendered badges by unique synthetic outbound flight number (`LY380`..`LY393`) since `data-ctos-raw` rounds 49.95 -> 50.0
        by_flight = {b["flightNum"]: b for b in badges}
        for idx, raw_sc in enumerate(boundary_scores):
            exp_flight = f"LY{380 + idx}"
            assert exp_flight in by_flight, f"[{locale}] Missing rendered card for boundary CTOS={raw_sc} ({exp_flight}): {badges}"
            b = by_flight[exp_flight]
            exp_score10, exp_word = _expected_rating_10(raw_sc, locale=locale)
            assert "/100" not in b["text"], f"[{locale}] Legacy '/100' leaked at CTOS={raw_sc}: {b}"
            assert float(b["rating10"]) == exp_score10, (
                f"[{locale}] CTOS={raw_sc}: expected data-rating-10={exp_score10}, got {b['rating10']}"
            )
            assert f"{exp_score10:.1f}" in b["text"] and exp_word in b["text"], (
                f"[{locale}] CTOS={raw_sc}: expected ({exp_score10:.1f}, {exp_word!r}) in {b['text']!r}"
            )

    assert_browser_clean(browser, "test_tier2_rating_1_to_10_formula_clamping_and_tier_thresholds")


def test_tier2_traveler_stepper_bounds_and_matmid_disclosure_boundary(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F3 Boundary: Adults clamped in `[1, 6]`, children in `[0, 6]`, Matmid disclosure starts closed and persists `45000`."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=390, height=844, mobile=True, dpr=2)

    browser.real_click("#btn-open-profile-sheet", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#zone-profile')", "#zone-profile open", timeout_ms=8000)

    def _read_counts() -> tuple[int, int]:
        adults_val = int(
            browser.eval(
                "Number(document.getElementById('prof-adults-count')?.value || "
                "document.getElementById('prof-adults-count')?.textContent || 0)"
            )
        )
        return adults_val, _read_profile_children_count(browser)

    # Push adults below lower bound -> must clamp at 1
    for _ in range(5):
        if browser.eval("!document.querySelector('.btn-stepper-adults-minus')?.disabled"):
            browser.real_click(".btn-stepper-adults-minus", after_ms=100)
    adults_min, _ = _read_counts()
    assert adults_min == 1, f"Adults must clamp at lower bound 1, got {adults_min}"

    # Push adults above upper bound -> must clamp at 6
    for _ in range(8):
        if browser.eval("!document.querySelector('.btn-stepper-adults-plus')?.disabled"):
            browser.real_click(".btn-stepper-adults-plus", after_ms=100)
    adults_max, _ = _read_counts()
    assert adults_max == 6, f"Adults must clamp at upper bound 6, got {adults_max}"

    # Reset adults to 2
    for _ in range(4):
        browser.real_click(".btn-stepper-adults-minus", after_ms=90)

    # Push children below 0 -> must stay 0
    for _ in range(3):
        if browser.eval("!document.querySelector('.btn-stepper-children-minus')?.disabled"):
            browser.real_click(".btn-stepper-children-minus", after_ms=100)
    _, kids_min = _read_counts()
    assert kids_min == 0, f"Children must clamp at 0, got {kids_min}"

    # Push children to upper bound -> must clamp <= 6
    for _ in range(8):
        if browser.eval("!document.querySelector('.btn-stepper-children-plus')?.disabled"):
            browser.real_click(".btn-stepper-children-plus", after_ms=110)
    _, kids_max = _read_counts()
    assert 4 <= kids_max <= 6, f"Children upper bound expected in [4, 6], got {kids_max}"

    # Matmid disclosure starts closed; open, enter 45000, apply, reopen & verify persistence
    assert browser.vis("#prof-matmid-points") is False, "#prof-matmid-points should stay collapsed before toggle"
    browser.real_click("#profile-matmid-details summary, #profile-matmid-details > button", after_ms=200)
    browser.wait_until("window.__fvpTest.vis('#prof-matmid-points')", "#prof-matmid-points visible", timeout_ms=5000)
    browser.real_replace_value("#prof-matmid-points", "45000")

    apply_sel = "#btn-apply-profile-sheet" if browser.vis("#btn-apply-profile-sheet") else "#btn-close-profile-sheet"
    browser.real_click(apply_sel, after_ms=260)
    browser.wait_until("!window.__fvpTest.vis('#zone-profile')", "#zone-profile closed", timeout_ms=8000)
    # On mobile, `#btn-apply-profile-sheet` switches to `results`; switch back to `search` so `#zone-search` is visible.
    _ensure_mobile_search_tab(browser)

    summary_txt = browser.text("#household-summary-bar")
    assert "2" in summary_txt and str(kids_max) in summary_txt, (
        f"#household-summary-bar did not reflect updated counts: {summary_txt!r}"
    )

    # Reopen profile sheet -> Matmid balance 45000 persisted
    browser.real_click("#btn-open-profile-sheet", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#zone-profile')", "#zone-profile reopened", timeout_ms=8000)
    saved_pts = str(browser.eval("document.getElementById('prof-matmid-points')?.value || ''")).replace(",", "").strip()
    assert saved_pts == "45000", f"Matmid balance 45000 did not persist across reopen, got {saved_pts!r}"

    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier2-steppers")
    assert_browser_clean(browser, "test_tier2_traveler_stepper_bounds_and_matmid_disclosure_boundary")


def test_tier2_stale_freshness_banner_single_row_and_alert_role(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F6 Boundary: Stale inventory (`44h > 36h`) sets `data-inventory-stale='true'` + `role='alert'` on the single unified info row."""
    env = ux_env["env"]
    base_url = ux_env["base_url"]
    set_bonus_inventory_timestamps(env.db_path, age_hours=44.0, expires_in_hours=168.0)
    try:
        for vw, vh, is_mob, dpr in ((1440, 900, False, 1), (390, 844, True, 2)):
            ctx = f"tier2-stale-{'mobile' if is_mob else 'desktop'}"
            _boot_page(browser, base_url, width=vw, height=vh, mobile=is_mob, dpr=dpr)
            _run_specific_dates_search(
                browser,
                dep_date=CLEAN_DEP,
                ret_date=CLEAN_RET,
                dest_codes=["ROM"],
                expect_cards=True,
                is_mobile=is_mob,
            )

            stale_info = browser.eval(
                """
                (() => {
                  const b = document.getElementById('inventory-freshness-banner');
                  return b ? {
                    vis: window.__fvpTest.vis('#inventory-freshness-banner'),
                    stale: b.getAttribute('data-inventory-stale'),
                    syncedAt: b.getAttribute('data-inventory-synced-at'),
                    role: b.getAttribute('role'),
                    h: b.getBoundingClientRect().height,
                    zeroPtsVis: window.__fvpTest.vis('#zero-points-search-alert'),
                    awardNoteVis: window.__fvpTest.vis('#award-source-note-banner'),
                  } : null;
                })()
                """
            )
            assert stale_info is not None and stale_info["vis"] is True, f"[{ctx}] Freshness banner missing"
            assert stale_info["stale"] == "true", f"[{ctx}] Expected data-inventory-stale='true': {stale_info}"
            assert stale_info["role"] == "alert", f"[{ctx}] Stale banner MUST set role='alert': {stale_info}"
            assert stale_info["zeroPtsVis"] is False and stale_info["awardNoteVis"] is False, (
                f"[{ctx}] Stale mode must remain 1 unified row (no legacy extra banners): {stale_info}"
            )

            # Expand and confirm 2+ explanation is still included
            browser.real_click_element_js(
                "document.querySelector('#inventory-freshness-banner summary, #inventory-freshness-banner button') || document.getElementById('inventory-freshness-banner')",
                what="stale info banner expand",
                after_ms=250,
            )
            exp_text = browser.text("#inventory-freshness-banner")
            assert "2+" in exp_text, f"[{ctx}] Expanded stale info banner missing '2+' explanation: {exp_text!r}"
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context=ctx)
    finally:
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.5, expires_in_hours=168.0)

    assert_browser_clean(browser, "test_tier2_stale_freshness_banner_single_row_and_alert_role")


def test_tier2_tuesday_strip_mobile_48px_hebrew_dates_and_no_economy_duplication(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F5/R3 Boundary: Mobile `#btn-tuesday-deal` >= 48px (`48px` target) at `390×844` & `360×800`, human Hebrew/English dates, zero duplicated 'מחלקת תיירים'."""
    base_url = ux_env["base_url"]
    tuesday_path = "/?as_of=2026-11-24"

    for vw, vh in ((390, 844), (360, 800)):
        _boot_page(browser, base_url, path=tuesday_path, width=vw, height=vh, mobile=True, dpr=2)
        _wait_tuesday_strip_state(browser, "active")

        strip_box = browser.rect("#tuesday-deal-strip")
        btn_box = browser.rect("#btn-tuesday-deal")
        assert strip_box is not None and btn_box is not None, (
            f"[{vw}x{vh}] Missing Tuesday strip/button: strip={strip_box}, btn={btn_box}"
        )
        assert strip_box["h"] >= 48, (
            f"[{vw}x{vh}] Mobile #tuesday-deal-strip height expected >=48px, got {strip_box['h']}"
        )
        assert btn_box["h"] >= 48, (
            f"[{vw}x{vh}] Mobile #btn-tuesday-deal height expected >=48px, got {btn_box['h']}"
        )
        cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context=f"tier2-tue-{vw}-he")

        # Open modal in Hebrew
        browser.real_click("#btn-tuesday-deal", after_ms=280)
        browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal open (he)", timeout_ms=8000)
        he_modal = browser.eval(
            """
            (() => {
              const m = document.getElementById('tuesday-deal-modal');
              const ranges = Array.from(m.querySelectorAll('.tuesday-period-range')).map(
                (el) => el.textContent.replace(/\\s+/g, ' ').trim()
              );
              return {text: m.textContent.replace(/\\s+/g, ' ').trim(), ranges};
            })()
            """
        )
        assert "וינה" not in he_modal["text"] and "VIE" not in he_modal["text"], "Business-only VIE leaked into modal"
        assert he_modal["text"].count("מחלקת תיירים") <= 1, (
            f"Duplicated 'מחלקת תיירים' ({he_modal['text'].count('מחלקת תיירים')}x) in Tuesday modal"
        )
        assert he_modal["ranges"] == [
            "20 בדצמבר – 31 בדצמבר 2026",
            "1 בינואר – 31 בינואר 2027",
            "1 בפברואר – 28 בפברואר 2027",
        ], f"Unexpected Hebrew Tuesday period ranges: {he_modal['ranges']}"
        assert not re.search(r"\b\d{2}/\d{2}/\d{2}\b", " ".join(he_modal["ranges"])), (
            f"Raw numeric dd/mm/yy date format leaked in period ranges: {he_modal['ranges']}"
        )
        browser.real_key("Escape", after_ms=220)

    # Verify English modal exact period ranges, single Economy mention, AND mobile EN click auto-search on WAW at 390x844
    _boot_page(browser, base_url, path=tuesday_path, width=390, height=844, mobile=True, dpr=2)
    _wait_tuesday_strip_state(browser, "active")
    _switch_locale_via_ui(browser, "en", is_mobile=True)
    browser.real_click("#btn-tuesday-deal", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal open (en)", timeout_ms=8000)
    en_modal = browser.eval(
        """
        (() => {
          const m = document.getElementById('tuesday-deal-modal');
          const ranges = Array.from(m.querySelectorAll('.tuesday-period-range')).map(
            (el) => el.textContent.replace(/\\s+/g, ' ').trim()
          );
          return {text: m.textContent.replace(/\\s+/g, ' ').trim(), ranges};
        })()
        """
    )
    assert en_modal["ranges"] == [
        "Dec 20 – Dec 31, 2026",
        "Jan 1 – Jan 31, 2027",
        "Feb 1 – Feb 28, 2027",
    ], f"Unexpected English Tuesday period ranges: {en_modal['ranges']}"
    assert "VIE" not in en_modal["text"] and "Vienna" not in en_modal["text"]
    _assert_zero_hebrew_in_visible_text(browser, "#tuesday-deal-modal", context="tier2-tuesday-en-modal")

    _install_search_observer(browser)
    browser.real_click(
        ".tuesday-period-card[data-period-start='2027-01-01'] .tuesday-dest-chip[data-tuesday-iata='WAW']",
        after_ms=350,
    )
    browser.wait_until("!window.__fvpTest.vis('#tuesday-deal-modal')", "EN Tuesday modal closed on WAW click", timeout_ms=6000)
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "EN mobile auto-search returned Warsaw card",
        timeout_ms=15000,
    )
    assert browser.eval("document.getElementById('dashboard-shell')?.getAttribute('data-mobile-tab')") == "results"
    assert "Warsaw" in browser.text("#proposals-container"), "Expected Warsaw card in EN mobile results"
    en_confirm = str(
        browser.eval(
            """
            (() => {
              const els = Array.from(document.querySelectorAll('#m6-toast-root, #tuesday-prefilled-notice'));
              return els
                .filter((el) => {
                  const st = getComputedStyle(el);
                  return !el.hidden && st.display !== 'none' && st.visibility !== 'hidden' && el.textContent.trim().length > 0;
                })
                .map((el) => el.textContent.replace(/\\s+/g, ' ').trim())
                .join(' | ');
            })()
            """
        )
        or ""
    )
    assert "Warsaw" in en_confirm and "Jan 1 – Jan 6, 2027" in en_confirm, (
        f"Expected EN confirmation notice with 'Warsaw' & 'Jan 1 – Jan 6, 2027', got {en_confirm!r}"
    )
    _assert_zero_hebrew_in_visible_text(browser, "body", context="tier2-tuesday-en-mobile-results")
    assert_browser_clean(browser, "test_tier2_tuesday_strip_mobile_48px_hebrew_dates_and_no_economy_duplication")


def test_tier2_booking_handoff_party_size_and_open_jaw_url_boundaries(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F9 Boundary: Solo (`1` adult) hides single-adult CTA; Family (`4` travelers) shows single+full CTAs; Open-Jaw (`LHR`/`LTN`) opens directional one-way Google Flights links."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)

    # 1. Solo traveler (adults=1, children=0) -> ONLY #btn-handoff-book-full
    _set_travelers_via_profile_sheet(browser, adults=1, children=0)
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True)
    browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "solo booking modal open", timeout_ms=8000)
    solo_ctas = browser.eval(
        """
        ({
          fullVis: window.__fvpTest.vis('#btn-handoff-book-full'),
          singleVis: window.__fvpTest.vis('#btn-handoff-book-single'),
          fullHref: document.getElementById('btn-handoff-book-full')?.getAttribute('href') || '',
        })
        """
    )
    assert solo_ctas["fullVis"] is True and solo_ctas["singleVis"] is False, (
        f"Solo traveler should show ONLY #btn-handoff-book-full: {solo_ctas}"
    )
    solo_q, _ = _parse_google_flights_url(solo_ctas["fullHref"], context="tier2-solo-full")
    assert f"Flights to Rome from Tel Aviv on {CLEAN_DEP} through {CLEAN_RET} with 1 adult" in solo_q, (
        f"Solo GF query mismatch: {solo_q!r}"
    )
    browser.real_key("Escape", after_ms=220)

    # 2. Family of 4 (adults=2, children=2) -> BOTH #btn-handoff-book-single (primary) and #btn-handoff-book-full (secondary) with distinct URLs
    _set_travelers_via_profile_sheet(browser, adults=2, children=2)
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True)
    browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "family booking modal open", timeout_ms=8000)
    fam_ctas = browser.eval(
        """
        ({
          fullVis: window.__fvpTest.vis('#btn-handoff-book-full'),
          singleVis: window.__fvpTest.vis('#btn-handoff-book-single'),
          fullHref: document.getElementById('btn-handoff-book-full')?.getAttribute('href') || '',
          singleHref: document.getElementById('btn-handoff-book-single')?.getAttribute('href') || '',
        })
        """
    )
    assert fam_ctas["singleVis"] is True and fam_ctas["fullVis"] is True, (
        f"4-traveler family must see both single-adult & full-party Google Flights CTAs: {fam_ctas}"
    )
    assert fam_ctas["singleHref"] != fam_ctas["fullHref"], "Single-adult & full-party URLs must differ"
    fam_single_q, _ = _parse_google_flights_url(fam_ctas["singleHref"], context="tier2-family-single")
    fam_full_q, _ = _parse_google_flights_url(fam_ctas["fullHref"], context="tier2-family-full")
    assert f"Flights to Rome from Tel Aviv on {CLEAN_DEP} through {CLEAN_RET} with 1 adult" in fam_single_q, (
        f"Family single-adult GF query mismatch: {fam_single_q!r}"
    )
    assert f"Flights to Rome from Tel Aviv on {CLEAN_DEP} through {CLEAN_RET} with 2 adults and 2 children" in fam_full_q, (
        f"Family full-party GF query mismatch: {fam_full_q!r}"
    )
    browser.real_key("Escape", after_ms=220)

    # 3. Same-city Open-Jaw (LHR out + LTN in) -> `.btn-elal-book-pair[data-open-jaw-actions="true"]` with outbound & inbound links
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["LON"], expect_cards=True)
    oj_info = browser.eval(
        """
        (() => {
          const pair = document.querySelector('#proposals-container .btn-elal-book-pair[data-open-jaw-actions="true"]');
          if (!pair) return null;
          const outA = pair.querySelector('a[data-elal-book-direction="outbound"]');
          const inA = pair.querySelector('a[data-elal-book-direction="inbound"]');
          return {
            outHref: outA ? outA.getAttribute('href') || '' : '',
            inHref: inA ? inA.getAttribute('href') || '' : '',
          };
        })()
        """
    )
    assert oj_info is not None and oj_info["outHref"] and oj_info["inHref"], (
        f"Missing Open-Jaw .btn-elal-book-pair for seeded LHR->LTN route: {oj_info}"
    )
    assert oj_info["outHref"] != oj_info["inHref"]
    oj_out_q, _ = _parse_google_flights_url(oj_info["outHref"], context="tier2-oj-card-out")
    oj_in_q, _ = _parse_google_flights_url(oj_info["inHref"], context="tier2-oj-card-in")
    assert f"One way flights to London Heathrow from Tel Aviv on {CLEAN_DEP}" in oj_out_q, (
        f"Open-Jaw outbound GF query mismatch: {oj_out_q!r}"
    )
    assert f"One way flights to Tel Aviv from London" in oj_in_q and CLEAN_RET in oj_in_q, (
        f"Open-Jaw inbound GF query mismatch: {oj_in_q!r}"
    )

    for direction in ("outbound", "inbound"):
        browser.real_click(
            f"#proposals-container .btn-elal-book-pair[data-open-jaw-actions='true'] a[data-elal-book-direction='{direction}']",
            after_ms=280,
        )
        browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", f"Open-Jaw {direction} modal open", timeout_ms=8000)
        assert_booking_modal_geometry(browser, vw=1440, vh=900, is_mobile=False, context=f"tier2-oj-{direction}")
        oj_modal = browser.eval(
            """
            ({
              singleHref: document.getElementById('btn-handoff-book-single')?.getAttribute('href') || '',
              fullHref: document.getElementById('btn-handoff-book-full')?.getAttribute('href') || '',
            })
            """
        )
        ms_q, _ = _parse_google_flights_url(oj_modal["singleHref"], context=f"tier2-oj-{direction}-single")
        mf_q, _ = _parse_google_flights_url(oj_modal["fullHref"], context=f"tier2-oj-{direction}-full")
        if direction == "outbound":
            assert f"One way flights to London Heathrow from Tel Aviv on {CLEAN_DEP}" in ms_q and "with 1 adult" in ms_q
            assert f"One way flights to London Heathrow from Tel Aviv on {CLEAN_DEP}" in mf_q and "with 2 adults and 2 children" in mf_q
        else:
            assert f"One way flights to Tel Aviv from London" in ms_q and CLEAN_RET in ms_q and "with 1 adult" in ms_q
            assert f"One way flights to Tel Aviv from London" in mf_q and CLEAN_RET in mf_q and "with 2 adults and 2 children" in mf_q
        browser.real_key("Escape", after_ms=200)

    assert_browser_clean(browser, "test_tier2_booking_handoff_party_size_and_open_jaw_url_boundaries")


def test_tier2_narrow_mobile_360px_zero_overflow_and_touch_targets(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F1–F4/F7/F9 Narrow Boundary: Zero horizontal overflow and `>=44px` touch targets at `360×800` in both `he` RTL & `en` LTR."""
    base_url = ux_env["base_url"]
    for locale, exp_dir in (("he", "rtl"), ("en", "ltr")):
        ctx = f"tier2-360-{locale}"
        _boot_page(browser, base_url, width=360, height=800, mobile=True, dpr=2)
        if locale == "en":
            _switch_locale_via_ui(browser, "en", is_mobile=True)
        cdp_settle_and_assert_clean(browser, expected_dir=exp_dir, expected_lang=locale, context=f"{ctx}-search")

        # Search CTA & 4 dock tabs >= 44px
        cta_r = browser.rect("#btn-run-search")
        assert cta_r is not None and cta_r["h"] >= 44, f"[{ctx}] #btn-run-search height < 44px: {cta_r}"

        # Open profile sheet -> 0 overflow, 44px+ steppers, compact close
        browser.real_click("#btn-open-profile-sheet", after_ms=260)
        browser.wait_until("window.__fvpTest.vis('#zone-profile')", f"[{ctx}] profile open", timeout_ms=8000)
        cdp_settle_and_assert_clean(browser, expected_dir=exp_dir, expected_lang=locale, context=f"{ctx}-profile")
        browser.real_click("#btn-close-profile-sheet", after_ms=220)

        # Open filter bottom sheet -> 0 overflow, sticky apply >= 44px
        browser.real_click("#btn-toggle-search-filters", after_ms=260)
        browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", f"[{ctx}] filters open", timeout_ms=8000)
        cdp_settle_and_assert_clean(browser, expected_dir=exp_dir, expected_lang=locale, context=f"{ctx}-filters")
        app_r = browser.rect("#btn-apply-search-filters")
        assert app_r is not None and app_r["h"] >= 44, f"[{ctx}] #btn-apply-search-filters < 44px: {app_r}"
        browser.real_key("Escape", after_ms=200)
        if browser.vis("#search-secondary-drawer"):
            browser.real_click("#btn-toggle-search-filters", after_ms=200)

        # Run search -> results tab: 0 overflow, seat chips beside their dates (the two chips of a both-direction
        # card on one row without overlap), no lane row / bonus label / strip, details & more menu clean
        payload_360 = _run_specific_dates_search(
            browser,
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            dest_codes=["ANYWHERE"],
            expect_cards=True,
            is_mobile=True,
        )
        cdp_settle_and_assert_clean(browser, expected_dir=exp_dir, expected_lang=locale, context=f"{ctx}-results")

        _expand_all_proposals_if_paginated(browser)
        cards_360 = _assert_all_cards_redesigned(
            browser, payload_360["proposals"], layout="narrow", locale=locale, has_kids=False, ctx=ctx
        )
        first_card = _card_redesign_audit(browser)[0]
        assert first_card["bonusDirections"] == "both" and first_card["chipTotal"] == 2, (
            f"[{ctx}] the first card is the both-direction one and carries two seat chips: {first_card['endpoints']}"
        )
        chips = [ep["chip"]["rect"] for ep in first_card["endpoints"]]
        assert abs(chips[0]["top"] - chips[1]["top"]) <= 5, f"[{ctx}] seat chips broke the single route row at 360px: {chips}"
        assert chips[0]["right"] <= chips[1]["left"] + 2 or chips[1]["right"] <= chips[0]["left"] + 2, (
            f"[{ctx}] seat chips overlapped horizontally at 360px: {chips}"
        )
        for chip_r in chips:
            assert chip_r["left"] >= first_card["cardRect"]["left"] and chip_r["right"] <= first_card["cardRect"]["right"], (
                f"[{ctx}] seat chip sticks out of the 360px card: {chip_r} vs {first_card['cardRect']}"
            )
        assert {key[4] for key in cards_360} >= {"both", "outbound", "inbound"}, (
            f"[{ctx}] expected both / outbound-only / inbound-only cards at 360px: {sorted(cards_360)}"
        )

        # Expand details drawer & open overflow menu -> zero overflow
        browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=250)
        cdp_settle_and_assert_clean(browser, expected_dir=exp_dir, expected_lang=locale, context=f"{ctx}-details")
        browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=240)
        cdp_settle_and_assert_clean(browser, expected_dir=exp_dir, expected_lang=locale, context=f"{ctx}-more-menu")

    assert_browser_clean(browser, "test_tier2_narrow_mobile_360px_zero_overflow_and_touch_targets")


def test_tier2_zero_bonus_empty_search_and_invalid_input_graceful_handling(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Boundary/Adversarial: Unseeded `MAD` returns graceful empty state (0 cards, no yellow 0-pts banner); invalid filter text & inverted dates handled without JS errors."""
    base_url = ux_env["base_url"]
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_zero_pts_no_kids"],
        expected_email="couple.ux@gmail.com",
    )

    # 1. Unseeded destination `MAD` -> 0 bonus rows -> graceful empty state, zero JS errors, no yellow 0-points alert
    payload = _run_specific_dates_search(
        browser,
        dep_date=CLEAN_DEP,
        ret_date=CLEAN_RET,
        dest_codes=["MAD"],
        expect_cards=False,
    )
    assert len(payload.get("proposals") or []) == 0 and browser.eval(
        "document.querySelectorAll('#proposals-container .proposal-card').length === 0"
    ), f"Expected 0 cards for unseeded MAD, payload count={payload.get('count')}"
    empty_state_text = browser.text("#proposals-container")
    assert len(empty_state_text) >= 10, f"Expected graceful empty-state explanation in #proposals-container: {empty_state_text!r}"
    assert browser.vis("#zero-points-search-alert") is False, "Yellow #zero-points-search-alert must NOT appear on empty search"

    # 2. Adversarial non-matching destination filter text -> zero crash, graceful empty filter list
    browser.real_click("#btn-dest-picker-toggle", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#dest-picker-popover')", "dest popover open", timeout_ms=6000)
    if browser.vis("#input-dest-filter"):
        browser.real_replace_value("#input-dest-filter", "ZZZZ_NO_MATCH_<script>")
        browser.pump(220)
        assert browser.js_errors() == [], f"Destination filter crashed on invalid text: {browser.js_errors()}"
        browser.real_replace_value("#input-dest-filter", "")
    browser.real_key("Escape", after_ms=180)
    assert browser.js_errors() == [], f"Unexpected JS errors before inverted-date step: {browser.js_errors()}"

    # 3. Inverted date range (dep > ret) -> handled gracefully (backend HTTP 422 is expected; zero uncaught JS/runtime errors)
    _set_date_value(browser, "#input-dep-date", "2027-05-15")
    _set_date_value(browser, "#input-ret-date", "2027-05-10")
    browser.real_click("#btn-run-search", after_ms=450)
    browser.pump(400)
    unexpected_errs = [e for e in browser.js_errors() if not ("log.error:" in e and "422" in e)]
    assert unexpected_errs == [], f"Inverted date range caused unexpected JS/non-422 error: {unexpected_errs}"
    browser.clear_js_errors()

    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier2-empty-invalid")
    assert_browser_clean(browser, "test_tier2_zero_bonus_empty_search_and_invalid_input_graceful_handling")


def test_tier2_english_ltr_mirroring_and_zero_hebrew_leaks(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F10 Boundary: Full English `LTR` mirroring (`html[dir='ltr'][lang='en']`) with ZERO Hebrew character leaks across search, info strip, cards, details drawer, menus, & Tuesday modal."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, path="/?as_of=2026-11-24", width=1440, height=900, mobile=False)
    _wait_tuesday_strip_state(browser, "active")
    _switch_locale_via_ui(browser, "en", is_mobile=False)

    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="tier2-en-init")

    # Verify LTR header mirroring: brand on left half, menu/auth on right half
    hdr_geom = browser.eval(
        """
        (() => {
          const b = document.getElementById('header-brand')?.getBoundingClientRect();
          const m = document.getElementById('btn-desktop-menu')?.getBoundingClientRect();
          const a = document.getElementById('btn-header-auth')?.getBoundingClientRect();
          return {brandLeft: b ? b.left : -1, menuLeft: m ? m.left : -1, authLeft: a ? a.left : -1};
        })()
        """
    )
    assert hdr_geom["brandLeft"] >= 0 and hdr_geom["brandLeft"] < hdr_geom["authLeft"], (
        f"LTR header not mirrored (brand should sit left of auth): {hdr_geom}"
    )

    # Search FCO + ATH in English LTR
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ANYWHERE"], expect_cards=True)

    # Expand unified info strip, expand details drawer, open overflow menu, scan entire page for ZERO Hebrew
    browser.real_click_element_js(
        "document.querySelector('#inventory-freshness-banner summary, #inventory-freshness-banner button') || document.getElementById('inventory-freshness-banner')",
        what="English info strip expand",
        after_ms=220,
    )
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=220)
    _assert_zero_hebrew_in_visible_text(browser, "body", context="tier2-en-results-expanded")
    browser.real_key("Escape", after_ms=160)

    # Open desktop menu -> scan for ZERO Hebrew (excluding explicit `#btn-toggle-locale` switching back to עברית)
    browser.real_click("#btn-desktop-menu", after_ms=220)
    _assert_zero_hebrew_in_visible_text(browser, "#desktop-menu-dropdown", context="tier2-en-desktop-menu")
    browser.real_key("Escape", after_ms=160)

    # Open Tuesday deal modal -> scan for ZERO Hebrew
    browser.real_click("#btn-tuesday-deal", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "English Tuesday modal open", timeout_ms=8000)
    _assert_zero_hebrew_in_visible_text(browser, "#tuesday-deal-modal", context="tier2-en-tuesday-modal")
    browser.real_key("Escape", after_ms=180)

    assert_browser_clean(browser, "test_tier2_english_ltr_mirroring_and_zero_hebrew_leaks")


def test_tier2_tooltips_english_keyboard_and_900x700_dock_clearance(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F8/M4-UI-2 Boundary: English hover tooltips (0 Hebrew), keyboard focus/Enter/Space/Escape on all 4 targets, & 900×700 dock clearance in Search AND Favorites."""
    base_url = ux_env["base_url"]
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )
    _switch_locale_via_ui(browser, "en", is_mobile=False)
    _run_specific_dates_search(browser, dep_date=PESACH_DEP, ret_date=PESACH_RET, dest_codes=["ROM"], expect_cards=True)

    # Tag all 4 tooltip targets on the first card
    tagged = browser.eval(
        """
        (() => {
          const card = document.querySelector('#proposals-container .proposal-card');
          if (!card) return {};
          const map = {
            workdays: card.querySelector('[data-kpi="workdays-cost"]'),
            school: card.querySelector('[data-kpi="school-fit"]'),
            weather: card.querySelector('.stub-weather-card'),
            rating: card.querySelector('.stub-ctos-badge'),
          };
          const out = {};
          for (const [k, el] of Object.entries(map)) {
            if (el) { el.setAttribute('data-ux-t2-tip', k); out[k] = true; }
            else { out[k] = false; }
          }
          return out;
        })()
        """
    )
    for k in ("workdays", "school", "weather", "rating"):
        assert tagged.get(k) is True, f"Missing tooltip target {k!r}: {tagged}"

    # 1. Desktop 1440x900 EN: Hover all 4 targets -> visible, >=4 chars, ZERO Hebrew
    for k in ("workdays", "school", "weather", "rating"):
        sel = f"[data-ux-t2-tip='{k}']"
        browser.hover(sel, after_ms=260)
        tip_data = browser.eval(
            """
            (() => {
              const tips = Array.from(document.querySelectorAll('.kpi-tooltip')).filter((t) => {
                const st = getComputedStyle(t);
                const r = t.getBoundingClientRect();
                return !t.hidden && st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) > 0.1 && r.width > 10 && r.height > 10;
              });
              return {count: tips.length, text: tips.map((t) => t.textContent.replace(/\\s+/g, ' ').trim()).join(' | ')};
            })()
            """
        )
        assert tip_data["count"] >= 1 and len(tip_data["text"]) >= 4, f"EN hover tooltip missing on {k!r}: {tip_data}"
        assert _HEBREW_RE.findall(tip_data["text"]) == [], f"Hebrew leaked into EN {k!r} tooltip: {tip_data['text']!r}"
        browser.unhover(after_ms=140)

    # 2. Keyboard on all 4 targets (focus -> open, Escape -> close) + Enter/Space toggle on `.stub-ctos-badge`
    for k in ("workdays", "school", "weather", "rating"):
        sel = f"[data-ux-t2-tip='{k}']"
        browser.eval(f"document.querySelector({json.dumps(sel)}).focus(); true")
        browser.pump(180)
        assert browser.eval(
            f"(() => {{ const t = document.querySelector({json.dumps(sel)} + ' > .kpi-tooltip'); "
            f"if (!t) return false; const st = getComputedStyle(t); const r = t.getBoundingClientRect(); "
            f"return !t.hidden && st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) > 0.1 && r.height > 10; }})()"
        ) is True, f"Keyboard focus failed to open tooltip on {k!r}"
        browser.real_key("Escape", after_ms=160)
        assert browser.eval(
            f"(() => {{ const t = document.querySelector({json.dumps(sel)} + ' > .kpi-tooltip'); "
            f"if (!t) return true; const st = getComputedStyle(t); const r = t.getBoundingClientRect(); "
            f"return t.hidden || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) <= 0.1 || r.height <= 0; }})()"
        ) is True, f"Escape failed to close tooltip on {k!r}"

    # Rating badge Enter/Space toggle + aria-expanded
    badge_sel = "[data-ux-t2-tip='rating']"
    browser.eval(f"document.querySelector({json.dumps(badge_sel)}).focus(); true")
    browser.pump(120)
    browser.real_key("Escape", after_ms=120)
    browser.eval(f"document.querySelector({json.dumps(badge_sel)}).focus(); true")
    browser.pump(120)
    browser.real_key("Enter", after_ms=180)
    assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "true"
    browser.real_key(" ", after_ms=180)
    assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"
    browser.real_key(" ", after_ms=180)
    assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "true"
    browser.real_key("Escape", after_ms=160)
    assert browser.eval(f"document.querySelector({json.dumps(badge_sel)})?.getAttribute('aria-expanded')") == "false"

    # Save the card so we can test 900x700 dock clearance in BOTH Search AND Favorites!
    browser.real_click("#proposals-container .proposal-card .btn-save-favorite", after_ms=350)
    browser.wait_until(
        "document.querySelector('#proposals-container .proposal-card .btn-save-favorite')?.getAttribute('aria-pressed') === 'true'",
        "card saved for 900x700 Favorites tooltip check",
        timeout_ms=8000,
    )

    def _assert_900x700_tooltip_clear(container_sel: str, ctx: str) -> None:
        for t_sel, t_name in (
            (f"{container_sel} .proposal-card .stub-weather-card", "weather"),
            (f"{container_sel} .proposal-card [data-kpi='workdays-cost']", "workdays"),
            (f"{container_sel} .proposal-card [data-kpi='school-fit']", "school"),
            (f"{container_sel} .proposal-card .stub-ctos-badge", "rating"),
        ):
            browser.eval(f"document.querySelector({json.dumps(t_sel)})?.scrollIntoView({{block: 'center'}}); true")
            browser.pump(140)
            browser.hover(t_sel, after_ms=260)
            geom = browser.eval(
                f"""
                (() => {{
                  const host = document.querySelector({json.dumps(t_sel)});
                  const tip = host ? host.querySelector('.kpi-tooltip') : null;
                  const dock = document.getElementById('mobile-thumb-dock');
                  const hdr = document.getElementById('app-header');
                  if (!host || !tip || !dock || !hdr) return null;
                  const tr = tip.getBoundingClientRect();
                  const dr = dock.getBoundingClientRect();
                  const hr = hdr.getBoundingClientRect();
                  const cx = Math.min(window.innerWidth - 2, Math.max(2, tr.left + tr.width / 2));
                  const cy = Math.min(window.innerHeight - 2, Math.max(2, tr.top + tr.height / 2));
                  const by = Math.min(window.innerHeight - 2, Math.max(2, tr.bottom - 4));
                  const hitCenter = document.elementFromPoint(cx, cy);
                  const hitBottom = document.elementFromPoint(cx, by);
                  return {{
                    tipTop: tr.top,
                    tipBottom: tr.bottom,
                    tipH: tr.height,
                    dockTop: dr.top,
                    hdrBottom: hr.bottom,
                    blockedByChrome: Boolean(
                      (hitCenter && (dock.contains(hitCenter) || hdr.contains(hitCenter))) ||
                      (hitBottom && (dock.contains(hitBottom) || hdr.contains(hitBottom)))
                    ),
                    bottomHitId: hitBottom ? (hitBottom.id || hitBottom.className) : null,
                  }};
                }})()
                """
            )
            assert geom is not None and geom["tipH"] > 10, f"[{ctx}-{t_name}] Tooltip failed to open at 900x700: {geom}"
            assert geom["tipTop"] >= geom["hdrBottom"] - 2, f"[{ctx}-{t_name}] Tooltip clipped under header: {geom}"
            assert geom["tipBottom"] <= geom["dockTop"] + 2, f"[{ctx}-{t_name}] Tooltip obscured behind mobile dock: {geom}"
            assert geom["blockedByChrome"] is False, (
                f"[{ctx}-{t_name}] Tooltip obscured by header or mobile dock at 900x700: {geom}"
            )
            browser.unhover(after_ms=140)

    # 3. 900x700 dock clearance in Search AND Favorites for BOTH HE and EN
    for loc in ("he", "en"):
        _boot_page(
            browser,
            base_url,
            width=900,
            height=700,
            mobile=False,
            client=ux_env["user_family"],
            expected_email="family.ux@gmail.com",
        )
        if loc == "en":
            _switch_locale_via_ui(browser, "en", is_mobile=True)
        _run_specific_dates_search(
            browser, dep_date=PESACH_DEP, ret_date=PESACH_RET, dest_codes=["ROM"], expect_cards=True, is_mobile=True
        )
        _assert_900x700_tooltip_clear("#proposals-container", f"900x700-search-{loc}")

        # Favorites view at 900x700 (where `.m6-workspace-topbar` pushes `.stub-weather-card` close to `#mobile-thumb-dock`)
        browser.real_click("#btn-mobile-dock-saved", after_ms=350)
        browser.wait_until(
            "window.__fvpTest.vis('#m6-dedicated-view') && document.querySelectorAll('#m6-dedicated-view .proposal-card').length >= 1",
            f"900x700 Favorites loaded ({loc})",
            timeout_ms=10000,
        )
        _assert_900x700_tooltip_clear("#m6-dedicated-view", f"900x700-favorites-{loc}")

    assert_browser_clean(browser, "test_tier2_tooltips_english_keyboard_and_900x700_dock_clearance")


def test_tier2_per_child_drawer_variants_single_differing_and_n5_fallback(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F8/B1/N5 Boundary: 1-child profile (`ילד/ה 1`/`Child 1` only), differing missed days (`0` vs `3`), & N5 fallback (`per_child_impact=[]` must NOT show 'חופשה מלאה')."""
    base_url = ux_env["base_url"]

    # 1. Real single-child guest (adults=2, children=1) in HE & EN
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    _set_travelers_via_profile_sheet(browser, adults=2, children=1)
    _run_specific_dates_search(browser, dep_date=PESACH_DEP, ret_date=PESACH_RET, dest_codes=["ROM"], expect_cards=True)
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    he_one = browser.text("#proposals-container .proposal-card .bf-details-drawer")
    assert "ילד/ה 1" in he_one and "ילד/ה 2" not in he_one, f"Single-child HE drawer mismatch: {he_one!r}"

    _switch_locale_via_ui(browser, "en", is_mobile=False)
    if not browser.vis("#proposals-container .proposal-card .bf-details-drawer"):
        browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    en_one = browser.text("#proposals-container .proposal-card .bf-details-drawer")
    assert "Child 1" in en_one and "Child 2" not in en_one, f"Single-child EN drawer mismatch: {en_one!r}"
    _assert_zero_hebrew_in_visible_text(browser, "#proposals-container .proposal-card", context="tier2-1child-en")

    # 2. Differing per-child missed days (0 vs 3) AND N5 fallback (`per_child_impact=[]`, missed=4) in HE & EN
    for mode_name, mutator_js in (
        (
            "differing",
            """
            p.total_school_days_missed_across_children = 3;
            p.per_child_impact = [
              {child_name: 'ChildA', framework_type: 'ELEMENTARY', bridge_school_days_missed: 0, nitzanim_days_overlapped: 0},
              {child_name: 'ChildB', framework_type: 'KINDERGARTEN', bridge_school_days_missed: 3, nitzanim_days_overlapped: 0},
            ];
            """,
        ),
        (
            "n5_fallback",
            """
            p.total_school_days_missed_across_children = 4;
            p.per_child_impact = [];
            """,
        ),
    ):
        _boot_page(
            browser,
            base_url,
            width=1440,
            height=900,
            mobile=False,
            client=ux_env["user_family"],
            expected_email="family.ux@gmail.com",
        )
        _set_date_value(browser, "#input-dep-date", PESACH_DEP)
        _set_date_value(browser, "#input-ret-date", PESACH_RET)
        _select_destinations_via_picker(browser, ["ROM"])
        browser.eval(
            f"""
            (() => {{
              const origFetch = window.fetch.bind(window);
              window.__uxChildModeDone = 0;
              window.fetch = async function(input, init) {{
                const url = typeof input === 'string' ? input : (input && input.url) || '';
                if (url.includes('/api/v1/vacations/search')) {{
                  const resp = await origFetch(input, init);
                  const data = await resp.clone().json();
                  if (Array.isArray(data.proposals) && data.proposals[0]) {{
                    const p = data.proposals[0];
                    {mutator_js}
                    data.proposals = [p];
                    data.count = 1;
                  }}
                  window.__uxChildModeDone += 1;
                  return new Response(JSON.stringify(data), {{status: resp.status, headers: {{'Content-Type': 'application/json'}}}});
                }}
                return origFetch(input, init);
              }};
              return true;
            }})()
            """
        )
        browser.real_click("#btn-run-search", after_ms=300)
        browser.wait_until(
            "window.__uxChildModeDone >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
            f"child variant {mode_name} card rendered",
            timeout_ms=12000,
        )
        browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
        he_txt = browser.text("#proposals-container .proposal-card .bf-details-drawer")
        assert "ילד/ה 1" in he_txt and "ילד/ה 2" in he_txt, f"[{mode_name}-he] Missing child labels: {he_txt!r}"
        if mode_name == "differing":
            assert "חופשה מלאה" in he_txt and "3 ימי חיסור" in he_txt, f"[differing-he] Mismatch: {he_txt!r}"
        else:
            assert "חופשה מלאה" not in he_txt, f"[N5-he] False 'חופשה מלאה' leaked when per_child_impact=[]: {he_txt!r}"

        _switch_locale_via_ui(browser, "en", is_mobile=False)
        if not browser.vis("#proposals-container .proposal-card .bf-details-drawer"):
            browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
        en_txt = browser.text("#proposals-container .proposal-card .bf-details-drawer")
        assert "Child 1" in en_txt and "Child 2" in en_txt, f"[{mode_name}-en] Missing Child 1/2: {en_txt!r}"
        if mode_name == "differing":
            assert "Full school break" in en_txt and "3 missed days" in en_txt, f"[differing-en] Mismatch: {en_txt!r}"
        else:
            assert "Full school break" not in en_txt, f"[N5-en] False 'Full school break' leaked: {en_txt!r}"
        _assert_zero_hebrew_in_visible_text(browser, "#proposals-container .proposal-card", context=f"tier2-{mode_name}-en")

    assert_browser_clean(browser, "test_tier2_per_child_drawer_variants_single_differing_and_n5_fallback")


def test_tier2_details_drawer_no_bonus_flight_and_weather_edge_modes(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F7/F8 Boundary: No-bonus leg in drawer (`טיסה רגילה של אל על (ללא בונוס)` / `Regular EL AL flight (no bonus)`, 0 `LY_CASH`), `STYLE_MISMATCH`, & `MISSING_DATA`."""
    base_url = ux_env["base_url"]

    # 1. Real outbound-only ATH card: outbound has LY### + times, inbound shows regular EL AL flight (no bonus), ZERO LY_CASH (HE & EN)
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ATH"], expect_cards=True)
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    he_drawer = browser.text("#proposals-container .proposal-card .bf-details-drawer")
    assert re.search(r"LY\d+", he_drawer) and re.search(r"\d{2}:\d{2}", he_drawer), f"Missing outbound LY flight/time: {he_drawer!r}"
    assert "אין טיסת בונוס בכיוון זה — להשלמה עצמאית" in he_drawer, f"Missing HE honest no-bonus leg copy: {he_drawer!r}"
    assert "טיסה רגילה" not in he_drawer, f"Legacy fabricated regular flight copy leaked into HE drawer: {he_drawer!r}"
    assert "LY_CASH" not in he_drawer, f"Internal token LY_CASH leaked into HE drawer: {he_drawer!r}"

    _switch_locale_via_ui(browser, "en", is_mobile=False)
    if not browser.vis("#proposals-container .proposal-card .bf-details-drawer"):
        browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    en_drawer = browser.text("#proposals-container .proposal-card .bf-details-drawer")
    assert re.search(r"LY\d+", en_drawer) and "No bonus flight on this leg — book separately" in en_drawer, (
        f"Missing EN honest no-bonus leg copy: {en_drawer!r}"
    )
    assert "Regular flight" not in en_drawer, f"Legacy fabricated regular flight copy leaked into EN drawer: {en_drawer!r}"
    assert "LY_CASH" not in en_drawer, f"Internal token LY_CASH leaked into EN drawer: {en_drawer!r}"
    _assert_zero_hebrew_in_visible_text(browser, "#proposals-container .proposal-card", context="tier2-no-bonus-en")

    # 2. STYLE_MISMATCH (real SNOW_AND_SKI filter on May ATH) -> `.stub-weather-card[data-weather-status="STYLE_MISMATCH"]`, no `0/100`
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    browser.real_click("#btn-toggle-search-filters", after_ms=240)
    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#search-secondary-drawer button')).find(b => b.textContent.includes('שלג וסקי'))",
        what="SNOW_AND_SKI filter",
        after_ms=160,
    )
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ATH"], expect_cards=True)
    assert browser.vis('#proposals-container .proposal-card .stub-weather-card[data-weather-status="STYLE_MISMATCH"]') is True, (
        "Expected .stub-weather-card[data-weather-status='STYLE_MISMATCH'] for SNOW_AND_SKI on May Athens"
    )
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    sm_txt = browser.text("#proposals-container .proposal-card .bf-details-drawer")
    assert "0/100" not in sm_txt, f"Unexpected '0/100' in STYLE_MISMATCH drawer: {sm_txt!r}"

    # 3. MISSING_DATA (`weather_metrics: null`) -> no `.stub-weather-card` on front, graceful unavailable message in drawer (HE & EN)
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    _set_date_value(browser, "#input-dep-date", CLEAN_DEP)
    _set_date_value(browser, "#input-ret-date", CLEAN_RET)
    _select_destinations_via_picker(browser, ["ROM"])
    browser.eval(
        """
        (() => {
          const origFetch = window.fetch.bind(window);
          window.__uxMissingWeatherDone = 0;
          window.fetch = async function(input, init) {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            if (url.includes('/api/v1/vacations/search')) {
              const resp = await origFetch(input, init);
              const data = await resp.clone().json();
              if (Array.isArray(data.proposals) && data.proposals[0]) {
                data.proposals[0].weather_metrics = null;
                data.proposals = [data.proposals[0]];
                data.count = 1;
              }
              window.__uxMissingWeatherDone += 1;
              return new Response(JSON.stringify(data), {status: resp.status, headers: {'Content-Type': 'application/json'}});
            }
            return origFetch(input, init);
          };
          return true;
        })()
        """
    )
    browser.real_click("#btn-run-search", after_ms=300)
    browser.wait_until(
        "window.__uxMissingWeatherDone >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "MISSING_DATA card rendered",
        timeout_ms=12000,
    )
    assert browser.vis("#proposals-container .proposal-card .stub-weather-card") is False, (
        "MISSING_DATA must not render .stub-weather-card on front"
    )
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    assert "אין נתוני אקלים זמינים ליעד זה" in browser.text("#proposals-container .proposal-card .bf-details-drawer")

    _switch_locale_via_ui(browser, "en", is_mobile=False)
    if not browser.vis("#proposals-container .proposal-card .bf-details-drawer"):
        browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    assert "Climate data unavailable for this destination" in browser.text("#proposals-container .proposal-card .bf-details-drawer")
    _assert_zero_hebrew_in_visible_text(browser, "#proposals-container .proposal-card", context="tier2-missing-weather-en")
    assert_browser_clean(browser, "test_tier2_details_drawer_no_bonus_flight_and_weather_edge_modes")


def test_tier2_zero_iata_jfk_ewr_and_open_jaw_n1_n3_geometry(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F7/F9/B2/N1/N3 Boundary: Zero 3-letter IATA (`JFK`/`EWR`/`LHR`/`LTN`) on card front & weather tooltip in Search + Favorites (HE & EN); Open-Jaw dual buttons `scrollWidth <= clientWidth`, `h >= 44`, & distinct localized airport labels across 6 viewports."""
    base_url = ux_env["base_url"]
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )

    def _audit_zero_iata_on_visible_cards(container_sel: str, ctx: str) -> None:
        audit = browser.eval(
            f"""
            (() => {{
              const cards = Array.from(document.querySelectorAll({json.dumps(container_sel)} + ' .proposal-card'));
              return cards.map((card, i) => {{
                const clone = card.cloneNode(true);
                clone.querySelectorAll('.bf-details-drawer, .card-more-menu, .kpi-tooltip, .bf-hover-tip, [role="tooltip"], [hidden]').forEach((n) => n.remove());
                const wTip = card.querySelector('.stub-weather-card .kpi-tooltip');
                return {{
                  idx: i,
                  front: clone.textContent.replace(/\\s+/g, ' ').trim(),
                  destTitle: (card.querySelector('.proposal-dest-title')?.textContent || '').trim(),
                  weatherTip: wTip ? wTip.textContent.replace(/\\s+/g, ' ').trim() : '',
                }};
              }});
            }})()
            """
        )
        assert len(audit) >= 1, f"[{ctx}] No cards rendered for IATA audit"
        for item in audit:
            assert _IATA_FRONT_RE.findall(item["front"]) == [], (
                f"[{ctx}] IATA/LY leaked on card front #{item['idx']}: {item['front']!r}"
            )
            assert _IATA_FRONT_RE.findall(item["destTitle"]) == [], (
                f"[{ctx}] IATA leaked in .proposal-dest-title: {item['destTitle']!r}"
            )
            assert _IATA_FRONT_RE.findall(item["weatherTip"]) == [], (
                f"[{ctx}] IATA leaked in weather tooltip: {item['weatherTip']!r}"
            )

    # 1. JFK roundtrip in Search AND Favorites (HE & EN) — proves B2 for JFK
    _run_specific_dates_search(browser, dep_date=JFK_RT_DEP, ret_date=JFK_RT_RET, dest_codes=["NYC"], expect_cards=True)
    _audit_zero_iata_on_visible_cards("#proposals-container", "jfk-rt-search-he")
    browser.real_click("#proposals-container .proposal-card .btn-save-favorite", after_ms=350)
    browser.wait_until(
        "document.querySelector('#proposals-container .proposal-card .btn-save-favorite')?.getAttribute('aria-pressed') === 'true'",
        "JFK card saved",
        timeout_ms=8000,
    )
    _switch_locale_via_ui(browser, "en", is_mobile=False)
    _audit_zero_iata_on_visible_cards("#proposals-container", "jfk-rt-search-en")

    browser.real_click("#btn-header-account", after_ms=220)
    browser.real_click("#btn-open-favorites", after_ms=350)
    browser.wait_until(
        "window.__fvpTest.vis('#m6-dedicated-view') && document.querySelectorAll('#m6-dedicated-view .proposal-card').length >= 1",
        "JFK favorite rendered",
        timeout_ms=10000,
    )
    _audit_zero_iata_on_visible_cards("#m6-dedicated-view", "jfk-rt-fav-en")
    _switch_locale_via_ui(browser, "he", is_mobile=False)
    _audit_zero_iata_on_visible_cards("#m6-dedicated-view", "jfk-rt-fav-he")

    # 2. Same-city Open-Jaw (`LHR→LTN` & `JFK→EWR`) across 6 viewports × {he, en}: N1 (no clipping, >=44px) + N3 (distinct airport names, 0 IATA)
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ANYWHERE"], expect_cards=True)
    _expand_all_proposals_if_paginated(browser)
    _audit_zero_iata_on_visible_cards("#proposals-container", "anywhere-oj-he")

    for loc in ("he", "en"):
        if loc == "en":
            _switch_locale_via_ui(browser, "en", is_mobile=False)
            _expand_all_proposals_if_paginated(browser)
            _audit_zero_iata_on_visible_cards("#proposals-container", "anywhere-oj-en")
        for vw, vh, is_mob in (
            (1440, 900, False),
            (1180, 800, False),
            (1179, 800, False),
            (768, 1024, True),
            (390, 844, True),
            (360, 800, True),
        ):
            browser.switch_viewport(vw, vh, mobile=is_mob, dpr=2 if is_mob else 1)
            if is_mob and browser.vis("#btn-mobile-dock-results"):
                browser.real_click("#btn-mobile-dock-results", after_ms=220)
            oj_audit = browser.eval(
                """
                (() => {
                  const pairs = Array.from(document.querySelectorAll('#proposals-container .btn-elal-book-pair[data-open-jaw-actions="true"]'));
                  return pairs.map((pair) => {
                    const stub = pair.closest('.proposal-pass-stub');
                    const sr = stub ? stub.getBoundingClientRect() : null;
                    const legs = Array.from(pair.querySelectorAll('a.btn-elal-book-leg')).map((a) => {
                      const r = a.getBoundingClientRect();
                      return {
                        dir: a.getAttribute('data-elal-book-direction') || '',
                        text: a.textContent.replace(/\\s+/g, ' ').trim(),
                        h: r.height,
                        w: r.width,
                        scrollW: a.scrollWidth,
                        clientW: a.clientWidth,
                        left: r.left,
                        right: r.right,
                      };
                    });
                    return {stubLeft: sr ? sr.left : 0, stubRight: sr ? sr.right : 9999, legs};
                  });
                })()
                """
            )
            assert len(oj_audit) >= 2, f"[{loc}-{vw}] Expected >=2 Open-Jaw pairs (LHR->LTN & JFK->EWR), got {oj_audit}"
            all_leg_texts = []
            for p_item in oj_audit:
                assert len(p_item["legs"]) == 2
                l_out, l_in = p_item["legs"][0], p_item["legs"][1]
                assert l_out["text"] != l_in["text"], f"[{loc}-{vw}] N3: Same-city Open-Jaw leg labels identical: {p_item}"
                for lg in (l_out, l_in):
                    all_leg_texts.append(lg["text"])
                    assert lg["h"] >= 44, f"[{loc}-{vw}] N1: Open-Jaw leg button <44px: {lg}"
                    assert lg["scrollW"] <= lg["clientW"] + 1, f"[{loc}-{vw}] N1: Open-Jaw button text clipped: {lg}"
                    assert lg["left"] >= p_item["stubLeft"] - 2 and lg["right"] <= p_item["stubRight"] + 2, (
                        f"[{loc}-{vw}] N1: Open-Jaw button overflows stub: leg={lg}, stub=({p_item['stubLeft']},{p_item['stubRight']})"
                    )
                    assert _IATA_FRONT_RE.findall(lg["text"]) == [], f"[{loc}-{vw}] N3: IATA leaked in Open-Jaw button: {lg}"
            joined_legs = " | ".join(all_leg_texts)
            if loc == "he":
                assert "הית'רו" in joined_legs and "לוטון" in joined_legs, f"[he-{vw}] Missing Heathrow/Luton labels: {joined_legs}"
                assert "קנדי" in joined_legs and "ניוארק" in joined_legs, f"[he-{vw}] Missing Kennedy/Newark labels: {joined_legs}"
            else:
                assert "Heathrow" in joined_legs and "Luton" in joined_legs, f"[en-{vw}] Missing Heathrow/Luton: {joined_legs}"
                assert "Kennedy" in joined_legs and "Newark" in joined_legs, f"[en-{vw}] Missing Kennedy/Newark: {joined_legs}"
        browser.switch_viewport(1440, 900, mobile=False, dpr=1)

    assert_browser_clean(browser, "test_tier2_zero_iata_jfk_ewr_and_open_jaw_n1_n3_geometry")


def test_tier2_guest_login_oauth_unconfigured_fallback_popover(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F2 Boundary: When OAuth & test_mode are unconfigured (`oauth_configured=false, test_mode=false`), clicking `#btn-header-auth` stays on `/` and opens `#header-auth-popover` with guidance in HE & EN."""
    base_url = ux_env["base_url"]
    override_js = """
    (() => {
      const origFetch = window.fetch.bind(window);
      window.fetch = async function(input, init) {
        const url = typeof input === 'string' ? input : (input && input.url) || '';
        if (url.includes('/api/v1/auth/session')) {
          return new Response(
            JSON.stringify({authenticated: false, oauth_configured: false, test_mode: false, user: null}),
            {status: 200, headers: {'Content-Type': 'application/json'}}
          );
        }
        return origFetch(input, init);
      };
    })();
    """
    added = browser.call("Page.addScriptToEvaluateOnNewDocument", {"source": override_js})
    script_id = str(added.get("identifier") or (added.get("result") or {}).get("identifier") or "")
    assert script_id, f"Expected Page.addScriptToEvaluateOnNewDocument identifier, got {added!r}"
    try:
        _boot_page(browser, base_url, width=1440, height=900, mobile=False)
        browser.real_click("#btn-header-auth", after_ms=280)
        browser.wait_until("window.__fvpTest.vis('#header-auth-popover')", "OAuth fallback popover open (he)", timeout_ms=6000)
        assert browser.eval("window.location.pathname") == "/", "Unconfigured OAuth must NOT navigate away from /"
        he_pop = browser.text("#header-auth-popover")
        assert "GOOGLE_OAUTH_CLIENT_ID" in he_pop and "כאורחים" in he_pop, f"Missing HE OAuth fallback notice: {he_pop!r}"
        browser.real_key("Escape", after_ms=180)

        _switch_locale_via_ui(browser, "en", is_mobile=False)
        browser.real_click("#btn-header-auth", after_ms=280)
        browser.wait_until("window.__fvpTest.vis('#header-auth-popover')", "OAuth fallback popover open (en)", timeout_ms=6000)
        en_pop = browser.text("#header-auth-popover")
        assert "GOOGLE_OAUTH_CLIENT_ID" in en_pop and "as a guest" in en_pop, f"Missing EN OAuth fallback notice: {en_pop!r}"
        _assert_zero_hebrew_in_visible_text(browser, "#header-auth-popover", context="tier2-oauth-fallback-en")
        browser.real_key("Escape", after_ms=180)
        assert_browser_clean(browser, "test_tier2_guest_login_oauth_unconfigured_fallback_popover")
    finally:
        if script_id:
            browser.call("Page.removeScriptToEvaluateOnNewDocument", {"identifier": script_id})


def test_tier2_holiday_calendar_desktop_workplace_past_yom_kippur_and_row_dates(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F2/M1-3/M1-4 Boundary: Desktop HE `#workplace-calendar-tbody` buttons; past `YOM_KIPPUR` advances to future `2027-10-11`; future `PESACH` uses `HOLIDAY_DIRECT_INTENT`; unmatched `PESACH_I` uses row dates; future different-year `2028` row respects `2028` (`M1-3`)."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, path="/?as_of=2026-11-24", width=1440, height=900, mobile=False)

    # 1. Open workplace holiday calendar on desktop HE & verify every row has direct CTA
    toggle_calendar_via_ui(browser)
    wp_rows = browser.eval(
        """
        (() => {
          const rows = Array.from(document.querySelectorAll('#workplace-calendar-tbody tr')).filter(
            (tr) => tr.querySelectorAll('td').length >= 2 && getComputedStyle(tr).display !== 'none'
          );
          return rows.map((tr) => {
            const btn = tr.querySelector('.btn-holiday-direct-search');
            return {
              hasBtn: Boolean(btn),
              code: btn ? (btn.getAttribute('data-search-holiday-code') || '') : '',
              start: btn ? (btn.getAttribute('data-search-start') || '') : '',
              end: btn ? (btn.getAttribute('data-search-end') || '') : '',
              text: btn ? btn.textContent.replace(/\\s+/g, ' ').trim() : '',
            };
          });
        })()
        """
    )
    assert len(wp_rows) >= 5, f"Expected >=5 workplace calendar rows, got {wp_rows}"
    for r in wp_rows:
        assert r["hasBtn"] is True and "חפש טיסות בחג זה" in r["text"], f"Workplace row missing direct CTA: {r}"

    # 2. M1-4: Past `YOM_KIPPUR` (`2026-09-21 < 2026-11-24`) advances to future `2027-10-11..2027-10-15` and returns seeded FCO!
    _install_search_observer(browser)
    browser.real_click_element_js(
        "document.querySelector('#workplace-calendar-tbody .btn-holiday-direct-search[data-search-holiday-code=\"YOM_KIPPUR\"]')",
        what="Workplace past YOM_KIPPUR direct search button",
        after_ms=350,
    )
    browser.wait_until("!window.__fvpTest.vis('#zone-calendar')", "calendar closed on YOM_KIPPUR", timeout_ms=8000)
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "future YOM_KIPPUR search returned live card",
        timeout_ms=15000,
    )
    yk_req = browser.eval("window.__uxLastSearchRequest")
    assert yk_req["date_selection_mode"] == "SPECIFIC_DATES", f"Expected SPECIFIC_DATES for YOM_KIPPUR: {yk_req}"
    assert yk_req["specific_departure_date"] == YOM_KIPPUR_NEXT_DEP, f"M1-4 failed to advance YOM_KIPPUR: {yk_req}"
    assert yk_req["specific_return_date"] > yk_req["specific_departure_date"], f"Invalid return date: {yk_req}"

    # 3. Future unmatched `PESACH_I` (`2027-04-22`) -> SPECIFIC_DATES honoring exact row start date
    toggle_calendar_via_ui(browser)
    _install_search_observer(browser)
    browser.real_click_element_js(
        "document.querySelector('#workplace-calendar-tbody .btn-holiday-direct-search[data-search-holiday-code=\"PESACH_I\"]')",
        what="Workplace future PESACH_I direct search button",
        after_ms=350,
    )
    browser.wait_until("window.__uxSearchCalls >= 1 && window.__uxLastSearchRequest !== null", "PESACH_I req", timeout_ms=12000)
    pi_req = browser.eval("window.__uxLastSearchRequest")
    assert pi_req["date_selection_mode"] == "SPECIFIC_DATES", f"Expected SPECIFIC_DATES for PESACH_I: {pi_req}"
    assert pi_req["specific_departure_date"] == "2027-04-22", f"PESACH_I row start date not honored: {pi_req}"

    # 4. Future matched `SHAVUOT` (same year 2027 as `#select-direct-holiday`) -> HOLIDAY_DIRECT_INTENT
    toggle_calendar_via_ui(browser)
    _install_search_observer(browser)
    browser.real_click_element_js(
        "document.querySelector('#workplace-calendar-tbody .btn-holiday-direct-search[data-search-holiday-code=\"SHAVUOT\"]')",
        what="Workplace future SHAVUOT direct search button",
        after_ms=350,
    )
    browser.wait_until("window.__uxSearchCalls >= 1 && window.__uxLastSearchRequest !== null", "SHAVUOT req", timeout_ms=12000)
    sh_req = browser.eval("window.__uxLastSearchRequest")
    assert sh_req["date_selection_mode"] == "HOLIDAY_DIRECT_INTENT", f"Expected HOLIDAY_DIRECT_INTENT for SHAVUOT: {sh_req}"
    assert sh_req.get("direct_holiday_code") == "SHAVUOT" and sh_req.get("direct_target_year") == 2027, (
        f"SHAVUOT payload mismatch: {sh_req}"
    )

    # 5. M1-3 defensive guard: Future row with matched code (`SHAVUOT`) in a DIFFERENT year (`2028`) must honor `2028` via SPECIFIC_DATES and NOT overwrite to `2027`
    toggle_calendar_via_ui(browser)
    browser.eval(
        """
        (() => {
          const btn = document.querySelector('#workplace-calendar-tbody .btn-holiday-direct-search[data-search-holiday-code="SHAVUOT"]');
          if (!btn) return false;
          btn.setAttribute('data-search-start', '2028-05-30');
          btn.setAttribute('data-search-end', '2028-06-03');
          return true;
        })()
        """
    )
    _install_search_observer(browser)
    browser.real_click_element_js(
        "document.querySelector('#workplace-calendar-tbody .btn-holiday-direct-search[data-search-holiday-code=\"SHAVUOT\"]')",
        what="Future 2028 SHAVUOT row button (M1-3)",
        after_ms=350,
    )
    browser.wait_until("window.__uxSearchCalls >= 1 && window.__uxLastSearchRequest !== null", "M1-3 2028 req", timeout_ms=12000)
    m13_req = browser.eval("window.__uxLastSearchRequest")
    assert m13_req["date_selection_mode"] == "SPECIFIC_DATES", (
        f"M1-3 failed: different-year future row fell into HOLIDAY_DIRECT_INTENT (2027): {m13_req}"
    )
    assert m13_req["specific_departure_date"] == "2028-05-30" and m13_req["specific_return_date"] == "2028-06-03", (
        f"M1-3 did not honor 2028 row dates: {m13_req}"
    )

    assert_browser_clean(browser, "test_tier2_holiday_calendar_desktop_workplace_past_yom_kippur_and_row_dates")


def test_tier2_single_night_pluralization_card_share_and_alert(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F7/M2-S1/M2-S2/N9 Boundary: 1-night trip renders `לילה אחד` / `1 night` on Boarding Pass route pill, inside `#share-plan-modal` (`.share-plan-dates-pill`), AND on `1–1` Bonus Seat Alert card."""
    base_url = ux_env["base_url"]
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )

    # 1. Real 1-night ATH search (`2027-05-03..2027-05-04`): route pill & share modal pill in HE & EN
    _run_specific_dates_search(
        browser, dep_date=ONE_NIGHT_DEP, ret_date=ONE_NIGHT_RET, dest_codes=["ATH"], expect_cards=True
    )
    for loc, exp_str, bad_str in (("he", "לילה אחד", "1 לילות"), ("en", "1 night", "1 nights")):
        if loc == "en":
            _switch_locale_via_ui(browser, "en", is_mobile=False)
        pill_txt = browser.text("#proposals-container .proposal-card .route-nights-pill")
        assert exp_str in pill_txt and bad_str not in pill_txt, (
            f"[{loc}] N9 1-night route pill mismatch: {pill_txt!r}"
        )
        browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=220)
        browser.real_click("#proposals-container .proposal-card .card-more-menu .btn-share-plan", after_ms=260)
        browser.wait_until("window.__fvpTest.vis('#share-plan-modal')", f"[{loc}] share modal open", timeout_ms=6000)
        share_pill = browser.text("#share-plan-modal .share-plan-dates-pill")
        assert exp_str in share_pill and bad_str not in share_pill, (
            f"[{loc}] M2-S1 .share-plan-dates-pill mismatch: {share_pill!r}"
        )
        browser.real_key("Escape", after_ms=180)

    # 2. M2-S2: Bonus Seat Alert with `min_trip_nights=1, max_trip_nights=1` renders `לילה אחד` / `1 night` (never `1–1 לילות`/`1–1 nights`)
    create_resp = ux_env["user_family"].post(
        "/api/v1/alerts",
        json={
            "alert_name": "Single Night Test",
            "origin_iata": "TLV",
            "destination_iatas": ["ATH"],
            "date_selection_mode": "SPECIFIC_DATES",
            "window_start_date": ONE_NIGHT_DEP,
            "window_end_date": "2027-05-10",
            "min_trip_nights": 1,
            "max_trip_nights": 1,
            "required_seats": 2,
            "preferred_cabins": ["ECONOMY"],
            "match_direction": "BOTH_DIRECTIONS",
            "notify_email": False,
        },
    )
    assert create_resp.status_code in (200, 201), f"Failed creating 1-night alert: {create_resp.status_code} {create_resp.text}"

    _boot_page(
        browser,
        base_url,
        path="/?view=hunter",
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )
    browser.wait_until(
        "window.__fvpTest.vis('#m6-dedicated-view') && document.querySelectorAll('#m6-dedicated-view .m6-crit-chip').length >= 1",
        "1-night alert card rendered (he)",
        timeout_ms=10000,
    )
    he_alert_txt = browser.text("#m6-dedicated-view")
    assert "לילה אחד" in he_alert_txt and "1–1 לילות" not in he_alert_txt, f"M2-S2 HE alert mismatch: {he_alert_txt!r}"

    _switch_locale_via_ui(browser, "en", is_mobile=False)
    en_alert_txt = browser.text("#m6-dedicated-view")
    assert "1 night" in en_alert_txt and "1–1 nights" not in en_alert_txt, f"M2-S2 EN alert mismatch: {en_alert_txt!r}"
    assert_browser_clean(browser, "test_tier2_single_night_pluralization_card_share_and_alert")


def test_tier2_alerts_terminology_zero_hunt_and_n2_badge_xss_safety(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """F2/F8/M1-2/N2 Boundary: Alerts workspace (`/?view=hunter`) has ZERO `ציד`/`צייד`/`Hunt`/`Hunter` in HE & EN (desktop + mobile), and `N2` XSS payload in `recommended_vacation_types[0]` is safely HTML-escaped."""
    base_url = ux_env["base_url"]

    # 1. M1-2 terminology audit on `/?view=hunter` (HE & EN, desktop & mobile) including open create-alert form
    for vw, vh, is_mob in ((1440, 900, False), (390, 844, True)):
        _boot_page(
            browser,
            base_url,
            path="/?view=hunter",
            width=vw,
            height=vh,
            mobile=is_mob,
            dpr=2 if is_mob else 1,
            client=ux_env["user_family"],
            expected_email="family.ux@gmail.com",
        )
        browser.wait_until("window.__fvpTest.vis('#m6-dedicated-view')", "alerts view open", timeout_ms=10000)
        if browser.vis("#m6-open-create-alert-btn"):
            browser.real_click("#m6-open-create-alert-btn", after_ms=250)
        he_txt = browser.text("#m6-dedicated-view")
        assert "ציד" not in he_txt and "צייד" not in he_txt, f"[M1-2-{vw}-he] Legacy hunt copy leaked: {he_txt!r}"

        _switch_locale_via_ui(browser, "en", is_mobile=is_mob)
        en_txt = browser.text("#m6-dedicated-view")
        assert not re.search(r"\bhunt(?:er|ing|s)?\b", en_txt, re.I), (
            f"[M1-2-{vw}-en] Legacy 'Hunt'/'Hunter' copy leaked: {en_txt!r}"
        )
        _assert_zero_hebrew_in_visible_text(browser, "#m6-dedicated-view", context=f"tier2-alerts-{vw}-en")

    # 2. N2 XSS safety: inject `<img src=x onerror="window.__uxXss=1">` into `weather_metrics.recommended_vacation_types[0]`
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    _set_date_value(browser, "#input-dep-date", CLEAN_DEP)
    _set_date_value(browser, "#input-ret-date", CLEAN_RET)
    _select_destinations_via_picker(browser, ["ROM"])
    browser.eval(
        """
        (() => {
          window.__uxXss = undefined;
          window.__uxXssDone = 0;
          const origFetch = window.fetch.bind(window);
          window.fetch = async function(input, init) {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            if (url.includes('/api/v1/vacations/search')) {
              const resp = await origFetch(input, init);
              const data = await resp.clone().json();
              if (Array.isArray(data.proposals) && data.proposals[0]) {
                const p = data.proposals[0];
                p.weather_metrics = Object.assign({}, p.weather_metrics || {}, {
                  recommended_vacation_types: ['<img src=x onerror="window.__uxXss=1">'],
                });
                data.proposals = [p];
                data.count = 1;
              }
              window.__uxXssDone += 1;
              return new Response(JSON.stringify(data), {status: resp.status, headers: {'Content-Type': 'application/json'}});
            }
            return origFetch(input, init);
          };
          return true;
        })()
        """
    )
    browser.real_click("#btn-run-search", after_ms=300)
    browser.wait_until(
        "window.__uxXssDone >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "N2 XSS card rendered",
        timeout_ms=12000,
    )
    xss_audit = browser.eval(
        """
        ({
          xssFlag: typeof window.__uxXss === 'undefined' ? null : window.__uxXss,
          imgCount: document.querySelectorAll('#proposals-container img').length,
          badgeText: document.querySelector('#proposals-container .proposal-card .weather-badge-tag')?.textContent || '',
        })
        """
    )
    assert xss_audit["xssFlag"] is None, f"N2 XSS executed!: {xss_audit}"
    assert xss_audit["imgCount"] == 0, f"N2 unescaped <img> injected into DOM!: {xss_audit}"
    assert "<img src=x" in xss_audit["badgeText"].lower(), (
        f"Expected safely escaped payload text in .weather-badge-tag: {xss_audit}"
    )
    assert_browser_clean(browser, "test_tier2_alerts_terminology_zero_hunt_and_n2_badge_xss_safety")


_DESK_COMPACT_MQ = "(min-width: 900px) and (hover: hover) and (pointer: fine)"
_ROUTE_FLIGHT_RE = re.compile(r"^LY\d+ · \d{2}:\d{2}–\d{2}:\d{2}$")
_CARD_FRONT_IATA_ONLY_RE = re.compile(r"\b[A-Z]{3}\b")


def _compact_card_audit(browser: UxCDPSession, idx: int, root: str = "#proposals-container") -> dict[str, Any]:
    """Geometry and content of one card under `root`, for the desktop compact layout assertions."""
    return browser.eval(
        f"""
        (() => {{
          const card = document.querySelectorAll({json.dumps(root + " .proposal-card")})[{idx}];
          if (!card) return null;
          const vis = (el) => el && el.getBoundingClientRect().height > 0 && getComputedStyle(el).display !== 'none';
          const pad = (el, side) => parseFloat(getComputedStyle(el)[side]) || 0;
          const main = card.querySelector('.proposal-pass-main');
          const stub = card.querySelector('.proposal-pass-stub');
          const mr = main.getBoundingClientRect();
          const cl = mr.left + pad(main, 'paddingLeft');
          const cr = mr.right - pad(main, 'paddingRight');
          const sk = Array.from(stub.children).filter(vis);
          const stubGaps = sk.slice(1).map((el, i) => Math.round(el.getBoundingClientRect().top - sk[i].getBoundingClientRect().bottom));
          const front = card.cloneNode(true);
          front.querySelectorAll('.kpi-tooltip, .card-more-menu, [role="tooltip"], [hidden]').forEach((n) => n.remove());
          return {{
            compact: card.classList.contains('is-desk-compact'),
            isOneWay: card.getAttribute('data-oneway') === 'true',
            toggles: card.querySelectorAll('.bf-details-toggle').length,
            drawers: card.querySelectorAll('.bf-details-drawer').length,
            strategyTags: card.querySelectorAll('.bonus-strategy-tag').length,
            badgeCount: card.querySelectorAll({json.dumps(_LEGACY_BADGE_SEL)}).length,
            chipsInsideMain: Array.from(card.querySelectorAll('.route-seat-chip')).map((ch) => {{
              const br = ch.getBoundingClientRect();
              return br.left >= cl - 1 && br.right <= cr + 1 && ch.scrollWidth <= ch.clientWidth + 1;
            }}),
            flights: Array.from(card.querySelectorAll('.route-endpoint')).map((e) => (e.querySelector('.route-flight')?.textContent || '').trim()),
            emptyLegs: Array.from(card.querySelectorAll('.route-endpoint')).map((e) => Boolean(e.querySelector('.route-empty-leg'))),
            laneCount: card.querySelectorAll({json.dumps(_LEGACY_LANE_SEL)}).length,
            stripKpiCells: card.querySelectorAll('.proposal-pass-main > .pass-facts-strip > .kpi-cell').length,
            stripOneWayFacts: card.querySelectorAll('.proposal-pass-main > .pass-facts-strip > .oneway-fact-cell').length,
            mainKpiCells: main.querySelectorAll('.kpi-cell').length,
            stubKpiCells: stub.querySelectorAll('.kpi-cell').length,
            headerIcons: Array.from(card.querySelectorAll('.proposal-top-bar .btn-save-favorite, .proposal-top-bar .btn-card-more')).map((b) => {{
              const r = b.getBoundingClientRect();
              const lbl = b.querySelector('.btn-save-favorite-label, .btn-card-more-label');
              const lr = lbl ? lbl.getBoundingClientRect() : {{width: 0, height: 0}};
              return {{w: Math.round(r.width), h: Math.round(r.height), title: b.getAttribute('title') || '', labelW: Math.round(lr.width), labelH: Math.round(lr.height)}};
            }}),
            stubSecondaryActions: stub.querySelectorAll('.proposal-secondary-actions').length,
            ctaOverflow: Array.from(stub.querySelectorAll('.btn-elal-book')).map((b) => b.scrollWidth - b.clientWidth),
            stubBlocks: sk.length,
            stubGaps,
            overflowX: Math.round(card.scrollWidth - card.clientWidth),
            frontText: front.textContent.replace(/\\s+/g, ' ').trim(),
          }};
        }})()
        """
    )


def test_tier2_hover_desktop_compact_card_flights_merged_badge_and_facts_row(
    ux_env: dict[str, Any], browser: UxCDPSession, hover_browser: UxCDPSession
) -> None:
    """Desktop with a mouse: no details drawer; flights under the route endpoints, a seat chip beside the date of each
    bonus direction (mirrored with the reading direction), Save / More as icon buttons in the card header, the
    workdays / school facts and the one-way points figure in ONE strip below the route with their tooltips, and
    rating / weather / booking in the stub. Touch desktop gets the same strip and keeps the drawer; the phone keeps
    the drawer layout without a strip. No layout shows a bonus label or a lane row. (The name is kept from the
    merged-badge design that this card replaced.)"""
    base_url = ux_env["base_url"]
    hb = hover_browser
    assert hb.eval(f"matchMedia({json.dumps(_DESK_COMPACT_MQ)}).matches") is True, "hover session must report a mouse"
    assert browser.eval(f"matchMedia({json.dumps(_DESK_COMPACT_MQ)}).matches") is False, (
        "default headless session is expected to report no hover (it stands in for a touch desktop)"
    )

    # 1. Family with 2 kids, 1440 wide: three coverage states from the seeded inventory.
    _boot_page(
        hb, base_url, width=1440, height=900, mobile=False,
        client=ux_env["user_family"], expected_email="family.ux@gmail.com",
    )
    family_payload = _run_specific_dates_search(
        hb, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ANYWHERE"], expect_cards=True
    )
    family_itineraries = _index_api_itineraries(family_payload["proposals"])
    fco_idx = _find_card_index_by_dest_name(hb, ["רומא", "Rome", "FCO"])
    ath_idx = _find_card_index_by_dest_name(hb, ["אתונה", "Athens", "ATH"])
    lca_idx = _find_card_index_by_dest_name(hb, ["לרנקה", "Larnaca", "LCA"])
    assert min(fco_idx, ath_idx, lca_idx) >= 0 and len({fco_idx, ath_idx, lca_idx}) == 3

    total_cards = int(hb.eval("document.querySelectorAll('#proposals-container .proposal-card').length"))
    # Every card against its API itinerary: chips per direction, strip in one row below the route, stub content,
    # one-way points figure and wording, no lanes / badge, no airport code.
    family_cards = _assert_all_cards_redesigned(
        hb, family_payload["proposals"], layout="desk", locale="he", has_kids=True, ctx="tier2-desk-compact-family"
    )
    assert len(family_cards) == total_cards, f"each card must map to its own API proposal: {sorted(family_cards)}"
    for idx in range(total_cards):
        a = _compact_card_audit(hb, idx)
        ctx = f"family card #{idx}: {a}"
        assert a["compact"] is True, f"card must carry .is-desk-compact on a mouse desktop: {ctx}"
        assert a["toggles"] == 0 and a["drawers"] == 0, f"compact card must not render the details drawer: {ctx}"
        assert a["badgeCount"] == 0 and a["strategyTags"] == 0, f"compact card must not carry a bonus label: {ctx}"
        if a["isOneWay"]:
            assert len(a["flights"]) == 2 and sum(1 for f in a["flights"] if f) == 1 and sum(1 for e in a["emptyLegs"] if e) == 1, (
                f"one-way card needs 1 bonus flight line + 1 honest empty leg: {ctx}"
            )
            assert a["stubKpiCells"] == 0 and a["mainKpiCells"] == 0 and a["stripKpiCells"] == 0 and a["stripOneWayFacts"] == 2, (
                f"one-way card keeps 2 honest facts in strip and 0 fabricated workday/school KPIs: {ctx}"
            )
        else:
            assert len(a["flights"]) == 2 and all(a["flights"]), f"both route endpoints need a flight line: {ctx}"
            assert a["stubKpiCells"] == 0 and a["mainKpiCells"] == 2 and a["stripKpiCells"] == 2, (
                f"family card keeps both facts in the strip under the route, none on the stub: {ctx}"
            )
        assert a["laneCount"] == 0, f"compact card must not render per-direction lanes: {ctx}"
        assert a["chipsInsideMain"] and all(a["chipsInsideMain"]), f"seat chips must sit unclipped inside the pass body: {ctx}"
        assert a["stubBlocks"] == 3, f"stub = rating / weather / booking: {ctx}"
        assert max(a["stubGaps"]) - min(a["stubGaps"]) <= 2, f"stub blocks must be evenly spaced: {ctx}"
        assert len(a["headerIcons"]) == 2 and a["stubSecondaryActions"] == 0, f"Save / More belong to the header: {ctx}"
        for ic in a["headerIcons"]:
            assert 32 <= ic["w"] <= 36 and 32 <= ic["h"] <= 36 and ic["title"], f"header icon button size/title: {ctx}"
            assert ic["labelW"] <= 2 and ic["labelH"] <= 2, f"icon button text must be visually hidden: {ctx}"
        assert a["ctaOverflow"] and max(a["ctaOverflow"]) <= 0, f"booking button text is clipped: {ctx}"
        assert a["overflowX"] <= 0, f"card overflows horizontally: {ctx}"
        assert not _CARD_FRONT_IATA_ONLY_RE.search(a["frontText"]), f"airport code leaked to the card front: {ctx}"

    def _chip_texts(card: dict[str, Any]) -> list[Optional[str]]:
        return [ep["chip"]["text"] if ep["chip"] else None for ep in card["endpoints"]]

    he_cards = _card_redesign_audit(hb)
    # Both directions: a green "2+ בונוס" chip beside each date, and the ONE-WAY number of the seeded Rome pair
    # (15,000 each way; the API still reports the combined 30,000 with basis ROUND_TRIP).
    fco = _compact_card_audit(hb, fco_idx)
    fco_card = he_cards[fco_idx]
    fco_itin = family_itineraries[_audited_card_key(fco_card)]
    assert (fco_card["destIata"], fco_card["bonusDirections"]) == ("FCO", "both"), fco_card
    assert _chip_texts(fco_card) == ["2+ בונוס", "2+ בונוס"], fco_card["endpoints"]
    for ep in fco_card["endpoints"]:
        assert _is_green_text(ep["chip"]["color"]) and _is_soft_green_bg(ep["chip"]["bg"]), ep
    assert (fco_itin["min_points_per_bonus_ticket"], fco_itin["min_points_basis"], fco_itin["min_points_one_way"]) == (
        30000,
        "ROUND_TRIP",
        15000,
    ), fco_itin
    assert fco_card["pill"]["minPoints"] == "15000" and fco_card["pill"]["value"] == "החל מ-15,000", fco_card["pill"]
    assert "30,000" not in fco_card["frontText"], f"the combined figure must not be shown: {fco_card['frontText']}"
    assert _ROUTE_FLIGHT_RE.match(fco["flights"][0]) and _ROUTE_FLIGHT_RE.match(fco["flights"][1]), fco
    # Hebrew RTL: the outbound endpoint (with its chip) is on the start side = to the right of the return endpoint.
    assert fco_card["endpoints"][0]["rect"]["left"] >= fco_card["endpoints"][1]["rect"]["right"], fco_card["endpoints"]

    # Outbound only: chip at the outbound date, honest empty leg at return date, that direction's number.
    ath = _compact_card_audit(hb, ath_idx)
    ath_card = he_cards[ath_idx]
    ath_itin = family_itineraries[_audited_card_key(ath_card)]
    assert (ath_card["destIata"], ath_card["bonusDirections"]) == ("ATH", "outbound"), ath_card
    assert _chip_texts(ath_card) == ["2+ בונוס", None], ath_card["endpoints"]
    assert _ROUTE_FLIGHT_RE.match(ath["flights"][0]) and ath["flights"][1] == "" and ath["emptyLegs"] == [False, True], ath
    assert "טיסה רגילה" not in ath["frontText"], ath
    assert ath_itin["min_points_basis"] == "ONE_WAY" and ath_card["pill"]["minPoints"] == str(
        ath_itin["min_points_per_bonus_ticket"]
    ), (ath_itin, ath_card["pill"])

    # Return only: the mirror case.
    lca = _compact_card_audit(hb, lca_idx)
    lca_card = he_cards[lca_idx]
    lca_itin = family_itineraries[_audited_card_key(lca_card)]
    assert (lca_card["destIata"], lca_card["bonusDirections"]) == ("LCA", "inbound"), lca_card
    assert _chip_texts(lca_card) == [None, "2+ בונוס"], lca_card["endpoints"]
    assert lca["flights"][0] == "" and _ROUTE_FLIGHT_RE.match(lca["flights"][1]) and lca["emptyLegs"] == [True, False], lca
    assert "טיסה רגילה" not in lca["frontText"], lca
    assert lca_itin["min_points_basis"] == "ONE_WAY" and lca_card["pill"]["minPoints"] == str(
        lca_itin["min_points_per_bonus_ticket"]
    ), (lca_itin, lca_card["pill"])

    # 2. A fact keeps its hover tooltip, inside the card and the viewport.
    fact_sel = "#proposals-container .proposal-card .pass-facts-strip > .kpi-cell"
    hb.eval("document.querySelector('#proposals-container .proposal-card').scrollIntoView({block: 'center'}); true")
    hb.hover(fact_sel, after_ms=320)
    tip = hb.eval(
        """
        (() => {
          const cell = document.querySelector('#proposals-container .proposal-card .pass-facts-strip > .kpi-cell');
          const t = cell.querySelector('.kpi-tooltip');
          const r = t.getBoundingClientRect();
          const cardR = cell.closest('.proposal-card').getBoundingClientRect();
          return {
            shown: getComputedStyle(t).display !== 'none' && r.height > 0,
            insideCardX: r.left >= cardR.left - 1 && r.right <= cardR.right + 1,
            insideViewport: r.left >= 0 && r.right <= window.innerWidth && r.top >= 0 && r.bottom <= window.innerHeight,
            textLen: t.textContent.trim().length,
          };
        })()
        """
    )
    assert tip["shown"] and tip["textLen"] > 20, f"fact tooltip did not open on hover: {tip}"
    assert tip["insideCardX"] and tip["insideViewport"], f"fact tooltip escapes the card or the viewport: {tip}"
    hb.unhover()

    # 2b. The More menu opens from the header icon, inside the card, with its two items.
    more_sel = "#proposals-container .proposal-card .proposal-top-bar .btn-card-more"
    hb.real_click(more_sel, after_ms=300)
    menu = hb.eval(
        """
        (() => {
          const card = document.querySelector('#proposals-container .proposal-card');
          const m = card.querySelector('.card-more-menu');
          const r = m.getBoundingClientRect();
          const cr = card.getBoundingClientRect();
          return {
            open: !m.hidden && r.height > 0,
            insideCardX: r.left >= cr.left - 1 && r.right <= cr.right + 1,
            items: m.querySelectorAll('button, a').length,
          };
        })()
        """
    )
    assert menu["open"] and menu["insideCardX"] and menu["items"] == 2, f"header More menu: {menu}"
    hb.real_click(more_sel, after_ms=250)

    # 3. English LTR: same structure, zero Hebrew, mirrored edges, English chip and points wording.
    _switch_locale_via_ui(hb, "en", is_mobile=False)
    _assert_all_cards_redesigned(
        hb,
        family_payload["proposals"],
        layout="desk",
        locale="en",
        has_kids=True,
        ctx="tier2-desk-compact-family-en",
        allowed_hebrew=_FAMILY_CHILD_NAMES,
    )
    en_ath_idx = _find_card_index_by_dest_name(hb, ["Athens", "ATH"])
    en_ath = _compact_card_audit(hb, en_ath_idx)
    en_cards = _card_redesign_audit(hb)
    en_ath_card = en_cards[en_ath_idx]
    assert en_ath["compact"] and en_ath["badgeCount"] == 0 and en_ath["laneCount"] == 0, en_ath
    assert _chip_texts(en_ath_card) == ["2+ bonus", None], en_ath_card["endpoints"]
    assert _ROUTE_FLIGHT_RE.match(en_ath["flights"][0]) and en_ath["flights"][1] == "" and en_ath["emptyLegs"] == [False, True], en_ath
    assert "Regular flight" not in en_ath["frontText"], en_ath
    # English LTR mirrors the route: the outbound endpoint (with its chip) is to the left of the return endpoint.
    assert en_ath_card["endpoints"][0]["rect"]["right"] <= en_ath_card["endpoints"][1]["rect"]["left"], en_ath_card["endpoints"]
    en_fco_card = en_cards[_find_card_index_by_dest_name(hb, ["Rome", "FCO"])]
    assert en_fco_card["bonusDirections"] == "both" and _chip_texts(en_fco_card) == ["2+ bonus", "2+ bonus"], en_fco_card["endpoints"]
    assert en_fco_card["pill"]["label"] == "Points for one bonus ticket (one way)", en_fco_card["pill"]
    assert en_fco_card["pill"]["value"] == "from 15,000" and "30,000" not in en_fco_card["frontText"], en_fco_card["pill"]
    assert en_ath["ctaOverflow"] and max(en_ath["ctaOverflow"]) <= 0, f"English booking button is clipped: {en_ath}"
    _assert_zero_hebrew_in_visible_text(hb, "#proposals-container .proposal-card", context="tier2-desk-compact-en")
    assert_browser_clean(hb, "tier2-desk-compact family")

    # 4. Guest couple without kids: a single fact, in the strip, followed by the points figure.
    _boot_page(hb, base_url, width=1440, height=900, mobile=False)
    couple_payload = _run_specific_dates_search(
        hb, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True
    )
    couple = _compact_card_audit(hb, 0)
    assert couple["compact"] and couple["stubKpiCells"] == 0 and couple["mainKpiCells"] == 1 and couple["stripKpiCells"] == 1, couple
    assert couple["badgeCount"] == 0 and couple["laneCount"] == 0, f"no bonus label, no lanes: {couple}"
    _assert_all_cards_redesigned(
        hb, couple_payload["proposals"], layout="desk", locale="he", has_kids=False, ctx="tier2-desk-compact-couple"
    )
    couple_card = _card_redesign_audit(hb)[0]
    assert couple_card["bonusDirections"] == "both" and _chip_texts(couple_card) == ["2+ בונוס", "2+ בונוס"], (
        f"2 adults on 2+ seats both ways: a green chip at each date: {couple_card['endpoints']}"
    )
    assert [child["kind"] for child in couple_card["strip"]["children"]] == ["workdays-cost", "points"], couple_card["strip"]
    for ep in couple_card["endpoints"]:
        assert _is_green_text(ep["chip"]["color"]), ep

    # 5. Crossing below 900px re-renders the drawer layout; crossing back restores the compact one.
    #    Plain `set_viewport` here: `switch_viewport` also re-sends the touch-emulation command, and on a live page
    #    that resets the mouse this session was launched with (a fresh navigation brings it back).
    hb.set_viewport(820, 900, mobile=False, dpr=1)
    hb.pump(250)
    hb.wait_until(
        "document.querySelectorAll('#proposals-container .proposal-card.is-desk-compact').length === 0",
        "cards re-rendered without .is-desk-compact below 900px",
        timeout_ms=5000,
    )
    assert hb.eval("document.querySelectorAll('#proposals-container .proposal-card .bf-details-toggle').length") >= 1
    assert hb.eval(
        "document.querySelectorAll('#proposals-container .proposal-card.has-facts-strip, #proposals-container .pass-facts-strip').length"
    ) == 0, "below 900px the cards must re-render without the facts strip"
    hb.set_viewport(1440, 900, mobile=False, dpr=1)
    hb.pump(250)
    hb.wait_until(
        "document.querySelectorAll('#proposals-container .proposal-card.is-desk-compact').length >= 1",
        "cards re-rendered with .is-desk-compact at 1440px",
        timeout_ms=5000,
    )
    _assert_all_cards_redesigned(
        hb, couple_payload["proposals"], layout="desk", locale="he", has_kids=False, ctx="tier2-desk-compact-couple-back-at-1440"
    )
    assert_browser_clean(hb, "tier2-desk-compact couple")

    # 6. Control: without a mouse (touch desktop) the card keeps the drawer and labelled buttons and gets the same
    #    strip; a phone keeps the drawer layout with the facts on the stub and no strip. No bonus label anywhere.
    _boot_page(
        browser, base_url, width=1440, height=900, mobile=False,
        client=ux_env["user_family"], expected_email="family.ux@gmail.com",
    )
    touch_payload = _run_specific_dates_search(
        browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True
    )
    touch_desktop = _compact_card_audit(browser, 0)
    assert touch_desktop["compact"] is False and touch_desktop["toggles"] == 1 and touch_desktop["drawers"] == 1, touch_desktop
    assert touch_desktop["badgeCount"] == 0 and touch_desktop["laneCount"] == 0 and touch_desktop["strategyTags"] == 0, (
        f"no layout shows a bonus label or a lane row: {touch_desktop}"
    )
    assert touch_desktop["stubKpiCells"] == 0 and touch_desktop["stripKpiCells"] == 2, (
        f"a wide touch screen shows the facts in the strip under the route: {touch_desktop}"
    )
    assert touch_desktop["stubSecondaryActions"] == 1 and touch_desktop["headerIcons"] == [], (
        f"without a mouse, Save / More stay as labelled buttons on the stub: {touch_desktop}"
    )
    assert touch_desktop["flights"] == ["", ""], f"flight numbers belong to the mouse layout only: {touch_desktop}"
    assert touch_desktop["chipsInsideMain"] == [True, True], touch_desktop
    _assert_all_cards_redesigned(
        browser, touch_payload["proposals"], layout="wide", locale="he", has_kids=True, ctx="tier2-touch-desktop-1440"
    )
    # Just above the 900px switch the strip is still one row below the route.
    browser.switch_viewport(912, 900, mobile=False, dpr=1)
    _assert_all_cards_redesigned(
        browser, touch_payload["proposals"], layout="wide", locale="he", has_kids=True, ctx="tier2-touch-desktop-912"
    )

    _boot_page(
        hb, base_url, width=390, height=844, mobile=True, dpr=2,
        client=ux_env["user_family"], expected_email="family.ux@gmail.com",
    )
    phone_payload = _run_specific_dates_search(
        hb, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True, is_mobile=True
    )
    phone = _compact_card_audit(hb, 0)
    assert phone["compact"] is False and phone["toggles"] == 1 and phone["stubKpiCells"] == 2 and phone["stripKpiCells"] == 0, (
        f"phone keeps the drawer layout, without a strip, even when the browser reports a mouse: {phone}"
    )
    # The stacked phone card measures 1px of scroll width from its tear-line notches, so the seat chips are checked
    # against the card body they sit in.
    assert phone["badgeCount"] == 0 and phone["laneCount"] == 0 and phone["strategyTags"] == 0, (
        f"phone shows no bonus label and no lane row: {phone}"
    )
    assert phone["chipsInsideMain"] == [True, True], f"phone seat chips must sit unclipped inside the card body: {phone}"
    _assert_all_cards_redesigned(
        hb, phone_payload["proposals"], layout="narrow", locale="he", has_kids=True, ctx="tier2-phone-390"
    )

    # 7. A saved card in the Favorites view uses the same compact layout.
    _boot_page(
        hb, base_url, width=1440, height=900, mobile=False,
        client=ux_env["user_family"], expected_email="family.ux@gmail.com",
    )
    _run_specific_dates_search(hb, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True)
    save_btn_sel = "#proposals-container .proposal-card .btn-save-favorite"
    is_saved_js = (
        f"(() => {{ const el = document.querySelector({json.dumps(save_btn_sel)}); "
        f"return Boolean(el && (el.classList.contains('is-saved') || el.getAttribute('aria-pressed') === 'true')); }})()"
    )
    if not hb.eval(is_saved_js):
        hb.real_click(save_btn_sel, after_ms=350)
    hb.wait_until(is_saved_js, "card saved to favorites", timeout_ms=8000)
    hb.real_click("#btn-header-account", after_ms=240)
    hb.wait_until("window.__fvpTest.vis('#btn-open-favorites')", "#btn-open-favorites visible", timeout_ms=6000)
    hb.real_click("#btn-open-favorites", after_ms=350)
    hb.wait_until(
        "window.__fvpTest.vis('#m6-dedicated-view') && document.querySelectorAll('#m6-dedicated-view .proposal-card').length >= 1",
        "favorite card rendered in #m6-dedicated-view",
        timeout_ms=10000,
    )
    fav = _compact_card_audit(hb, 0, root="#m6-dedicated-view")
    assert fav["compact"] is True and fav["toggles"] == 0, f"favorites card not compact: {fav}"
    assert fav["badgeCount"] == 0 and fav["laneCount"] == 0, f"favorites card must not show a bonus label or lanes: {fav}"
    assert _ROUTE_FLIGHT_RE.match(fav["flights"][0]) and _ROUTE_FLIGHT_RE.match(fav["flights"][1]), fav
    assert fav["stubKpiCells"] == 0 and fav["mainKpiCells"] == 2 and fav["stripKpiCells"] == 2, fav
    assert len(fav["headerIcons"]) == 2, fav
    assert fav["chipsInsideMain"] == [True, True], fav
    fav_cards = _assert_all_cards_redesigned(
        hb,
        _favorites_live_proposals(ux_env["user_family"]),
        layout="desk",
        locale="he",
        has_kids=True,
        ctx="tier2-desk-compact-favorites",
        root="#m6-dedicated-view",
    )
    assert [key[4] for key in fav_cards] == ["both"], f"the saved Rome card has bonus both ways: {sorted(fav_cards)}"
    assert fav["overflowX"] <= 0, fav
    assert_browser_clean(hb, "tier2-desk-compact favorites")
    assert_browser_clean(browser, "test_tier2_hover_desktop_compact_card_flights_merged_badge_and_facts_row")


# ---------------------------------------------------------------------------
# Acceptance of the "strip below the route" card (request checklist), on the seeded environment
# ---------------------------------------------------------------------------
_CARD_ACCEPTANCE_PATH = "/?as_of=2026-11-24"
# Dates used by no other seeded inventory; the rows are synced inside one test and deleted when it ends.
_ASYM_DEP = "2027-06-14"
_ASYM_RET = "2027-06-21"


def _delete_bonus_rows_on_dates(env: M7TestEnv, flight_dates: tuple[str, ...]) -> int:
    """Remove the award rows a test synced for its own dates from the isolated temp DB."""
    conn = sqlite3.connect(str(env.db_path))
    try:
        marks = ", ".join("?" for _ in flight_dates)
        cur = conn.execute(f"DELETE FROM elal_bonus_availability WHERE flight_date IN ({marks})", flight_dates)
        conn.commit()
        return int(cur.rowcount)
    finally:
        conn.close()


def test_tier2_card_redesign_strip_chips_and_one_way_points_three_screens_he_en(
    ux_env: dict[str, Any], browser: UxCDPSession, hover_browser: UxCDPSession
) -> None:
    """Acceptance checklist, search results, Hebrew and English, with and without children.

    Desktop 1440 with a mouse and a touch screen above 900px (1440 and 912): workdays, school break (with children)
    and the points figure in ONE row BELOW the route row; rating, weather and booking in the stub. Mobile 390: no
    strip, drawer layout. Every screen: no lane row, no bonus label; a seat chip beside the date of each bonus
    direction and none otherwise; "טיסה רגילה" / "Regular flight" at 900px and up in a no-bonus direction; the
    one-way number (never the combined one) with wording free of round trip; no Hebrew in English; no airport codes.
    """
    base_url = ux_env["base_url"]
    family = ux_env["user_family"]
    screens = (
        # label, session, layout, width, height, mobile, (has_kids, locale) combinations
        ("desktop-1440-mouse", hover_browser, "desk", 1440, 900, False, ((True, "he"), (True, "en"), (False, "he"), (False, "en"))),
        ("touch-1440", browser, "wide", 1440, 900, False, ((True, "he"), (True, "en"), (False, "he"), (False, "en"))),
        ("touch-912", browser, "wide", 912, 800, False, ((True, "he"), (True, "en"))),
        ("mobile-390", browser, "narrow", 390, 844, True, ((True, "he"), (True, "en"), (False, "he"), (False, "en"))),
    )
    rome_key = ("FCO", "FCO", CLEAN_DEP, CLEAN_RET, "both")
    for label, session, layout, width, height, mobile, combos in screens:
        for has_kids, locale in combos:
            ctx = f"{label}-{'kids' if has_kids else 'nokids'}-{locale}"
            _boot_page(
                session,
                base_url,
                path=_CARD_ACCEPTANCE_PATH,
                width=width,
                height=height,
                mobile=mobile,
                dpr=2 if mobile else 1,
                client=family if has_kids else None,
                expected_email="family.ux@gmail.com" if has_kids else None,
            )
            assert session.eval(f"matchMedia({json.dumps(_DESK_COMPACT_MQ)}).matches") is (layout == "desk"), (
                f"[{ctx}] the session must answer the desktop media query exactly on the mouse desktop"
            )
            assert session.eval("matchMedia('(min-width: 900px)').matches") is (layout != "narrow"), ctx
            if locale == "en":
                _switch_locale_via_ui(session, "en", is_mobile=width < 1100)
            payload = _run_specific_dates_search(
                session,
                dep_date=CLEAN_DEP,
                ret_date=CLEAN_RET,
                dest_codes=["ANYWHERE"],
                expect_cards=True,
                is_mobile=mobile,
            )
            _expand_all_proposals_if_paginated(session)
            proposals = payload["proposals"]
            cards = _assert_all_cards_redesigned(
                session,
                proposals,
                layout=layout,
                locale=locale,
                has_kids=has_kids,
                ctx=ctx,
                allowed_hebrew=_FAMILY_CHILD_NAMES if has_kids else (),
            )
            assert len(cards) == len(proposals), f"[{ctx}] {len(cards)} cards audited for {len(proposals)} API proposals"
            assert {key[4] for key in cards} == {"both", "outbound", "inbound"}, (
                f"[{ctx}] the seed must yield both / outbound-only / inbound-only cards: {sorted(cards)}"
            )

            # Both directions, known seeded figures: Rome costs 15,000 each way, the API's combined figure is 30,000.
            rome_itin = _index_api_itineraries(proposals)[rome_key]
            assert (
                rome_itin["min_points_per_bonus_ticket"],
                rome_itin["min_points_basis"],
                rome_itin["min_points_one_way"],
            ) == (30000, "ROUND_TRIP", 15000), f"[{ctx}] {rome_itin}"
            rome = cards[rome_key]
            assert rome["pill"]["minPoints"] == "15000" and rome["pill"]["source"] == "api", f"[{ctx}] {rome['pill']}"
            assert rome["pill"]["value"] == ("החל מ-15,000" if locale == "he" else "from 15,000"), f"[{ctx}] {rome['pill']}"
            assert "30,000" not in rome["allText"], f"[{ctx}] the combined 30,000 must not appear on the Rome card"

            # One direction: the number of that direction (Athens 8,500 outbound, Larnaca 7,500 return).
            one_way_expected = {("ATH", "outbound"): 8500, ("LCA", "inbound"): 7500}
            seen_one_way: set[tuple[str, str]] = set()
            for key, card in cards.items():
                expected = one_way_expected.get((key[0], key[4]))
                if expected is None:
                    continue
                seen_one_way.add((key[0], key[4]))
                assert card["pill"]["minPoints"] == str(expected) and card["pill"]["source"] == "basis", (
                    f"[{ctx}] one-direction card {key}: {card['pill']}"
                )
            assert seen_one_way == set(one_way_expected), f"[{ctx}] one-direction cards found: {seen_one_way}"

            assert session.js_errors() == [], f"[{ctx}] JS errors: {session.js_errors()}"
            assert session.external_requests == [], f"[{ctx}] external requests: {session.external_requests}"
    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="card-redesign-mobile-390-en")


def test_tier2_card_redesign_asymmetric_prices_show_cheaper_one_way_and_single_seat_chip(
    ux_env: dict[str, Any], browser: UxCDPSession, hover_browser: UxCDPSession
) -> None:
    """A both-direction card whose two directions cost differently shows the cheaper direction's real price, not the
    combined figure and not its half; a direction with exactly one seat gets the chip "1 בונוס" / "1 bonus".

    Seed (own dates, removed at the end): open-jaw London with Premium seats only, Heathrow out (32,500) and Luton
    back (30,000) -> combined 62,500, one way 30,000, half would be 31,250; Vienna with 1 seat out and 2+ back.
    """
    env: M7TestEnv = ux_env["env"]
    base_url = ux_env["base_url"]
    guest = env.make_guest_client()
    try:
        resp = env.sync_flights(
            [
                env.flight_row("LHR", _ASYM_DEP, "OUTBOUND", economy_seats=0, premium_seats="2+"),
                env.flight_row("LTN", _ASYM_RET, "INBOUND", economy_seats=0, premium_seats="2+"),
            ],
            destinations=["LHR", "LTN"],
            start_date=_ASYM_DEP,
            end_date=_ASYM_RET,
            client=guest,
        )
        assert resp.status_code == 200, f"asymmetric open-jaw sync failed: {resp.status_code}"
        resp = env.sync_roundtrip("VIE", _ASYM_DEP, _ASYM_RET, out_econ=1, in_econ="2+", client=guest)
        assert resp.status_code == 200, f"single-seat sync failed: {resp.status_code}"
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.5, expires_in_hours=168.0)

        london_key = ("LHR", "LTN", _ASYM_DEP, _ASYM_RET, "both")
        vienna_key = ("VIE", "VIE", _ASYM_DEP, _ASYM_RET, "both")
        for label, session, layout, width, height, mobile in (
            ("desktop-1440-mouse", hover_browser, "desk", 1440, 900, False),
            ("touch-1440", browser, "wide", 1440, 900, False),
            ("mobile-390", browser, "narrow", 390, 844, True),
        ):
            for locale in ("he", "en"):
                ctx = f"asym-{label}-{locale}"
                _boot_page(
                    session,
                    base_url,
                    path=_CARD_ACCEPTANCE_PATH,
                    width=width,
                    height=height,
                    mobile=mobile,
                    dpr=2 if mobile else 1,
                )
                if locale == "en":
                    _switch_locale_via_ui(session, "en", is_mobile=width < 1100)
                payload = _run_specific_dates_search(
                    session,
                    dep_date=_ASYM_DEP,
                    ret_date=_ASYM_RET,
                    dest_codes=["ANYWHERE"],
                    expect_cards=True,
                    is_mobile=mobile,
                )
                _expand_all_proposals_if_paginated(session)
                proposals = payload["proposals"]
                itineraries = _index_api_itineraries(proposals)
                cards = _assert_all_cards_redesigned(
                    session, proposals, layout=layout, locale=locale, has_kids=False, ctx=ctx
                )

                london_itin = itineraries[london_key]
                assert (
                    london_itin["min_points_per_bonus_ticket"],
                    london_itin["min_points_basis"],
                    london_itin["min_points_one_way"],
                ) == (62500, "ROUND_TRIP", 30000), f"[{ctx}] {london_itin}"
                london = cards[london_key]
                assert london["pill"]["minPoints"] == "30000" and london["pill"]["source"] == "api", f"[{ctx}] {london['pill']}"
                assert london["pill"]["value"] == ("החל מ-30,000" if locale == "he" else "from 30,000"), f"[{ctx}] {london['pill']}"
                for wrong in ("62,500", "31,250", "32,500"):
                    assert wrong not in london["allText"], f"[{ctx}] {wrong} must not appear on the London card"
                unit = _CARD_SEAT_UNIT[locale]
                assert [ep["chip"]["text"] for ep in london["endpoints"]] == [f"2+ {unit}", f"2+ {unit}"], london["endpoints"]

                # F2 (R1) paired_ids suppression: paired open-jaw London legs must NOT be duplicated as standalone one-way cards.
                sibling_keys = {("LHR", "LHR", "outbound"), ("LTN", "LTN", "inbound")}
                seen_siblings = {
                    (key[0], key[1], key[4]) for key in cards if (key[0], key[1], key[4]) in sibling_keys
                }
                assert seen_siblings == set(), f"[{ctx}] paired open-jaw London legs duplicated as one-way cards: {seen_siblings}"

                vienna_itin = itineraries[vienna_key]
                assert (vienna_itin["outbound_bonus_seats"], vienna_itin["outbound_bonus_seats_is_two_plus"]) == (1, False), vienna_itin
                assert vienna_itin["inbound_bonus_seats_is_two_plus"] is True, vienna_itin
                vienna = cards[vienna_key]
                out_chip, in_chip = vienna["endpoints"][0]["chip"], vienna["endpoints"][1]["chip"]
                assert out_chip["text"] == f"1 {unit}" and out_chip["seats"] == "1" and out_chip["twoPlus"] == "false", f"[{ctx}] {out_chip}"
                assert in_chip["text"] == f"2+ {unit}" and in_chip["twoPlus"] == "true", f"[{ctx}] {in_chip}"
                assert vienna["pill"]["minPoints"] == str(vienna_itin["min_points_one_way"]) == "15000", f"[{ctx}] {vienna['pill']}"

                assert session.js_errors() == [], f"[{ctx}] JS errors: {session.js_errors()}"
                assert session.external_requests == [], f"[{ctx}] external requests: {session.external_requests}"
    finally:
        deleted = _delete_bonus_rows_on_dates(env, (_ASYM_DEP, _ASYM_RET))
        set_bonus_inventory_timestamps(env.db_path, age_hours=1.5, expires_in_hours=168.0)
    assert deleted == 4, f"expected to remove exactly the 4 rows this test synced, removed {deleted}"
    leftover = env.search_explicit(guest, ["ANYWHERE"], _ASYM_DEP, _ASYM_RET, include_open_jaw=True)
    assert leftover.status_code == 200 and (leftover.json().get("proposals") or []) == [], (
        "the temporary inventory must be gone after the test"
    )


def test_tier2_card_redesign_favorites_view_desktop_touch_and_mobile_he_en(
    ux_env: dict[str, Any], browser: UxCDPSession, hover_browser: UxCDPSession
) -> None:
    """Acceptance checklist in the Favorites view: one saved trip per coverage state (both / outbound only / return
    only), on a mouse desktop, a wide touch screen and a 390px phone, Hebrew and English: no lane row, no bonus
    label, seat chips beside the dates, the strip (wide) or the drawer layout (phone), the one-way points figure
    equal to the favorites API's `min_points_one_way`, never the halving guard."""
    base_url = ux_env["base_url"]
    family = ux_env["user_family"]
    _boot_page(
        browser, base_url, path=_CARD_ACCEPTANCE_PATH, width=1440, height=900, mobile=False,
        client=family, expected_email="family.ux@gmail.com",
    )
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ANYWHERE"], expect_cards=True)
    for names in (["רומא", "Rome", "FCO"], ["אתונה", "Athens", "ATH"], ["לרנקה", "Larnaca", "LCA"]):
        idx = _find_card_index_by_dest_name(browser, names)
        save_js = f"document.querySelectorAll('#proposals-container .proposal-card')[{idx}].querySelector('.btn-save-favorite')"
        browser.eval(f"{save_js}.scrollIntoView({{block: 'center'}}); true")
        browser.real_click_element_js(save_js, what=f"save button of {names[-1]}", after_ms=350)
        browser.wait_until(
            f"{save_js}.getAttribute('aria-pressed') === 'true'", f"{names[-1]} card saved to favorites", timeout_ms=8000
        )
    saved = _favorites_live_proposals(family)
    assert sorted(str(p["itinerary"].get("bonus_direction_coverage")) for p in saved) == [
        "BOTH_DIRECTIONS",
        "INBOUND_ONLY",
        "OUTBOUND_ONLY",
    ], f"three saved trips, one per coverage state: {[p['itinerary'].get('bonus_direction_coverage') for p in saved]}"
    saved_itineraries = _index_api_itineraries(saved)
    rome_key = ("FCO", "FCO", CLEAN_DEP, CLEAN_RET, "both")
    assert (
        saved_itineraries[rome_key]["min_points_per_bonus_ticket"],
        saved_itineraries[rome_key]["min_points_basis"],
        saved_itineraries[rome_key]["min_points_one_way"],
    ) == (30000, "ROUND_TRIP", 15000), saved_itineraries[rome_key]

    for label, session, layout, width, height, mobile in (
        ("desktop-1440-mouse", hover_browser, "desk", 1440, 900, False),
        ("touch-1440", browser, "wide", 1440, 900, False),
        ("mobile-390", browser, "narrow", 390, 844, True),
    ):
        for locale in ("he", "en"):
            ctx = f"favorites-{label}-{locale}"
            _boot_page(
                session,
                base_url,
                path="/?view=favorites&as_of=2026-11-24",
                width=width,
                height=height,
                mobile=mobile,
                dpr=2 if mobile else 1,
                client=family,
                expected_email="family.ux@gmail.com",
            )
            cards_ready_js = (
                "window.__fvpTest.vis('#m6-dedicated-view') && "
                "document.querySelectorAll('#m6-dedicated-view .proposal-card').length === 3"
            )
            session.wait_until(cards_ready_js, f"[{ctx}] three favorite cards rendered", timeout_ms=10000)
            assert session.eval(f"matchMedia({json.dumps(_DESK_COMPACT_MQ)}).matches") is (layout == "desk"), ctx
            if locale == "en":
                _switch_locale_via_ui(session, "en", is_mobile=mobile)
                session.wait_until(cards_ready_js, f"[{ctx}] favorite cards re-rendered in English", timeout_ms=10000)
            cards = _assert_all_cards_redesigned(
                session,
                saved,
                layout=layout,
                locale=locale,
                has_kids=True,
                ctx=ctx,
                root="#m6-dedicated-view",
                allowed_hebrew=_FAMILY_CHILD_NAMES,
            )
            assert {key[4] for key in cards} == {"both", "outbound", "inbound"} and len(cards) == 3, f"[{ctx}] {sorted(cards)}"
            rome = cards[rome_key]
            assert rome["pill"]["minPoints"] == "15000" and rome["pill"]["source"] == "api", f"[{ctx}] {rome['pill']}"
            assert rome["pill"]["value"] == ("החל מ-15,000" if locale == "he" else "from 15,000"), f"[{ctx}] {rome['pill']}"
            assert "30,000" not in rome["frontText"], f"[{ctx}] the combined 30,000 must not appear on the saved Rome card"
            for key, card in cards.items():
                if key[4] != "both":
                    assert card["pill"]["source"] == "basis" and card["pill"]["minPoints"] == str(
                        saved_itineraries[key]["min_points_per_bonus_ticket"]
                    ), f"[{ctx}] one-direction favorite {key}: {card['pill']}"
            assert session.js_errors() == [], f"[{ctx}] JS errors: {session.js_errors()}"
            assert session.external_requests == [], f"[{ctx}] external requests: {session.external_requests}"


# ===========================================================================
# TIER 3 — Pairwise & Cross-Feature Interactions (`7` tests)
# ===========================================================================
def test_tier3_pairwise_viewport_x_locale_core_layout_and_copy(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Pairwise `{Desktop 1440×900, Mobile 390×844} × {he RTL, en LTR}` + state preservation across live locale toggle."""
    base_url = ux_env["base_url"]

    for vw, vh, is_mob, dpr in ((1440, 900, False, 1), (390, 844, True, 2)):
        vp_tag = "mobile" if is_mob else "desktop"
        _boot_page(browser, base_url, width=vw, height=vh, mobile=is_mob, dpr=dpr)

        # Cell (vp, he RTL): run real search so cards render
        _run_specific_dates_search(
            browser,
            dep_date=CLEAN_DEP,
            ret_date=CLEAN_RET,
            dest_codes=["ROM"],
            expect_cards=True,
            is_mobile=is_mob,
        )
        he_cards_before = int(browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length"))
        assert he_cards_before >= 1
        he_dep_before = browser.eval("document.getElementById('input-dep-date')?.value")
        he_info_txt = browser.text("#inventory-freshness-banner")
        assert "איך זה עובד" in he_info_txt, f"[{vp_tag}-he] Missing Hebrew unified info text: {he_info_txt!r}"
        he_badge_txt = _visible_text_without_tooltips(browser, "#proposals-container .proposal-card .stub-ctos-badge")
        assert any(w in he_badge_txt for w in ("מעולה", "טוב מאוד", "טוב", "בסיסי")), (
            f"[{vp_tag}-he] Missing Hebrew tier word in rating badge: {he_badge_txt!r}"
        )
        cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context=f"tier3-vp-{vp_tag}-he")

        # Live locale switch via `☰ תפריט ▾` (desktop) or `☰ עוד` (mobile) -> MUST preserve active search & rendered cards!
        _switch_locale_via_ui(browser, "en", is_mobile=is_mob)
        en_cards_after = int(browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length"))
        en_dep_after = browser.eval("document.getElementById('input-dep-date')?.value")
        assert en_cards_after == he_cards_before, (
            f"[{vp_tag}] Switching locale lost rendered search results: {he_cards_before} -> {en_cards_after}"
        )
        assert en_dep_after == he_dep_before, f"[{vp_tag}] Switching locale reset search dates: {he_dep_before} -> {en_dep_after}"

        en_info_txt = browser.text("#inventory-freshness-banner")
        assert "How it works" in en_info_txt, f"[{vp_tag}-en] Info banner did not translate: {en_info_txt!r}"
        en_badge_txt = _visible_text_without_tooltips(browser, "#proposals-container .proposal-card .stub-ctos-badge")
        assert any(w in en_badge_txt for w in ("Excellent", "Very Good", "Good", "Basic")), (
            f"[{vp_tag}-en] Rating tier word did not translate: {en_badge_txt!r}"
        )
        en_book_txt = browser.text("#proposals-container .proposal-card a.btn-elal-book")
        assert "Continue to Booking" in en_book_txt or "Booking" in en_book_txt, (
            f"[{vp_tag}-en] Book CTA did not translate: {en_book_txt!r}"
        )
        if is_mob:
            # Verify mobile 4-tab dock labels translated & hero visibility matches tab
            dock_txt = browser.text("#mobile-thumb-dock")
            for word in ("Search", "Results", "Saved", "More"):
                assert word in dock_txt, f"[mobile-en] Dock missing {word!r}: {dock_txt!r}"
            assert browser.vis("#vacation-hero") is False, "[mobile-en] Hero must remain hidden on results tab"
        else:
            assert "Menu" in browser.text("#btn-desktop-menu")
            hero_r = browser.rect("#vacation-hero")
            assert hero_r is not None and 50 <= hero_r["h"] <= 72

        cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context=f"tier3-vp-{vp_tag}-en")

    assert_browser_clean(browser, "test_tier3_pairwise_viewport_x_locale_core_layout_and_copy")


def test_tier3_pairwise_family_mode_vs_workplace_mode_cards_and_tooltips(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Pairwise `{children=0 (Workplace), children=2 (Family MoE)} × {Card Front, Hover Tooltips, Details Drawer}`."""
    base_url = ux_env["base_url"]
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_zero_pts_no_kids"],
        expected_email="couple.ux@gmail.com",
    )

    # 1. Workplace mode (0 children) -> NO school-break chip or per-child school breakdown in drawer
    _run_specific_dates_search(browser, dep_date=PESACH_DEP, ret_date=PESACH_RET, dest_codes=["ROM"], expect_cards=True)
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    workplace_card_txt = browser.text("#proposals-container .proposal-card")
    for forbidden_school in ("חופשת בית ספר", "התאמה לבי״ס", 'התאמה לבי"ס', "בי״ס", 'בי"ס'):
        assert forbidden_school not in workplace_card_txt, (
            f"Workplace mode (0 kids) should not display school-break token {forbidden_school!r}: {workplace_card_txt!r}"
        )

    # 2. Switch to Family mode (+2 children via real 44px+ steppers) and re-search Pesach FCO,
    #    restoring `couple.ux@gmail.com` back to 0 children in `finally` to prevent cross-test DB pollution.
    try:
        _set_travelers_via_profile_sheet(browser, adults=2, children=2)
        _run_specific_dates_search(browser, dep_date=PESACH_DEP, ret_date=PESACH_RET, dest_codes=["ROM"], expect_cards=True)

        # School-break metric appears on card & desktop hover tooltip reveals school info
        has_school_target = browser.eval(
            """
            (() => {
              const card = document.querySelector('#proposals-container .proposal-card');
              const direct = card.querySelector('[data-kpi="school-fit"]');
              const el = direct || Array.from(
                card.querySelectorAll('[data-kpi], [data-tooltip-kind], .kpi-cell, .kpi-pill, .metric-pill, .kpi-chip, [aria-describedby], [tabindex]')
              ).find((n) => {
                const txt = n.textContent || '';
                const kind = ((n.getAttribute('data-tooltip-kind') || '') + ' ' + (n.getAttribute('data-kpi') || '')).toLowerCase();
                return txt.includes('בי״ס') || txt.includes('בי"ס') || txt.includes('בית ספר') || kind.includes('school');
              });
              if (el) { el.setAttribute('data-ux-school-tip', '1'); return true; }
              return false;
            })()
            """
        )
        assert has_school_target is True, "Family mode (2 kids) must display school-break metric on card"
        browser.hover("[data-ux-school-tip='1']", after_ms=260)
        tip_vis = browser.eval(
            """
            Array.from(document.querySelectorAll('.kpi-tooltip, .bf-hover-tip, [role="tooltip"]')).some((t) => {
              const st = getComputedStyle(t);
              return !t.hidden && st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) > 0.1 && t.textContent.trim().length > 3;
            })
            """
        )
        assert tip_vis is True, "School-break Hover Tooltip did not appear in Family mode"
        browser.unhover(after_ms=150)

        # Open details drawer -> per-child school breakdown present
        browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
        drawer_txt = browser.text("#proposals-container .proposal-card .bf-details-drawer")
        assert "בי״ס" in drawer_txt or 'בי"ס' in drawer_txt or "בית ספר" in drawer_txt, (
            f"Family mode details drawer missing school-break breakdown: {drawer_txt!r}"
        )

        cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier3-family-vs-workplace")
        assert_browser_clean(browser, "test_tier3_pairwise_family_mode_vs_workplace_mode_cards_and_tooltips")
    finally:
        restore_resp = ux_env["user_zero_pts_no_kids"].put(
            "/api/v1/profile",
            json={"adults_count": 2, "matmid_points_balance": 0, "has_flycard": False, "children": []},
        )
        assert restore_resp.status_code == 200, (
            f"Failed to restore couple.ux@gmail.com profile after family-mode test: "
            f"{restore_resp.status_code} {restore_resp.text}"
        )


def test_tier3_pairwise_bonus_coverage_states_desktop_and_mobile(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Pairwise `{2-way FCO, Outbound-only ATH, Inbound-only LCA} × {Desktop 1440×900, Mobile 390×844}`: seat-chip
    matrix (chip / chip, chip / none, none / chip), chip colour, the plain-flight line in a no-bonus direction, and
    no lane row or bonus label in any state."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    payload = _run_specific_dates_search(
        browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ANYWHERE"], expect_cards=True
    )
    itineraries = _index_api_itineraries(payload["proposals"])

    fco_idx = _find_card_index_by_dest_name(browser, ["רומא", "Rome", "FCO"])
    ath_idx = _find_card_index_by_dest_name(browser, ["אתונה", "Athens", "ATH"])
    lca_idx = _find_card_index_by_dest_name(browser, ["לרנקה", "Larnaca", "LCA"])
    assert len({fco_idx, ath_idx, lca_idx}) == 3, (
        f"FCO, ATH, and LCA must resolve to 3 distinct cards: fco_idx={fco_idx}, ath_idx={ath_idx}, lca_idx={lca_idx}"
    )

    def _audit_three_cards(vp_label: str) -> None:
        layout = "wide" if vp_label == "desktop" else "narrow"
        cards = _card_redesign_audit(browser)
        fco, ath, lca = cards[fco_idx], cards[ath_idx], cards[lca_idx]
        assert (fco["destIata"], fco["bonusDirections"]) == ("FCO", "both"), f"[{vp_label}] {fco}"
        assert (ath["destIata"], ath["bonusDirections"]) == ("ATH", "outbound"), f"[{vp_label}] {ath}"
        assert (lca["destIata"], lca["bonusDirections"]) == ("LCA", "inbound"), f"[{vp_label}] {lca}"
        for one in (fco, ath, lca):
            # Chip text / attributes / colour / position beside the date, no chip without bonus, 0 lanes, 0 badges.
            _assert_redesigned_card(
                one,
                itineraries[_audited_card_key(one)],
                layout=layout,
                locale="he",
                has_kids=False,
                ctx=f"tier3-coverage-{vp_label}",
            )

        def _chip_texts(card: dict[str, Any]) -> list[Optional[str]]:
            return [ep["chip"]["text"] if ep["chip"] else None for ep in card["endpoints"]]

        def _plain_texts(card: dict[str, Any]) -> list[Optional[str]]:
            return [ep["flight"]["text"] if ep["flight"] else None for ep in card["endpoints"]]

        # FCO: 2-way -> a green chip at each date
        assert _chip_texts(fco) == ["2+ בונוס", "2+ בונוס"], f"[{vp_label}] FCO chips: {fco['endpoints']}"
        # ATH: Outbound-only -> chip at the outbound date, none at the return date
        assert _chip_texts(ath) == ["2+ בונוס", None], f"[{vp_label}] ATH chips: {ath['endpoints']}"
        # LCA: Inbound-only -> none at the outbound date, chip at the return date
        assert _chip_texts(lca) == [None, "2+ בונוס"], f"[{vp_label}] LCA chips: {lca['endpoints']}"
        for name, card in (("FCO", fco), ("ATH", ath), ("LCA", lca)):
            for ep in card["endpoints"]:
                if ep["chip"] is not None:
                    assert _is_green_text(ep["chip"]["color"]) and _is_soft_green_bg(ep["chip"]["bg"]), (
                        f"[{vp_label}] {name} seat chip not green: {ep['chip']}"
                    )
            assert card["laneCount"] == 0 and card["badgeCount"] == 0, f"[{vp_label}] {name} still renders lanes / a badge"

        if vp_label == "desktop":
            # 900px and up: Variation B honest empty leg with alert trigger on missing leg; zero fabricated regular flight.
            assert _plain_texts(fco) == [None, None], f"[desktop] FCO plain lines: {fco['endpoints']}"
            assert _plain_texts(ath) == [None, None], f"[desktop] ATH plain lines: {ath['endpoints']}"
            assert _plain_texts(lca) == [None, None], f"[desktop] LCA plain lines: {lca['endpoints']}"
            assert ath["endpoints"][1]["emptyLeg"]["statusText"] == "אין בונוס בחזור" and ath["endpoints"][1]["emptyLeg"]["hasAlertTrigger"], (
                f"[desktop] ATH missing leg: {ath['endpoints'][1]}"
            )
            assert lca["endpoints"][0]["emptyLeg"]["statusText"] == "אין בונוס בהלוך" and lca["endpoints"][0]["emptyLeg"]["hasAlertTrigger"], (
                f"[desktop] LCA missing leg: {lca['endpoints'][0]}"
            )
            assert "טיסה רגילה" not in ath["frontText"] and "טיסה רגילה" not in lca["frontText"]
        else:
            for name, card in (("FCO", fco), ("ATH", ath), ("LCA", lca)):
                assert _plain_texts(card) == [None, None], f"[mobile] {name} must not show a flight line: {card['endpoints']}"
            fco_chips = [ep["chip"]["rect"] for ep in fco["endpoints"]]
            assert abs(fco_chips[0]["top"] - fco_chips[1]["top"]) <= 5, f"[mobile] FCO seat chips not on same row: {fco_chips}"

    _audit_three_cards("desktop")
    browser.switch_viewport(390, 844, mobile=True, dpr=2)
    browser.real_click("#btn-mobile-dock-results", after_ms=300)
    _audit_three_cards("mobile")
    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier3-coverage-mobile")
    assert_browser_clean(browser, "test_tier3_pairwise_bonus_coverage_states_desktop_and_mobile")


def test_tier3_pairwise_auth_role_x_tuesday_modal_and_header_controls(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Pairwise `{Guest, Regular User, Admin} × {Header Auth Controls, Tuesday Modal Admin Tools}`."""
    base_url = ux_env["base_url"]
    path = "/?as_of=2026-11-24"

    matrix = [
        ("guest", None, None, False, False),
        ("regular", ux_env["user_zero_pts_no_kids"], "couple.ux@gmail.com", True, False),
        ("admin", ux_env["admin"], "admin.ux@gmail.com", True, True),
    ]
    for role, client, email, expect_signed_in, expect_admin in matrix:
        _boot_page(browser, base_url, path=path, width=1440, height=900, mobile=False, client=client, expected_email=email)
        _wait_tuesday_strip_state(browser, "active")

        if expect_signed_in:
            assert browser.vis("#btn-header-account") is True, f"[{role}] Expected #btn-header-account"
            browser.real_click("#btn-header-account", after_ms=240)
            browser.wait_until("window.__fvpTest.vis('#header-auth-popover')", f"[{role}] popover open", timeout_ms=6000)
            browser.real_key("Escape", after_ms=180)
        else:
            assert browser.vis("#btn-header-auth") is True, f"[{role}] Expected #btn-header-auth"
            assert browser.vis("#btn-header-account") is False

        # Non-admin must NEVER see `#admin-bonus-sync-panel`
        has_admin_panel = bool(browser.eval("Boolean(document.getElementById('admin-bonus-sync-panel'))"))
        if expect_admin:
            assert has_admin_panel is True, "[admin] Missing #admin-bonus-sync-panel"
        else:
            assert has_admin_panel is False, f"[{role}] Admin sync panel leaked to non-admin!"

        # Tuesday modal admin gating
        browser.real_click("#btn-tuesday-deal", after_ms=260)
        browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", f"[{role}] Tuesday modal open", timeout_ms=8000)
        assert browser.vis(".tuesday-paste-details") is expect_admin, (
            f"[{role}] .tuesday-paste-details visibility expected {expect_admin}"
        )
        assert browser.vis("#btn-tuesday-refresh") is expect_admin, (
            f"[{role}] #btn-tuesday-refresh visibility expected {expect_admin}"
        )
        browser.real_key("Escape", after_ms=180)
        cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context=f"tier3-auth-{role}")

    assert_browser_clean(browser, "test_tier3_pairwise_auth_role_x_tuesday_modal_and_header_controls")


def test_tier3_pairwise_card_interactions_in_search_vs_favorites_view(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Pairwise `{Search Stream, Favorites View /?view=favorites} × {Desktop, Mobile}` proving `document.body` event delegation."""
    base_url = ux_env["base_url"]
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )

    # 1. Search FCO and save as favorite
    _run_specific_dates_search(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True)
    save_btn_sel = "#proposals-container .proposal-card .btn-save-favorite"
    is_saved_js = (
        f"(() => {{ const el = document.querySelector({json.dumps(save_btn_sel)}); "
        f"return Boolean(el && (el.classList.contains('is-saved') || el.getAttribute('aria-pressed') === 'true')); }})()"
    )
    if not browser.eval(is_saved_js):
        browser.real_click(save_btn_sel, after_ms=350)
    browser.wait_until(
        is_saved_js,
        "card saved to favorites",
        timeout_ms=8000,
    )
    assert "שמור" in browser.text(save_btn_sel), f"Expected saved label 'שמור', got {browser.text(save_btn_sel)!r}"

    def _verify_card_interactions_in_favorites(vw: int, vh: int, is_mob: bool) -> None:
        ctx = f"tier3-fav-{'mobile' if is_mob else 'desktop'}"
        browser.wait_until(
            "window.__fvpTest.vis('#m6-dedicated-view') && document.querySelectorAll('#m6-dedicated-view .proposal-card').length >= 1",
            f"[{ctx}] favorite card rendered in #m6-dedicated-view",
            timeout_ms=10000,
        )
        # (a0) Touch target >=44px for all primary & secondary card buttons in Favorites (under m6_features.css)
        fav_btns = browser.eval(
            """
            (() => {
              const card = document.querySelector('#m6-dedicated-view .proposal-card');
              const check = (sel) => {
                const el = card ? card.querySelector(sel) : null;
                if (!el) return null;
                const r = el.getBoundingClientRect();
                return {h: r.height, w: r.width, text: el.textContent.replace(/\\s+/g, ' ').trim()};
              };
              return {
                book: check('a.btn-elal-book'),
                save: check('.btn-save-favorite'),
                more: check('.btn-card-more'),
              };
            })()
            """
        )
        for bname, binfo in fav_btns.items():
            assert binfo is not None and binfo["h"] >= 44, f"[{ctx}] Favorites button {bname!r} below 44px: {binfo}"

        # (a) `פרטים נוספים ▾` opens `.bf-details-drawer` via document.body delegation
        browser.real_click("#m6-dedicated-view .proposal-card .bf-details-toggle", after_ms=260)
        assert browser.vis("#m6-dedicated-view .proposal-card .bf-details-drawer") is True, (
            f"[{ctx}] .bf-details-drawer did not open inside Favorites view (check document.body event delegation!)"
        )

        # (b) `⋯ עוד` opens `.card-more-menu` with exact 2 items (Share + Guide, no duplicate Details, each >=44px)
        browser.real_click("#m6-dedicated-view .proposal-card .btn-card-more", after_ms=240)
        more_items = browser.eval(
            """
            Array.from(document.querySelectorAll('#m6-dedicated-view .proposal-card .card-more-menu button, #m6-dedicated-view .proposal-card .card-more-menu a')).filter((el) => {
              const st = getComputedStyle(el);
              return !el.hidden && st.display !== 'none' && st.visibility !== 'hidden' && el.getBoundingClientRect().height > 0;
            }).map((el) => ({text: el.textContent.replace(/\\s+/g, ' ').trim(), h: el.getBoundingClientRect().height}))
            """
        )
        assert len(more_items) == 2, f"[{ctx}] Expected 2 items in Favorites .card-more-menu, got {more_items}"
        for mi in more_items:
            assert mi["h"] >= 44, f"[{ctx}] Favorites overflow menu item below 44px: {mi}"
        more_combined = " ".join(mi["text"] for mi in more_items)
        assert "שתף" in more_combined and "מדריך" in more_combined, f"[{ctx}] Missing Share/Guide in Favorites menu: {more_items}"
        assert "פרטים נוספים" not in more_combined, f"[{ctx}] Duplicate Details leaked into Favorites overflow menu: {more_items}"
        browser.real_key("Escape", after_ms=180)

        # (c) `✈️ המשך להזמנה ↗` opens `#booking-handoff-modal` cleanly
        browser.real_click("#m6-dedicated-view .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=280)
        browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", f"[{ctx}] booking modal open", timeout_ms=8000)
        assert_booking_modal_geometry(browser, vw=vw, vh=vh, is_mobile=is_mob, context=ctx)
        browser.real_key("Escape", after_ms=200)
        cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context=ctx)

    # 2. Desktop Favorites via `#header-auth-popover` -> `#btn-open-favorites`
    browser.real_click("#btn-header-account", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#btn-open-favorites')", "#btn-open-favorites visible", timeout_ms=6000)
    browser.real_click("#btn-open-favorites", after_ms=350)
    _verify_card_interactions_in_favorites(1440, 900, False)

    # 3. Mobile Favorites via 4-tab dock `#btn-mobile-dock-saved`
    browser.switch_viewport(390, 844, mobile=True, dpr=2)
    browser.navigate(f"{base_url}/")
    wait_spa_boot(browser, expected_email="family.ux@gmail.com")
    browser.real_click("#btn-mobile-dock-saved", after_ms=350)
    _verify_card_interactions_in_favorites(390, 844, True)

    assert_browser_clean(browser, "test_tier3_pairwise_card_interactions_in_search_vs_favorites_view")


def test_tier3_pairwise_intermediate_viewports_768_1100_1179_he_and_en(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Pairwise `{768×1024, 1100×800, 1179×800} × {he RTL, en LTR}`: 0 overflow, hero/CTA/card geometry, details drawer, booking modal, & dock vs desktop-menu switch at 1024px."""
    base_url = ux_env["base_url"]
    for vw, vh, is_mob in ((768, 1024, True), (1100, 800, False), (1179, 800, False)):
        for loc, exp_dir in (("he", "rtl"), ("en", "ltr")):
            ctx = f"tier3-vp-{vw}x{vh}-{loc}"
            _boot_page(browser, base_url, width=vw, height=vh, mobile=is_mob, dpr=1)
            if loc == "en":
                _switch_locale_via_ui(browser, "en", is_mobile=is_mob)

            if is_mob:
                assert browser.vis("#mobile-thumb-dock") is True, f"[{ctx}] Expected 4-tab mobile dock at {vw}px"
                assert browser.vis("#btn-desktop-menu") is False, f"[{ctx}] Desktop menu must be hidden at {vw}px"
            else:
                assert browser.vis("#btn-desktop-menu") is True, f"[{ctx}] Expected #btn-desktop-menu at {vw}px"
                assert browser.vis("#mobile-thumb-dock") is False, f"[{ctx}] Mobile dock must be hidden at {vw}px"

            hero_r = browser.rect("#vacation-hero")
            cta_r = browser.rect("#btn-run-search")
            assert hero_r is not None and 44 <= hero_r["h"] <= 72, f"[{ctx}] Hero height invalid: {hero_r}"
            assert cta_r is not None and cta_r["h"] >= 44, f"[{ctx}] CTA invalid: {cta_r}"

            _run_specific_dates_search(
                browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ANYWHERE"], expect_cards=True, is_mobile=is_mob
            )
            card_geom = browser.eval(
                """
                (() => {
                  const card = document.querySelector('#proposals-container .proposal-card');
                  const book = card ? card.querySelector('a.btn-elal-book') : null;
                  if (!card || !book) return null;
                  const cr = card.getBoundingClientRect();
                  const br = book.getBoundingClientRect();
                  return {
                    cardLeft: cr.left, cardRight: cr.right,
                    bookLeft: br.left, bookRight: br.right, bookH: br.height,
                    vw: window.innerWidth,
                  };
                })()
                """
            )
            assert card_geom is not None and card_geom["bookH"] >= 44, f"[{ctx}] Card/CTA geometry missing: {card_geom}"
            assert card_geom["cardLeft"] >= -2 and card_geom["cardRight"] <= card_geom["vw"] + 2, (
                f"[{ctx}] Card clipped horizontally: {card_geom}"
            )
            assert card_geom["bookLeft"] >= -2 and card_geom["bookRight"] <= card_geom["vw"] + 2, (
                f"[{ctx}] Book CTA clipped horizontally: {card_geom}"
            )

            browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=220)
            assert browser.vis("#proposals-container .proposal-card .bf-details-drawer") is True
            browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=260)
            browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", f"[{ctx}] booking modal open", timeout_ms=8000)
            assert_booking_modal_geometry(browser, vw=vw, vh=vh, is_mobile=(vw < 768), context=ctx)
            browser.real_key("Escape", after_ms=180)
            cdp_settle_and_assert_clean(browser, expected_dir=exp_dir, expected_lang=loc, context=ctx)

    assert_browser_clean(browser, "test_tier3_pairwise_intermediate_viewports_768_1100_1179_he_and_en")


def test_tier3_pairwise_mobile_english_flows_booking_details_guest_login_holiday(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Pairwise Mobile EN LTR (`390×844` + `360×640`): Guest direct login, Holiday Calendar direct search, More details, 2-item `⋯ More`, Booking modal, & `360×640` EN holiday-tab CTA above dock with ZERO Hebrew."""
    base_url = ux_env["base_url"]

    # 1. Mobile 390x844 EN LTR: direct guest login without popover
    _boot_page(browser, base_url, width=390, height=844, mobile=True, dpr=2)
    _switch_locale_via_ui(browser, "en", is_mobile=True)
    _assert_zero_hebrew_in_visible_text(browser, "body", context="tier3-mob-en-search")
    browser.real_click("#btn-header-auth", after_ms=0)
    browser.wait_until(
        "window.location.pathname.includes('/api/v1/auth/test-oauth-authorize')",
        "mobile EN guest direct OAuth redirect",
        timeout_ms=10000,
    )
    assert browser.external_requests == []

    # 2. Mobile 390x844 EN LTR: More Sheet -> Holiday Calendar -> Pesach direct search -> Results -> Details -> ⋯ More -> Booking modal
    _boot_page(browser, base_url, width=390, height=844, mobile=True, dpr=2)
    _switch_locale_via_ui(browser, "en", is_mobile=True)
    browser.real_click("#btn-mobile-dock-more", after_ms=250)
    browser.wait_until("window.__fvpTest.vis('#btn-mobile-more-calendar')", "mobile EN more sheet open", timeout_ms=6000)
    browser.real_click("#btn-mobile-more-calendar", after_ms=300)
    browser.wait_until(
        "window.__fvpTest.vis('#zone-calendar') && document.querySelectorAll('#zone-calendar .btn-holiday-direct-search').length >= 1",
        "mobile EN holiday calendar open",
        timeout_ms=10000,
    )
    _assert_zero_hebrew_in_visible_text(browser, "#zone-calendar", context="tier3-mob-en-calendar")

    _install_search_observer(browser)
    browser.real_click_element_js(
        """
        Array.from(document.querySelectorAll('#zone-calendar .btn-holiday-direct-search')).find((b) => {
          const r = b.getBoundingClientRect();
          if (r.width <= 0 || r.height <= 0 || getComputedStyle(b).display === 'none') return false;
          const code = (b.getAttribute('data-search-holiday-code') || '').toUpperCase();
          const start = b.getAttribute('data-search-start') || '';
          return code.includes('PESACH') && start.startsWith('2027-04');
        }) || Array.from(document.querySelectorAll('#zone-calendar .btn-holiday-direct-search[data-search-holiday-code*="PESACH"]')).find((b) => {
          const r = b.getBoundingClientRect();
          return r.width > 0 && r.height > 0 && getComputedStyle(b).display !== 'none';
        })
        """,
        what="mobile EN Pesach direct search",
        after_ms=350,
    )
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "mobile EN Pesach results rendered",
        timeout_ms=15000,
    )
    assert browser.eval("document.getElementById('dashboard-shell')?.getAttribute('data-mobile-tab')") == "results"

    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    assert browser.vis("#proposals-container .proposal-card .bf-details-drawer") is True
    browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=220)
    en_more = browser.text("#proposals-container .proposal-card .card-more-menu")
    assert "Share" in en_more and "Guide" in en_more, f"Unexpected mobile EN More menu: {en_more!r}"
    _assert_zero_hebrew_in_visible_text(browser, "body", context="tier3-mob-en-results-expanded")
    browser.real_key("Escape", after_ms=180)

    browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "mobile EN booking modal open", timeout_ms=8000)
    assert_booking_modal_geometry(browser, vw=390, vh=844, is_mobile=True, context="tier3-mob-en-booking-modal")
    _assert_zero_hebrew_in_visible_text(browser, "#booking-handoff-modal", context="tier3-mob-en-booking-modal")
    browser.real_key("Escape", after_ms=180)
    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="tier3-mob-en-390")

    # 3. Narrow 360x640 EN LTR in By Holiday tab (`#tab-mode-holiday`): CTA fully above dock, 0 overflow, 0 Hebrew
    _boot_page(browser, base_url, path="/?as_of=2026-11-25", width=360, height=640, mobile=True, dpr=2)
    _switch_locale_via_ui(browser, "en", is_mobile=True)
    browser.real_click("#tab-mode-holiday", after_ms=220)
    cta_r = browser.rect("#btn-run-search")
    dock_r = browser.rect("#mobile-thumb-dock")
    assert cta_r is not None and dock_r is not None
    assert cta_r["bottom"] <= dock_r["y"], f"[360x640-en-holiday] #btn-run-search overlaps dock: cta={cta_r}, dock={dock_r}"
    _assert_zero_hebrew_in_visible_text(browser, "body", context="tier3-mob-en-360x640-holiday")
    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="tier3-mob-en-360x640")

    assert_browser_clean(browser, "test_tier3_pairwise_mobile_english_flows_booking_details_guest_login_holiday")


# ===========================================================================
# TIER 4 — Real-World End-to-End User Journeys (`4` tests)
# ===========================================================================
def test_tier4_journey_non_tech_parent_desktop_planning_to_booking_handoff(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Journey 1 (Desktop 1440×900, he RTL, Guest parent): Thin hero -> add 2 kids via 44px+ steppers -> Pesach holiday + inline filters -> info strip -> hover tooltips -> details drawer -> share -> Google Flights handoff."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)

    # Thin hero + above-the-fold CTA
    hero_r = browser.rect("#vacation-hero")
    cta_r = browser.rect("#btn-run-search")
    assert hero_r is not None and 50 <= hero_r["h"] <= 72
    assert cta_r is not None and cta_r["bottom"] <= 900

    # Step 1: Add 2 children via 44px+ steppers
    _set_travelers_via_profile_sheet(browser, adults=2, children=2)

    # Step 2: Select Pesach in Holiday tab + open inline filters & choose workday/duration presets
    browser.real_click("#tab-mode-holiday", after_ms=220)
    picked_pesach = browser.eval(
        """
        (() => {
          const sel = document.getElementById('select-direct-holiday');
          if (!sel) return false;
          const opt = Array.from(sel.options).find((o) => o.value.toUpperCase().includes('PESACH'));
          if (!opt) return false;
          sel.value = opt.value;
          sel.dispatchEvent(new Event('change', {bubbles: true}));
          return true;
        })()
        """
    )
    assert picked_pesach is True, "Could not select Pesach holiday in #select-direct-holiday"

    browser.real_click("#btn-toggle-search-filters", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", "desktop filters inline open", timeout_ms=6000)
    assert browser.vis("#controls-workday-budget") is False, (
        "M1-1 Option A: #controls-workday-budget MUST be hidden for family with 2 children"
    )
    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#search-secondary-drawer button')).find(b => b.textContent.includes('שבוע'))",
        what="duration שבוע",
        after_ms=160,
    )

    # Run search
    _install_search_observer(browser)
    browser.real_click("#btn-run-search", after_ms=300)
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "Pesach family search cards rendered",
        timeout_ms=15000,
    )

    # Expand unified info strip
    browser.real_click_element_js(
        "document.querySelector('#inventory-freshness-banner summary, #inventory-freshness-banner button') || document.getElementById('inventory-freshness-banner')",
        what="expand unified info line",
        after_ms=240,
    )
    assert "2+" in browser.text("#inventory-freshness-banner")

    # Hover rating badge tooltip + expand `פרטים נוספים ▾`
    browser.hover("#proposals-container .proposal-card .stub-ctos-badge", after_ms=240)
    browser.unhover(after_ms=120)
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=250)
    drawer_txt = browser.text("#proposals-container .proposal-card .bf-details-drawer")
    assert re.search(r"LY\d+", drawer_txt), f"Details drawer missing LY flight number: {drawer_txt!r}"

    # Open `⋯ עוד` -> Share modal -> Escape -> `✈️ המשך להזמנה ↗` -> Google Flights handoff for 4 travelers
    browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=220)
    browser.real_click("#proposals-container .proposal-card .card-more-menu .btn-share-plan", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#share-plan-modal')", "share modal open", timeout_ms=6000)
    browser.real_key("Escape", after_ms=200)

    browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "booking modal open", timeout_ms=8000)
    assert_booking_modal_geometry(browser, vw=1440, vh=900, is_mobile=False, context="tier4-journey1-handoff")
    assert browser.vis("#btn-handoff-book-single") is True and browser.vis("#btn-handoff-book-full") is True
    browser.real_key("Escape", after_ms=180)

    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier4-journey1")
    assert_browser_clean(browser, "test_tier4_journey_non_tech_parent_desktop_planning_to_booking_handoff")


def test_tier4_journey_mobile_thumb_zone_family_end_to_end(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Journey 2 (Mobile 390×844, he RTL, Guest family): Thin hero -> 4-tab dock -> steppers -> Pesach + Bottom Sheet sticky Apply -> results (hero hidden, seat chips beside the dates) -> details -> Google Flights handoff."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=390, height=844, mobile=True, dpr=2)

    mob_hero = browser.rect("#vacation-hero")
    dock_r = browser.rect("#mobile-thumb-dock")
    cta_r = browser.rect("#btn-run-search")
    assert mob_hero is not None and 44 <= mob_hero["h"] <= 64
    assert dock_r is not None and cta_r is not None and cta_r["bottom"] <= dock_r["y"] + 2

    # Step 1: Add 2 children via mobile profile sheet
    _set_travelers_via_profile_sheet(browser, adults=2, children=2)

    # Step 2: Select Pesach holiday
    browser.real_click("#tab-mode-holiday", after_ms=220)
    picked_pesach = browser.eval(
        """
        (() => {
          const sel = document.getElementById('select-direct-holiday');
          const opt = sel && Array.from(sel.options).find((o) => o.value.toUpperCase().includes('PESACH'));
          if (!opt) return false;
          sel.value = opt.value;
          sel.dispatchEvent(new Event('change', {bubbles: true}));
          return true;
        })()
        """
    )
    assert picked_pesach is True, "Could not select Pesach holiday in #select-direct-holiday"

    # Step 3: Open Mobile Filter Bottom Sheet, verify M1-1 hides workday budget for family, choose duration preset, tap sticky `#btn-apply-search-filters`
    browser.real_click("#btn-toggle-search-filters", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", "mobile bottom sheet open", timeout_ms=6000)
    assert browser.vis("#controls-workday-budget") is False, (
        "M1-1 Option A: #controls-workday-budget MUST be hidden on mobile for family with 2 children"
    )
    browser.real_click_element_js(
        "Array.from(document.querySelectorAll('#search-secondary-drawer button')).find(b => b.textContent.includes('שבוע'))",
        what="mobile duration שבוע",
        after_ms=150,
    )
    _install_search_observer(browser)
    browser.real_click("#btn-apply-search-filters", after_ms=350)
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "mobile family search results rendered",
        timeout_ms=15000,
    )

    # Transitions to results tab with `#vacation-hero` hidden
    assert browser.eval("document.getElementById('dashboard-shell')?.getAttribute('data-mobile-tab')") == "results"
    assert browser.vis("#vacation-hero") is False

    # Verify seat chips beside the dates (both chips of the first, both-direction card on one row, no lane row,
    # no bonus label, one-way points figure equal to the API field) & 1-10 rating without `/100`
    journey_payload = browser.eval("window.__uxLastSearchPayload")
    assert isinstance(journey_payload, dict) and journey_payload.get("proposals"), journey_payload
    _assert_all_cards_redesigned(
        browser, journey_payload["proposals"], layout="narrow", locale="he", has_kids=True, ctx="tier4-journey2-cards"
    )
    first_card = _card_redesign_audit(browser)[0]
    assert first_card["bonusDirections"] == "both" and first_card["chipTotal"] == 2, first_card["endpoints"]
    chip_rects = [ep["chip"]["rect"] for ep in first_card["endpoints"]]
    assert abs(chip_rects[0]["top"] - chip_rects[1]["top"]) <= 5, f"mobile seat chips must share the route row: {chip_rects}"
    assert chip_rects[0]["right"] <= chip_rects[1]["left"] + 2 or chip_rects[1]["right"] <= chip_rects[0]["left"] + 2, (
        f"mobile seat chips overlap: {chip_rects}"
    )
    assert "/100" not in _visible_text_without_tooltips(browser, "#proposals-container .proposal-card .stub-ctos-badge")

    # Expand info strip + details drawer + open mobile booking handoff bottom sheet
    browser.real_click_element_js(
        "document.querySelector('#inventory-freshness-banner summary, #inventory-freshness-banner button') || document.getElementById('inventory-freshness-banner')",
        what="mobile info strip toggle",
        after_ms=220,
    )
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    assert browser.vis("#proposals-container .proposal-card .bf-details-drawer") is True

    browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "mobile booking modal open", timeout_ms=8000)
    assert_booking_modal_geometry(browser, vw=390, vh=844, is_mobile=True, context="tier4-journey2-mobile-handoff")
    browser.real_key("Escape", after_ms=200)

    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier4-journey2")
    assert_browser_clean(browser, "test_tier4_journey_mobile_thumb_zone_family_end_to_end")


def test_tier4_journey_admin_tuesday_refresh_paste_then_guest_auto_search(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Journey 3 (Desktop 1440×900, Tuesday `as_of=2026-11-24`): Admin verifies Tuesday refresh/paste & bonus alerts nav -> Guest sees zero admin tools, clicks `PAR` chip -> auto-search + booking modal."""
    base_url = ux_env["base_url"]
    path = "/?as_of=2026-11-24"

    # Phase 1: Admin
    _boot_page(
        browser,
        base_url,
        path=path,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["admin"],
        expected_email="admin.ux@gmail.com",
    )
    _wait_tuesday_strip_state(browser, "active")
    browser.real_click("#btn-tuesday-deal", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "admin Tuesday modal open", timeout_ms=8000)
    assert browser.vis("#btn-tuesday-refresh") is True and browser.vis(".tuesday-paste-details") is True
    browser.real_key("Escape", after_ms=200)

    # Admin navigates via `☰ תפריט ▾` -> `התראות על מושבי בונוס` (zero "צייד בונוסים") -> returns home via `#header-brand`
    browser.real_click("#btn-desktop-menu", after_ms=240)
    assert "צייד בונוסים" not in browser.text("#desktop-menu-dropdown")
    browser.real_click("#btn-menu-alerts", after_ms=350)
    browser.wait_until(
        "window.location.search.includes('view=hunter') || window.__fvpTest.vis('#m6-dedicated-view')",
        "bonus seat alerts workspace loaded",
        timeout_ms=10000,
    )
    browser.real_click("#header-brand", after_ms=300)
    wait_spa_boot(browser, expected_email="admin.ux@gmail.com")

    # Phase 2: Guest on Tuesday
    _boot_page(browser, base_url, path=path, width=1440, height=900, mobile=False)
    _wait_tuesday_strip_state(browser, "active")
    browser.real_click("#btn-tuesday-deal", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "guest Tuesday modal open", timeout_ms=8000)
    assert browser.vis("#btn-tuesday-refresh") is False and browser.vis(".tuesday-paste-details") is False
    modal_txt = browser.text("#tuesday-deal-modal")
    assert modal_txt.count("מחלקת תיירים") <= 1
    assert "↵" not in modal_txt

    # Click Paris (`PAR` -> seeded `CDG`) -> immediate auto-search + confirmation + booking modal
    _install_search_observer(browser)
    browser.real_click(
        ".tuesday-period-card[data-period-start='2027-01-01'] .tuesday-dest-chip[data-tuesday-iata='PAR']",
        after_ms=350,
    )
    browser.wait_until("!window.__fvpTest.vis('#tuesday-deal-modal')", "modal closed on PAR click", timeout_ms=6000)
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "PAR auto-search returned Paris card",
        timeout_ms=15000,
    )
    browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "Paris booking modal open", timeout_ms=8000)
    assert_booking_modal_geometry(browser, vw=1440, vh=900, is_mobile=False, context="tier4-journey3-par-handoff")
    browser.real_key("Escape", after_ms=180)

    cdp_settle_and_assert_clean(browser, expected_dir="rtl", expected_lang="he", context="tier4-journey3")
    assert_browser_clean(browser, "test_tier4_journey_admin_tuesday_refresh_paste_then_guest_auto_search")


def test_tier4_journey_full_english_ltr_family_trip_and_favorites(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Journey 4 (Desktop 1440×900 -> Mobile 390×844, English LTR, signed-in family): Switch to EN -> Holiday Calendar direct search -> English Boarding Pass & More details -> Save favorite -> Mobile Saved view interactions with ZERO Hebrew leaks."""
    base_url = ux_env["base_url"]
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )

    # 1. Switch to English LTR via desktop menu
    _switch_locale_via_ui(browser, "en", is_mobile=False)
    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="tier4-journey4-en-boot")

    # 2. Open Calendar & Holidays -> click `Search flights for this holiday` on Pesach
    browser.real_click("#btn-desktop-menu", after_ms=240)
    browser.real_click("#btn-toggle-calendar", after_ms=300)
    browser.wait_until(
        "window.__fvpTest.vis('#zone-calendar') && document.querySelectorAll('#zone-calendar .btn-holiday-direct-search').length >= 1",
        "English holiday calendar open",
        timeout_ms=10000,
    )
    _assert_zero_hebrew_in_visible_text(browser, "#zone-calendar", context="tier4-journey4-en-calendar")

    _install_search_observer(browser)
    browser.real_click_element_js(
        """
        Array.from(document.querySelectorAll('#zone-calendar .btn-holiday-direct-search')).find((b) => {
          const code = (b.getAttribute('data-search-holiday-code') || '').toUpperCase();
          const start = b.getAttribute('data-search-start') || '';
          return code.includes('PESACH') && start.startsWith('2027-04');
        }) || document.querySelector('#zone-calendar .btn-holiday-direct-search[data-search-holiday-code*="PESACH"]')
        """,
        what="English Pesach direct search CTA",
        after_ms=350,
    )
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "English Pesach results loaded",
        timeout_ms=15000,
    )

    # 3. Verify English Boarding Pass, 1-10 rating, More details, zero Hebrew leaks, & Save Favorite
    badge_txt = _visible_text_without_tooltips(browser, "#proposals-container .proposal-card .stub-ctos-badge")
    assert "/100" not in badge_txt and any(w in badge_txt for w in ("Excellent", "Very Good", "Good", "Basic")), (
        f"Invalid English rating badge: {badge_txt!r}"
    )
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
    assert browser.vis("#proposals-container .proposal-card .bf-details-drawer") is True
    en_search_drawer = browser.text("#proposals-container .proposal-card .bf-details-drawer")
    assert "Child 1" in en_search_drawer and "Child 2" in en_search_drawer, (
        f"EN search drawer missing localized 'Child 1'/'Child 2': {en_search_drawer!r}"
    )
    assert "נועם" not in en_search_drawer and "מאיה" not in en_search_drawer
    _assert_zero_hebrew_in_visible_text(
        browser,
        "#proposals-container .proposal-card",
        context="tier4-journey4-en-card",
    )

    save_sel = "#proposals-container .proposal-card .btn-save-favorite"
    is_saved_en_js = (
        f"(() => {{ const el = document.querySelector({json.dumps(save_sel)}); "
        f"return Boolean(el && (el.classList.contains('is-saved') || el.getAttribute('aria-pressed') === 'true')); }})()"
    )
    if not browser.eval(is_saved_en_js):
        browser.real_click(save_sel, after_ms=350)
    browser.wait_until(
        is_saved_en_js,
        "English card saved",
        timeout_ms=8000,
    )
    assert "Saved" in browser.text(save_sel), f"Expected 'Saved' label, got {browser.text(save_sel)!r}"

    # 4. Switch to Mobile 390x844 -> open Saved tab -> verify More details, More menu (2 English items), & Booking handoff with ZERO Hebrew leaks
    browser.switch_viewport(390, 844, mobile=True, dpr=2)
    browser.real_click("#btn-mobile-dock-saved", after_ms=350)
    browser.wait_until(
        "window.__fvpTest.vis('#m6-dedicated-view') && document.querySelectorAll('#m6-dedicated-view .proposal-card').length >= 1",
        "mobile English Saved favorites loaded",
        timeout_ms=10000,
    )
    browser.real_click("#m6-dedicated-view .proposal-card .bf-details-toggle", after_ms=240)
    assert browser.vis("#m6-dedicated-view .proposal-card .bf-details-drawer") is True
    en_fav_drawer = browser.text("#m6-dedicated-view .proposal-card .bf-details-drawer")
    assert "Child 1" in en_fav_drawer and "Child 2" in en_fav_drawer, (
        f"EN Favorites drawer missing localized 'Child 1'/'Child 2': {en_fav_drawer!r}"
    )
    assert "נועם" not in en_fav_drawer and "מאיה" not in en_fav_drawer

    browser.real_click("#m6-dedicated-view .proposal-card .btn-card-more", after_ms=220)
    more_txt = browser.text("#m6-dedicated-view .proposal-card .card-more-menu")
    assert "Share" in more_txt and "Guide" in more_txt, f"Unexpected English overflow menu: {more_txt!r}"
    _assert_zero_hebrew_in_visible_text(
        browser,
        "#m6-dedicated-view",
        context="tier4-journey4-mobile-en-saved",
    )
    browser.real_key("Escape", after_ms=180)

    browser.real_click("#m6-dedicated-view .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "mobile English booking modal open", timeout_ms=8000)
    assert_booking_modal_geometry(browser, vw=390, vh=844, is_mobile=True, context="tier4-journey4-mobile-en-handoff")
    _assert_zero_hebrew_in_visible_text(browser, "#booking-handoff-modal", context="tier4-journey4-mobile-en-modal")
    browser.real_key("Escape", after_ms=180)

    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="tier4-journey4-final")
    assert_browser_clean(browser, "test_tier4_journey_full_english_ltr_family_trip_and_favorites")



# ===========================================================================
# TIER 5 — White-Box Adversarial Hardening (7 tests)
# ===========================================================================
def test_tier5_tuesday_prefill_notice_clears_on_subsequent_non_tuesday_search(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """T5-1: `#tuesday-prefilled-notice` clears on any subsequent non-Tuesday search and never resurrects on locale switch."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, path="/?as_of=2026-11-24", width=1440, height=900, mobile=False)
    _wait_tuesday_strip_state(browser, "active")

    # 1. Trigger Tuesday quick-search for Warsaw (`WAW`) -> notice must appear with Warsaw text
    browser.real_click("#btn-tuesday-deal", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal open", timeout_ms=8000)
    _install_search_observer(browser)
    browser.real_click(
        ".tuesday-dest-chip[data-tuesday-iata='WAW']",
        after_ms=350,
    )
    browser.wait_until(
        "window.__uxSearchCalls >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "Tuesday WAW auto-search completed",
        timeout_ms=15000,
    )
    notice_after_tue = browser.eval(
        """
        (() => {
          const el = document.getElementById('tuesday-prefilled-notice');
          if (!el) return null;
          return {
            hidden: Boolean(el.hidden || el.hasAttribute('hidden')),
            visible: window.__fvpTest.vis('#tuesday-prefilled-notice'),
            text: (el.textContent || '').trim(),
          };
        })()
        """
    )
    assert notice_after_tue is not None and notice_after_tue["visible"] is True, (
        f"Expected visible #tuesday-prefilled-notice after Tuesday click: {notice_after_tue}"
    )
    assert "ורשה" in notice_after_tue["text"], (
        f"Expected Warsaw ('ורשה') in Tuesday confirmation notice: {notice_after_tue}"
    )

    # 2. Switch to non-Tuesday Pesach holiday search (`ANYWHERE`) -> notice MUST clear immediately
    browser.real_click("#tab-mode-holiday", after_ms=220)
    picked_pesach = browser.eval(
        """
        (() => {
          const sel = document.getElementById('select-direct-holiday');
          const opt = sel && Array.from(sel.options).find((o) => o.value.toUpperCase().includes('PESACH'));
          if (!opt) return false;
          sel.value = opt.value;
          sel.dispatchEvent(new Event('change', {bubbles: true}));
          return true;
        })()
        """
    )
    assert picked_pesach is True, "Could not select PESACH in #select-direct-holiday"
    _select_destinations_via_picker(browser, ["ANYWHERE"])
    prev_calls = int(browser.eval("window.__uxSearchCalls || 0"))
    browser.real_click("#btn-run-search", after_ms=350)
    browser.wait_until(
        f"(window.__uxSearchCalls || 0) > {prev_calls} && "
        "document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "Subsequent Pesach search rendered",
        timeout_ms=15000,
    )

    notice_after_pesach = browser.eval(
        """
        (() => {
          const el = document.getElementById('tuesday-prefilled-notice');
          if (!el) return {exists: false, hidden: true, visible: false, text: ''};
          return {
            exists: true,
            hidden: Boolean(el.hidden || el.hasAttribute('hidden')),
            visible: window.__fvpTest.vis('#tuesday-prefilled-notice'),
            text: (el.textContent || '').trim(),
          };
        })()
        """
    )
    assert notice_after_pesach["hidden"] is True and notice_after_pesach["visible"] is False, (
        f"T5-1 FAIL: #tuesday-prefilled-notice leaked into subsequent Pesach search: {notice_after_pesach}"
    )
    assert notice_after_pesach["text"] == "", (
        f"T5-1 FAIL: #tuesday-prefilled-notice text was not cleared: {notice_after_pesach}"
    )

    # 3. Switch locale HE -> EN and verify the cleared Tuesday notice NEVER resurrects
    _switch_locale_via_ui(browser, "en", is_mobile=False)
    notice_after_en = browser.eval(
        """
        (() => {
          const el = document.getElementById('tuesday-prefilled-notice');
          if (!el) return {hidden: true, visible: false, text: ''};
          return {
            hidden: Boolean(el.hidden || el.hasAttribute('hidden')),
            visible: window.__fvpTest.vis('#tuesday-prefilled-notice'),
            text: (el.textContent || '').trim(),
          };
        })()
        """
    )
    assert notice_after_en["hidden"] is True and notice_after_en["visible"] is False and notice_after_en["text"] == "", (
        f"T5-1 FAIL: #tuesday-prefilled-notice resurrected after HE->EN locale toggle: {notice_after_en}"
    )
    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="tier5-t5-1-en")
    assert_browser_clean(browser, "test_tier5_tuesday_prefill_notice_clears_on_subsequent_non_tuesday_search")


def test_tier5_iata_sanitization_bare_pairs_and_legitimate_3letter_acronyms(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """T5-2: `stripIataFromCityLabel` & `sanitizeWeatherIata` strip bare `JFK / EWR` pairs and real IATA codes without mangling `USA`/`UAE`/`SPA`/`VIP` or leaving orphaned `/` or `,`."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    _set_date_value(browser, "#input-dep-date", CLEAN_DEP)
    _set_date_value(browser, "#input-ret-date", CLEAN_RET)
    _select_destinations_via_picker(browser, ["ROM"])

    browser.eval(
        """
        (() => {
          const origFetch = window.fetch.bind(window);
          window.__t5IataCompleted = 0;
          window.fetch = async function(input, init) {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            if (url.includes('/api/v1/vacations/search')) {
              const resp = await origFetch(input, init);
              const data = await resp.clone().json();
              const base = (data.proposals && data.proposals[0]) || null;
              if (base) {
                const mk = (idx, destCode, cityHe, cityEn, sumHe, sumEn, actHe, actEn, dep, ret) => {
                  const p = JSON.parse(JSON.stringify(base));
                  const uid = 't5-iata-' + idx;
                  p.id = uid;
                  p.itinerary_id = uid;
                  p.departure_date = dep;
                  p.return_date = ret;
                  p.itinerary.id = uid;
                  p.itinerary.departure_date = dep;
                  p.itinerary.return_date = ret;
                  p.itinerary.destination_iata = destCode;
                  p.itinerary.return_origin_iata = destCode;
                  p.itinerary.destination_city_he = cityHe;
                  p.itinerary.destination_city_en = cityEn;
                  if (Array.isArray(p.itinerary.outbound_legs) && p.itinerary.outbound_legs[0]) {
                    p.itinerary.outbound_legs[0].destination_iata = destCode;
                    p.itinerary.outbound_legs[0].flight_number = 'LY' + (501 + idx);
                  }
                  if (Array.isArray(p.itinerary.inbound_legs) && p.itinerary.inbound_legs[0]) {
                    p.itinerary.inbound_legs[0].origin_iata = destCode;
                    p.itinerary.inbound_legs[0].flight_number = 'LY' + (502 + idx);
                  }
                  p.weather_metrics = Object.assign({}, p.weather_metrics || {}, {
                    data_available: true,
                    weather_suitability_score: 88,
                    weather_summary_he: sumHe,
                    weather_summary_en: sumEn,
                    activity_recommendations_he: actHe,
                    activity_recommendations_en: actEn,
                  });
                  return p;
                };
                data.proposals = [
                  mk(
                    1, 'DXB',
                    'דובאי, UAE (DXB)', 'Dubai, UAE (DXB)',
                    'שמש חמימה ב-UAE עם מתחמי SPA וטרקליני VIP לטיסות DXB.',
                    'Warm UAE sun with SPA resorts and VIP lounges. Direct DXB flights.',
                    'אטרקציות SPA ו-VIP ב-UAE (DXB).',
                    'Museums in the USA and UAE plus SPA resorts (DXB).',
                    '2027-05-02', '2027-05-07'
                  ),
                  mk(
                    2, 'JFK',
                    'ניו יורק JFK / EWR', 'New York, USA JFK / EWR',
                    'טיסות דרך JFK / EWR נהנות ממזג אוויר נעים 21°C.',
                    'Flights via JFK / EWR enjoy mild 21°C in the USA.',
                    'בניו יורק JFK / EWR: ברודוויי ופארקים.',
                    'In New York JFK / EWR: Broadway and parks.',
                    '2027-05-03', '2027-05-08'
                  ),
                  mk(
                    3, 'LHR',
                    'לונדון (LHR / LTN)', 'London (LHR / LTN)',
                    'מזג אוויר נוח בלונדון LHR ו-LTN וטוקיו HND.',
                    'Mild weather in London LHR and LTN plus Tokyo HND.',
                    'סיורים עירוניים ב-LHR / LTN.',
                    'City walks via LHR / LTN and HND.',
                    '2027-05-04', '2027-05-09'
                  ),
                ];
                data.count = data.proposals.length;
                window.__t5IataCompleted += 1;
                return new Response(JSON.stringify(data), {
                  status: 200,
                  headers: {'Content-Type': 'application/json'},
                });
              }
            }
            return origFetch(input, init);
          };
          return true;
        })()
        """
    )

    _switch_locale_via_ui(browser, "en", is_mobile=False)
    browser.real_click("#btn-run-search", after_ms=350)
    browser.wait_until(
        "(window.__t5IataCompleted || 0) >= 1 && "
        "document.querySelectorAll('#proposals-container .proposal-card').length === 3",
        "3 adversarial IATA sanitization cards rendered in EN",
        timeout_ms=12000,
    )

    en_audit = browser.eval(
        """
        Array.from(document.querySelectorAll('#proposals-container .proposal-card')).map((card) => ({
          title: (card.querySelector('.proposal-dest-title')?.textContent || '').replace(/\\s+/g, ' ').trim(),
          weatherTip: (card.querySelector('.stub-weather-card .kpi-tooltip')?.textContent || '').replace(/\\s+/g, ' ').trim(),
          drawerWeather: (card.querySelector('.bf-details-drawer')?.textContent || '').replace(/\\s+/g, ' ').trim(),
        }))
        """
    )
    assert len(en_audit) == 3, f"Expected 3 cards, got {en_audit}"

    dxb_card, jfk_card, lhr_card = en_audit[0], en_audit[1], en_audit[2]
    # 1. Legitimate 3-letter acronyms preserved, no trailing comma, real IATA removed
    assert dxb_card["title"] == "Dubai, UAE", f"T5-2 FAIL Dubai title mangled: {dxb_card!r}"
    assert "UAE" in dxb_card["weatherTip"] and "SPA" in dxb_card["weatherTip"] and "VIP" in dxb_card["weatherTip"], (
        f"T5-2 FAIL legitimate 3-letter acronyms stripped from weather: {dxb_card!r}"
    )
    assert "USA" in dxb_card["weatherTip"], f"T5-2 FAIL 'USA' stripped from weather tip: {dxb_card!r}"
    assert "DXB" not in dxb_card["title"] and "DXB" not in dxb_card["weatherTip"], (
        f"T5-2 FAIL real IATA DXB leaked: {dxb_card!r}"
    )

    # 2. Bare pair `JFK / EWR` stripped cleanly without orphaned `/` and preserving `USA`
    assert jfk_card["title"] == "New York, USA", f"T5-2 FAIL New York title mangled: {jfk_card!r}"
    assert "JFK" not in jfk_card["title"] and "EWR" not in jfk_card["title"], f"JFK/EWR leaked in title: {jfk_card!r}"
    assert "JFK" not in jfk_card["weatherTip"] and "EWR" not in jfk_card["weatherTip"], (
        f"JFK/EWR leaked in weather tip: {jfk_card!r}"
    )
    assert "USA" in jfk_card["weatherTip"], f"USA stripped from JFK weather tip: {jfk_card!r}"
    assert "via /" not in jfk_card["weatherTip"] and "/:" not in jfk_card["weatherTip"] and " / " not in jfk_card["weatherTip"], (
        f"T5-2 FAIL orphaned '/' left after bare pair removal: {jfk_card!r}"
    )

    # 3. Real IATA codes (`LHR`, `LTN`, `HND`) fully stripped
    assert lhr_card["title"] == "London", f"T5-2 FAIL London title mismatch: {lhr_card!r}"
    for forbidden_iata in ("LHR", "LTN", "HND"):
        assert forbidden_iata not in lhr_card["title"] and forbidden_iata not in lhr_card["weatherTip"], (
            f"T5-2 FAIL real IATA {forbidden_iata} leaked: {lhr_card!r}"
        )
    assert " / " not in lhr_card["weatherTip"], f"Orphaned '/' in London weather tip: {lhr_card!r}"

    # 4. Also verify Hebrew rendering preserves `UAE`/`SPA`/`VIP` and strips `JFK / EWR` without `/`
    _switch_locale_via_ui(browser, "he", is_mobile=False)
    he_audit = browser.eval(
        """
        Array.from(document.querySelectorAll('#proposals-container .proposal-card')).map((card) => ({
          title: (card.querySelector('.proposal-dest-title')?.textContent || '').replace(/\\s+/g, ' ').trim(),
          weatherTip: (card.querySelector('.stub-weather-card .kpi-tooltip')?.textContent || '').replace(/\\s+/g, ' ').trim(),
        }))
        """
    )
    assert "UAE" in he_audit[0]["title"] and "DXB" not in he_audit[0]["title"], f"HE Dubai mismatch: {he_audit[0]}"
    assert "SPA" in he_audit[0]["weatherTip"] and "VIP" in he_audit[0]["weatherTip"], f"HE SPA/VIP stripped: {he_audit[0]}"
    assert "JFK" not in he_audit[1]["title"] and "EWR" not in he_audit[1]["title"] and "/" not in he_audit[1]["title"], (
        f"HE JFK bare pair leaked: {he_audit[1]}"
    )
    assert " / " not in he_audit[1]["weatherTip"] and "/:" not in he_audit[1]["weatherTip"], (
        f"HE weather orphaned slash: {he_audit[1]}"
    )
    assert_browser_clean(browser, "test_tier5_iata_sanitization_bare_pairs_and_legitimate_3letter_acronyms")


def test_tier5_narrow_360x640_signed_in_couple_200k_matmid_tuesday_en(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """T5-4: Signed-in childless couple with `200,000` Matmid points + active `48px` Tuesday strip + EN LTR + `BEST_YEAR_MAXIMIZER` at `360×640` keeps `#btn-run-search` fully above `#mobile-thumb-dock`."""
    base_url = ux_env["base_url"]
    upd = ux_env["user_zero_pts_no_kids"].put(
        "/api/v1/profile",
        json={
            "adults_count": 2,
            "matmid_points_balance": 200000,
            "has_flycard": True,
            "children": [],
        },
    )
    assert upd.status_code == 200, f"Profile update failed: {upd.status_code} {upd.text}"

    _boot_page(
        browser,
        base_url,
        path="/?as_of=2026-11-24",
        width=360,
        height=640,
        mobile=True,
        dpr=2,
        client=ux_env["user_zero_pts_no_kids"],
        expected_email="couple.ux@gmail.com",
    )
    _wait_tuesday_strip_state(browser, "active")
    _switch_locale_via_ui(browser, "en", is_mobile=True)

    # Check both Holiday tab (`BEST_YEAR_MAXIMIZER`) and Specific Dates tab
    browser.real_click("#tab-mode-holiday", after_ms=220)
    picked_best = browser.eval(
        """
        (() => {
          const sel = document.getElementById('select-direct-holiday');
          const opt = sel && Array.from(sel.options).find((o) => o.value === 'BEST_YEAR_MAXIMIZER');
          if (!opt) return false;
          sel.value = 'BEST_YEAR_MAXIMIZER';
          sel.dispatchEvent(new Event('change', {bubbles: true}));
          return true;
        })()
        """
    )
    assert picked_best is True, "Could not select BEST_YEAR_MAXIMIZER"
    browser.pump(220)

    geom_hol = browser.eval(
        """
        (() => {
          const hero = document.getElementById('vacation-hero')?.getBoundingClientRect();
          const tue = document.getElementById('tuesday-deal-strip')?.getBoundingClientRect();
          const btn = document.getElementById('btn-run-search')?.getBoundingClientRect();
          const dock = document.getElementById('mobile-thumb-dock')?.getBoundingClientRect();
          const hh = document.getElementById('household-summary-bar')?.getBoundingClientRect();
          const briefVis = window.__fvpTest.vis('#workplace-holiday-brief');
          return {
            heroH: hero ? hero.height : 0,
            tueH: tue ? tue.height : 0,
            btnH: btn ? btn.height : 0,
            btnBottom: btn ? btn.bottom : 9999,
            dockTop: dock ? dock.top : 0,
            clearance: (dock && btn) ? (dock.top - btn.bottom) : -999,
            hhH: hh ? hh.height : 0,
            briefVis,
            scrollWidth: document.documentElement.scrollWidth,
            clientWidth: document.documentElement.clientWidth,
          };
        })()
        """
    )
    assert 52 <= geom_hol["heroH"] <= 56, f"360x640 mobile hero height expected ~54px: {geom_hol}"
    assert geom_hol["tueH"] >= 48, f"360x640 mobile Tuesday strip height expected >=48px: {geom_hol}"
    assert geom_hol["btnH"] >= 44, f"360x640 #btn-run-search height expected >=44px: {geom_hol}"
    assert geom_hol["btnBottom"] <= geom_hol["dockTop"], (
        f"T5-4 FAIL: #btn-run-search overlaps/clips under dock at 360x640 signed-in 200k EN Tuesday: {geom_hol}"
    )
    assert geom_hol["scrollWidth"] <= geom_hol["clientWidth"], (
        f"360x640 horizontal overflow detected: {geom_hol}"
    )

    # Also verify Specific Dates tab keeps positive clearance
    browser.real_click("#tab-mode-specific", after_ms=220)
    geom_dates = browser.eval(
        """
        (() => {
          const btn = document.getElementById('btn-run-search')?.getBoundingClientRect();
          const dock = document.getElementById('mobile-thumb-dock')?.getBoundingClientRect();
          return {
            btnBottom: btn ? btn.bottom : 9999,
            dockTop: dock ? dock.top : 0,
            clearance: (dock && btn) ? (dock.top - btn.bottom) : -999,
          };
        })()
        """
    )
    assert geom_dates["btnBottom"] <= geom_dates["dockTop"], (
        f"T5-4 FAIL: Specific dates tab CTA overlaps dock at 360x640: {geom_dates}"
    )
    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="tier5-t5-4-360x640")
    assert_browser_clean(browser, "test_tier5_narrow_360x640_signed_in_couple_200k_matmid_tuesday_en")


def test_tier5_modal_sheet_mutex_aria_inert_and_mobile_escape_focus(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """T5-3: Mobile Escape focus restore (calendar -> dock-more, filters -> toggle), mobile filter bottom-sheet dialog ARIA, Tuesday modal inert across locale toggle, and backdrop mutexes."""
    base_url = ux_env["base_url"]

    # (a) & (b) Mobile 390x844: Holiday Calendar Escape focus restore + Search Filters dialog ARIA & Escape/close focus restore + Profile sheet Run 13 contract
    _boot_page(browser, base_url, path="/?as_of=2026-11-24", width=390, height=844, mobile=True, dpr=2)
    _wait_tuesday_strip_state(browser, "active")

    # (a) Mobile More -> Holiday Calendar -> Escape restores focus to `#btn-mobile-dock-more`
    browser.real_click("#btn-mobile-dock-more", after_ms=220)
    browser.wait_until("window.__fvpTest.vis('#mobile-more-sheet')", "mobile more sheet open", timeout_ms=6000)
    browser.real_click("#btn-mobile-more-calendar", after_ms=280)
    browser.wait_until("window.__fvpTest.vis('#zone-calendar')", "mobile calendar open", timeout_ms=8000)
    browser.real_key("Escape", after_ms=220)
    browser.wait_until("!window.__fvpTest.vis('#zone-calendar')", "mobile calendar closed via Escape", timeout_ms=6000)
    cal_esc_active = browser.eval(
        "({tag: document.activeElement?.tagName || '', id: document.activeElement?.id || ''})"
    )
    assert cal_esc_active["id"] == "btn-mobile-dock-more", (
        f"T5-3 FAIL: Escape from mobile calendar dropped focus instead of #btn-mobile-dock-more: {cal_esc_active}"
    )

    # (b1) Mobile `#search-secondary-drawer` gets `role="dialog"` + `aria-modal="true"` on open, removes on close, and Escape/close restores focus to `#btn-toggle-search-filters`
    browser.real_click("#btn-toggle-search-filters", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", "mobile filters sheet open", timeout_ms=6000)
    filters_open_aria = browser.eval(
        """
        (() => {
          const d = document.getElementById('search-secondary-drawer');
          const inside = d && d.querySelector('button, input, select');
          if (inside) inside.focus();
          return {
            role: d ? d.getAttribute('role') : null,
            ariaModal: d ? d.getAttribute('aria-modal') : null,
            backdropVis: window.__fvpTest.vis('#search-filters-backdrop'),
          };
        })()
        """
    )
    assert filters_open_aria == {"role": "dialog", "ariaModal": "true", "backdropVis": True}, (
        f"T5-3 FAIL: mobile #search-secondary-drawer missing dialog ARIA: {filters_open_aria}"
    )
    browser.real_key("Escape", after_ms=220)
    browser.wait_until("!window.__fvpTest.vis('#search-secondary-drawer')", "mobile filters closed via Escape", timeout_ms=6000)
    filters_closed = browser.eval(
        """
        (() => {
          const d = document.getElementById('search-secondary-drawer');
          return {
            role: d ? d.getAttribute('role') : null,
            ariaModal: d ? d.getAttribute('aria-modal') : null,
            activeId: document.activeElement?.id || '',
          };
        })()
        """
    )
    assert filters_closed == {"role": None, "ariaModal": None, "activeId": "btn-toggle-search-filters"}, (
        f"T5-3 FAIL: Escape from mobile filters did not clean ARIA or restore focus: {filters_closed}"
    )

    # Clicking `#btn-close-search-filters` also restores focus to `#btn-toggle-search-filters`
    browser.real_click("#btn-toggle-search-filters", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", "mobile filters reopened", timeout_ms=6000)
    browser.real_click("#btn-close-search-filters", after_ms=220)
    browser.wait_until("!window.__fvpTest.vis('#search-secondary-drawer')", "mobile filters closed via close button", timeout_ms=6000)
    assert browser.eval("document.activeElement?.id || ''") == "btn-toggle-search-filters", (
        "T5-3 FAIL: #btn-close-search-filters did not restore focus to #btn-toggle-search-filters"
    )

    # (b2) Mobile `#zone-profile` preserves Run 13 contract (`is-sheet-open`, `role === null`, `Escape` restores focus to `#btn-open-profile-sheet`)
    browser.real_click("#btn-open-profile-sheet", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#zone-profile')", "mobile profile sheet open", timeout_ms=6000)
    prof_mob = browser.eval(
        """
        (() => {
          const p = document.getElementById('zone-profile');
          return {
            sheetOpen: Boolean(p && p.classList.contains('is-sheet-open')),
            role: p ? p.getAttribute('role') : null,
            labelledBy: p ? p.getAttribute('aria-labelledby') : null,
          };
        })()
        """
    )
    assert prof_mob == {"sheetOpen": True, "role": None, "labelledBy": "zone-profile-title"}, (
        f"Mobile profile sheet Run 13 contract mismatch: {prof_mob}"
    )
    browser.real_key("Escape", after_ms=220)
    browser.wait_until("!window.__fvpTest.vis('#zone-profile')", "mobile profile closed via Escape", timeout_ms=6000)
    assert browser.eval("document.activeElement?.id || ''") == "btn-open-profile-sheet"

    # (d) Backdrop mutexes on mobile: opening `#tuesday-deal-modal` closes `#search-secondary-drawer`, `#mobile-more-sheet`, and `.card-more-wrap.is-open`
    browser.real_click("#btn-toggle-search-filters", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#search-secondary-drawer')", "filters open before Tuesday modal", timeout_ms=6000)
    browser.eval("document.getElementById('btn-tuesday-deal')?.click()")
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal opened over filters", timeout_ms=6000)
    mutex_filters = browser.eval(
        "({filtersVis: window.__fvpTest.vis('#search-secondary-drawer'), filtersBackdrop: window.__fvpTest.vis('#search-filters-backdrop')})"
    )
    assert mutex_filters == {"filtersVis": False, "filtersBackdrop": False}, (
        f"T5-3 FAIL: double backdrop when opening Tuesday modal over filters: {mutex_filters}"
    )
    browser.real_key("Escape", after_ms=200)
    browser.wait_until("!window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal closed", timeout_ms=6000)

    # Open `#mobile-more-sheet` -> open Tuesday modal -> `#mobile-more-sheet` must close
    browser.real_click("#btn-mobile-dock-more", after_ms=220)
    browser.wait_until("window.__fvpTest.vis('#mobile-more-sheet')", "more sheet open before Tuesday modal", timeout_ms=6000)
    browser.eval("document.getElementById('btn-tuesday-deal')?.click()")
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal opened over more sheet", timeout_ms=6000)
    assert browser.vis("#mobile-more-sheet") is False, "T5-3 FAIL: #mobile-more-sheet stayed open under Tuesday modal"
    browser.real_key("Escape", after_ms=200)
    browser.wait_until("!window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal closed after more sheet mutex", timeout_ms=6000)

    # Run mobile search -> open `.card-more-wrap` -> open Tuesday modal -> `.card-more-wrap.is-open` must close
    _run_specific_dates_search(
        browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True, is_mobile=True
    )
    browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=220)
    assert int(browser.eval("document.querySelectorAll('.card-more-wrap.is-open').length")) == 1
    browser.eval("document.getElementById('btn-tuesday-deal')?.click()")
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal opened over card more menu", timeout_ms=6000)
    assert int(browser.eval("document.querySelectorAll('.card-more-wrap.is-open').length")) == 0, (
        "T5-3 FAIL: .card-more-wrap.is-open remained open under Tuesday modal"
    )
    browser.real_key("Escape", after_ms=200)
    browser.wait_until("!window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal closed after card menu mutex", timeout_ms=6000)

    # Opening `#booking-handoff-modal` or `#share-plan-modal` closes `#mobile-more-sheet` & `.card-more-wrap.is-open`
    browser.real_click("#btn-mobile-dock-more", after_ms=200)
    browser.wait_until("window.__fvpTest.vis('#mobile-more-sheet')", "more sheet open before handoff", timeout_ms=6000)
    browser.eval("document.querySelector('#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link=\"true\"]')?.click()")
    browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "booking modal opened over more sheet", timeout_ms=6000)
    assert browser.vis("#mobile-more-sheet") is False, "T5-3 FAIL: #mobile-more-sheet stayed open under booking modal"
    browser.real_key("Escape", after_ms=200)
    browser.wait_until("!window.__fvpTest.vis('#booking-handoff-modal')", "booking modal closed", timeout_ms=6000)

    # (c) Desktop 1440x900: `#tuesday-deal-modal` keeps `inert` on `#site-footer` & `#m6-dedicated-view` across live locale switch
    _boot_page(browser, base_url, path="/?as_of=2026-11-24", width=1440, height=900, mobile=False)
    _wait_tuesday_strip_state(browser, "active")
    browser.real_click("#btn-tuesday-deal", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "desktop Tuesday modal open", timeout_ms=8000)
    inert_before = browser.eval(
        "({footer: Boolean(document.getElementById('site-footer')?.hasAttribute('inert')), m6: Boolean(document.getElementById('m6-dedicated-view')?.hasAttribute('inert'))})"
    )
    assert inert_before == {"footer": True, "m6": True}, f"Expected inert before locale toggle: {inert_before}"

    # Trigger live locale switch while `#tuesday-deal-modal` is open
    browser.eval("document.getElementById('btn-toggle-locale')?.click()")
    browser.wait_until("document.documentElement.lang === 'en'", "locale switched to EN while Tuesday modal open", timeout_ms=6000)
    inert_after = browser.eval(
        "({tueOpen: window.__fvpTest.vis('#tuesday-deal-modal'), footer: Boolean(document.getElementById('site-footer')?.hasAttribute('inert')), m6: Boolean(document.getElementById('m6-dedicated-view')?.hasAttribute('inert'))})"
    )
    assert inert_after == {"tueOpen": True, "footer": True, "m6": True}, (
        f"T5-3 FAIL: locale switch stripped inert under open #tuesday-deal-modal: {inert_after}"
    )
    browser.real_key("Escape", after_ms=220)
    browser.wait_until("!window.__fvpTest.vis('#tuesday-deal-modal')", "desktop Tuesday modal closed", timeout_ms=6000)
    inert_cleared = browser.eval(
        "({footer: Boolean(document.getElementById('site-footer')?.hasAttribute('inert')), m6: Boolean(document.getElementById('m6-dedicated-view')?.hasAttribute('inert'))})"
    )
    assert inert_cleared == {"footer": False, "m6": False}, f"inert not cleared after modal close: {inert_cleared}"

    # Also verify Desktop `>=1180px` `#zone-profile` gets `role="dialog"` + `aria-modal="true"`
    browser.real_click("#btn-open-profile-sheet", after_ms=240)
    browser.wait_until("window.__fvpTest.vis('#zone-profile')", "desktop profile dialog open", timeout_ms=6000)
    prof_desk = browser.eval(
        "({role: document.getElementById('zone-profile')?.getAttribute('role'), ariaModal: document.getElementById('zone-profile')?.getAttribute('aria-modal')})"
    )
    assert prof_desk == {"role": "dialog", "ariaModal": "true"}, f"Desktop profile dialog ARIA mismatch: {prof_desk}"
    browser.real_key("Escape", after_ms=200)
    assert_browser_clean(browser, "test_tier5_modal_sheet_mutex_aria_inert_and_mobile_escape_focus")


def test_tier5_open_jaw_in_favorites_and_single_night_pdf_booking_handoff(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """T5-5 + Open-Jaw in Favorites + Live 1-night PDF: Open-Jaw saved card works in Favorites (Desktop+Mobile, HE+EN) with directional GF URLs, and 1-night shows `לילה אחד`/`1 night` in `#booking-handoff-modal` and live `%PDF-1.4`."""
    base_url = ux_env["base_url"]

    # Part A: Save live Open-Jaw (`LHR` out + `LTN` in, already seeded on CLEAN_DEP..CLEAN_RET) into Favorites
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )
    _run_specific_dates_search(
        browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["LON"], expect_cards=True, is_mobile=False
    )
    browser.wait_until(
        "Boolean(document.querySelector('#proposals-container .proposal-card a.btn-elal-book-outbound') && "
        "document.querySelector('#proposals-container .proposal-card a.btn-elal-book-inbound'))",
        "London Open-Jaw card rendered in search",
        timeout_ms=10000,
    )
    save_sel = "#proposals-container .proposal-card .btn-save-favorite"
    browser.real_click(save_sel, after_ms=350)
    browser.wait_until(
        f"document.querySelector({json.dumps(save_sel)})?.classList.contains('is-saved') === true",
        "London Open-Jaw saved to favorites",
        timeout_ms=8000,
    )

    for vw, vh, is_mob, dpr in ((1440, 900, False, 1), (390, 844, True, 2)):
        _boot_page(
            browser,
            base_url,
            path="/?view=favorites",
            width=vw,
            height=vh,
            mobile=is_mob,
            dpr=dpr,
            client=ux_env["user_family"],
            expected_email="family.ux@gmail.com",
        )
        browser.wait_until(
            "window.__fvpTest.vis('#m6-dedicated-view') && "
            "Boolean(document.querySelector('#m6-dedicated-view .proposal-card a.btn-elal-book-outbound')) && "
            "Boolean(document.querySelector('#m6-dedicated-view .proposal-card a.btn-elal-book-inbound'))",
            f"Open-Jaw bookable card rendered in favorites at {vw}x{vh}",
            timeout_ms=10000,
        )
        for loc in ("he", "en"):
            if loc == "en":
                _switch_locale_via_ui(browser, "en", is_mobile=is_mob)
            oj_geom = browser.eval(
                """
                (() => {
                  const card = document.querySelector('#m6-dedicated-view .proposal-card');
                  const outBtn = card?.querySelector('a.btn-elal-book-outbound');
                  const inBtn = card?.querySelector('a.btn-elal-book-inbound');
                  const title = (card?.querySelector('.proposal-dest-title')?.textContent || '').trim();
                  const rectOf = (el) => {
                    if (!el) return null;
                    const r = el.getBoundingClientRect();
                    return {
                      h: r.height,
                      w: r.width,
                      scrollWidth: el.scrollWidth,
                      clientWidth: el.clientWidth,
                      text: (el.textContent || '').replace(/\\s+/g, ' ').trim(),
                    };
                  };
                  return {title, outBtn: rectOf(outBtn), inBtn: rectOf(inBtn)};
                })()
                """
            )
            assert not _IATA_FRONT_RE.search(oj_geom["title"]), f"[{vw}-{loc}] IATA leaked in fav Open-Jaw title: {oj_geom}"
            for key in ("outBtn", "inBtn"):
                b = oj_geom[key]
                assert b is not None and b["h"] >= 44, f"[{vw}-{loc}] Fav Open-Jaw {key} <44px: {b}"
                assert b["scrollWidth"] <= b["clientWidth"] + 2, f"[{vw}-{loc}] Fav Open-Jaw {key} clipped: {b}"
                assert not _IATA_FRONT_RE.search(b["text"]), f"[{vw}-{loc}] IATA leaked in {key} label: {b}"

            # Click outbound & inbound buttons -> verify directional one-way Google Flights links
            for btn_sel, exp_phrase, exp_date in (
                ("#m6-dedicated-view .proposal-card a.btn-elal-book-outbound", "from Tel Aviv", CLEAN_DEP),
                ("#m6-dedicated-view .proposal-card a.btn-elal-book-inbound", "to Tel Aviv from London", CLEAN_RET),
            ):
                browser.real_click(btn_sel, after_ms=280)
                browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", "fav Open-Jaw handoff open", timeout_ms=8000)
                href = str(
                    browser.eval(
                        "(document.querySelector('#booking-handoff-modal a.btn-handoff-primary')?.getAttribute('href') || '')"
                    )
                    or ""
                )
                q_text, _ = _parse_google_flights_url(href, context=f"fav-oj-{vw}-{loc}-{exp_phrase}")
                assert exp_phrase in q_text and "London" in q_text and exp_date in q_text, (
                    f"[{vw}-{loc}] Directional GF URL mismatch ({exp_phrase} on {exp_date}): {q_text!r}"
                )
                assert "one way" in q_text.lower() or "oneway" in q_text.lower(), (
                    f"[{vw}-{loc}] Expected one-way Open-Jaw GF query, got: {q_text!r}"
                )
                browser.real_key("Escape", after_ms=180)
                browser.wait_until("!window.__fvpTest.vis('#booking-handoff-modal')", "fav Open-Jaw handoff closed", timeout_ms=6000)

    # Part B: Single-night ATH (`ONE_NIGHT_DEP..ONE_NIGHT_RET`) -> `#booking-handoff-modal` (`T5-5`) + live PDF (`%PDF-1.4`) in HE and EN
    _boot_page(
        browser,
        base_url,
        width=1440,
        height=900,
        mobile=False,
        client=ux_env["user_family"],
        expected_email="family.ux@gmail.com",
    )
    _run_specific_dates_search(
        browser, dep_date=ONE_NIGHT_DEP, ret_date=ONE_NIGHT_RET, dest_codes=["ATH"], expect_cards=True, is_mobile=False
    )

    for loc, exp_night, bad_night in (("he", "לילה אחד", "לילה 1"), ("en", "1 night", "1 nights")):
        if loc == "en":
            _switch_locale_via_ui(browser, "en", is_mobile=False)

        # 1. Booking handoff modal (`T5-5`)
        browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=280)
        browser.wait_until("window.__fvpTest.vis('#booking-handoff-modal')", f"1-night handoff open ({loc})", timeout_ms=8000)
        handoff_nights = browser.text("#booking-handoff-modal .handoff-slip-nights")
        handoff_all = browser.text("#booking-handoff-modal")
        assert exp_night in handoff_nights and bad_night not in handoff_all, (
            f"T5-5 FAIL [{loc}] #booking-handoff-modal nights mismatch: nights={handoff_nights!r}"
        )
        browser.real_key("Escape", after_ms=180)
        browser.wait_until("!window.__fvpTest.vis('#booking-handoff-modal')", "1-night handoff closed", timeout_ms=6000)

        # 2. Share modal + live PDF generation (`%PDF-1.4` + canvas text check)
        browser.eval(
            """
            (() => {
              window.__t5PdfCanvasTexts = [];
              if (!window.__t5OrigFillText) {
                window.__t5OrigFillText = CanvasRenderingContext2D.prototype.fillText;
                CanvasRenderingContext2D.prototype.fillText = function(text, ...rest) {
                  if (Array.isArray(window.__t5PdfCanvasTexts)) {
                    window.__t5PdfCanvasTexts.push(String(text || ''));
                  }
                  return window.__t5OrigFillText.call(this, text, ...rest);
                };
              }
              window.__fvpLastSharePdfMeta = null;
              return true;
            })()
            """
        )
        browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=200)
        browser.real_click("#proposals-container .proposal-card .card-more-menu .btn-share-plan", after_ms=240)
        browser.wait_until("window.__fvpTest.vis('#share-plan-modal')", f"share modal open ({loc})", timeout_ms=6000)
        share_pill = browser.text("#share-plan-modal .share-plan-dates-pill")
        assert exp_night in share_pill and bad_night not in share_pill, (
            f"[{loc}] share modal nights mismatch: {share_pill!r}"
        )
        browser.real_click("#btn-share-download-pdf", after_ms=400)
        browser.wait_until(
            "Boolean(window.__fvpLastSharePdfMeta && window.__fvpLastSharePdfMeta.size > 5000)",
            f"live PDF generated ({loc})",
            timeout_ms=10000,
        )
        pdf_res = browser.eval(
            "({meta: window.__fvpLastSharePdfMeta, texts: window.__t5PdfCanvasTexts.join(' | ')})"
        )
        assert str(pdf_res["meta"]["header"]).startswith("%PDF-1.4"), (
            f"[{loc}] Invalid PDF header: {pdf_res['meta']}"
        )
        assert int(pdf_res["meta"]["size"]) > 5000, f"[{loc}] Unexpectedly small PDF: {pdf_res['meta']}"
        assert exp_night in pdf_res["texts"] and bad_night not in pdf_res["texts"], (
            f"[{loc}] PDF canvas missing '{exp_night}' or contains '{bad_night}': {pdf_res['texts'][:300]!r}"
        )
        browser.real_key("Escape", after_ms=180)
        browser.wait_until("!window.__fvpTest.vis('#share-plan-modal')", "share modal closed", timeout_ms=6000)

    assert_browser_clean(browser, "test_tier5_open_jaw_in_favorites_and_single_night_pdf_booking_handoff")


def test_tier5_broad_xss_escaping_cards_tuesday_favorites_and_alerts(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Tier 5 Security: Broad XSS injection across all M1–M4 modified surfaces (card fields, Tuesday modal, favorites `user_note`, alerts `alert_name`) executes ZERO scripts and injects ZERO `<img>` elements."""
    base_url = ux_env["base_url"]
    xss_payload = '<img src=x onerror="window.__t5XssFired=(window.__t5XssFired||0)+1">'

    # 1. Seed a saved favorite with XSS payload in `user_note` and an alert with XSS payload in `alert_name`
    search_resp = ux_env["user_family"].post(
        "/api/v1/vacations/search",
        json={
            "origin_iata": "TLV",
            "destination_iatas": ["FCO"],
            "date_selection_mode": "SPECIFIC_DATES",
            "specific_departure_date": CLEAN_DEP,
            "specific_return_date": CLEAN_RET,
            "date_flexibility_days": 0,
            "min_trip_nights": 5,
            "max_trip_nights": 7,
        },
    )
    assert search_resp.status_code == 200
    props = (search_resp.json() or {}).get("proposals") or []
    assert len(props) >= 1, "Expected seeded FCO proposal for XSS favorites test"
    prop0 = props[0]
    it0 = prop0.get("itinerary") or {}
    fav_resp = ux_env["user_family"].post(
        "/api/v1/favorites",
        json={
            "itinerary_id": prop0.get("itinerary_id") or prop0.get("id") or "t5-xss-fav",
            "destination_iata": it0.get("destination_iata") or "FCO",
            "departure_date": it0.get("departure_date") or CLEAN_DEP,
            "return_date": it0.get("return_date") or CLEAN_RET,
            "proposal_snapshot": prop0,
            "user_note": f"Family note {xss_payload}",
        },
    )
    assert fav_resp.status_code in (200, 201), f"Failed creating XSS favorite: {fav_resp.status_code} {fav_resp.text}"

    al_resp = ux_env["user_family"].post(
        "/api/v1/alerts",
        json={
            "alert_name": f"Rome Alert {xss_payload}",
            "origin_iata": "TLV",
            "destination_iatas": ["FCO"],
            "date_selection_mode": "SPECIFIC_DATES",
            "window_start_date": CLEAN_DEP,
            "window_end_date": CLEAN_RET,
            "min_trip_nights": 4,
            "max_trip_nights": 7,
            "required_seats": 2,
            "preferred_cabins": ["ECONOMY"],
            "match_direction": "BOTH_DIRECTIONS",
            "notify_email": False,
        },
    )
    assert al_resp.status_code in (200, 201), f"Failed creating XSS alert: {al_resp.status_code} {al_resp.text}"

    # 2. Install CDP pre-document fetch interceptor BEFORE booting on Tuesday so both initial Tuesday status & search responses carry XSS payloads
    pre_script_id = None
    try:
        res_add = browser.call(
            "Page.addScriptToEvaluateOnNewDocument",
            {
                "source": f"""
                (() => {{
                  const PAYLOAD = {json.dumps(xss_payload)};
                  window.__t5XssFired = 0;
                  window.__t5XssSearchCount = 0;
                  window.__t5XssTueInjected = 0;
                  const origFetch = window.fetch.bind(window);
                  window.fetch = async function(input, init) {{
                    const url = typeof input === 'string' ? input : (input && input.url) || '';
                    const resp = await origFetch(input, init);
                    if (url.includes('/api/v1/vacations/search')) {{
                      const data = await resp.clone().json();
                      if (Array.isArray(data.proposals) && data.proposals[0]) {{
                        const p = data.proposals[0];
                        p.itinerary.destination_city_he = 'רומא ' + PAYLOAD;
                        p.itinerary.destination_city_en = 'Rome ' + PAYLOAD;
                        if (Array.isArray(p.itinerary.outbound_legs) && p.itinerary.outbound_legs[0]) {{
                          p.itinerary.outbound_legs[0].flight_number = 'LY385 ' + PAYLOAD;
                        }}
                        p.weather_metrics = Object.assign({{}}, p.weather_metrics || {{}}, {{
                          data_available: true,
                          weather_suitability_score: 86,
                          weather_summary_he: 'שמש ' + PAYLOAD,
                          weather_summary_en: 'Sun ' + PAYLOAD,
                          activity_recommendations_he: 'טיולים ' + PAYLOAD,
                          activity_recommendations_en: 'Walks ' + PAYLOAD,
                          recommended_vacation_types: ['BEACH ' + PAYLOAD],
                        }});
                        if (p.school_impact) {{
                          p.school_impact.merged_holiday_names_he = ['פסח ' + PAYLOAD];
                          p.school_impact.merged_holiday_names_en = ['Passover ' + PAYLOAD];
                          if (Array.isArray(p.school_impact.per_child_impact) && p.school_impact.per_child_impact[0]) {{
                            p.school_impact.per_child_impact[0].framework_name_he = 'יסודי ' + PAYLOAD;
                            p.school_impact.per_child_impact[0].framework_name_en = 'Elementary ' + PAYLOAD;
                          }}
                        }}
                      }}
                      window.__t5XssSearchCount += 1;
                      return new Response(JSON.stringify(data), {{
                        status: resp.status,
                        headers: {{'Content-Type': 'application/json'}},
                      }});
                    }}
                    if (url.includes('/api/v1/elal-tuesday-deal') && !url.includes('/sync')) {{
                      const data = await resp.clone().json();
                      const deal = data && data.deal ? data.deal : data;
                      if (deal) {{
                        deal.headline_he = 'מבצע ' + PAYLOAD;
                        deal.headline_en = 'Deal ' + PAYLOAD;
                        if (Array.isArray(deal.periods) && deal.periods[0]) {{
                          deal.periods[0].label = 'תקופה ' + PAYLOAD;
                          const dests = deal.periods[0].economy_destinations || [];
                          if (dests[0]) {{
                            dests[0].city_he = 'ורשה ' + PAYLOAD;
                            dests[0].city_en = 'Warsaw ' + PAYLOAD;
                          }}
                        }}
                      }}
                      window.__t5XssTueInjected += 1;
                      return new Response(JSON.stringify(data), {{
                        status: resp.status,
                        headers: {{'Content-Type': 'application/json'}},
                      }});
                    }}
                    return resp;
                  }};
                }})();
                """
            },
        )
        pre_script_id = (res_add or {}).get("identifier")

        _boot_page(
            browser,
            base_url,
            path="/?as_of=2026-11-24",
            width=1440,
            height=900,
            mobile=False,
            client=ux_env["user_family"],
            expected_email="family.ux@gmail.com",
        )
        _wait_tuesday_strip_state(browser, "active")

        # Trigger search and expand details drawer
        _set_date_value(browser, "#input-dep-date", CLEAN_DEP)
        _set_date_value(browser, "#input-ret-date", CLEAN_RET)
        _select_destinations_via_picker(browser, ["ROM"])
        browser.real_click("#btn-run-search", after_ms=350)
        browser.wait_until(
            "(window.__t5XssSearchCount || 0) >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
            "XSS-injected proposal card rendered",
            timeout_ms=12000,
        )
        browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=240)
        assert browser.vis("#proposals-container .proposal-card .bf-details-drawer") is True

        browser.real_click("#btn-tuesday-deal", after_ms=260)
        browser.wait_until("window.__fvpTest.vis('#tuesday-deal-modal')", "Tuesday modal open for XSS check", timeout_ms=8000)

        card_tue_xss = browser.eval(
            """
            ({
              xssFired: window.__t5XssFired || 0,
              tueInjected: window.__t5XssTueInjected || 0,
              cardImgs: document.querySelectorAll('#proposals-container img').length,
              tueImgs: document.querySelectorAll('#tuesday-deal-modal img').length,
              cardTextHasLiteralPayload: (document.getElementById('proposals-container')?.textContent || '').includes('<img src=x'),
              tueTextHasLiteralPayload: (document.getElementById('tuesday-deal-modal')?.textContent || '').includes('<img src=x'),
            })
            """
        )
        assert card_tue_xss["xssFired"] == 0, f"XSS executed on search/Tuesday modal!: {card_tue_xss}"
        assert card_tue_xss["tueInjected"] >= 1, f"Tuesday XSS status interceptor did not fire: {card_tue_xss}"
        assert card_tue_xss["cardImgs"] == 0 and card_tue_xss["tueImgs"] == 0, (
            f"Unescaped <img> injected into search/Tuesday modal!: {card_tue_xss}"
        )
        assert card_tue_xss["cardTextHasLiteralPayload"] is True, (
            f"Expected escaped payload text to be present in rendered card: {card_tue_xss}"
        )
        assert card_tue_xss["tueTextHasLiteralPayload"] is True, (
            f"Expected escaped payload text to be present in Tuesday modal: {card_tue_xss}"
        )
        browser.real_key("Escape", after_ms=180)
    finally:
        if pre_script_id:
            browser.call("Page.removeScriptToEvaluateOnNewDocument", {"identifier": pre_script_id})

    # 3. Check Favorites (`/?view=favorites`) & Bonus Alerts (`/?view=hunter`) for zero XSS / zero injected `<img>`
    for view_path, ctx in (("/?view=favorites", "favorites"), ("/?view=hunter", "alerts")):
        _boot_page(
            browser,
            base_url,
            path=view_path,
            width=1440,
            height=900,
            mobile=False,
            client=ux_env["user_family"],
            expected_email="family.ux@gmail.com",
        )
        browser.wait_until(
            "window.__fvpTest.vis('#m6-dedicated-view')",
            f"{ctx} dedicated view rendered",
            timeout_ms=10000,
        )
        browser.pump(350)
        m6_xss = browser.eval(
            """
            (() => {
              const root = document.getElementById('m6-dedicated-view');
              const txt = root ? (root.textContent || '') : '';
              const inputVals = root
                ? Array.from(root.querySelectorAll('input, textarea')).map((el) => el.value || '').join(' ')
                : '';
              return {
                xssFired: window.__t5XssFired || 0,
                imgs: root ? root.querySelectorAll('img').length : -1,
                hasEscapedText: txt.includes('<img src=x') || inputVals.includes('<img src=x'),
              };
            })()
            """
        )
        assert m6_xss["xssFired"] == 0, f"XSS executed in {ctx}!: {m6_xss}"
        assert m6_xss["imgs"] == 0, f"Unescaped <img> injected in {ctx}!: {m6_xss}"
        assert m6_xss["hasEscapedText"] is True, f"Expected escaped payload text in {ctx}: {m6_xss}"

    assert_browser_clean(browser, "test_tier5_broad_xss_escaping_cards_tuesday_favorites_and_alerts")


def test_tier5_live_locale_switch_double_click_and_error_info_bar_resilience(
    ux_env: dict[str, Any], browser: UxCDPSession
) -> None:
    """Tier 5 State Resilience: `details[open]` survives HE->EN with 0 Hebrew, live locale switch while drawers/menus/calendar are open stays clean, rapid double-click on search & details stays consistent, and HTTP 500 / invalid dates keep unified info bar clean."""
    base_url = ux_env["base_url"]
    _boot_page(browser, base_url, width=1440, height=900, mobile=False)
    _run_specific_dates_search(
        browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_codes=["ROM"], expect_cards=True, is_mobile=False
    )

    # (a) Open `details.results-info-disclosure` -> live switch HE -> EN preserves `open=true` & zero Hebrew
    browser.real_click("#inventory-freshness-banner details.results-info-disclosure > summary", after_ms=220)
    assert browser.eval("Boolean(document.querySelector('#inventory-freshness-banner details.results-info-disclosure')?.open)") is True
    _switch_locale_via_ui(browser, "en", is_mobile=False)
    info_after_en = browser.eval(
        "Boolean(document.querySelector('#inventory-freshness-banner details.results-info-disclosure')?.open)"
    )
    assert info_after_en is True, "details.results-info-disclosure did not preserve open=true across HE->EN"
    _assert_zero_hebrew_in_visible_text(browser, "#inventory-freshness-banner", context="tier5-info-open-en")
    _switch_locale_via_ui(browser, "he", is_mobile=False)

    # (b) Open details drawer + `⋯ עוד` menu -> live switch HE -> EN -> 0 Hebrew, 0 JS errors
    browser.real_click("#proposals-container .proposal-card .bf-details-toggle", after_ms=220)
    assert browser.vis("#proposals-container .proposal-card .bf-details-drawer") is True
    browser.real_click("#proposals-container .proposal-card .btn-card-more", after_ms=200)
    assert int(browser.eval("document.querySelectorAll('.card-more-wrap.is-open').length")) == 1
    _switch_locale_via_ui(browser, "en", is_mobile=False)
    _assert_zero_hebrew_in_visible_text(browser, "#proposals-container .proposal-card", context="tier5-card-live-en")

    # Open Holiday Calendar -> live switch EN -> HE -> EN -> 0 Hebrew in EN, 0 JS errors
    browser.real_click("#btn-desktop-menu", after_ms=200)
    browser.real_click("#btn-toggle-calendar", after_ms=260)
    browser.wait_until("window.__fvpTest.vis('#zone-calendar')", "calendar open for locale test", timeout_ms=8000)
    browser.eval("document.getElementById('btn-toggle-locale')?.click()")
    browser.wait_until("document.documentElement.lang === 'he'", "calendar switched to HE", timeout_ms=6000)
    browser.eval("document.getElementById('btn-toggle-locale')?.click()")
    browser.wait_until("document.documentElement.lang === 'en'", "calendar switched back to EN", timeout_ms=6000)
    _assert_zero_hebrew_in_visible_text(browser, "#zone-calendar", context="tier5-calendar-live-en")
    browser.real_key("Escape", after_ms=200)
    browser.wait_until("!window.__fvpTest.vis('#zone-calendar')", "calendar closed", timeout_ms=6000)

    # (c) Fast double-click on `.bf-details-toggle` and `#btn-run-search`
    browser.eval(
        """
        (() => {
          const t = document.querySelector('#proposals-container .proposal-card .bf-details-toggle');
          if (t) { t.click(); t.click(); }
          return true;
        })()
        """
    )
    browser.pump(180)
    dbl_drawer = browser.eval(
        """
        (() => {
          const card = document.querySelector('#proposals-container .proposal-card');
          const t = card?.querySelector('.bf-details-toggle');
          const d = card?.querySelector('.bf-details-drawer');
          return {
            expanded: t ? t.getAttribute('aria-expanded') : null,
            drawerHidden: Boolean(d && (d.hidden || d.hasAttribute('hidden'))),
          };
        })()
        """
    )
    assert dbl_drawer == {"expanded": "false", "drawerHidden": True}, (
        f"Inconsistent state after rapid double-click on .bf-details-toggle: {dbl_drawer}"
    )

    _install_search_observer(browser)
    browser.eval(
        """
        (() => {
          const b = document.getElementById('btn-run-search');
          if (b) { b.click(); b.click(); }
          return true;
        })()
        """
    )
    browser.wait_until(
        "(window.__uxSearchCalls || 0) >= 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
        "search settled cleanly after rapid double-click",
        timeout_ms=15000,
    )
    browser.pump(250)

    # (d) Server HTTP 500 & invalid dates keep `.status-banner-card` visible and `#inventory-freshness-banner` clean (0 yellow banner)
    _switch_locale_via_ui(browser, "he", is_mobile=False)
    browser.eval(
        """
        (() => {
          window.__t5FailOnce = true;
          const origFetch = window.fetch.bind(window);
          window.fetch = async function(input, init) {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            if (window.__t5FailOnce && url.includes('/api/v1/vacations/search')) {
              window.__t5FailOnce = false;
              return new Response(JSON.stringify({detail: 'Simulated 500 server error'}), {
                status: 500,
                headers: {'Content-Type': 'application/json'},
              });
            }
            return origFetch(input, init);
          };
          return true;
        })()
        """
    )
    browser.real_click("#btn-run-search", after_ms=350)
    browser.wait_until(
        "window.__fvpTest.vis('#proposals-container .status-banner-card')",
        "HTTP 500 status banner card rendered",
        timeout_ms=10000,
    )
    err_500 = browser.eval(
        """
        ({
          statusVis: window.__fvpTest.vis('#proposals-container .status-banner-card'),
          infoVis: window.__fvpTest.vis('#inventory-freshness-banner'),
          zeroBannerExists: Boolean(document.getElementById('zero-points-search-alert')),
          awardNoteExists: Boolean(document.getElementById('award-source-note-banner')),
        })
        """
    )
    assert err_500 == {
        "statusVis": True,
        "infoVis": True,
        "zeroBannerExists": False,
        "awardNoteExists": False,
    }, f"Unified info bar degraded under HTTP 500: {err_500}"

    # Switch to EN while error banner is shown -> zero Hebrew in `#inventory-freshness-banner`
    _switch_locale_via_ui(browser, "en", is_mobile=False)
    _assert_zero_hebrew_in_visible_text(browser, "#inventory-freshness-banner", context="tier5-500-info-en")

    # Invalid inverted dates (departure after return) -> clean error status banner, clean info bar, 0 JS errors
    _set_date_value(browser, "#input-dep-date", "2027-05-15")
    _set_date_value(browser, "#input-ret-date", "2027-05-10")
    browser.real_click("#btn-run-search", after_ms=350)
    browser.wait_until(
        "window.__fvpTest.vis('#proposals-container .status-banner-card')",
        "invalid dates status banner rendered",
        timeout_ms=10000,
    )
    assert browser.vis("#inventory-freshness-banner") is True
    assert browser.eval("Boolean(document.getElementById('zero-points-search-alert'))") is False
    # Verify only the expected HTTP 422 resource status log occurred (ZERO uncaught JS exceptions)
    unexpected_errs = [e for e in browser.js_errors() if "422" not in e]
    assert unexpected_errs == [], f"Unexpected JS errors during 500/422 error resilience test: {unexpected_errs}"
    browser.clear_js_errors()
    cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="tier5-resilience-final")
    assert_browser_clean(browser, "test_tier5_live_locale_switch_double_click_and_error_info_bar_resilience")
